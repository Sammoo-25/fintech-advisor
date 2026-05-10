"""
Conversation repository.

Handles all database access for Conversation, Message, and the
monthly token usage counter (UserTokenUsage).

Decision: Token usage is tracked in a separate table (user_token_usage)
rather than summing messages. This makes monthly totals an O(1) lookup
instead of an expensive aggregate over potentially millions of rows.
"""

import uuid
from datetime import UTC, datetime, date

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.conversations.models import (
    Conversation,
    ConversationChannel,
    ConversationStatus,
    Message,
    MessageRole,
)

logger = get_logger(__name__)


class ConversationRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── Conversation CRUD ──────────────────────────────────────────────────────

    async def create(
        self,
        user_id: uuid.UUID,
        channel: ConversationChannel = ConversationChannel.WEB,
        title: str | None = None,
        telegram_chat_id: str | None = None,
    ) -> Conversation:
        conv = Conversation(
            user_id=user_id,
            channel=channel,
            title=title,
            telegram_chat_id=telegram_chat_id,
        )
        self.db.add(conv)
        await self.db.flush()
        logger.info("conversation_created", conversation_id=str(conv.id), channel=channel)
        return conv

    async def get_by_id(
        self,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
    ) -> Conversation | None:
        conditions = [
            Conversation.id == conversation_id,
            Conversation.deleted_at.is_(None),
        ]
        if user_id:
            conditions.append(Conversation.user_id == user_id)

        result = await self.db.execute(
            select(Conversation).where(and_(*conditions))
        )
        return result.scalar_one_or_none()

    async def get_user_conversations(
        self,
        user_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
        status: ConversationStatus | None = None,
    ) -> list[Conversation]:
        conditions = [
            Conversation.user_id == user_id,
            Conversation.deleted_at.is_(None),
        ]
        if status:
            conditions.append(Conversation.status == status)

        result = await self.db.execute(
            select(Conversation)
            .where(and_(*conditions))
            .order_by(Conversation.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def update_summary(self, conversation_id: uuid.UUID, summary: str) -> None:
        await self.db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(summary=summary)
        )

    async def update_title(self, conversation_id: uuid.UUID, title: str) -> None:
        await self.db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(title=title)
        )

    async def increment_token_counts(
        self,
        conversation_id: uuid.UUID,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        await self.db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(
                total_input_tokens=Conversation.total_input_tokens + input_tokens,
                total_output_tokens=Conversation.total_output_tokens + output_tokens,
            )
        )

    async def soft_delete(self, conversation_id: uuid.UUID, user_id: uuid.UUID) -> None:
        await self.db.execute(
            update(Conversation)
            .where(
                and_(
                    Conversation.id == conversation_id,
                    Conversation.user_id == user_id,
                )
            )
            .values(deleted_at=datetime.now(UTC), status=ConversationStatus.ARCHIVED)
        )

    # ── Message CRUD ───────────────────────────────────────────────────────────

    async def add_message(
        self,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
        role: MessageRole,
        content: str,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        agent_name: str | None = None,
    ) -> Message:
        msg = Message(
            conversation_id=conversation_id,
            user_id=user_id,
            role=role,
            content=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            agent_name=agent_name,
        )
        self.db.add(msg)
        await self.db.flush()
        return msg

    async def get_messages(
        self,
        conversation_id: uuid.UUID,
        limit: int | None = None,
        exclude_id: uuid.UUID | None = None,
    ) -> list[Message]:
        conditions = [Message.conversation_id == conversation_id]
        if exclude_id:
            conditions.append(Message.id != exclude_id)

        q = (
            select(Message)
            .where(and_(*conditions))
            .order_by(Message.created_at.asc())
        )
        if limit:
            q = q.limit(limit)

        result = await self.db.execute(q)
        return list(result.scalars().all())

    async def get_message_count(self, conversation_id: uuid.UUID) -> int:
        result = await self.db.execute(
            select(func.count(Message.id)).where(
                Message.conversation_id == conversation_id
            )
        )
        return result.scalar_one()

    # ── Token budget ────────────────────────────────────────────────────────────

    async def get_monthly_token_usage(self, user_id: uuid.UUID) -> int:
        from app.domains.conversations.models import UserTokenUsage
        today = date.today()
        result = await self.db.execute(
            select(UserTokenUsage).where(
                and_(
                    UserTokenUsage.user_id == user_id,
                    UserTokenUsage.year == today.year,
                    UserTokenUsage.month == today.month,
                )
            )
        )
        record = result.scalar_one_or_none()
        return record.total_tokens if record else 0

    async def increment_monthly_usage(
        self,
        user_id: uuid.UUID,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        from sqlalchemy.dialects.postgresql import insert
        from app.domains.conversations.models import UserTokenUsage

        today = date.today()
        total = input_tokens + output_tokens

        stmt = insert(UserTokenUsage).values(
            user_id=user_id,
            year=today.year,
            month=today.month,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total,
        ).on_conflict_do_update(
            index_elements=["user_id", "year", "month"],
            set_={
                "input_tokens": UserTokenUsage.input_tokens + input_tokens,
                "output_tokens": UserTokenUsage.output_tokens + output_tokens,
                "total_tokens": UserTokenUsage.total_tokens + total,
            },
        )
        await self.db.execute(stmt)
