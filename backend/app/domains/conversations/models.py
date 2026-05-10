"""
Conversation domain models.

Conversation: A chat session with a start time and optional summary.
Message: An individual turn in a conversation (user or assistant).

Decision: Messages are never deleted — they form the audit trail and
training signal. Conversations are soft-deleted when a user requests
history deletion. pgvector embeddings are stored on Message for Phase 3
semantic search — the column exists but is nullable until the embedding
worker populates it.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin


class ConversationChannel(str, enum.Enum):
    WEB = "web"
    TELEGRAM = "telegram"
    API = "api"


class MessageRole(str, enum.Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class ConversationStatus(str, enum.Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class Conversation(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """
    A conversation session. Groups messages for display and context loading.
    The 'summary' field is populated by the Memory Agent at session end.
    """

    __tablename__ = "conversations"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    channel: Mapped[ConversationChannel] = mapped_column(
        Enum(ConversationChannel, name="conversation_channel_enum"),
        default=ConversationChannel.WEB,
        nullable=False,
    )

    status: Mapped[ConversationStatus] = mapped_column(
        Enum(ConversationStatus, name="conversation_status_enum"),
        default=ConversationStatus.ACTIVE,
        nullable=False,
    )

    title: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Set by the Memory Agent after session ends (Phase 3)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Token accounting — updated as messages are added
    total_input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Telegram-specific: the chat ID for threading responses
    telegram_chat_id: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Relationships
    messages: Mapped[list["Message"]] = relationship(
        "Message",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.created_at",
        lazy="select",
    )

    __table_args__ = (
        Index("ix_conversations_user_status", "user_id", "status"),
        Index("ix_conversations_user_created", "user_id", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<Conversation id={self.id} user_id={self.user_id} channel={self.channel}>"


class Message(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    A single turn in a conversation.

    Embedding is populated asynchronously by the Memory Agent in Phase 3.
    The Column definition is here now so Alembic generates the schema correctly —
    enables zero-downtime Phase 3 rollout.
    """

    __tablename__ = "messages"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    role: Mapped[MessageRole] = mapped_column(
        Enum(MessageRole, name="message_role_enum"),
        nullable=False,
    )

    content: Mapped[str] = mapped_column(Text, nullable=False)

    # Token usage (populated when role=assistant)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Which agent generated this response (Phase 4)
    agent_name: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Phase 3: pgvector embedding stored here after async processing
    # We define the column now so schema is ready; left NULL until populated
    # embedding: Mapped[Vector | None] — added in Phase 3 migration

    # Relationship
    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")

    __table_args__ = (
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
        Index("ix_messages_user_id", "user_id"),
    )

    def __repr__(self) -> str:
        preview = self.content[:50].replace("\n", " ") if self.content else ""
        return f"<Message id={self.id} role={self.role} content='{preview}...'>"


class UserTokenUsage(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Monthly token usage counter per user.

    Decision: One row per (user, year, month). Upserted atomically on each
    AI call. This gives O(1) budget checks and simple monthly resets without
    a cron job — the month boundary is handled by the query key.
    """

    __tablename__ = "user_token_usage"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    year: Mapped[int] = mapped_column(nullable=False)
    month: Mapped[int] = mapped_column(nullable=False)
    input_tokens: Mapped[int] = mapped_column(default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(default=0, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "year", "month", name="uq_token_usage_user_month"),
        Index("ix_token_usage_user_month", "user_id", "year", "month"),
    )

    def __repr__(self) -> str:
        return f"<UserTokenUsage user={self.user_id} {self.year}-{self.month:02d} total={self.total_tokens}>"
