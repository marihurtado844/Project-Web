"""Real coach timetables from BlaBlaCar Bus's open GTFS feed, without prices.

The BlaBlaCar Bus API (fares) is not available, so coaches come from the timetable the
company publishes on transport.data.gouv.fr (decision 22):
https://transport.data.gouv.fr/datasets/blablacar-bus-horaires-theoriques-et-temps-reel-du-reseau-europeen

The feed is small (about 130 KB), so it is downloaded and kept in memory, and downloaded
again at most once a day. It only covers the next days (about ten), so a later date gets
the status "not_published". Journeys are direct or with one change at the same stop.
Prices are unknown: fare_basis is "unknown" and the page says the fare is unavailable.
"""

import asyncio
import csv
import io
import logging
import sys
import zipfile
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import httpx2

from app.providers.base import (
    Direction,
    NoCoverage,
    NotPublished,
    ProviderError,
    ProviderOption,
    ProviderTimeout,
    coordinates,
    leg_of,
)
from app.schemas import SearchRequest

logger = logging.getLogger(__name__)

FEED_URL = "https://www.data.gouv.fr/api/1/datasets/r/fd54f81f-4389-4e73-be75-491133d011c3"
REFRESH_AFTER = timedelta(days=1)
# A change needs at least this long at the stop, and a journey is dropped past MAX_TOTAL.
MIN_CHANGE = timedelta(minutes=30)
MAX_WAIT = timedelta(hours=12)
MAX_TOTAL = timedelta(hours=48)
MAX_OPTIONS = 12


@dataclass(frozen=True, slots=True)
class Call:
    """A trip calling at a stop: seconds after midnight of its service day (may pass 24 h)."""

    stop_id: str
    arrival: int
    departure: int


@dataclass
class Timetable:
    """The parts of a GTFS feed a search needs."""

    stops: dict[str, str]  # stop_id -> name
    timezone: ZoneInfo  # GTFS times are in the agency's time zone.
    trips: dict[str, list[Call]]  # trip_id -> calls in order
    service_of: dict[str, str]  # trip_id -> service_id
    days: dict[str, set[date]]  # service_id -> the dates it runs
    booking_url: str | None
    # stop_id -> (latitude, longitude), for the stops whose coordinates are valid (#95).
    stop_coords: dict[str, tuple[float, float]] = field(default_factory=dict)
    by_stop: dict[str, list[tuple[str, int]]] = field(default_factory=dict)  # stop -> (trip, index)

    def __post_init__(self) -> None:
        index: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for trip_id, calls in self.trips.items():
            for i, call in enumerate(calls):
                index[call.stop_id].append((trip_id, i))
        self.by_stop = dict(index)

    @property
    def last_day(self) -> date | None:
        return max((day for days in self.days.values() for day in days), default=None)

    def serves(self, stop_id: str) -> bool:
        return stop_id in self.by_stop


def _seconds(value: str) -> int:
    hours, minutes, seconds = (int(part) for part in value.split(":"))
    return hours * 3600 + minutes * 60 + seconds


def _number(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


def coordinates_of(table: "Timetable", origin: str, destination: str) -> dict[str, float]:
    """The ProviderOption coordinate fields for two stops, leaving out a stop without them."""
    fields: dict[str, float] = {}
    for end, stop in (("origin", origin), ("destination", destination)):
        if (point := table.stop_coords.get(stop)) is not None:
            fields[f"{end}_latitude"], fields[f"{end}_longitude"] = point
    return fields


def _day(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def _rows(feed: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    if name not in feed.namelist():
        return []
    with feed.open(name) as raw:
        return list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig")))


def parse_feed(data: bytes) -> Timetable:
    """Reads a GTFS zip. Raises ValueError (or zipfile.BadZipFile) when it is not one."""
    with zipfile.ZipFile(io.BytesIO(data)) as feed:
        agency = (_rows(feed, "agency.txt") or [{}])[0]
        stop_rows = _rows(feed, "stops.txt")
        stops = {row["stop_id"]: row["stop_name"] for row in stop_rows}
        stop_coords = {
            row["stop_id"]: point
            for row in stop_rows
            if (point := coordinates(_number(row.get("stop_lat")), _number(row.get("stop_lon"))))
        }
        service_of = {row["trip_id"]: row["service_id"] for row in _rows(feed, "trips.txt")}
        trips: dict[str, list[tuple[int, Call]]] = defaultdict(list)
        for row in _rows(feed, "stop_times.txt"):
            # The same ids repeat on every row: one shared string each keeps the table small.
            trips[sys.intern(row["trip_id"])].append((
                int(row["stop_sequence"]),
                Call(sys.intern(row["stop_id"]), _seconds(row["arrival_time"]), _seconds(row["departure_time"])),
            ))
        days: dict[str, set[date]] = defaultdict(set)
        weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        for row in _rows(feed, "calendar.txt"):
            day, end = _day(row["start_date"]), _day(row["end_date"])
            while day <= end:
                if row[weekdays[day.weekday()]] == "1":
                    days[row["service_id"]].add(day)
                day += timedelta(days=1)
        for row in _rows(feed, "calendar_dates.txt"):
            if row["exception_type"] == "1":
                days[row["service_id"]].add(_day(row["date"]))
            elif row["exception_type"] == "2":
                days[row["service_id"]].discard(_day(row["date"]))
    if not stops or not trips:
        raise ValueError("not a GTFS feed with stops and trips")
    # The agency's page without the tracking parameters it carries in the feed.
    url = agency.get("agency_url") or ""
    parts = urlsplit(url)
    booking_url = urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")) if parts.scheme == "https" else None
    return Timetable(
        stops=stops,
        timezone=ZoneInfo(agency.get("agency_timezone") or "Europe/Paris"),
        trips={trip: [call for _, call in sorted(calls, key=lambda c: c[0])] for trip, calls in trips.items()},
        service_of=service_of,
        days=dict(days),
        booking_url=booking_url,
        stop_coords=stop_coords,
    )


# The user's dates are local dates. Every supported city is in Spain, Germany or France, which
# share the same time, so one zone is enough, and it lets a feed in UTC (FlixBus) be searched
# by local day: a 00:30 departure belongs to that day, not to the day before in UTC.
LOCAL_TIME = ZoneInfo("Europe/Berlin")


@dataclass(frozen=True)
class _Ride:
    """One trip from one stop to a later one, on one service day."""

    trip_id: str
    depart: datetime
    arrive: datetime
    to_stop: str


def _rides_from(table: Timetable, stop_id: str, service_days: list[date]) -> list[_Ride]:
    """Every ride leaving `stop_id`, to every later stop of its trip, on those service days."""
    rides = []
    for trip_id, i in table.by_stop.get(stop_id, []):
        calls = table.trips[trip_id]
        runs = table.days.get(table.service_of.get(trip_id, ""), set())
        for day in service_days:
            if day not in runs:
                continue
            base = datetime.combine(day, datetime.min.time(), table.timezone)
            for later in calls[i + 1 :]:
                rides.append(_Ride(
                    trip_id,
                    base + timedelta(seconds=calls[i].departure),
                    base + timedelta(seconds=later.arrival),
                    later.stop_id,
                ))
    return rides


def journeys(table: Timetable, origin: str, destination: str, day: date) -> list[list[_Ride]]:
    """Direct and one-change journeys leaving `origin` on `day` (local date), best first.

    A journey is dropped when another leaves later and arrives no later (it is never better).
    """
    # Times past 24 h belong to the previous service day.
    first_legs = [
        ride for ride in _rides_from(table, origin, [day - timedelta(days=1), day])
        if ride.depart.astimezone(LOCAL_TIME).date() == day
    ]
    found: list[list[_Ride]] = [[ride] for ride in first_legs if ride.to_stop == destination]
    for first in first_legs:
        if first.to_stop == destination:
            continue
        days = sorted({(first.arrive - timedelta(days=1)).date(), first.arrive.date()})
        for second in _rides_from(table, first.to_stop, days):
            if (
                second.to_stop == destination
                and second.trip_id != first.trip_id
                and first.arrive + MIN_CHANGE <= second.depart <= first.arrive + MAX_WAIT
                and second.arrive - first.depart <= MAX_TOTAL
            ):
                found.append([first, second])

    def rank(j: list[_Ride]) -> tuple[datetime, datetime, int]:
        return j[0].depart, j[-1].arrive, len(j)

    def worse(j: list[_Ride], other: list[_Ride]) -> bool:
        """`other` leaves no earlier, arrives no later, changes no more, and is not the same."""
        (dj, aj, nj), (do, ao, no) = rank(j), rank(other)
        return do >= dj and ao <= aj and no <= nj and (do, ao, no) != (dj, aj, nj)

    best = {rank(j): j for j in found if not any(worse(j, other) for other in found)}
    return [best[key] for key in sorted(best)][:MAX_OPTIONS]


class BlaBlaCarTimetableProvider:
    name = "BlaBlaCar Bus"
    # The timetable is free and already kept in memory.
    cacheable = False

    def __init__(
        self,
        url: str = FEED_URL,
        timeout: float = 15.0,
        transport: httpx2.AsyncBaseTransport | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._url = url
        self._timeout = timeout
        self._transport = transport  # Tests serve a saved feed instead of the network.
        self._clock = clock
        self._table: Timetable | None = None
        self._fetched_at: datetime | None = None
        self._lock = asyncio.Lock()

    async def timetable(self) -> tuple[Timetable, datetime]:
        """The feed, downloaded again when it is a day old. If that fails, the old one is used."""
        async with self._lock:  # Two searches at once download it once.
            now = self._clock()
            if self._table is None or self._fetched_at is None or now - self._fetched_at >= REFRESH_AFTER:
                try:
                    self._table = await self._download()
                    self._fetched_at = now
                except ProviderError as error:
                    if self._table is None:
                        raise
                    logger.warning("Keeping the old coach timetable: %s", error)
            assert self._table is not None and self._fetched_at is not None
            return self._table, self._fetched_at

    async def _download(self) -> Timetable:
        try:
            async with httpx2.AsyncClient(
                timeout=self._timeout, transport=self._transport, follow_redirects=True
            ) as client:
                response = await client.get(self._url)
            response.raise_for_status()
            return await asyncio.to_thread(parse_feed, response.content)
        except httpx2.TimeoutException:
            raise ProviderTimeout(self.name, "the timetable did not download in time") from None
        except (httpx2.HTTPError, ValueError, zipfile.BadZipFile, KeyError) as error:
            raise ProviderError(self.name, f"timetable not available ({type(error).__name__})") from None

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        leg = leg_of(search, direction)
        table, fetched_at = await self.timetable()
        origin, destination = leg.origin.coach_stop, leg.destination.coach_stop
        if not (table.serves(origin) and table.serves(destination)):
            raise NoCoverage(self.name, f"no service at {origin} or {destination}")
        if table.last_day is not None and leg.date > table.last_day:
            raise NotPublished(self.name, table.last_day)
        options = []
        for journey in journeys(table, origin, destination, leg.date):
            depart, arrive = journey[0].depart, journey[-1].arrive
            options.append(
                ProviderOption(
                    direction=direction,
                    mode="coach",
                    provider=self.name,
                    carrier="BlaBlaCar Bus",
                    origin_place=table.stops.get(origin, origin),
                    destination_place=table.stops.get(destination, destination),
                    depart_at=depart,
                    arrive_at=arrive,
                    duration_min=int((arrive - depart).total_seconds() // 60),
                    stops=len(journey) - 1,  # Changes of coach, as for flights.
                    price_total_eur=None,
                    fare_basis="unknown",
                    booking_url=table.booking_url,
                    # A timetable, not a quote: when it was downloaded.
                    quoted_at=fetched_at,
                    **coordinates_of(table, origin, destination),
                )
            )
        return options
