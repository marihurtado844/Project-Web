from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.services.estimates import EstimateRules


class Settings(BaseSettings):
    """App settings, read from environment variables or a local .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
    )

    database_url: str
    session_secret: str
    env: Literal["development", "production"] = "development"
    # Searches each visitor (IP address) or signed-in user may run per hour.
    search_limit_per_hour: int = Field(default=20, ge=1)
    # How long a provider's answer is reused for the same trip (flights and coaches).
    provider_cache_ttl_minutes: int = Field(default=60, ge=1)
    # Seconds each provider gets for one direction; past it, its status is "timeout".
    provider_timeout_seconds: float = Field(default=20.0, gt=0)
    # Without a key the demo provider answers for flights too (local development, tests).
    # SerpApi took 3.7-6.8 s to process the searches of #49, plus the network.
    serpapi_api_key: SecretStr | None = None
    serpapi_timeout_seconds: float = Field(default=15.0, gt=0)
    # Coaches from BlaBlaCar Bus's open timetable (no key, no prices). Off in tests.
    # Real calls a provider may receive per month, by the provider's name (the SerpApi flights
    # provider is "Google Flights"). SerpApi's free plan is 250 a month; 200 keeps a reserve
    # for the defence. A provider not listed has no limit.
    provider_monthly_budgets: dict[str, Annotated[int, Field(ge=0)]] = Field(
        default_factory=lambda: {"Google Flights": 200}
    )
    # Rules for the price estimates of coaches and trains (decision 27), as JSON. Any part
    # that is left out keeps its default.
    price_estimate_rules: EstimateRules = Field(default_factory=EstimateRules)
    # Off by default: no open source gives a coach or train fare, so the estimates are only
    # shown when this is switched on (decision 27).
    price_estimates_enabled: bool = False
    blablacar_timetable: bool = True
    # Coaches from FlixBus's open timetable, read from data/flixbus/ (#86). Off in tests.
    flixbus_timetable: bool = True
    # Trains from Transitous (no key, no prices). Off in tests. Its usage policy asks for a
    # contact in the User-Agent: an email address or a URL.
    transitous_trains: bool = True
    transitous_contact: str = "https://github.com/marihurtado844/Project-Web"
    # The trip assistant (signed-in users). Without a key the button says it is unavailable.
    groq_api_key: SecretStr | None = None
    # A production model on Groq's free plan; the Llama 3.x models were retired in August 2026.
    groq_model: str = "openai/gpt-oss-20b"
    groq_timeout_seconds: float = Field(default=30.0, gt=0)
    # Recommendations each user may ask for per hour (a saved one shown again does not count).
    recommendation_limit_per_hour: int = Field(default=5, ge=1)


class MissingSettingsError(RuntimeError):
    pass


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            name = str(error["loc"][0]).upper()
            if error["type"] == "missing":
                problems.append(f"{name} is required but not set")
            else:
                problems.append(f"{name}: {error['msg']}")
        raise MissingSettingsError(
            "Invalid configuration:\n  - "
            + "\n  - ".join(problems)
            + "\nSet them in the environment or in a .env file (see .env.example)."
        ) from None
