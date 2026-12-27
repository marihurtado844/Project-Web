"""Create a search: ask every provider for every direction, then save the search and its options."""

import asyncio
from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.models import Search, TravelOption
from app.providers.base import Direction, ProviderOption, TravelProvider
from app.schemas import SearchRequest


def directions_of(search: SearchRequest) -> tuple[Direction, ...]:
    """A round trip is two one-way searches: outbound, then return."""
    return ("outbound", "return") if search.trip_type == "round_trip" else ("outbound",)


async def collect_options(
    search: SearchRequest, providers: Sequence[TravelProvider]
) -> list[ProviderOption]:
    """Every option of every provider, outbound first, in provider order within a direction."""
    calls = [
        provider.search(search, direction)
        for direction in directions_of(search)
        for provider in providers
    ]
    results = await asyncio.gather(*calls)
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
