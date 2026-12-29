"""A monthly budget of real calls per provider, so a free plan is never used up (#58).

The count lives in the database, not in memory, for the same reason as the cache: Render's
free instance sleeps and restarts. A call is counted before it is made, so a failed call
still counts, which keeps the real total on the safe side.
"""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ProviderUsage


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ProviderBudget:
    """Counts calls with one database session. Not for concurrent use of the same session."""

    def __init__(
        self,
        db: Session,
        budgets: Mapping[str, int],
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.db = db
        self.budgets = budgets
        self._clock = clock

    def limit_of(self, provider: str) -> int | None:
        """The monthly limit, or None when the provider is not limited."""
        return self.budgets.get(provider)

    def reserve(self, provider: str) -> bool:
        """Count one call. False when the month's budget is already spent: do not call."""
        limit = self.limit_of(provider)
        if limit is None:
            return True
        month = self._clock().strftime("%Y-%m")
        if self._bump(provider, month, limit):
            return True
        if limit < 1 or self._row_exists(provider, month):
            return False
        # First call of the month.
        self.db.add(ProviderUsage(provider=provider, month=month, calls=1))
        try:
            self.db.commit()
            return True
        except IntegrityError:
            # Another search created the row at the same moment; count on top of it.
            self.db.rollback()
            return self._bump(provider, month, limit)

    def used(self, provider: str) -> int:
        """Calls counted so far this month."""
        month = self._clock().strftime("%Y-%m")
        return self.db.scalar(
            select(ProviderUsage.calls).where(
                ProviderUsage.provider == provider, ProviderUsage.month == month
            )
        ) or 0

    def _bump(self, provider: str, month: str, limit: int) -> bool:
        # One statement, so two searches at once cannot both take the last call.
        result = self.db.execute(
            update(ProviderUsage)
            .where(
                ProviderUsage.provider == provider,
                ProviderUsage.month == month,
                ProviderUsage.calls < limit,
            )
            .values(calls=ProviderUsage.calls + 1)
        )
        self.db.commit()
        return result.rowcount == 1

    def _row_exists(self, provider: str, month: str) -> bool:
        return (
            self.db.scalar(
                select(ProviderUsage.id).where(
                    ProviderUsage.provider == provider, ProviderUsage.month == month
                )
            )
            is not None
        )
