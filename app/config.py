from functools import lru_cache
from typing import Literal

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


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
