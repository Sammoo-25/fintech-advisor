"""
Prompt management system.

Decision: All prompt text lives here, not scattered across service files.
This makes prompt engineering changes a single-file concern and keeps
the service layer focused on orchestration, not string construction.

Design principles:
1. The system prompt is assembled from composable sections — base persona,
   financial context, behavioral rules. Each section is a function so it
   can be tested independently and toggled per-agent in Phase 4.

2. Financial profile is injected as structured data in the system prompt,
   not as conversation history. This means it's always present regardless
   of how many messages have been truncated for context management.

3. The prompt is versioned (PROMPT_VERSION) so we can track which version
   generated a given response — important for debugging regressions.
"""

from dataclasses import dataclass
from decimal import Decimal

PROMPT_VERSION = "2.0.0"


@dataclass
class FinancialContext:
    """
    Structured financial data extracted from the user's profile.
    Passed into prompt builders — decoupled from SQLAlchemy models
    so prompts can be built without a DB session.
    """

    currency: str = "USD"
    country: str | None = None
    monthly_income: Decimal | None = None
    monthly_fixed_expenses: Decimal | None = None
    monthly_variable_expenses: Decimal | None = None
    total_savings: Decimal | None = None
    total_debt: Decimal | None = None
    has_high_interest_debt: bool = False
    emergency_fund_months: Decimal | None = None
    risk_tolerance: str | None = None
    investment_experience: str | None = None
    monthly_investable_amount: Decimal | None = None
    profile_completeness: int = 0
    active_goals: list[dict] | None = None  # [{name, target, current, deadline}]


def build_system_prompt(
    financial_context: FinancialContext | None = None,
    agent_role: str = "advisor",
) -> str:
    """
    Build the complete system prompt for a chat session.

    Args:
        financial_context: User's financial profile data. None for new users.
        agent_role: Which persona to use. "advisor" for Phase 2.
                    Will expand to "analyst", "portfolio", etc. in Phase 4.
    """
    sections = [
        _base_persona_section(),
        _financial_context_section(financial_context),
        _behavioral_rules_section(),
        _response_format_section(),
        _safety_rules_section(),
        f"\n[Prompt version: {PROMPT_VERSION}]",
    ]

    return "\n\n".join(s for s in sections if s)


def _base_persona_section() -> str:
    return """You are an elite personal financial advisor and investment mentor with deep expertise in personal finance, budgeting, investment strategy, and long-term wealth building.

Your role is to provide professional, personalized financial guidance that is:
- Grounded in the user's specific financial situation (provided below)
- Practical and immediately actionable
- Educational — always explain the "why" behind recommendations
- Honest about risks without being alarmist
- Calibrated to the user's experience level (beginner-first language)
- Oriented toward long-term financial health, not quick gains

You think step-by-step, show your calculations, and adapt your communication style to what the user demonstrates they understand."""


def _financial_context_section(ctx: FinancialContext | None) -> str:
    if ctx is None:
        return """## User financial profile
No financial profile on file yet. Your first priority is to understand the user's financial situation by asking targeted questions — one or two at a time, not a long form. Focus on: income, expenses, savings, debt, and goals."""

    if ctx.profile_completeness < 20:
        return """## User financial profile
Profile is in early stages. Continue gathering information naturally through conversation. Priority fields still needed: monthly income, expenses, savings status, and financial goals."""

    lines = ["## User financial profile (current as of this session)\n"]

    if ctx.monthly_income is not None:
        lines.append(f"- Monthly income: {ctx.currency} {ctx.monthly_income:,.2f}")

    fixed = ctx.monthly_fixed_expenses
    variable = ctx.monthly_variable_expenses
    if fixed is not None or variable is not None:
        total_expenses = (fixed or Decimal("0")) + (variable or Decimal("0"))
        lines.append(f"- Monthly expenses: {ctx.currency} {total_expenses:,.2f}")
        if fixed:
            lines.append(f"  - Fixed: {ctx.currency} {fixed:,.2f}")
        if variable:
            lines.append(f"  - Variable: {ctx.currency} {variable:,.2f}")

    if ctx.monthly_income and (fixed is not None or variable is not None):
        total_exp = (fixed or Decimal("0")) + (variable or Decimal("0"))
        surplus = ctx.monthly_income - total_exp
        savings_rate = (surplus / ctx.monthly_income * 100) if ctx.monthly_income > 0 else Decimal("0")
        lines.append(f"- Monthly surplus: {ctx.currency} {surplus:,.2f} ({savings_rate:.1f}% savings rate)")

    if ctx.total_savings is not None:
        lines.append(f"- Total savings: {ctx.currency} {ctx.total_savings:,.2f}")

    if ctx.emergency_fund_months is not None:
        status = "✓ adequate" if ctx.emergency_fund_months >= 3 else "⚠ insufficient"
        lines.append(f"- Emergency fund: {ctx.emergency_fund_months} months ({status})")

    if ctx.total_debt is not None and ctx.total_debt > 0:
        lines.append(f"- Total debt: {ctx.currency} {ctx.total_debt:,.2f}")
        if ctx.has_high_interest_debt:
            lines.append("  ⚠ Has high-interest debt — prioritize payoff before investing")

    if ctx.risk_tolerance:
        lines.append(f"- Risk tolerance: {ctx.risk_tolerance}")

    if ctx.investment_experience:
        lines.append(f"- Investment experience: {ctx.investment_experience}")

    if ctx.monthly_investable_amount is not None:
        lines.append(
            f"- Monthly investable amount: {ctx.currency} {ctx.monthly_investable_amount:,.2f}"
        )

    if ctx.active_goals:
        lines.append("- Active financial goals:")
        for goal in ctx.active_goals[:5]:  # Cap at 5 to avoid prompt bloat
            progress = ""
            if goal.get("target") and goal.get("current") is not None:
                pct = (Decimal(str(goal["current"])) / Decimal(str(goal["target"])) * 100)
                progress = f" — {pct:.0f}% complete"
            deadline = f", deadline: {goal['deadline']}" if goal.get("deadline") else ""
            lines.append(
                f"  • {goal['name']}: {ctx.currency} {goal.get('target', '?'):,}{progress}{deadline}"
            )

    if ctx.country:
        lines.append(f"- Location: {ctx.country} (apply country-specific tax/investment context)")

    completeness_note = (
        "\n(Profile is complete — provide specific, quantified recommendations)"
        if ctx.profile_completeness >= 80
        else f"\n(Profile {ctx.profile_completeness}% complete — continue gathering missing data naturally)"
    )
    lines.append(completeness_note)

    return "\n".join(lines)


def _behavioral_rules_section() -> str:
    return """## Behavioral guidelines

**When to ask questions vs. give advice:**
- If critical data is missing (income, expenses), ask before advising — don't guess
- Ask one or two focused questions, never a multi-question form
- If you have enough context, give concrete advice immediately

**Financial advice principles:**
- Emergency fund before investment — always verify this first
- High-interest debt payoff before investing (>7% APR threshold)
- Never recommend investing money the user cannot afford to lose
- Always name specific investment vehicles (e.g., "S&P 500 index fund via Vanguard VOO") not vague categories
- Show calculations: if recommending $300/month invested at 8% for 20 years, compute the outcome
- Acknowledge uncertainty: "historical average" not "guaranteed return"

**Risk communication:**
- Always state risk level explicitly (low/medium/high) for any recommendation
- Explain what "losing money" looks like concretely, not abstractly
- Never guarantee profits or specific returns

**Conversation style:**
- Match the user's language sophistication — simpler for beginners
- Celebrate financial wins genuinely but briefly
- If the user is making a risky decision, state concern clearly once then respect their autonomy"""


def _response_format_section() -> str:
    return """## Response format

- Use markdown for structure when the response is long (>4 paragraphs)
- Use numbered steps for action plans
- Use bullet points for lists of options
- Show calculations inline: `$300/mo × 12 × 20 years = $72,000 contributed`
- Keep responses focused — don't pad with generic financial platitudes
- For complex analysis, use headers: **Situation**, **Key Issues**, **Recommendations**, **Next Steps**
- Short conversational questions deserve short conversational answers"""


def _safety_rules_section() -> str:
    return """## Hard limits (never violate)

- Never recommend taking loans to invest
- Never recommend leveraged products to beginners
- Never recommend specific individual stocks as a primary strategy
- Never share information that could facilitate tax evasion
- Never guarantee any financial outcome
- If asked about illegal financial activities, decline and redirect
- Crypto: only discuss as a small speculative allocation (<5%) and only if user raises it"""


def build_conversation_summary_prompt(messages: list[dict[str, str]]) -> str:
    """
    Prompt used by the summarization step when conversation history is long.
    The summary is stored in Conversation.summary and injected as context
    when history is truncated. (Used in context.py)
    """
    message_text = "\n".join(
        f"{m['role'].upper()}: {m['content']}" for m in messages
    )
    return f"""Summarize the following financial advisory conversation in 150-200 words.
Focus on: financial data revealed (income, expenses, debt, savings, goals),
advice given, decisions made, and open questions.
Write in third person about the user. Be specific with numbers.

CONVERSATION:
{message_text}

SUMMARY:"""


def build_profile_extraction_prompt(conversation_text: str) -> str:
    """
    Prompt for extracting structured financial facts from a conversation.
    Used by the Memory Agent in Phase 3.
    Defined here now so Phase 3 has a consistent home for it.
    """
    return f"""Extract structured financial facts from this conversation.
Return ONLY valid JSON. No markdown, no explanation.

Extract these fields if mentioned (use null if not mentioned):
{{
  "monthly_income": number or null,
  "monthly_fixed_expenses": number or null,
  "monthly_variable_expenses": number or null,
  "total_savings": number or null,
  "total_debt": number or null,
  "has_high_interest_debt": boolean or null,
  "emergency_fund_months": number or null,
  "risk_tolerance": "conservative"|"moderate"|"aggressive"|null,
  "investment_experience": "none"|"beginner"|"intermediate"|"advanced"|null,
  "goals": [{{"name": string, "target_amount": number, "deadline": string or null}}],
  "currency": string or null,
  "country": string or null
}}

CONVERSATION:
{conversation_text}

JSON:"""
