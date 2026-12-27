"""Demo provider: invented options read from fixtures/, always marked as demo data.

Each file is one direction of a route, named <origin id>-<destination id>.json. Times are
local and repeat every day; fares are per traveller and are added up for the group. To
cover another route, add its two files.
"""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.providers.base import Direction, Mode, ProviderOption, leg_of
from app.schemas import TRIP_TIMEZONE, SearchRequest

FIXTURES_DIR = Path(__file__).parent / "fixtures"

Euros = Annotated[Decimal, Field(ge=0, decimal_places=2)]


class _Fares(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adult: Euros
    child: Euros
    infant: Euros

    def group_total(self, search: SearchRequest) -> Decimal:
        return (
            self.adult * search.adults
            + self.child * search.children
            + self.infant * search.infants
        )


class _FixtureOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode
    carrier: str
    origin_place: str
    destination_place: str
    depart: time
    arrive: time
    arrive_days_later: Annotated[int, Field(ge=0)] = 0
    stops: Annotated[int, Field(ge=0)] = 0
    fares_eur: _Fares | None = None  # Trains have a schedule but no fare.


_FIXTURE = TypeAdapter(list[_FixtureOption])


@lru_cache
def _load(origin_id: str, destination_id: str) -> tuple[_FixtureOption, ...]:
    path = FIXTURES_DIR / f"{origin_id}-{destination_id}.json"
    if not path.exists():
        return ()
    return tuple(_FIXTURE.validate_json(path.read_bytes()))


def _local(day: date, at: time) -> datetime:
    # In UTC, so that subtracting two of them is right when the clocks change in between.
    return datetime.combine(day, at, TRIP_TIMEZONE).astimezone(UTC)


class DemoProvider:
    # Shown as the source of each option.
    name = "Demo data"
    # Its answers cost nothing and depend on the date of the search, so they are not cached.
    cacheable = False

    def __init__(self, modes: Iterable[Mode] = ("flight", "coach", "train")) -> None:
        # The modes it still answers for: a real provider takes a mode over (decision 14).
        self.modes = frozenset(modes)

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        leg = leg_of(search, direction)
        quoted_at = datetime.now(UTC)
        options = []
        for item in _load(leg.origin.id, leg.destination.id):
            if item.mode not in self.modes:
                continue
            depart_at = _local(leg.date, item.depart)
            arrive_at = _local(leg.date + timedelta(days=item.arrive_days_later), item.arrive)
            fares = item.fares_eur
            options.append(
                ProviderOption(
                    direction=direction,
                    mode=item.mode,
                    provider=self.name,
                    carrier=item.carrier,
                    origin_place=item.origin_place,
                    destination_place=item.destination_place,
                    depart_at=depart_at,
                    arrive_at=arrive_at,
                    duration_min=int((arrive_at - depart_at).total_seconds() // 60),
                    stops=item.stops,
                    price_total_eur=fares.group_total(search) if fares else None,
                    fare_basis="group_total" if fares else "unknown",
                    quoted_at=quoted_at,
                    is_demo=True,
                )
            )
        return options
