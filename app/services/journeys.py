"""Which train and coach to recommend (#117).

Trains and coaches have no fares we can trust, so the traveller is guided by how easy the
journey is: the fewest changes first, then not leaving in the small hours, then the shortest
time, then the earliest departure. One journey per direction and mode gets the mark.
"""

from collections.abc import Iterable
from datetime import UTC
from typing import Protocol
from zoneinfo import ZoneInfo

GUIDED_MODES = ("train", "coach")
# Every trip starts in Spain or Germany, which share the same time.
TRIP_TIMEZONE = ZoneInfo("Europe/Madrid")
# A departure from midnight to 5:59 is a poor first choice: no station services, no sleep.
SMALL_HOURS = range(0, 6)


class Journey(Protocol):
    id: int
    direction: str
    mode: str
    stops: int
    duration_min: int
    depart_at: object


def _key(option) -> tuple:
    depart = option.depart_at
    if depart.tzinfo is None:  # SQLite drops the timezone; the database stores UTC.
        depart = depart.replace(tzinfo=UTC)
    local = depart.astimezone(TRIP_TIMEZONE)
    return (option.stops, local.hour in SMALL_HOURS, option.duration_min, depart)


def recommended_ids(options: Iterable) -> set[int]:
    """The id of the best journey for each direction and guided mode."""
    best: dict[tuple[str, str], object] = {}
    for option in options:
        if option.mode not in GUIDED_MODES:
            continue
        group = (option.direction, option.mode)
        if group not in best or _key(option) < _key(best[group]):
            best[group] = option
    return {option.id for option in best.values()}
