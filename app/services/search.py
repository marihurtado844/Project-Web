"""Create a search: ask every provider for every direction, then save the search and its options."""

import asyncio
import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.models import Search, TravelOption
from app.providers.base import (
    Direction,
    ProviderError,
    ProviderOption,
    ProviderStatus,
    ProviderTimeout,
    TravelProvider,
)
from app.providers.demo import DemoProvider
from app.schemas import SearchRequest
from app.services.estimates import EstimateRules, with_estimates
from app.services.provider_budget import ProviderBudget
from app.services.provider_cache import ProviderCache, cache_key

logger = logging.getLogger(__name__)

# Seconds each provider gets for one direction, unless the app sets another value.
DEFAULT_TIMEOUT = 20.0


def directions_of(search: SearchRequest) -> tuple[Direction, ...]:
    """A round trip is two one-way searches: outbound, then return."""
    return ("outbound", "return") if search.trip_type == "round_trip" else ("outbound",)


# Statuses worth asking again: the provider may answer next time.
RETRYABLE: frozenset[ProviderStatus] = frozenset({"timeout", "error"})


@dataclass(frozen=True)
class Collected:
    """Every option found, and how each provider did for each direction."""

    options: list[ProviderOption]
    statuses: list[dict[str, str]] = field(default_factory=list)


async def _ask(
    provider: TravelProvider, search: SearchRequest, direction: Direction, timeout: float
) -> list[ProviderOption]:
    try:
        return await asyncio.wait_for(provider.search(search, direction), timeout)
    except TimeoutError:
        raise ProviderTimeout(provider.name, f"no answer within {timeout:g} s") from None


def _demo_for(provider: TravelProvider) -> DemoProvider:
    """A demo provider for the modes of a provider whose budget is spent, and no others."""
    modes = getattr(provider, "modes", None)
    return DemoProvider(modes=modes) if modes else DemoProvider()


async def collect_options(
    search: SearchRequest,
    providers: Sequence[TravelProvider],
    cache: ProviderCache | None = None,
    budget: ProviderBudget | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    only: Collection[tuple[str, Direction]] | None = None,
    estimates: EstimateRules | None = None,
) -> Collected:
    """Asks every provider for every direction at the same time, each within `timeout`.

    Options come outbound first, in provider order within a direction. With a cache, a
    provider is asked only for the directions it has no fresh answer for, and its new
    answers are stored. Providers with `cacheable = False` are always asked. A provider
    that fails adds no options, nothing is cached for it, and its status says why.
    `only` limits the work to some (provider name, direction) pairs, for a retry.

    With a budget, every real call is counted before it is made. When a provider's monthly
    budget is spent, the demo provider answers for its modes instead (status `budget_spent`),
    and that answer is not cached under the real provider's key.

    With `estimates`, a coach or train without a price gets a labelled price range from those
    rules. That is done after the cache, so a stored answer never keeps an out-of-date estimate.
    """
    jobs = [
        (direction, provider)
        for direction in directions_of(search)
        for provider in providers
        if only is None or (provider.name, direction) in only
    ]
    keys = {
        i: cache_key(provider.name, search, direction)
        for i, (direction, provider) in enumerate(jobs)
        if cache is not None and getattr(provider, "cacheable", True)
    }
    # The session is synchronous, so the database work runs off the event loop.
    cached = await run_in_threadpool(cache.get_many, list(keys.values())) if keys else {}

    misses = [i for i in range(len(jobs)) if i not in keys or keys[i] not in cached]
    results: list[list[ProviderOption]] = [cached.get(keys.get(i, ""), []) for i in range(len(jobs))]
    status: list[ProviderStatus] = ["ok" if results[i] else "no_results" for i in range(len(jobs))]
    until: dict[int, str] = {}  # "not_published": the last day of the provider's timetable.
    if budget is not None and misses:
        allowed = await run_in_threadpool(
            lambda: [budget.reserve(jobs[i][1].name) for i in misses]
        )
        spent = [i for i, ok in zip(misses, allowed, strict=True) if not ok]
        for i in spent:
            logger.warning("Monthly budget of %s is spent; answering with demo data", jobs[i][1].name)
            results[i] = await _demo_for(jobs[i][1]).search(search, jobs[i][0])
            status[i] = "budget_spent"
        misses = [i for i in misses if i not in spent]
    answers = await asyncio.gather(
        *(_ask(jobs[i][1], search, jobs[i][0], timeout) for i in misses), return_exceptions=True
    )
    for i, answer in zip(misses, answers, strict=True):
        if isinstance(answer, ProviderError):
            logger.warning("Provider failed, searching without it: %s", answer)
            status[i] = answer.status
            if getattr(answer, "until", None) is not None:
                until[i] = answer.until.isoformat()
        elif isinstance(answer, BaseException):
            raise answer  # A bug, not a provider problem.
        else:
            results[i] = answer
            status[i] = "ok" if answer else "no_results"

    fresh = {
        keys[i]: (jobs[i][1].name, results[i])
        for i in misses
        if i in keys and status[i] in ("ok", "no_results")
    }
    if cache is not None and fresh:
        await run_in_threadpool(cache.put_many, fresh)
    options = [option for options in results for option in options]
    return Collected(
        options=with_estimates(options, search, estimates) if estimates is not None else options,
        statuses=[
            {"provider": provider.name, "direction": direction, "status": status[i]}
            | ({"until": until[i]} if i in until else {})
            for i, (direction, provider) in enumerate(jobs)
        ],
    )


def save_search(
    db: Session, search: SearchRequest, collected: Collected, user_id: int | None
) -> Search:
    """Save the search, its options and the providers' statuses in one transaction.
    user_id is None for a visitor."""
    row = Search(**search.model_dump(), user_id=user_id, provider_status=collected.statuses)
    row.options = [TravelOption(**option.model_dump()) for option in collected.options]
    db.add(row)
    db.commit()
    return row


def merge_retry(db: Session, row: Search, collected: Collected) -> Search:
    """Adds a retry's options to a saved search and replaces the retried statuses."""
    retried = {(s["provider"], s["direction"]): s for s in collected.statuses}
    row.provider_status = [
        retried.get((s["provider"], s["direction"]), s) for s in row.provider_status
    ]
    row.options.extend(TravelOption(**option.model_dump()) for option in collected.options)
    if collected.options:
        # New options make the saved explanation out of date; the next one includes them.
        row.recommendation = None
    db.commit()
    db.refresh(row)
    return row
