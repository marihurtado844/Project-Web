"""A shared cache of provider answers, so repeated searches do not use the quota again.

It lives in the database, not in memory: Render's free instance sleeps after a few idle
minutes and would lose an in-memory cache every time (decision 19).
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ProviderCacheEntry
from app.providers.base import Direction, ProviderOption, leg_of
from app.schemas import SearchRequest

# Every provider is asked for prices in euros.
CURRENCY = "EUR"


def cache_key(provider: str, search: SearchRequest, direction: Direction) -> str:
    """'serpapi|zaragoza>munich|2027-02-10|outbound|a2c1i0|EUR': only the trip, never who asked.

    The cities stand for their airports and stops, which come from the fixed city list.
    """
    leg = leg_of(search, direction)
    return "|".join([
        provider,
        f"{leg.origin.id}>{leg.destination.id}",
        leg.date.isoformat(),
        direction,
        f"a{search.adults}c{search.children}i{search.infants}",
        CURRENCY,
    ])


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ProviderCache:
    """Reads and writes cached answers with one database session. Not for concurrent use."""

    def __init__(
        self, db: Session, ttl: timedelta, clock: Callable[[], datetime] = _utc_now
    ) -> None:
        self.db = db
        self.ttl = ttl
        self._clock = clock

    def get_many(self, keys: Sequence[str]) -> dict[str, list[ProviderOption]]:
        """The answers still fresh for these keys. Their options keep the original quoted_at."""
        if not keys:
            return {}
        rows = self.db.scalars(
            select(ProviderCacheEntry).where(
                ProviderCacheEntry.key.in_(keys), ProviderCacheEntry.expires_at > self._clock()
            )
        )
        return {
            row.key: [ProviderOption.model_validate(option) for option in row.options]
            for row in rows
        }

    def put_many(self, answers: Mapping[str, tuple[str, Sequence[ProviderOption]]]) -> None:
        """Stores {key: (provider name, options)} for the time to live; drops expired answers."""
        if not answers:
            return
        now = self._clock()
        # Expired answers go, and so does an older answer under the same key.
        self.db.execute(
            delete(ProviderCacheEntry).where(
                (ProviderCacheEntry.expires_at <= now) | ProviderCacheEntry.key.in_(list(answers))
            )
        )
        self.db.add_all(
            ProviderCacheEntry(
                key=key,
                provider=provider,
                options=[option.model_dump(mode="json") for option in options],
                created_at=now,
                expires_at=now + self.ttl,
            )
            for key, (provider, options) in answers.items()
        )
        try:
            self.db.commit()
        except IntegrityError:
            # Another search stored the same answer at the same moment; theirs is as good.
            self.db.rollback()
