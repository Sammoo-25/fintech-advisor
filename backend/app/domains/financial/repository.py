"""
Financial profile repository.
Provides profile load (for AI context injection) and basic CRUD.
"""

import uuid

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.financial.models import (
    FinancialProfile,
    Goal,
    GoalStatus,
)


class FinancialProfileRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_by_user_id(self, user_id: uuid.UUID) -> FinancialProfile | None:
        result = await self.db.execute(
            select(FinancialProfile).where(FinancialProfile.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def create_or_update(
        self, user_id: uuid.UUID, **kwargs: object
    ) -> FinancialProfile:
        profile = await self.get_by_user_id(user_id)
        if profile is None:
            profile = FinancialProfile(user_id=user_id, **kwargs)
            self.db.add(profile)
        else:
            for k, v in kwargs.items():
                if v is not None:
                    setattr(profile, k, v)
        await self.db.flush()
        return profile

    async def get_active_goals(self, user_id: uuid.UUID) -> list[Goal]:
        result = await self.db.execute(
            select(Goal).where(
                and_(
                    Goal.user_id == user_id,
                    Goal.status == GoalStatus.ACTIVE,
                    Goal.deleted_at.is_(None),
                )
            ).order_by(Goal.created_at.asc())
        )
        return list(result.scalars().all())

    async def create_goal(
        self,
        user_id: uuid.UUID,
        profile_id: uuid.UUID,
        name: str,
        target_amount: object,
        **kwargs: object,
    ) -> Goal:
        goal = Goal(
            user_id=user_id,
            profile_id=profile_id,
            name=name,
            target_amount=target_amount,
            **kwargs,
        )
        self.db.add(goal)
        await self.db.flush()
        return goal
