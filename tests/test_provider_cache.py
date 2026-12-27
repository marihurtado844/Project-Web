"""The shared cache of provider answers (#51)."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, sessionmaker

from app import schemas
from app.config import Settings
from app.db import create_db_engine
from app.models import ProviderCacheEntry
from app.providers.base import Direction, ProviderOption, leg_of
from app.routers.searches import get_provider_cache, get_providers
from app.schemas import SearchRequest
from app.services.provider_cache import ProviderCache, cache_key
from tests.test_models import migrated_url, run_alembic  # noqa: F401  (fixtures)

SEARCHES = "/api/searches"
TODAY = date(2027, 1, 10)
ONE_WAY = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "one_way",
    "departure_date": "2027-02-10",
    "adults": 2,
    "children": 1,
}
ROUND_TRIP = {**ONE_WAY, "trip_type": "round_trip", "return_date": "2027-02-17"}
HOUR = timedelta(hours=1)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2027, 1, 10, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Counting:
    """A paid provider: one flight per call, quoted at the time of the call."""

    name = "paid"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.calls: list[tuple[str, Direction]] = []
        self.fail = False

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        if self.fail:
            raise RuntimeError("provider down")
        leg = leg_of(search, direction)
        self.calls.append((leg.date.isoformat(), direction))
        depart = datetime.combine(leg.date, datetime.min.time(), UTC) + timedelta(hours=8)
        return [
            ProviderOption(
                direction=direction,
                mode="flight",
                provider=self.name,
                carrier="Iberia",
                origin_place=leg.origin.airports[0],
                destination_place=leg.destination.airports[0],
                depart_at=depart,
                arrive_at=depart + timedelta(hours=3),
                duration_min=180,
                stops=1,
                price_total_eur=Decimal("321.50"),
                fare_basis="group_total",
                booking_url="https://example.com/book",
                quoted_at=self.clock(),
            )
        ]


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: TODAY)
    yield


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def provider(app: FastAPI, clock: Clock) -> Counting:
    paid = Counting(clock)
    app.dependency_overrides[get_providers] = lambda: (paid,)
    return paid


@pytest.fixture
def cached_app(app: FastAPI, clock: Clock, db_session_factory: sessionmaker[Session]) -> FastAPI:
    """The search route with a cache on the test clock."""

    def cache() -> Iterator[ProviderCache]:
        with db_session_factory() as db:
            yield ProviderCache(db, HOUR, clock=clock)

    app.dependency_overrides[get_provider_cache] = cache
    return app


def entries(factory: sessionmaker[Session]) -> list[ProviderCacheEntry]:
    with factory() as db:
        return list(db.scalars(select(ProviderCacheEntry).order_by(ProviderCacheEntry.key)))


# --- Through the search route ---


def test_two_identical_searches_call_the_provider_once(
    cached_app: FastAPI, client: TestClient, provider: Counting
) -> None:
    first = client.post(SEARCHES, json=ONE_WAY).json()
    second = client.post(SEARCHES, json=ONE_WAY).json()

    assert provider.calls == [("2027-02-10", "outbound")]
    strip = lambda options: [{k: v for k, v in o.items() if k != "id"} for o in options]  # noqa: E731
    assert strip(second["options"]) == strip(first["options"])
    # Each search is still saved on its own, with its own copy of the options.
    assert second["search_id"] != first["search_id"]


def test_cached_options_keep_their_original_quote_time(
    cached_app: FastAPI, client: TestClient, provider: Counting, clock: Clock
) -> None:
    client.post(SEARCHES, json=ONE_WAY)
    clock.now += timedelta(minutes=40)

    option = client.post(SEARCHES, json=ONE_WAY).json()["options"][0]

    assert option["quoted_at"] == "2027-01-10T09:00:00Z"


def test_the_answer_expires_after_the_time_to_live(
    cached_app: FastAPI, client: TestClient, provider: Counting, clock: Clock
) -> None:
    client.post(SEARCHES, json=ONE_WAY)
    clock.now += HOUR - timedelta(seconds=1)
    client.post(SEARCHES, json=ONE_WAY)
    assert len(provider.calls) == 1

    clock.now += timedelta(seconds=1)
    option = client.post(SEARCHES, json=ONE_WAY).json()["options"][0]

    assert len(provider.calls) == 2
    assert option["quoted_at"] == "2027-01-10T10:00:00Z"


def test_the_cache_is_shared_by_visitors_and_users(
    cached_app: FastAPI, client: TestClient, provider: Counting
) -> None:
    client.post(SEARCHES, json=ONE_WAY)  # A visitor.
    account = {"email": "ana@example.com", "password": "correct horse battery"}
    client.post("/api/auth/register", json=account)
    client.post("/api/auth/login", json=account)

    assert client.post(SEARCHES, json=ONE_WAY).status_code == 201

    assert len(provider.calls) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"departure_date": "2027-02-11"},
        {"adults": 3},
        {"children": 0},
        {"adults": 2, "infants": 1},
        {"destination_city": "berlin"},
        {"origin_city": "munich", "destination_city": "zaragoza"},
    ],
    ids=["date", "adults", "children", "infants", "destination", "reversed"],
)
def test_a_different_trip_calls_the_provider_again(
    cached_app: FastAPI, client: TestClient, provider: Counting, change: dict
) -> None:
    client.post(SEARCHES, json=ONE_WAY)

    assert client.post(SEARCHES, json={**ONE_WAY, **change}).status_code == 201

    assert len(provider.calls) == 2


def test_a_round_trip_reuses_a_cached_outbound(
    cached_app: FastAPI, client: TestClient, provider: Counting
) -> None:
    client.post(SEARCHES, json=ONE_WAY)

    options = client.post(SEARCHES, json=ROUND_TRIP).json()["options"]

    # Only the return was asked; the answer still has both directions, outbound first.
    assert provider.calls == [("2027-02-10", "outbound"), ("2027-02-17", "return")]
    assert [o["direction"] for o in options] == ["outbound", "return"]


def test_a_failed_call_is_not_cached(
    cached_app: FastAPI,
    client: TestClient,
    provider: Counting,
    db_session_factory: sessionmaker[Session],
) -> None:
    provider.fail = True
    assert TestClient(cached_app, raise_server_exceptions=False).post(
        SEARCHES, json=ONE_WAY
    ).status_code == 500
    assert entries(db_session_factory) == []

    provider.fail = False
    assert client.post(SEARCHES, json=ONE_WAY).status_code == 201
    assert len(provider.calls) == 1


def test_an_empty_answer_is_cached(
    cached_app: FastAPI, client: TestClient, provider: Counting, app: FastAPI
) -> None:
    calls = []

    class Empty:
        name = "empty"

        async def search(self, search: SearchRequest, direction: Direction) -> list:
            calls.append(direction)
            return []

    app.dependency_overrides[get_providers] = lambda: (Empty(),)
    client.post(SEARCHES, json=ONE_WAY)
    client.post(SEARCHES, json=ONE_WAY)

    assert calls == ["outbound"]


def test_the_demo_provider_is_not_cached(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    assert client.post(SEARCHES, json=ONE_WAY).json()["options"]

    assert entries(db_session_factory) == []


def test_the_cache_holds_only_the_trip(
    cached_app: FastAPI,
    client: TestClient,
    provider: Counting,
    db_session_factory: sessionmaker[Session],
) -> None:
    account = {"email": "ana@example.com", "password": "correct horse battery"}
    client.post("/api/auth/register", json=account)
    client.post("/api/auth/login", json=account)
    client.post(SEARCHES, json=ROUND_TRIP, headers={"CF-Connecting-IP": "203.0.113.7"})

    rows = entries(db_session_factory)

    assert [row.key for row in rows] == [
        "paid|munich>zaragoza|2027-02-17|return|a2c1i0|EUR",
        "paid|zaragoza>munich|2027-02-10|outbound|a2c1i0|EUR",
    ]
    stored = repr([(row.key, row.options) for row in rows])
    assert "ana@example.com" not in stored and "203.0.113.7" not in stored
    columns = {c.key for c in ProviderCacheEntry.__table__.columns}
    assert columns == {"id", "key", "provider", "options", "created_at", "expires_at"}


# --- The cache on its own ---


def test_storing_drops_expired_answers(
    db_session_factory: sessionmaker[Session], clock: Clock
) -> None:
    empty = ("paid", [])
    with db_session_factory() as db:
        cache = ProviderCache(db, HOUR, clock=clock)
        cache.put_many({"old": empty})
        clock.now += 2 * HOUR
        cache.put_many({"new": empty})

    assert [row.key for row in entries(db_session_factory)] == ["new"]


def test_storing_again_replaces_the_answer(
    db_session_factory: sessionmaker[Session], clock: Clock
) -> None:
    with db_session_factory() as db:
        cache = ProviderCache(db, HOUR, clock=clock)
        cache.put_many({"k": ("paid", [])})
        clock.now += timedelta(minutes=5)
        cache.put_many({"k": ("paid", [])})

    rows = entries(db_session_factory)
    assert len(rows) == 1
    assert rows[0].created_at.replace(tzinfo=UTC) == clock.now


def test_cache_key_names_every_part_of_the_trip() -> None:
    search = SearchRequest.model_validate({**ROUND_TRIP, "infants": 1})

    assert cache_key("serpapi", search, "outbound") == (
        "serpapi|zaragoza>munich|2027-02-10|outbound|a2c1i1|EUR"
    )
    assert cache_key("serpapi", search, "return") == (
        "serpapi|munich>zaragoza|2027-02-17|return|a2c1i1|EUR"
    )


# --- Settings and the migration ---


def test_the_time_to_live_is_an_hour_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(database_url="sqlite://", session_secret="x").provider_cache_ttl_minutes == 60
    monkeypatch.setenv("PROVIDER_CACHE_TTL_MINUTES", "15")
    assert Settings(database_url="sqlite://", session_secret="x").provider_cache_ttl_minutes == 15


def test_the_app_uses_the_time_to_live_from_the_settings() -> None:
    from app.main import create_app

    app = create_app(Settings(database_url="sqlite://", session_secret="x",
                              provider_cache_ttl_minutes=30))

    assert app.state.provider_cache_ttl == timedelta(minutes=30)


def test_migration_creates_the_cache_table(migrated_url: str) -> None:  # noqa: F811
    engine = create_db_engine(migrated_url)
    inspector = inspect(engine)
    columns = {c["name"] for c in inspector.get_columns("provider_cache")}
    indexes = {i["name"] for i in inspector.get_indexes("provider_cache")}
    engine.dispose()

    assert columns == {"id", "key", "provider", "options", "created_at", "expires_at"}
    assert "ix_provider_cache_expires_at" in indexes
