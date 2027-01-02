"""Pydantic request and response models."""

from datetime import UTC, date, datetime
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StrictBool,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.cities import CITIES_BY_ID
from app.operators import site_name

Email = Annotated[EmailStr, Field(max_length=254, examples=["ana@example.com"])]
# repr=False keeps the password out of reprs, so it cannot leak through logs or tracebacks.
Password = Annotated[
    str, Field(min_length=8, max_length=128, repr=False, examples=["correct horse battery"])
]


class RegisterRequest(BaseModel):
    email: Email
    password: Password


class LoginRequest(BaseModel):
    # Deliberately loose: any wrong credential gets the same 401, never a 422 hint.
    email: Annotated[str, Field(max_length=254, examples=["ana@example.com"])]
    # The upper bound stops very long inputs from being hashed.
    password: Annotated[str, Field(max_length=128, repr=False, examples=["correct horse battery"])]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        # SQLite drops the timezone; the database stores UTC, so say so explicitly.
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class CityOut(BaseModel):
    """What the autocomplete and the map need. Airport codes and coach stops stay on the backend."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    country: str
    # The city centre, in WGS 84 degrees (#95).
    latitude: float
    longitude: float


MAX_TRAVELLERS = 9
# Every trip starts in Spain or Germany, which share the same time. The server runs on UTC,
# where "today" is still yesterday for an hour or two after midnight.
TRIP_TIMEZONE = ZoneInfo("Europe/Madrid")


def today() -> date:
    return datetime.now(TRIP_TIMEZONE).date()


def _invalid(message: str) -> PydanticCustomError:
    # Unlike ValueError, this does not add "Value error, " in front of the message.
    return PydanticCustomError("invalid_search", message)


class SearchRequest(BaseModel):
    """A trip search. Every rule is checked here, before any provider is called.

    Validators run in field order and `info.data` only holds the earlier fields that were
    valid, so one mistake is reported once.
    """

    origin_city: Annotated[str, Field(description="City id", examples=["zaragoza"])]
    destination_city: Annotated[str, Field(description="City id", examples=["munich"])]
    trip_type: Literal["one_way", "round_trip"]
    departure_date: date
    # validate_default: a round trip without a return date must still reach the validator.
    return_date: Annotated[date | None, Field(validate_default=True)] = None
    adults: Annotated[int, Field(ge=1, description="12 or older")]
    children: Annotated[int, Field(ge=0, description="2 to 11")] = 0
    infants: Annotated[int, Field(ge=0, description="Under 2")] = 0

    @field_validator("origin_city", "destination_city")
    @classmethod
    def _city_is_supported(cls, value: str) -> str:
        if value not in CITIES_BY_ID:
            raise _invalid("Choose a city from the list.")
        return value

    @field_validator("destination_city")
    @classmethod
    def _cities_differ(cls, value: str, info: ValidationInfo) -> str:
        if value == info.data.get("origin_city"):
            raise _invalid("The destination must be different from the origin.")
        return value

    @field_validator("departure_date")
    @classmethod
    def _departure_not_in_the_past(cls, value: date) -> date:
        if value < today():
            raise _invalid("The departure date must be today or later.")
        return value

    @field_validator("return_date")
    @classmethod
    def _return_date_fits_the_trip(cls, value: date | None, info: ValidationInfo) -> date | None:
        trip_type = info.data.get("trip_type")
        departure = info.data.get("departure_date")
        if trip_type == "round_trip" and value is None:
            raise _invalid("A round trip needs a return date.")
        if trip_type == "one_way" and value is not None:
            raise _invalid("A one-way trip has no return date.")
        if value is not None and departure is not None and value < departure:
            raise _invalid("The return date must be on or after the departure date.")
        return value

    @field_validator("infants")
    @classmethod
    def _one_adult_per_infant(cls, value: int, info: ValidationInfo) -> int:
        if "adults" in info.data and value > info.data["adults"]:
            raise _invalid("There cannot be more infants than adults.")
        return value

    @model_validator(mode="after")
    def _group_size(self) -> Self:
        if self.adults + self.children + self.infants > MAX_TRAVELLERS:
            raise _invalid(f"A search can have at most {MAX_TRAVELLERS} travellers.")
        return self


def _as_utc(value: datetime) -> datetime:
    # SQLite drops the timezone; the database stores UTC, so say so explicitly.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class TravelOptionOut(BaseModel):
    """One option of a search, as the results page reads it."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    direction: Literal["outbound", "return"]
    mode: Literal["flight", "coach", "train"]
    provider: str
    carrier: str | None
    origin_place: str
    destination_place: str
    depart_at: datetime
    arrive_at: datetime
    duration_min: int
    stops: int
    # A JSON number, so the page can sort by price; null when the provider gives none.
    price_total_eur: float | None
    fare_basis: Literal["group_total", "per_person", "unknown", "estimated"]
    # An estimate has no price_total_eur: its group price is this range, as JSON numbers.
    price_low_eur: float | None
    price_high_eur: float | None
    co2_kg: float | None
    booking_url: str | None
    quoted_at: datetime
    is_demo: bool
    # Where the option starts and ends, in WGS 84 degrees (#95). Null when the provider
    # gives no coordinates (flights and demo options); the map then uses the city's.
    origin_latitude: float | None = None
    origin_longitude: float | None = None
    destination_latitude: float | None = None
    destination_longitude: float | None = None
    # The train or coach we suggest first for this direction (#117); set when the list is built.
    recommended: bool = False

    @field_validator("depart_at", "arrive_at", "quoted_at")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        return _as_utc(value)

    @computed_field
    @property
    def booking_site(self) -> str | None:
        """The name to show in "Buy at ...", from the site the booking link goes to."""
        return site_name(self.booking_url) if self.booking_url else None


class SearchResultOut(BaseModel):
    """The answer to POST /api/searches: the saved search and its options, outbound first."""

    search_id: int
    options: list[TravelOptionOut]


class SearchOut(BaseModel):
    """A saved search, as the user entered it."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    origin_city: str
    destination_city: str
    trip_type: Literal["one_way", "round_trip"]
    departure_date: date
    return_date: date | None
    adults: int
    children: int
    infants: int
    is_saved: bool
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        return _as_utc(value)


class SearchUpdate(BaseModel):
    """Body of PATCH /api/searches/{id}. Only the favourite flag can change."""

    # Unknown fields are refused rather than ignored, so a typo is not a silent no-op.
    model_config = ConfigDict(extra="forbid")

    # Strict: "yes" or 1 is a mistake, not a favourite.
    is_saved: StrictBool


class ProviderStatusOut(BaseModel):
    """How one provider did for one direction of a search."""

    provider: str
    direction: Literal["outbound", "return"]
    status: Literal[
        "ok",
        "no_results",
        "no_coverage",
        "not_published",
        "timeout",
        "quota_exhausted",
        "budget_spent",
        "error",
    ] = Field(
        description=(
            "`ok`: options found · `no_results`: it answered with none · `no_coverage`: it does "
            "not serve these cities · `not_published`: its timetable does not reach this date "
            "yet (see `until`) · `timeout`: no answer in time · `quota_exhausted`: its monthly "
            "searches are spent · `budget_spent`: the app's own monthly limit for it is reached, "
            "so demo data answered instead · `error`: it failed. `timeout` and `error` can be asked again "
            "with POST /api/searches/{id}/retry."
        )
    )
    until: date | None = Field(
        default=None, description="For `not_published`: the last day of the timetable."
    )


class SearchDetailOut(SearchResultOut):
    """The answer to POST /api/searches and GET /api/searches/{id}: the search as it was
    entered and its options, so the results page reads both the same way."""

    search: SearchOut
    providers: list[ProviderStatusOut] = Field(
        default_factory=list, description="Each provider's status, per direction."
    )
    recommendation: str | None = Field(
        default=None, description="The trip assistant's saved explanation, if it was asked for."
    )
