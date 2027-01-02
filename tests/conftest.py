import os
from collections.abc import Iterator
from pathlib import Path

import pytest

# Test values, set before the app is imported so get_settings() succeeds.
os.environ.setdefault("DATABASE_URL", "sqlite://")  # in-memory
os.environ.setdefault("SESSION_SECRET", "test-secret")

# Never read the developer's .env in tests: its SERPAPI_API_KEY would make searches call
# the real API and use the monthly quota. Tests use fixtures instead.
from app.config import Settings  # noqa: E402

Settings.model_config["env_file"] = None
os.environ.pop("SERPAPI_API_KEY", None)
# Nor download BlaBlaCar Bus's timetable: tests serve a saved copy.
os.environ["BLABLACAR_TIMETABLE"] = "false"
os.environ["FLIXBUS_TIMETABLE"] = "false"
# Nor ask Transitous for trains: tests answer with saved responses.
os.environ["TRANSITOUS_TRAINS"] = "false"
# Nor call Groq: tests stream saved answers.
os.environ.pop("GROQ_API_KEY", None)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.db import Base, create_db_engine, get_db  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.services.estimates import EstimateRules  # noqa: E402
from app.main import app as default_app  # noqa: E402
from app.rate_limit import RateLimiter  # noqa: E402
from app.routers.searches import build_assistant, build_providers  # noqa: E402


@pytest.fixture
def db_session_factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    """A fresh SQLite file with all tables, one per test."""
    engine = create_db_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def app(db_session_factory: sessionmaker[Session]) -> Iterator[FastAPI]:
    def override_get_db() -> Iterator[Session]:
        with db_session_factory() as db:
            yield db

    default_app.dependency_overrides[get_db] = override_get_db
    # A fresh search limit for each test, so counts do not leak between tests.
    default_app.state.search_limiter = RateLimiter(get_settings().search_limit_per_hour)
    # And the providers, which a test may replace with a fake.
    default_app.state.providers = build_providers(get_settings())
    # The trip assistant (None without a key) and its own hourly limit.
    default_app.state.assistant = build_assistant(get_settings())
    default_app.state.recommendation_limiter = RateLimiter(get_settings().recommendation_limit_per_hour)
    # Price estimates are off unless a test switches them on with the estimates_on fixture.
    default_app.state.estimate_rules = None
    yield default_app
    default_app.dependency_overrides.clear()


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def estimates_on(app: FastAPI) -> None:
    """Switch the coach and train price estimates on for one test."""
    app.state.estimate_rules = EstimateRules()
