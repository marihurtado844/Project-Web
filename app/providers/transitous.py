"""Real train timetables from Transitous, a free routing service over open data, without
prices (decision 23).

Transitous runs MOTIS (https://transitous.org/api/). One plan request per direction asks
for every train journey from one city's main station to the other's over the whole day. Its usage
policy asks for a User-Agent with the app's name, version and a contact, and for a visible
link to its data sources: https://transitous.org/sources/ (the results page shows it).

When Transitous reaches a train from another station of the city (by metro, S-Bahn or a
short Cercanías hop), those city legs at either end are left out, so a journey goes from
station to station, as train operators show it. Prices are unknown: fare_basis is "unknown" and the page says the
fare is unavailable.
"""

import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx2

from app.providers.base import (
    Direction,
    NotPublished,
    ProviderError,
    ProviderOption,
    ProviderTimeout,
    coordinates,
    leg_of,
)
from app.operators import train_operator
from app.schemas import TRIP_TIMEZONE, SearchRequest

logger = logging.getLogger(__name__)

PLAN_URL = "https://api.transitous.org/api/v6/plan"
SOURCES_URL = "https://transitous.org/sources/"
DEFAULT_CONTACT = "https://github.com/marihurtado844/Project-Web"
APP_VERSION = "1.0"
# Every kind of train. Metro and S-Bahn let a journey use another station of the city
# (Madrid Chamartín, say); they are cut off the ends of a journey below.
TRANSIT_MODES = "HIGHSPEED_RAIL,LONG_DISTANCE,NIGHT_RAIL,REGIONAL_RAIL,SUBURBAN,SUBWAY"
# Legs that only cross a city: left out at either end of a journey.
CITY_MODES = frozenset({"WALK", "SUBWAY", "TRAM", "BUS", "SUBURBAN", "FERRY", "CABLE_CAR", "FUNICULAR"})
SHORT_LEG = timedelta(minutes=20)
MAX_NAMES = 4

_WINDOW = re.compile(r"outside of loaded timetable window \[[^,]+, (\d{4}-\d{2}-\d{2})")


def user_agent(contact: str) -> str:
    return f"Project-Web/{APP_VERSION} (+{contact})"


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def _is_city_leg(leg: dict[str, Any]) -> bool:
    if leg["mode"] in CITY_MODES:
        return True
    return _at(leg["endTime"]) - _at(leg["startTime"]) < SHORT_LEG


def main_legs(itinerary: dict[str, Any]) -> list[dict[str, Any]]:
    """The itinerary's vehicles without the city legs at either end (and without walking)."""
    legs = [leg for leg in itinerary["legs"] if leg["mode"] != "WALK"]
    while len(legs) > 1 and _is_city_leg(legs[0]):
        legs.pop(0)
    while len(legs) > 1 and _is_city_leg(legs[-1]):
        legs.pop()
    return legs


def _name(leg: dict[str, Any]) -> str:
    return leg.get("displayName") or leg.get("routeShortName") or leg.get("agencyName") or "Train"


def trains(legs: list[dict[str, Any]]) -> str:
    """'AVE 03073 · TGV INOUI 6873 · ICE 267', shortened past MAX_NAMES trains.

    A metro across a city on the way (Paris, say) still counts as a change, but is not named.
    """
    names = [_name(leg) for leg in legs if leg["mode"] not in CITY_MODES] or [_name(legs[0])]
    if len(names) > MAX_NAMES:
        names = [*names[: MAX_NAMES - 1], f"+{len(names) - MAX_NAMES + 1} more"]
    return " · ".join(names)[:100]


def _booking_url(legs: list[dict[str, Any]], country: str) -> str | None:
    """The operator's home page for a journey: the agency of its first train."""
    operator = train_operator(legs[0].get("agencyName"), country)
    return operator.url if operator else None


def journeys(data: dict[str, Any], day: date) -> list[list[dict[str, Any]]]:
    """The answer's journeys whose first train leaves on `day` (local date), best first.

    Two itineraries that differ only in how they cross a city become the same journey, and
    a journey is dropped when another leaves no earlier, arrives no later and changes no
    more often (it is never better).
    """
    found: dict[tuple[datetime, datetime, int], list[dict[str, Any]]] = {}
    for itinerary in data.get("itineraries", []):
        legs = main_legs(itinerary)
        if not legs:
            continue
        depart, arrive = _at(legs[0]["startTime"]), _at(legs[-1]["endTime"])
        if depart.astimezone(TRIP_TIMEZONE).date() != day:
            continue
        key = (depart, arrive, len(legs))
        found.setdefault(key, legs)

    def worse(a: tuple[datetime, datetime, int], b: tuple[datetime, datetime, int]) -> bool:
        return b[0] >= a[0] and b[1] <= a[1] and b[2] <= a[2] and a != b

    best = [key for key in found if not any(worse(key, other) for other in found)]
    return [found[key] for key in sorted(best)]


def _coordinates(origin: dict, destination: dict) -> dict[str, float]:
    """The coordinate fields of the first and last station, as MOTIS gives them in lat/lon (#95)."""
    fields: dict[str, float] = {}
    for end, place in (("origin", origin), ("destination", destination)):
        if (point := coordinates(place.get("lat"), place.get("lon"))) is not None:
            fields[f"{end}_latitude"], fields[f"{end}_longitude"] = point
    return fields


class TransitousProvider:
    name = "Transitous"

    def __init__(
        self,
        contact: str = DEFAULT_CONTACT,
        timeout: float = 15.0,
        transport: httpx2.AsyncBaseTransport | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._headers = {"User-Agent": user_agent(contact), "Accept": "application/json"}
        self._timeout = timeout
        self._transport = transport  # Tests answer with saved responses instead of the network.
        self._clock = clock

    def params(self, search: SearchRequest, direction: Direction) -> dict[str, str | int]:
        leg = leg_of(search, direction)
        start = datetime.combine(leg.date, time(0), TRIP_TIMEZONE)
        return {
            "fromPlace": "{},{}".format(*leg.origin.train_station),
            "toPlace": "{},{}".format(*leg.destination.train_station),
            "time": start.isoformat(),
            "transitModes": TRANSIT_MODES,
            # The whole day: every journey leaving from midnight to midnight.
            "searchWindow": 24 * 60 * 60,
            "detailedLegs": "false",
            "detailedTransfers": "false",
        }

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        leg = leg_of(search, direction)
        data = await self._plan(self.params(search, direction))
        quoted_at = self._clock()
        options = []
        for legs in journeys(data, leg.date):
            depart, arrive = _at(legs[0]["startTime"]), _at(legs[-1]["endTime"])
            options.append(
                ProviderOption(
                    direction=direction,
                    mode="train",
                    provider=self.name,
                    carrier=trains(legs),
                    origin_place=legs[0]["from"]["name"][:100],
                    destination_place=legs[-1]["to"]["name"][:100],
                    depart_at=depart,
                    arrive_at=arrive,
                    duration_min=int((arrive - depart).total_seconds() // 60),
                    stops=len(legs) - 1,  # Changes of train, as for flights.
                    price_total_eur=None,
                    fare_basis="unknown",
                    # No deep link for a timetable: the home page of the company that runs it.
                    booking_url=_booking_url(legs, leg.origin.country),
                    # A timetable, not a quote: when it was asked.
                    quoted_at=quoted_at,
                    **_coordinates(legs[0]["from"], legs[-1]["to"]),
                )
            )
        return options

    async def _plan(self, params: dict[str, str | int]) -> dict[str, Any]:
        try:
            async with httpx2.AsyncClient(
                timeout=self._timeout, transport=self._transport, headers=self._headers
            ) as client:
                response = await client.get(PLAN_URL, params=params)
        except httpx2.TimeoutException:
            raise ProviderTimeout(self.name, "the plan request did not answer in time") from None
        except httpx2.HTTPError as error:
            raise ProviderError(self.name, f"not reachable ({type(error).__name__})") from None
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code == 400 and isinstance(data, dict):
            # The date is past the timetables Transitous has loaded (about three months).
            match = _WINDOW.search(str(data.get("error", "")))
            if match:
                last_day = date.fromisoformat(match.group(1)) - timedelta(days=1)
                raise NotPublished(self.name, last_day)
        if response.status_code != 200 or not isinstance(data, dict):
            reason = data.get("error") if isinstance(data, dict) else None
            logger.warning("Transitous answered %s: %s", response.status_code, reason)
            raise ProviderError(self.name, f"HTTP {response.status_code}")
        return data
