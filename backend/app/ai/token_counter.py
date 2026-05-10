"""
Token counting and budget management.

Decision: We estimate token counts before sending to Anthropic using tiktoken's
cl100k_base encoding, which approximates Claude's tokenizer closely enough for
our purposes (within ~5%). Exact counts come back in the API response and are
persisted to the DB for accurate budget tracking.

Why track tokens at all?
- Anthropic charges per token. Untracked usage = unpredictable bills.
- Per-user monthly budgets protect against abuse and runaway agentic loops.
- Token counts feed the context window management algorithm in context.py.

Why tiktoken instead of Anthropic's count_tokens API?
- count_tokens makes an API call for every estimation — too slow for
  real-time context management decisions.
- tiktoken runs locally in microseconds.
- We use actual counts from API responses for billing/budget, not estimates.
"""

from functools import lru_cache

import tiktoken

from app.core.logging import get_logger

logger = get_logger(__name__)

# Claude uses a BPE tokenizer close to cl100k_base (GPT-4's encoding).
# This gives us ~95% accuracy without needing an API round-trip.
ENCODING_NAME = "cl100k_base"

# Overhead per message in the messages array (role token, formatting)
MESSAGE_OVERHEAD_TOKENS = 4
REPLY_OVERHEAD_TOKENS = 3  # Added to every response


@lru_cache(maxsize=1)
def _get_encoding() -> tiktoken.Encoding:
    """Load tokenizer once and cache — it's expensive to initialize."""
    return tiktoken.get_encoding(ENCODING_NAME)


def count_tokens(text: str) -> int:
    """
    Estimate the token count for a string.
    Fast local estimation using tiktoken.
    """
    if not text:
        return 0
    enc = _get_encoding()
    return len(enc.encode(text))


def count_message_tokens(role: str, content: str) -> int:
    """
    Estimate tokens for a single message dict as Anthropic counts it.
    Includes per-message overhead beyond raw content tokens.
    """
    return count_tokens(content) + MESSAGE_OVERHEAD_TOKENS


def estimate_messages_tokens(messages: list[dict[str, str]]) -> int:
    """
    Estimate total tokens for a list of message dicts.
    Used by context.py to decide which history to include.
    """
    total = REPLY_OVERHEAD_TOKENS  # Base overhead
    for msg in messages:
        total += count_message_tokens(msg.get("role", ""), msg.get("content", ""))
    return total


def estimate_system_prompt_tokens(system_prompt: str) -> int:
    """
    Estimate tokens used by the system prompt.
    System prompts have slightly different overhead than messages.
    """
    return count_tokens(system_prompt) + MESSAGE_OVERHEAD_TOKENS


class TokenBudgetTracker:
    """
    Tracks remaining token budget for a user within a request context.
    Holds a local copy of the budget state for fast in-memory checks
    during a request — DB is updated asynchronously after response.

    Usage:
        tracker = TokenBudgetTracker(used=50_000, limit=1_000_000)
        tracker.check()  # raises AITokenBudgetError if exceeded
        tracker.record(input_tokens=200, output_tokens=800)
        new_total = tracker.session_total
    """

    def __init__(self, used: int, limit: int) -> None:
        self.used = used
        self.limit = limit
        self._session_input = 0
        self._session_output = 0

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    @property
    def session_total(self) -> int:
        return self._session_input + self._session_output

    def check(self) -> None:
        """
        Raise AITokenBudgetError if the budget is exhausted.
        Call this before each AI call in a session.
        """
        from app.ai.exceptions import AITokenBudgetError
        if self.used >= self.limit:
            raise AITokenBudgetError(used=self.used, limit=self.limit)

    def record(self, input_tokens: int, output_tokens: int) -> None:
        """
        Record actual token usage from an API response.
        Updates both session totals and the running used counter.
        """
        self._session_input += input_tokens
        self._session_output += output_tokens
        self.used += input_tokens + output_tokens

    def log_summary(self, user_id: str) -> None:
        """Log session token usage for observability."""
        logger.info(
            "token_usage_session",
            user_id=user_id,
            session_input_tokens=self._session_input,
            session_output_tokens=self._session_output,
            session_total=self.session_total,
            budget_used=self.used,
            budget_limit=self.limit,
            budget_remaining=self.remaining,
        )
