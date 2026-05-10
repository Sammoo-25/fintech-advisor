"""
Chat API endpoints.

Three endpoint groups:
1. POST /chat — send a message, get a response (streaming or not)
2. GET /chat/conversations — list the user's conversations
3. GET /chat/conversations/{id} — full conversation with messages
4. DELETE /chat/conversations/{id} — soft-delete a conversation
5. GET /chat/token-usage — check monthly token budget

Decision: We support both streaming and non-streaming from the same POST endpoint,
controlled by the `stream` field in the request body. This is cleaner than two
separate endpoints and lets clients switch modes without changing the URL.

SSE format (streaming):
    data: {"type":"chunk","content":"Hello"}\n\n
    data: {"type":"chunk","content":" there"}\n\n
    data: {"type":"done","conversation_id":"...","input_tokens":120}\n\n

On error during stream:
    data: {"type":"error","error":"Rate limit exceeded"}\n\n
"""

import uuid
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.ai.client import AnthropicClient, get_ai_client
from app.ai.exceptions import (
    AIContextLengthError,
    AIRateLimitError,
    AIServiceError,
    AITimeoutError,
    AITokenBudgetError,
)
from app.ai.service import AIService
from app.api.v1.dependencies.auth import get_current_active_user
from app.api.v1.dependencies.database import get_db
from app.api.v1.dependencies.rate_limit import chat_rate_limit
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.domains.conversations.models import ConversationChannel
from app.domains.conversations.schemas import (
    ChatRequest,
    ChatResponse,
    ConversationDetailResponse,
    ConversationListResponse,
    StreamEvent,
    TokenUsageResponse,
)
from app.domains.conversations.service import ConversationService
from app.domains.users.models import User

router = APIRouter(prefix="/chat", tags=["Chat"])
logger = get_logger(__name__)


@router.post(
    "",
    summary="Send a message to the AI advisor",
    response_model=ChatResponse,
    responses={
        200: {"description": "Non-streaming JSON response"},
        429: {"description": "Rate limit or token budget exceeded"},
        502: {"description": "AI service unavailable"},
    },
)
async def chat(
    request_data: ChatRequest,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
    ai_client: AnthropicClient = Depends(get_ai_client),
    _: None = Depends(chat_rate_limit),
) -> ChatResponse | StreamingResponse:
    """
    Send a message and receive a response from the AI financial advisor.

    Set `stream: true` in the request body to receive a Server-Sent Events stream.
    Set `conversation_id` to continue an existing conversation.
    Omit `conversation_id` to start a new conversation.
    """
    service = AIService(db=db, client=ai_client, user=current_user)

    if request_data.stream:
        return EventSourceResponse(
            _stream_generator(
                service=service,
                message=request_data.message,
                conversation_id=request_data.conversation_id,
            ),
            media_type="text/event-stream",
        )

    # Non-streaming path
    result = await service.chat(
        message=request_data.message,
        conversation_id=request_data.conversation_id,
        channel=ConversationChannel.WEB,
    )

    return ChatResponse(
        conversation_id=result.conversation_id,
        message_id=result.message_id,
        content=result.content,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        model=result.model,
        was_context_truncated=result.was_context_truncated,
    )


async def _stream_generator(
    service: AIService,
    message: str,
    conversation_id: uuid.UUID | None,
) -> AsyncGenerator[dict, None]:
    """
    Inner generator for the SSE stream.
    Yields dicts that sse-starlette serializes to SSE events.
    Handles AI errors gracefully by sending an error event instead of crashing.
    """
    try:
        async for chunk in service.stream_chat(
            message=message,
            conversation_id=conversation_id,
            channel=ConversationChannel.WEB,
        ):
            if chunk.is_final:
                event = StreamEvent(
                    type="done",
                    conversation_id=str(chunk.conversation_id) if chunk.conversation_id else None,
                    message_id=str(chunk.message_id) if chunk.message_id else None,
                    input_tokens=chunk.input_tokens,
                    output_tokens=chunk.output_tokens,
                )
            else:
                event = StreamEvent(
                    type="chunk",
                    content=chunk.text,
                    conversation_id=str(chunk.conversation_id) if chunk.conversation_id else None,
                )

            yield {"data": event.model_dump_json()}

    except AITokenBudgetError as e:
        logger.warning("stream_token_budget_exceeded", error=str(e))
        yield {"data": StreamEvent(type="error", error=e.message).model_dump_json()}
    except AIRateLimitError as e:
        logger.warning("stream_rate_limit", retry_after=e.retry_after)
        yield {"data": StreamEvent(type="error", error=e.message).model_dump_json()}
    except AIContextLengthError as e:
        logger.warning("stream_context_length_error")
        yield {"data": StreamEvent(type="error", error=e.message).model_dump_json()}
    except AITimeoutError:
        logger.error("stream_timeout")
        yield {"data": StreamEvent(type="error", error="AI response timed out").model_dump_json()}
    except AIServiceError as e:
        logger.error("stream_service_error", error=str(e))
        yield {"data": StreamEvent(type="error", error="AI service error").model_dump_json()}
    except Exception as e:
        logger.exception("stream_unexpected_error", error=str(e))
        yield {"data": StreamEvent(type="error", error="Unexpected error").model_dump_json()}


# ── Conversation management ────────────────────────────────────────────────────

@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    summary="List conversations",
)
async def list_conversations(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> ConversationListResponse:
    """List the authenticated user's conversations, newest first."""
    service = ConversationService(db)
    return await service.list_conversations(
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Get conversation with messages",
)
async def get_conversation(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> ConversationDetailResponse:
    """Get a specific conversation and all its messages."""
    service = ConversationService(db)
    return await service.get_conversation_with_messages(
        conversation_id=conversation_id,
        user_id=current_user.id,
    )


@router.delete(
    "/conversations/{conversation_id}",
    status_code=204,
    summary="Delete a conversation",
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Soft-delete a conversation (messages are retained for audit trail)."""
    service = ConversationService(db)
    await service.delete_conversation(
        conversation_id=conversation_id,
        user_id=current_user.id,
    )


@router.get(
    "/token-usage",
    response_model=TokenUsageResponse,
    summary="Check monthly AI token usage",
)
async def get_token_usage(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> TokenUsageResponse:
    """Return the current user's monthly AI token usage and remaining budget."""
    service = ConversationService(db)
    return await service.get_token_usage(user_id=current_user.id)
