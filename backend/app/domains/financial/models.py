"""
Financial domain models.

FinancialProfile: The canonical snapshot of a user's financial situation.
Goal: A named, time-bound financial target.
Account: A financial account (bank, investment, debt) with a tracked balance.

Decision: Financial amounts use Python Decimal (via SQLAlchemy Numeric) — never
float. Float arithmetic is non-deterministic for financial calculations.
"""

import enum
import uuid
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    DateTime,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin


class RiskTolerance(str, enum.Enum):
    CONSERVATIVE = "conservative"
    MODERATE = "moderate"
    AGGRESSIVE = "aggressive"


class InvestmentExperience(str, enum.Enum):
    NONE = "none"
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class GoalPriority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class GoalStatus(str, enum.Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    PAUSED = "paused"
    CANCELLED = "cancelled"


class AccountType(str, enum.Enum):
    CHECKING = "checking"
    SAVINGS = "savings"
    INVESTMENT = "investment"
    RETIREMENT = "retirement"
    CREDIT_CARD = "credit_card"
    LOAN = "loan"
    REAL_ESTATE = "real_estate"
    OTHER = "other"


class FinancialProfile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    The user's complete financial snapshot. Updated by the Profiler agent
    after each relevant conversation.

    One profile per user — updated in place (not versioned). Historical
    snapshots are captured in monthly_reports.
    """

    __tablename__ = "financial_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,  # Enforce one profile per user at DB level
        nullable=False,
        index=True,
    )

    # Income
    monthly_income: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=12, scale=2),
        CheckConstraint("monthly_income >= 0"),
        nullable=True,
    )
    income_sources: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON array of sources

    # Expenses
    monthly_fixed_expenses: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=12, scale=2),
        nullable=True,
    )
    monthly_variable_expenses: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=12, scale=2),
        nullable=True,
    )

    # Savings & Emergency
    total_savings: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=15, scale=2),
        nullable=True,
    )
    emergency_fund_months: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=4, scale=1),
        nullable=True,
    )  # How many months of expenses are covered

    # Debt
    total_debt: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=15, scale=2),
        nullable=True,
    )
    has_high_interest_debt: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Investment profile
    risk_tolerance: Mapped[RiskTolerance | None] = mapped_column(
        Enum(RiskTolerance, name="risk_tolerance_enum"),
        nullable=True,
    )
    investment_experience: Mapped[InvestmentExperience] = mapped_column(
        Enum(InvestmentExperience, name="investment_experience_enum"),
        default=InvestmentExperience.NONE,
        nullable=False,
    )
    monthly_investable_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=12, scale=2),
        nullable=True,
    )

    # Meta
    profile_completeness: Mapped[int] = mapped_column(
        default=0,
        nullable=False,
    )  # 0-100 score, updated by AI

    # Relationships
    goals: Mapped[list["Goal"]] = relationship(
        "Goal",
        back_populates="profile",
        cascade="all, delete-orphan",
        lazy="select",
    )
    accounts: Mapped[list["Account"]] = relationship(
        "Account",
        back_populates="profile",
        cascade="all, delete-orphan",
        lazy="select",
    )

    __table_args__ = (
        UniqueConstraint("user_id", name="uq_financial_profile_user"),
    )

    def __repr__(self) -> str:
        return f"<FinancialProfile user_id={self.user_id} income={self.monthly_income}>"


class Goal(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A named financial goal with a target amount and deadline."""

    __tablename__ = "goals"

    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("financial_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_amount: Mapped[Decimal] = mapped_column(
        Numeric(precision=15, scale=2),
        CheckConstraint("target_amount > 0"),
        nullable=False,
    )
    current_amount: Mapped[Decimal] = mapped_column(
        Numeric(precision=15, scale=2),
        nullable=False,
        default=Decimal("0"),
    )
    deadline: Mapped["DateTime | None"] = mapped_column(DateTime(timezone=True), nullable=True)
    priority: Mapped[GoalPriority] = mapped_column(
        Enum(GoalPriority, name="goal_priority_enum"),
        default=GoalPriority.MEDIUM,
        nullable=False,
    )
    status: Mapped[GoalStatus] = mapped_column(
        Enum(GoalStatus, name="goal_status_enum"),
        default=GoalStatus.ACTIVE,
        nullable=False,
        index=True,
    )

    # Relationship
    profile: Mapped["FinancialProfile"] = relationship("FinancialProfile", back_populates="goals")

    __table_args__ = (
        Index("ix_goals_user_status", "user_id", "status"),
    )

    def __repr__(self) -> str:
        return f"<Goal id={self.id} name={self.name} target={self.target_amount}>"


class Account(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """
    A financial account — asset (positive balance) or liability (negative).
    Tracked for net worth calculation and AI analysis.
    """

    __tablename__ = "accounts"

    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("financial_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    account_type: Mapped[AccountType] = mapped_column(
        Enum(AccountType, name="account_type_enum"),
        nullable=False,
    )
    balance: Mapped[Decimal] = mapped_column(
        Numeric(precision=15, scale=2),
        nullable=False,
        default=Decimal("0"),
    )
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    interest_rate: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=6, scale=4),
        nullable=True,
    )  # Annual %, e.g., 0.2490 for 24.90% APR
    institution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_debt: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Relationship
    profile: Mapped["FinancialProfile"] = relationship("FinancialProfile", back_populates="accounts")

    __table_args__ = (
        Index("ix_accounts_user_type", "user_id", "account_type"),
    )

    def __repr__(self) -> str:
        return f"<Account id={self.id} name={self.name} balance={self.balance}>"
