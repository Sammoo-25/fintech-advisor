"""
Conversation service — lifecycle management above the repository layer.
The AI orchestration itself lives in app/ai/service.py.
This service handles: listing, deleting, and retrieving conversation history.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.domains.conversations.models import ConversationChannel, ConversationStatus
from app.domains.conversations.repository import ConversationRepository
from app.domains.conversations.schemas import (
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationResponse,
    MessageResponse,
    TokenUsageResponse,
)
from app.core.config import settings


class ConversationService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = ConversationRepository(db)

    async def list_conversations(
        self,
        user_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> ConversationListResponse:
        convs = await self.repo.get_user_conversations(
            user_id=user_id,
            limit=limit,
            offset=offset,
            status=ConversationStatus.ACTIVE,
        )
        return ConversationListResponse(
            conversations=[ConversationResponse.model_validate(c) for c in convs],
            total=len(convs),
            limit=limit,
            offset=offset,
        )

    async def get_conversation_with_messages(
        self,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> ConversationDetailResponse:
        conv = await self.repo.get_by_id(conversation_id, user_id=user_id)
        if not conv:
            raise NotFoundError("Conversation", conversation_id)

        messages = await self.repo.get_messages(conversation_id=conversation_id)
        return ConversationDetailResponse(
            **ConversationResponse.model_validate(conv).model_dump(),
            messages=[MessageResponse.model_validate(m) for m in messages],
        )

    async def delete_conversation(
        self,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        conv = await self.repo.get_by_id(conversation_id, user_id=user_id)
        if not conv:
            raise NotFoundError("Conversation", conversation_id)
        await self.repo.soft_delete(conversation_id=conversation_id, user_id=user_id)

    async def get_token_usage(self, user_id: uuid.UUID) -> TokenUsageResponse:
        used = await self.repo.get_monthly_token_usage(user_id=user_id)
        limit = settings.ANTHROPIC_MONTHLY_TOKEN_BUDGET
        remaining = max(0, limit - used)
        pct = round((used / limit * 100) if limit else 0, 1)
        return TokenUsageResponse(
            used=used,
            limit=limit,
            remaining=remaining,
            percentage_used=pct,
        )
