"""What every provider has in common: the interface and the normalized option."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Protocol

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.cities import CITIES_BY_ID, City
from app.schemas import SearchRequest

Direction = Literal["outbound", "return"]
Mode = Literal["flight", "coach", "train"]
FareBasis = Literal["group_total", "per_person", "unknown", "estimated"]

# SQLite drops the timezone, so everything is converted to UTC before it can be saved.
UtcDatetime = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


def coordinates(latitude: float | None, longitude: float | None) -> tuple[float, float] | None:
    """A (latitude, longitude) pair when both are real numbers in range, otherwise None."""
    if not isinstance(latitude, int | float) or not isinstance(longitude, int | float):
        return None
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return float(latitude), float(longitude)


class ProviderOption(BaseModel):
    """One option in the TravelOption format, not tied to a saved search.

    The fields are the TravelOption columns without id and search_id, so saving one is
    TravelOption(**option.model_dump()). Being independent of the database, the same
    option can also be cached and shared between searches.
    """

    model_config = ConfigDict(frozen=True)

    direction: Direction
    mode: Mode
    provider: str
    carrier: str | None = None
    origin_place: str
    destination_place: str
    depart_at: UtcDatetime
    arrive_at: UtcDatetime
    duration_min: Annotated[int, Field(gt=0)]
    stops: Annotated[int, Field(ge=0)] = 0
    price_total_eur: Annotated[Decimal | None, Field(ge=0)] = None
    fare_basis: FareBasis = "unknown"
    # Only for an estimate: the range of the group's price.
    price_low_eur: Annotated[Decimal | None, Field(ge=0)] = None
    price_high_eur: Annotated[Decimal | None, Field(ge=0)] = None
    co2_kg: float | None = None
    booking_url: str | None = None
    quoted_at: UtcDatetime
    is_demo: bool = False
    # The stop, station or airport where the option starts and ends (#95), when the provider
    # has them. Each end has both or neither.
    origin_latitude: Latitude | None = None
    origin_longitude: Longitude | None = None
    destination_latitude: Latitude | None = None
    destination_longitude: Longitude | None = None

    @model_validator(mode="after")
    def _each_end_has_both_coordinates_or_none(self) -> "ProviderOption":
        for end in ("origin", "destination"):
            if (getattr(self, f"{end}_latitude") is None) != (getattr(self, f"{end}_longitude") is None):
                raise ValueError(f"The {end} needs both a latitude and a longitude, or neither.")
        return self

    @model_validator(mode="after")
    def _estimate_has_a_range_and_no_price(self) -> "ProviderOption":
        if self.fare_basis == "estimated":
            if self.price_total_eur is not None or self.price_low_eur is None or self.price_high_eur is None:
                raise ValueError("An estimate has a low and a high price and no single price.")
            if self.price_high_eur < self.price_low_eur:
                raise ValueError("The high price of an estimate cannot be below the low price.")
        elif self.price_low_eur is not None or self.price_high_eur is not None:
            raise ValueError("Only an estimate has a price range.")
        return self


ProviderStatus = Literal[
    "ok",
    "no_results",
    "no_coverage",
    "not_published",
    "timeout",
    "quota_exhausted",
    "budget_spent",
    "error",
]


class ProviderError(Exception):
    """A provider could not answer. The search goes on without it (decision 3).

    The subclasses say why, as the status the results page shows. `reason` is for the logs
    only: it never reaches the browser.
    """

    status: ProviderStatus = "error"

    def __init__(self, provider: str, reason: str) -> None:
        self.provider = provider
        self.reason = reason
        super().__init__(f"{provider}: {reason}")


class ProviderTimeout(ProviderError):
    status = "timeout"


class QuotaExhausted(ProviderError):
    """The provider's own quota (for example SerpApi's monthly searches) is spent."""

    status = "quota_exhausted"


class NoCoverage(ProviderError):
    """The provider does not serve these cities (for example no coach stop)."""

    status = "no_coverage"


class NotPublished(ProviderError):
    """The date is after the last day of the provider's published timetable."""

    status = "not_published"

    def __init__(self, provider: str, until: date) -> None:
        super().__init__(provider, f"timetable published until {until.isoformat()}")
        # Shown on the page: "… has published its timetable only until …".
        self.until = until


class TravelProvider(Protocol):
    """A source of travel options."""

    name: str
    # Whether its answers are cached (services/provider_cache.py). A provider without the
    # attribute counts as True, so a real provider cannot forget it and use up the quota.
    cacheable: bool
    # The modes it answers for. When its monthly budget is spent, the demo provider takes
    # over exactly these modes (services/search.py). Without it, the demo answers for all.
    modes: frozenset[Mode]

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        """Return the options of one direction, or an empty list if there are none."""
        ...


@dataclass(frozen=True)
class Leg:
    origin: City
    destination: City
    date: date


def leg_of(search: SearchRequest, direction: Direction) -> Leg:
    """Where and when one direction of a search travels. The return swaps the cities."""
    origin = CITIES_BY_ID[search.origin_city]
    destination = CITIES_BY_ID[search.destination_city]
    if direction == "outbound":
        return Leg(origin, destination, search.departure_date)
    if search.return_date is None:
        raise ValueError("A one-way search has no return direction.")
    return Leg(destination, origin, search.return_date)
