"""Real coach timetables from FlixBus's open GTFS feed, without prices (#86).

The full feed is about 52 MB, too much for the free instance, so the app reads a smaller
file built from it (app/providers/flixbus_feed.py, scripts/build_flixbus_feed.py) that holds
the trips calling at a supported city, with all their calls, so a change can happen anywhere.
It is about 1.4 MB and takes about 35 MB of memory. The file is part of the repository, so
there is nothing to download while the app runs.

Each city has one or more FlixBus stops (its main station and sometimes the airport), listed
in city_stops.json. Journeys are direct or with one change at the same stop (a trip with two changes is left to FlixBus's own page), as for the
BlaBlaCar Bus provider, and prices are unknown.

Data: FlixBus, Open Database Licence (ODbL), through transport.data.gouv.fr.
"""

import asyncio
import json
import logging
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from app.providers.base import (
    Direction,
    NoCoverage,
    NotPublished,
    ProviderError,
    ProviderOption,
    leg_of,
)
from app.providers.blablacar_gtfs import MAX_OPTIONS, Timetable, coordinates_of, journeys, parse_feed
from app.providers.flixbus_feed import BOOKING_URL, INFO_NAME, STOPS_NAME, ZIP_NAME
from app.providers.flixbus_links import search_url
from app.schemas import SearchRequest

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "flixbus"


def available(data_dir: Path = DATA_DIR) -> bool:
    """Whether the small timetable has been built and committed."""
    return all((data_dir / name).is_file() for name in (ZIP_NAME, STOPS_NAME))


class FlixBusTimetableProvider:
    name = "FlixBus"
    # The timetable is a local file already kept in memory.
    cacheable = False

    def __init__(self, data_dir: Path = DATA_DIR) -> None:
        self._dir = data_dir
        self._loaded: tuple[Timetable, dict[str, list[str]], datetime] | None = None
        self._lock = asyncio.Lock()

    def _load(self) -> tuple[Timetable, dict[str, list[str]], datetime]:
        try:
            table = parse_feed((self._dir / ZIP_NAME).read_bytes())
            stops = json.loads((self._dir / STOPS_NAME).read_text())
            built = datetime.fromisoformat(json.loads((self._dir / INFO_NAME).read_text())["built_on"])
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
            raise ProviderError(self.name, f"timetable not available ({type(error).__name__})") from None
        return table, stops, built.replace(tzinfo=UTC)

    async def _data(self) -> tuple[Timetable, dict[str, list[str]], datetime]:
        async with self._lock:
            if self._loaded is None:
                self._loaded = await asyncio.to_thread(self._load)
            return self._loaded

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        leg = leg_of(search, direction)
        table, city_stops, built = await self._data()
        origins = city_stops.get(leg.origin.id, [])
        destinations = city_stops.get(leg.destination.id, [])
        if not origins or not destinations:
            raise NoCoverage(self.name, f"no service between {leg.origin.name} and {leg.destination.name}")
        if table.last_day is not None and leg.date > table.last_day:
            raise NotPublished(self.name, table.last_day)
        found = {}
        for origin in origins:
            for destination in destinations:
                for journey in journeys(table, origin, destination, leg.date):
                    depart, arrive = journey[0].depart, journey[-1].arrive
                    found[(depart, arrive, len(journey))] = (journey, origin, destination)
        # Where the user sees every departure with its price; the home page if the city is unknown.
        link = search_url(leg.origin.id, leg.destination.id, leg.date, search.adults, search.children) or BOOKING_URL
        options = []
        for key in sorted(found)[:MAX_OPTIONS]:
            journey, origin, destination = found[key]
            depart, arrive = journey[0].depart, journey[-1].arrive
            options.append(
                ProviderOption(
                    direction=direction,
                    mode="coach",
                    provider=self.name,
                    carrier="FlixBus",
                    origin_place=table.stops.get(origin, origin),
                    destination_place=table.stops.get(destination, destination),
                    depart_at=depart,
                    arrive_at=arrive,
                    duration_min=int((arrive - depart).total_seconds() // 60),
                    stops=len(journey) - 1,  # Changes of coach, as for flights.
                    price_total_eur=None,
                    fare_basis="unknown",
                    booking_url=link,
                    # A timetable, not a quote: when the file was built.
                    quoted_at=built,
                    **coordinates_of(table, origin, destination),
                )
            )
        return options
