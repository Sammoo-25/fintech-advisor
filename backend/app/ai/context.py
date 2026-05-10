"""
Context window management.

The hardest problem in production LLM systems is fitting a long conversation
history into a finite context window without losing coherence.

Our strategy (in priority order):
1. Always include the system prompt (never truncate).
2. Always include the last N messages verbatim (recency is most important).
3. If a conversation summary exists (set by Memory Agent in Phase 3),
   inject it as a synthetic "assistant" message before the kept history.
4. Fill remaining token budget with older messages, newest-first.
5. If a single message exceeds the budget, raise AIContextLengthError.

Context budget allocation:
  Total model limit:           200,000 tokens  (claude-3-5-sonnet)
  Reserved for output:          4,096 tokens   (ANTHROPIC_MAX_TOKENS)
  Reserved for system prompt:  ~2,000 tokens   (estimated)
  Safety buffer:                1,000 tokens
  Available for history:     ~192,904 tokens
"""

from dataclasses import dataclass

from app.ai.exceptions import AIContextLengthError
from app.ai.token_counter import (
    count_message_tokens,
    estimate_messages_tokens,
    estimate_system_prompt_tokens,
)
from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Model context limits (tokens)
MODEL_CONTEXT_LIMITS: dict[str, int] = {
    "claude-sonnet-4-20250514": 200_000,
    "claude-haiku-4-5-20251001": 200_000,
    "claude-opus-4-6": 200_000,
}

# How many of the most recent messages to always keep verbatim
ALWAYS_KEEP_LAST_N = 6

# Token safety buffer — never use the absolute limit
SAFETY_BUFFER = 1_000


@dataclass
class BuiltContext:
    """The result of context building — everything needed to make an API call."""
    messages: list[dict[str, str]]
    system_prompt: str
    estimated_input_tokens: int
    history_messages_included: int
    was_truncated: bool
    truncation_reason: str | None = None


def build_context(
    system_prompt: str,
    history: list[dict[str, str]],
    new_message: str,
    conversation_summary: str | None = None,
    max_output_tokens: int | None = None,
) -> BuiltContext:
    """
    Build the final messages array to send to Anthropic.

    Args:
        system_prompt: The assembled system prompt (from prompts.py).
        history: All previous messages as [{"role": ..., "content": ...}].
                 Ordered oldest → newest. Does NOT include the new message.
        new_message: The user's current message text.
        conversation_summary: Optional summary of older history (Phase 3).
        max_output_tokens: Tokens to reserve for the response.

    Returns:
        BuiltContext with the trimmed messages list and metadata.

    Raises:
        AIContextLengthError: If the new message alone exceeds the budget.
    """
    output_tokens = max_output_tokens or settings.ANTHROPIC_MAX_TOKENS
    model = settings.ANTHROPIC_PRIMARY_MODEL
    context_limit = MODEL_CONTEXT_LIMITS.get(model, 200_000)

    # Calculate available token budget for messages
    system_tokens = estimate_system_prompt_tokens(system_prompt)
    available = context_limit - system_tokens - output_tokens - SAFETY_BUFFER

    # The new user message always goes in
    new_msg = {"role": "user", "content": new_message}
    new_msg_tokens = count_message_tokens("user", new_message)

    if new_msg_tokens > available:
        raise AIContextLengthError(token_count=new_msg_tokens, limit=available)

    remaining = available - new_msg_tokens

    final_messages: list[dict[str, str]] = []
    was_truncated = False
    truncation_reason = None

    if not history:
        final_messages = [new_msg]
        return BuiltContext(
            messages=final_messages,
            system_prompt=system_prompt,
            estimated_input_tokens=system_tokens + new_msg_tokens,
            history_messages_included=0,
            was_truncated=False,
        )

    # Step 1: Always keep the last N messages
    recent = history[-ALWAYS_KEEP_LAST_N:]
    recent_tokens = estimate_messages_tokens(recent)

    if recent_tokens > remaining:
        recent = _fit_messages_to_budget(history, remaining)
        was_truncated = True
        truncation_reason = "recent_messages_too_large"

    remaining -= estimate_messages_tokens(recent)

    # Step 2: Inject conversation summary if available and we have older history
    summary_msg = None
    older_history = history[: -ALWAYS_KEEP_LAST_N] if len(history) > ALWAYS_KEEP_LAST_N else []

    if conversation_summary and older_history:
        summary_text = (
            f"[Summary of earlier conversation]\n{conversation_summary}"
        )
        summary_tokens = count_message_tokens("assistant", summary_text)
        if summary_tokens <= remaining:
            summary_msg = {"role": "assistant", "content": summary_text}
            remaining -= summary_tokens
            was_truncated = bool(older_history)
            truncation_reason = truncation_reason or "history_summarized"

    # Step 3: Fill remaining budget with older history (newest first within older block)
    older_included = []
    if older_history and not summary_msg:
        for msg in reversed(older_history):
            msg_tokens = count_message_tokens(msg["role"], msg["content"])
            if msg_tokens <= remaining:
                older_included.insert(0, msg)
                remaining -= msg_tokens
            else:
                was_truncated = True
                truncation_reason = truncation_reason or "token_budget_exceeded"
                break

    # Assemble final message list
    if summary_msg:
        final_messages = [summary_msg] + recent + [new_msg]
    else:
        final_messages = older_included + recent + [new_msg]

    total_estimated = system_tokens + (available - remaining)

    if was_truncated:
        logger.info(
            "context_truncated",
            reason=truncation_reason,
            history_total=len(history),
            history_included=len(final_messages) - 1,
            estimated_tokens=total_estimated,
        )

    return BuiltContext(
        messages=final_messages,
        system_prompt=system_prompt,
        estimated_input_tokens=total_estimated,
        history_messages_included=len(final_messages) - 1,
        was_truncated=was_truncated,
        truncation_reason=truncation_reason,
    )


def _fit_messages_to_budget(
    messages: list[dict[str, str]],
    budget: int,
) -> list[dict[str, str]]:
    """Greedily select messages from the end of history that fit in budget."""
    selected: list[dict[str, str]] = []
    used = 0
    for msg in reversed(messages):
        tokens = count_message_tokens(msg["role"], msg["content"])
        if used + tokens <= budget:
            selected.insert(0, msg)
            used += tokens
        else:
            break
    return selected


def messages_from_db_records(
    db_messages: list,
) -> list[dict[str, str]]:
    """
    Convert SQLAlchemy Message model instances to the dict format
    expected by the Anthropic API and our context builder.
    """
    result = []
    for msg in db_messages:
        role = msg.role.value if hasattr(msg.role, "value") else str(msg.role)
        # Anthropic only accepts "user" and "assistant" roles in messages array
        if role == "system":
            continue
        result.append({"role": role, "content": msg.content})
    return result
