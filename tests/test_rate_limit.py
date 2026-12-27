from collections.abc import Iterator
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import schemas
from app.config import Settings
from app.rate_limit import RateLimiter, wait_text

SEARCHES = "/api/searches"
ONE_WAY = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "one_way",
    "departure_date": "2027-02-10",
    "adults": 1,
}
LIMIT = 3
HOUR = 3600


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 1, 10))
    yield


@pytest.fixture
def clock(app: FastAPI) -> Clock:
    """A small limit on a hand-moved clock for the search route."""
    clock = Clock()
    app.state.search_limiter = RateLimiter(LIMIT, clock=clock)
    return clock


def search(client: TestClient, ip: str | None = "203.0.113.7", **headers: str):
    if ip is not None:
        headers["CF-Connecting-IP"] = ip
    return client.post(SEARCHES, json=ONE_WAY, headers=headers)


# --- The route ---


def test_the_search_after_the_limit_gets_429_in_the_standard_format(
    client: TestClient, clock: Clock
) -> None:
    for _ in range(LIMIT):
        assert search(client).status_code == 201

    response = search(client)

    assert response.status_code == 429
    error = response.json()["error"]
    assert error["code"] == "too_many_searches"
    assert error["message"] == (
        "You have reached the limit of searches for this hour. Please try again in 60 minutes."
    )
    assert response.headers["Retry-After"] == str(HOUR)


def test_the_message_says_when_a_place_frees_up(client: TestClient, clock: Clock) -> None:
    search(client)
    clock.now += 20 * 60
    search(client)
    search(client)
    clock.now += 5 * 60

    response = search(client)

    # The first search, 25 minutes ago, leaves the hour in 35 minutes.
    assert "Please try again in 35 minutes." in response.json()["error"]["message"]
    assert response.headers["Retry-After"] == str(35 * 60)


def test_the_limit_resets_after_an_hour(client: TestClient, clock: Clock) -> None:
    for _ in range(LIMIT):
        search(client)
    assert search(client).status_code == 429

    clock.now += HOUR

    assert search(client).status_code == 201


def test_the_window_slides_one_search_at_a_time(client: TestClient, clock: Clock) -> None:
    search(client)
    clock.now += 600
    search(client)
    search(client)

    clock.now += HOUR - 600  # Only the first search has left the hour.

    assert search(client).status_code == 201
    assert search(client).status_code == 429


def test_refused_searches_do_not_count(client: TestClient, clock: Clock) -> None:
    for _ in range(LIMIT):
        search(client)
    for _ in range(5):
        assert search(client).status_code == 429

    clock.now += HOUR

    for _ in range(LIMIT):
        assert search(client).status_code == 201


def test_invalid_searches_do_not_count(client: TestClient, clock: Clock) -> None:
    for _ in range(LIMIT + 2):
        bad = client.post(SEARCHES, json={**ONE_WAY, "adults": 0},
                          headers={"CF-Connecting-IP": "203.0.113.7"})
        assert bad.status_code == 422

    assert search(client).status_code == 201


def test_each_ip_has_its_own_limit(client: TestClient, clock: Clock) -> None:
    for _ in range(LIMIT):
        search(client, ip="203.0.113.7")
    assert search(client, ip="203.0.113.7").status_code == 429

    assert search(client, ip="198.51.100.20").status_code == 201


def test_x_forwarded_for_cannot_dodge_the_limit(client: TestClient, clock: Clock) -> None:
    # Render appends to X-Forwarded-For, so its first entry is whatever the visitor sends.
    for i in range(LIMIT):
        search(client, **{"X-Forwarded-For": f"10.0.0.{i}"})

    assert search(client, **{"X-Forwarded-For": "10.0.0.99"}).status_code == 429


def test_without_the_cloudflare_header_the_connection_address_counts(
    client: TestClient, clock: Clock
) -> None:
    for _ in range(LIMIT):
        assert search(client, ip=None).status_code == 201

    assert search(client, ip=None).status_code == 429


def test_a_signed_in_user_has_their_own_limit(client: TestClient, clock: Clock) -> None:
    # Decision 17: per IP for visitors, per user when signed in.
    for _ in range(LIMIT):
        search(client)
    assert search(client).status_code == 429

    account = {"email": "ana@example.com", "password": "correct horse battery"}
    client.post("/api/auth/register", json=account)
    client.post("/api/auth/login", json=account)
    for _ in range(LIMIT):
        assert search(client).status_code == 201
    assert search(client).status_code == 429


def test_the_429_is_in_the_api_docs(client: TestClient) -> None:
    responses = client.get("/openapi.json").json()["paths"][SEARCHES]["post"]["responses"]

    assert "too_many_searches" in responses["429"]["description"]


# --- Settings ---


def test_the_default_limit_is_20_per_hour() -> None:
    settings = Settings(database_url="sqlite://", session_secret="x")

    assert settings.search_limit_per_hour == 20


def test_the_limit_is_set_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEARCH_LIMIT_PER_HOUR", "5")

    settings = Settings(database_url="sqlite://", session_secret="x")

    assert settings.search_limit_per_hour == 5


def test_the_app_uses_the_limit_from_the_settings() -> None:
    from app.main import create_app

    app = create_app(Settings(database_url="sqlite://", session_secret="x",
                              search_limit_per_hour=7))

    assert app.state.search_limiter.limit == 7


# --- The limiter on its own ---


def test_limiter_forgets_idle_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.rate_limit._SWEEP_AT", 3)
    clock = Clock()
    limiter = RateLimiter(2, clock=clock)
    for key in ("a", "b", "c"):
        limiter.hit(key)
    clock.now += HOUR

    limiter.hit("d")

    assert set(limiter._hits) == {"d"}


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(1, "1 minute"), (60, "1 minute"), (61, "2 minutes"), (35 * 60, "35 minutes"),
     (HOUR, "60 minutes")],
)
def test_wait_text_rounds_up_to_whole_minutes(seconds: float, text: str) -> None:
    assert wait_text(seconds) == text
