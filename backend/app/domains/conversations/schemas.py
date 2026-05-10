"""
Conversation domain Pydantic schemas — request/response for chat API.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.domains.conversations.models import ConversationChannel, MessageRole


# ── Chat request/response ──────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=32_000)
    conversation_id: uuid.UUID | None = None
    stream: bool = False


class ChatResponse(BaseModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    content: str
    input_tokens: int
    output_tokens: int
    model: str
    was_context_truncated: bool = False


class StreamEvent(BaseModel):
    """SSE event payload for streaming responses."""
    type: Literal["chunk", "done", "error"]
    content: str = ""
    conversation_id: str | None = None
    message_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: str | None = None


# ── Conversation list/detail ───────────────────────────────────────────────────

class MessageResponse(BaseModel):
    id: uuid.UUID
    role: MessageRole
    content: str
    input_tokens: int | None
    output_tokens: int | None
    agent_name: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationResponse(BaseModel):
    id: uuid.UUID
    channel: ConversationChannel
    title: str | None
    summary: str | None
    total_input_tokens: int
    total_output_tokens: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ConversationDetailResponse(ConversationResponse):
    messages: list[MessageResponse] = []


class ConversationListResponse(BaseModel):
    conversations: list[ConversationResponse]
    total: int
    limit: int
    offset: int


# ── Token usage ────────────────────────────────────────────────────────────────

class TokenUsageResponse(BaseModel):
    used: int
    limit: int
    remaining: int
    percentage_used: float
