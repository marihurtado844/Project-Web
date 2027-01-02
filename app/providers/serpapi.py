"""Real flights from SerpApi's Google Flights API: https://serpapi.com/google-flights-api

One request per direction: a one-way search for the cities' airports, in euros, for the
whole group. Validation test 1 (#49) showed that `price` is the total for the group, so
fare_basis is group_total. The API key stays on the backend and never appears in a log.
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx2
from pydantic import ValidationError

from app.airports import AIRPORT_COORDINATES
from app.providers.base import (
    Direction,
    ProviderError,
    ProviderOption,
    ProviderTimeout,
    QuotaExhausted,
    leg_of,
)
from app.schemas import TRIP_TIMEZONE, SearchRequest

logger = logging.getLogger(__name__)

URL = "https://serpapi.com/search.json"
# Google Flights answers with this "error" when a route has no flights: not a failure.
NO_RESULTS = "hasn't returned any results"
# SerpApi's answer when the plan's searches are spent ("Your account has run out of searches.").
OUT_OF_SEARCHES = "run out of searches"


def _local_time(value: str) -> datetime:
    """'2027-02-10 07:05', the airport's local time. Every endpoint is in Spain or Germany,
    which share TRIP_TIMEZONE; layovers elsewhere do not matter, only the two ends."""
    return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=TRIP_TIMEZONE)


def _quoted_at(metadata: dict[str, Any]) -> datetime:
    """When SerpApi fetched the answer: it may serve its own cache for up to an hour."""
    stamp = metadata.get("processed_at") or metadata.get("created_at")
    try:
        return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return datetime.now(UTC)


def _carrier(legs: list[dict[str, Any]]) -> str | None:
    """'Iberia', or 'KLM · Air Europa' when the legs fly with different airlines."""
    names = list(dict.fromkeys(leg["airline"] for leg in legs if leg.get("airline")))
    return " · ".join(names) or None


def to_options(answer: dict[str, Any], direction: Direction, provider: str) -> list[ProviderOption]:
    """Maps a Google Flights answer to options. A result that does not fit is skipped."""
    metadata = answer.get("search_metadata", {})
    quoted_at = _quoted_at(metadata)
    # Google Flights gives no link per flight without another (paid) request, so every
    # option links to the same search on Google Flights, where it can be booked.
    booking_url = metadata.get("google_flights_url")
    options = []
    for result in answer.get("best_flights", []) + answer.get("other_flights", []):
        try:
            legs = result["flights"]
            price = result.get("price")
            emissions = (result.get("carbon_emissions") or {}).get("this_flight")
            options.append(
                ProviderOption(
                    direction=direction,
                    mode="flight",
                    provider=provider,
                    carrier=_carrier(legs),
                    origin_place=legs[0]["departure_airport"]["id"],
                    destination_place=legs[-1]["arrival_airport"]["id"],
                    depart_at=_local_time(legs[0]["departure_airport"]["time"]),
                    arrive_at=_local_time(legs[-1]["arrival_airport"]["time"]),
                    duration_min=result["total_duration"],
                    stops=len(legs) - 1,
                    price_total_eur=Decimal(str(price)) if price is not None else None,
                    fare_basis="group_total" if price is not None else "unknown",
                    co2_kg=emissions / 1000 if emissions is not None else None,
                    booking_url=booking_url,
                    quoted_at=quoted_at,
                    **_airport_coordinates(legs[0]["departure_airport"]["id"], legs[-1]["arrival_airport"]["id"]),
                )
            )
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as error:
            logger.warning("SerpApi: skipped a result that does not fit: %r", error)
    return options


def _airport_coordinates(origin: str, destination: str) -> dict[str, float]:
    """The coordinate fields of two airports, leaving out one that is not in the table (#95)."""
    fields: dict[str, float] = {}
    for end, code in (("origin", origin), ("destination", destination)):
        if (point := AIRPORT_COORDINATES.get(code)) is not None:
            fields[f"{end}_latitude"], fields[f"{end}_longitude"] = point
    return fields


class SerpApiProvider:
    name = "Google Flights"
    modes = frozenset({"flight"})

    def __init__(
        self,
        api_key: str,
        timeout: float = 15.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport  # Tests replace the network with a fixture.

    def params(self, search: SearchRequest, direction: Direction) -> dict[str, str | int]:
        """The request, without the API key."""
        leg = leg_of(search, direction)
        return {
            "engine": "google_flights",
            "type": 2,  # One way: a round trip is two of these (decision 11).
            "departure_id": ",".join(leg.origin.airports),
            "arrival_id": ",".join(leg.destination.airports),
            "outbound_date": leg.date.isoformat(),
            "currency": "EUR",
            "hl": "en",
            "gl": "es",
            "adults": search.adults,
            "children": search.children,
            # The form says infants travel on a lap.
            "infants_on_lap": search.infants,
        }

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        params = {**self.params(search, direction), "api_key": self._api_key}
        try:
            async with httpx2.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                response = await client.get(URL, params=params)
            answer = response.json()
        except httpx2.TimeoutException:
            raise ProviderTimeout(self.name, f"no answer within {self._timeout:g} s") from None
        except (httpx2.HTTPError, ValueError) as error:
            # Never str(error): an httpx error message can contain the URL, with the key.
            raise ProviderError(self.name, f"request failed ({type(error).__name__})") from None

        error = answer.get("error") if isinstance(answer, dict) else "not a JSON object"
        if error:
            if NO_RESULTS in str(error):
                return []
            if OUT_OF_SEARCHES in str(error) or response.status_code == 429:
                raise QuotaExhausted(self.name, f"HTTP {response.status_code}: {error}")
            raise ProviderError(self.name, f"HTTP {response.status_code}: {error}")
        if response.status_code != 200:
            raise ProviderError(self.name, f"HTTP {response.status_code}")
        return to_options(answer, direction, self.name)
