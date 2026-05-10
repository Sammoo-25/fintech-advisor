"""
AI orchestration service — Phase 2 single-agent implementation.

This is the central coordinator for AI interactions. In Phase 2 it operates
as a single agent. In Phase 4, this becomes the entry point for multi-agent
routing — the Router agent will live here and delegate to specialists.

The service:
1. Loads conversation history from DB
2. Loads user financial profile
3. Builds the system prompt with profile context
4. Constructs the context window (with truncation)
5. Calls the Anthropic client (streaming or non-streaming)
6. Persists the AI response to the DB
7. Updates token usage counters
8. Returns the result to the caller

Decision: The service does not know about HTTP. It receives plain Python types
and returns plain Python types. The endpoint layer handles SSE framing.
"""

import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from decimal import Decimal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.client import AnthropicClient
from app.ai.context import build_context, messages_from_db_records
from app.ai.exceptions import AITokenBudgetError
from app.ai.prompts import FinancialContext, build_system_prompt
from app.ai.token_counter import TokenBudgetTracker
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.conversations.models import ConversationChannel, MessageRole
from app.domains.conversations.repository import ConversationRepository
from app.domains.financial.repository import FinancialProfileRepository
from app.domains.users.models import User

logger = get_logger(__name__)


@dataclass
class ChatResult:
    """Returned by non-streaming chat calls."""
    content: str
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    input_tokens: int
    output_tokens: int
    model: str
    was_context_truncated: bool


@dataclass
class StreamChunk:
    """A single chunk from a streaming chat call."""
    text: str
    is_final: bool = False
    conversation_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class AIService:
    """
    Orchestrates AI interactions for a single user session.

    Instantiated per-request (not a singleton) so it holds per-request
    state like the budget tracker without threading issues.
    """

    def __init__(
        self,
        db: AsyncSession,
        client: AnthropicClient,
        user: User,
    ) -> None:
        self.db = db
        self.client = client
        self.user = user
        self.conv_repo = ConversationRepository(db)
        self.profile_repo = FinancialProfileRepository(db)

    async def chat(
        self,
        message: str,
        conversation_id: uuid.UUID | None = None,
        channel: ConversationChannel = ConversationChannel.WEB,
        streaming: bool = False,
    ) -> ChatResult:
        """
        Process a user message and return the AI response (non-streaming).
        """
        # 1. Load or create conversation
        conversation = await self._get_or_create_conversation(conversation_id, channel)

        # 2. Persist the user message immediately
        user_msg = await self.conv_repo.add_message(
            conversation_id=conversation.id,
            user_id=self.user.id,
            role=MessageRole.USER,
            content=message,
        )

        # 3. Load financial profile for context
        financial_ctx = await self._load_financial_context()

        # 4. Build system prompt
        system_prompt = build_system_prompt(financial_ctx)

        # 5. Load conversation history (excluding the message we just added)
        history_records = await self.conv_repo.get_messages(
            conversation_id=conversation.id,
            exclude_id=user_msg.id,
        )
        history = messages_from_db_records(history_records)

        # 6. Build context window with truncation
        context = build_context(
            system_prompt=system_prompt,
            history=history,
            new_message=message,
            conversation_summary=conversation.summary,
        )

        # 7. Check token budget
        budget = await self._load_budget_tracker()
        budget.check()

        # 8. Call Anthropic
        log = structlog.contextvars.get_contextvars()
        metadata = {
            "user_id": str(self.user.id),
            "conversation_id": str(conversation.id),
            "request_id": log.get("request_id", ""),
        }

        content, input_tokens, output_tokens = await self.client.complete(
            messages=context.messages,
            system=context.system_prompt,
            metadata=metadata,
        )

        # 9. Record token usage
        budget.record(input_tokens, output_tokens)
        budget.log_summary(str(self.user.id))
        await self._update_token_usage(input_tokens, output_tokens)

        # 10. Persist assistant response
        assistant_msg = await self.conv_repo.add_message(
            conversation_id=conversation.id,
            user_id=self.user.id,
            role=MessageRole.ASSISTANT,
            content=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            agent_name="advisor",
        )

        # 11. Update conversation token totals
        await self.conv_repo.increment_token_counts(
            conversation_id=conversation.id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

        return ChatResult(
            content=content,
            conversation_id=conversation.id,
            message_id=assistant_msg.id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=settings.ANTHROPIC_PRIMARY_MODEL,
            was_context_truncated=context.was_truncated,
        )

    async def stream_chat(
        self,
        message: str,
        conversation_id: uuid.UUID | None = None,
        channel: ConversationChannel = ConversationChannel.WEB,
    ) -> AsyncGenerator[StreamChunk, None]:
        """
        Process a user message and stream the AI response chunk by chunk.
        Yields StreamChunk objects. The final chunk has is_final=True and
        carries token counts.
        """
        conversation = await self._get_or_create_conversation(conversation_id, channel)

        user_msg = await self.conv_repo.add_message(
            conversation_id=conversation.id,
            user_id=self.user.id,
            role=MessageRole.USER,
            content=message,
        )

        financial_ctx = await self._load_financial_context()
        system_prompt = build_system_prompt(financial_ctx)

        history_records = await self.conv_repo.get_messages(
            conversation_id=conversation.id,
            exclude_id=user_msg.id,
        )
        history = messages_from_db_records(history_records)

        context = build_context(
            system_prompt=system_prompt,
            history=history,
            new_message=message,
            conversation_summary=conversation.summary,
        )

        budget = await self._load_budget_tracker()
        budget.check()

        log = structlog.contextvars.get_contextvars()
        metadata = {
            "user_id": str(self.user.id),
            "conversation_id": str(conversation.id),
            "request_id": log.get("request_id", ""),
        }

        accumulated_content = ""
        final_input_tokens = 0
        final_output_tokens = 0
        assistant_msg_id: uuid.UUID | None = None

        async for chunk_text, in_tok, out_tok in self.client.stream(
            messages=context.messages,
            system=context.system_prompt,
            metadata=metadata,
        ):
            if in_tok is not None:
                # Final sentinel from client.stream()
                final_input_tokens = in_tok or 0
                final_output_tokens = out_tok or 0

                assistant_msg = await self.conv_repo.add_message(
                    conversation_id=conversation.id,
                    user_id=self.user.id,
                    role=MessageRole.ASSISTANT,
                    content=accumulated_content,
                    input_tokens=final_input_tokens,
                    output_tokens=final_output_tokens,
                    agent_name="advisor",
                )
                assistant_msg_id = assistant_msg.id

                budget.record(final_input_tokens, final_output_tokens)
                budget.log_summary(str(self.user.id))
                await self._update_token_usage(final_input_tokens, final_output_tokens)
                await self.conv_repo.increment_token_counts(
                    conversation_id=conversation.id,
                    input_tokens=final_input_tokens,
                    output_tokens=final_output_tokens,
                )

                yield StreamChunk(
                    text="",
                    is_final=True,
                    conversation_id=conversation.id,
                    message_id=assistant_msg_id,
                    input_tokens=final_input_tokens,
                    output_tokens=final_output_tokens,
                )
            else:
                accumulated_content += chunk_text
                yield StreamChunk(
                    text=chunk_text,
                    is_final=False,
                    conversation_id=conversation.id,
                )

    # ── Private helpers ────────────────────────────────────────────────────────

    async def _get_or_create_conversation(
        self,
        conversation_id: uuid.UUID | None,
        channel: ConversationChannel,
    ):
        """Load existing or create new conversation."""
        if conversation_id:
            conv = await self.conv_repo.get_by_id(conversation_id, user_id=self.user.id)
            if conv:
                return conv
            logger.warning(
                "conversation_not_found_creating_new",
                conversation_id=str(conversation_id),
            )

        return await self.conv_repo.create(
            user_id=self.user.id,
            channel=channel,
        )

    async def _load_financial_context(self) -> FinancialContext | None:
        """Load the user's financial profile and convert to prompt context."""
        profile = await self.profile_repo.get_by_user_id(self.user.id)
        if not profile:
            return None

        goals = await self.profile_repo.get_active_goals(self.user.id)
        goal_dicts = [
            {
                "name": g.name,
                "target": float(g.target_amount),
                "current": float(g.current_amount),
                "deadline": g.deadline.isoformat() if g.deadline else None,
            }
            for g in goals
        ]

        return FinancialContext(
            currency=self.user.currency,
            country=self.user.country,
            monthly_income=profile.monthly_income,
            monthly_fixed_expenses=profile.monthly_fixed_expenses,
            monthly_variable_expenses=profile.monthly_variable_expenses,
            total_savings=profile.total_savings,
            total_debt=profile.total_debt,
            has_high_interest_debt=profile.has_high_interest_debt,
            emergency_fund_months=profile.emergency_fund_months,
            risk_tolerance=profile.risk_tolerance.value if profile.risk_tolerance else None,
            investment_experience=profile.investment_experience.value,
            monthly_investable_amount=profile.monthly_investable_amount,
            profile_completeness=profile.profile_completeness,
            active_goals=goal_dicts,
        )

    async def _load_budget_tracker(self) -> TokenBudgetTracker:
        """Load the user's current month token usage from DB."""
        used = await self.conv_repo.get_monthly_token_usage(
            user_id=self.user.id,
        )
        return TokenBudgetTracker(
            used=used,
            limit=settings.ANTHROPIC_MONTHLY_TOKEN_BUDGET,
        )

    async def _update_token_usage(
        self, input_tokens: int, output_tokens: int
    ) -> None:
        """Persist token usage to the monthly counter table."""
        await self.conv_repo.increment_monthly_usage(
            user_id=self.user.id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
