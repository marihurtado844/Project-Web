"""Create a search: ask every provider for every direction, then save the search and its options."""

import asyncio
import logging
from collections.abc import Sequence

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.models import Search, TravelOption
from app.providers.base import Direction, ProviderError, ProviderOption, TravelProvider
from app.schemas import SearchRequest
from app.services.provider_cache import ProviderCache, cache_key

logger = logging.getLogger(__name__)


def directions_of(search: SearchRequest) -> tuple[Direction, ...]:
    """A round trip is two one-way searches: outbound, then return."""
    return ("outbound", "return") if search.trip_type == "round_trip" else ("outbound",)


async def collect_options(
    search: SearchRequest,
    providers: Sequence[TravelProvider],
    cache: ProviderCache | None = None,
) -> list[ProviderOption]:
    """Every option of every provider, outbound first, in provider order within a direction.

    With a cache, a provider is asked only for the directions it has no fresh answer for,
    and its new answers are stored. Providers with `cacheable = False` are always asked.
    A provider that raises ProviderError adds no options and nothing is cached for it.
    """
    jobs = [(direction, provider) for direction in directions_of(search) for provider in providers]
    keys = {
        i: cache_key(provider.name, search, direction)
        for i, (direction, provider) in enumerate(jobs)
        if cache is not None and getattr(provider, "cacheable", True)
    }
    # The session is synchronous, so the database work runs off the event loop.
    cached = await run_in_threadpool(cache.get_many, list(keys.values())) if keys else {}

    misses = [i for i in range(len(jobs)) if i not in keys or keys[i] not in cached]
    results: list[list[ProviderOption]] = [cached.get(keys.get(i, ""), []) for i in range(len(jobs))]
    answers = await asyncio.gather(
        *(jobs[i][1].search(search, jobs[i][0]) for i in misses), return_exceptions=True
    )
    failed = set()
    for i, answer in zip(misses, answers, strict=True):
        if isinstance(answer, ProviderError):
            # Partial results are allowed (decision 3); showing the failure is issue #53.
            logger.warning("Provider failed, searching without it: %s", answer)
            failed.add(i)
        elif isinstance(answer, BaseException):
            raise answer  # A bug, not a provider problem.
        else:
            results[i] = answer

    fresh = {keys[i]: (jobs[i][1].name, results[i]) for i in misses if i in keys and i not in failed}
    if cache is not None and fresh:
        await run_in_threadpool(cache.put_many, fresh)
    return [option for options in results for option in options]


def save_search(
    db: Session, search: SearchRequest, options: Sequence[ProviderOption], user_id: int | None
) -> Search:
    """Save the search and its options in one transaction. user_id is None for a visitor."""
    row = Search(**search.model_dump(), user_id=user_id)
    row.options = [TravelOption(**option.model_dump()) for option in options]
    db.add(row)
    db.commit()
    return row
