"""One provider failing never hides the results of the others (#53)."""

import asyncio
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import schemas
from app.providers.base import (
    Direction,
    NoCoverage,
    ProviderError,
    ProviderOption,
    ProviderTimeout,
    QuotaExhausted,
    leg_of,
)
from app.providers.serpapi import SerpApiProvider
from app.rate_limit import RateLimiter
from app.schemas import SearchRequest
from app.services.search import collect_options

SEARCHES = "/api/searches"
TODAY = date(2027, 1, 10)
ONE_WAY = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "one_way",
    "departure_date": "2027-02-10",
    "adults": 1,
}
ROUND_TRIP = {**ONE_WAY, "trip_type": "round_trip", "return_date": "2027-02-17"}
PASSWORD = "correct horse battery"


class Fake:
    """A provider that behaves as told: "ok", "empty", "slow", "crash" (a bug), or raises
    the ProviderError class it is given."""

    def __init__(self, name: str, behaviour: object = "ok", delay: float = 0.0) -> None:
        self.name = name
        self.behaviour = behaviour
        self.delay = delay
        self.calls: list[Direction] = []

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        self.calls.append(direction)
        if self.delay:
            await asyncio.sleep(self.delay)
        if isinstance(self.behaviour, type) and issubclass(self.behaviour, ProviderError):
            raise self.behaviour(self.name, "told to fail")
        if self.behaviour == "slow":
            await asyncio.sleep(5)
        if self.behaviour == "crash":
            raise ZeroDivisionError("a bug in the provider")
        if self.behaviour == "empty":
            return []
        leg = leg_of(search, direction)
        depart = datetime.combine(leg.date, datetime.min.time(), UTC) + timedelta(hours=9)
        return [
            ProviderOption(
                direction=direction, mode="coach", provider=self.name,
                origin_place=leg.origin.name, destination_place=leg.destination.name,
                depart_at=depart, arrive_at=depart + timedelta(hours=20), duration_min=1200,
                price_total_eur=99, fare_basis="group_total", quoted_at=datetime.now(UTC),
            )
        ]


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: TODAY)
    yield


@pytest.fixture
def use(app: FastAPI):  # noqa: ANN201
    """use(*providers, timeout=...) sets the app's providers for the test."""

    def set_providers(*providers: Fake, timeout: float = 2.0) -> None:
        app.state.providers = providers
        app.state.provider_timeout = timeout

    return set_providers


def statuses(body: dict) -> dict[tuple[str, str], str]:
    return {(s["provider"], s["direction"]): s["status"] for s in body["providers"]}


def sign_in(client: TestClient, email: str) -> None:
    account = {"email": email, "password": PASSWORD}
    client.post("/api/auth/register", json=account)
    assert client.post("/api/auth/login", json=account).status_code == 200


# --- Statuses in the response ---


@pytest.mark.parametrize(
    ("behaviour", "status"),
    [
        ("ok", "ok"),
        ("empty", "no_results"),
        ("slow", "timeout"),
        (ProviderTimeout, "timeout"),
        (QuotaExhausted, "quota_exhausted"),
        (NoCoverage, "no_coverage"),
        (ProviderError, "error"),
    ],
)
def test_each_outcome_has_its_status(client: TestClient, use, behaviour: object, status: str) -> None:
    use(Fake("Coaches", behaviour), timeout=0.2)

    response = client.post(SEARCHES, json=ONE_WAY)

    assert response.status_code == 201
    assert response.json()["providers"] == [
        {"provider": "Coaches", "direction": "outbound", "status": status, "until": None}
    ]


@pytest.mark.parametrize("failure", ["slow", QuotaExhausted, ProviderError, "empty"])
def test_one_provider_failing_never_hides_the_others(client: TestClient, use, failure: object) -> None:
    use(Fake("Flights", failure), Fake("Coaches"), timeout=0.2)

    body = client.post(SEARCHES, json=ROUND_TRIP).json()

    assert {o["provider"] for o in body["options"]} == {"Coaches"}
    assert [o["direction"] for o in body["options"]] == ["outbound", "return"]
    assert statuses(body)[("Coaches", "outbound")] == "ok"
    assert statuses(body)[("Flights", "return")] != "ok"


def test_round_trip_has_a_status_per_provider_and_direction(client: TestClient, use) -> None:
    use(Fake("Flights"), Fake("Coaches", "empty"))

    body = client.post(SEARCHES, json=ROUND_TRIP).json()

    assert statuses(body) == {
        ("Flights", "outbound"): "ok",
        ("Coaches", "outbound"): "no_results",
        ("Flights", "return"): "ok",
        ("Coaches", "return"): "no_results",
    }


def test_providers_run_at_the_same_time(client: TestClient, use) -> None:
    use(Fake("A", delay=0.3), Fake("B", delay=0.3), Fake("C", delay=0.3))

    start = time.monotonic()
    client.post(SEARCHES, json=ROUND_TRIP)  # 6 calls of 0.3 s each.

    assert time.monotonic() - start < 1.0


def test_the_timeout_stops_waiting_for_a_slow_provider(client: TestClient, use) -> None:
    use(Fake("Slow", "slow"), Fake("Fast"), timeout=0.2)

    start = time.monotonic()
    body = client.post(SEARCHES, json=ONE_WAY).json()

    assert time.monotonic() - start < 2
    assert statuses(body) == {("Slow", "outbound"): "timeout", ("Fast", "outbound"): "ok"}


def test_saved_searches_keep_their_statuses(client: TestClient, use) -> None:
    sign_in(client, "ana@example.com")
    use(Fake("Flights", QuotaExhausted), Fake("Coaches"))
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]

    body = client.get(f"{SEARCHES}/{search_id}").json()

    assert statuses(body) == {("Flights", "outbound"): "quota_exhausted",
                              ("Coaches", "outbound"): "ok"}


def test_cached_answers_count_as_ok(client: TestClient, use, app: FastAPI) -> None:
    flights = Fake("Flights")
    use(flights)
    client.post(SEARCHES, json=ONE_WAY)

    body = client.post(SEARCHES, json=ONE_WAY).json()

    assert flights.calls == ["outbound"]
    assert statuses(body) == {("Flights", "outbound"): "ok"}


def test_a_bug_in_a_provider_is_not_hidden(app: FastAPI, use) -> None:
    # Only ProviderError means "the provider could not answer"; anything else is a bug.
    use(Fake("Broken", "crash"), Fake("Coaches"))

    response = TestClient(app, raise_server_exceptions=False).post(SEARCHES, json=ONE_WAY)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"


# --- Retry ---


def test_retry_asks_only_the_providers_that_failed(client: TestClient, use) -> None:
    flights, coaches = Fake("Flights", ProviderTimeout), Fake("Coaches")
    use(flights, coaches)
    first = client.post(SEARCHES, json=ROUND_TRIP).json()
    flights.behaviour = "ok"

    response = client.post(f"{SEARCHES}/{first['search_id']}/retry")

    assert response.status_code == 200
    body = response.json()
    assert flights.calls == ["outbound", "return", "outbound", "return"]
    assert coaches.calls == ["outbound", "return"]
    assert set(statuses(body).values()) == {"ok"}
    assert len(body["options"]) == len(first["options"]) + 2
    assert body["search_id"] == first["search_id"]


def test_retry_only_retries_timeouts_and_errors(client: TestClient, use) -> None:
    quota, coverage, empty = Fake("Q", QuotaExhausted), Fake("N", NoCoverage), Fake("E", "empty")
    use(quota, coverage, empty)
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]

    body = client.post(f"{SEARCHES}/{search_id}/retry").json()

    assert quota.calls == coverage.calls == empty.calls == ["outbound"]
    assert set(statuses(body).values()) == {"quota_exhausted", "no_coverage", "no_results"}


def test_a_retry_that_fails_again_keeps_the_failure(client: TestClient, use) -> None:
    use(Fake("Flights", ProviderError), Fake("Coaches"))
    first = client.post(SEARCHES, json=ONE_WAY).json()

    body = client.post(f"{SEARCHES}/{first['search_id']}/retry").json()

    assert statuses(body)[("Flights", "outbound")] == "error"
    assert len(body["options"]) == len(first["options"])


def test_the_retried_search_is_saved(client: TestClient, use) -> None:
    sign_in(client, "ana@example.com")
    flights = Fake("Flights", ProviderTimeout)
    use(flights)
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]
    flights.behaviour = "ok"
    client.post(f"{SEARCHES}/{search_id}/retry")

    body = client.get(f"{SEARCHES}/{search_id}").json()

    assert statuses(body) == {("Flights", "outbound"): "ok"}
    assert len(body["options"]) == 1
    assert len(client.get(SEARCHES).json()) == 1  # No new search in the history.


def test_another_users_search_cannot_be_retried(client: TestClient, use) -> None:
    flights = Fake("Flights", ProviderTimeout)
    use(flights)
    sign_in(client, "ana@example.com")
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]
    client.post("/api/auth/logout")

    assert client.post(f"{SEARCHES}/{search_id}/retry").status_code == 404  # Signed out.
    sign_in(client, "ben@example.com")
    assert client.post(f"{SEARCHES}/{search_id}/retry").status_code == 404
    assert flights.calls == ["outbound"]


def test_a_search_without_an_account_can_be_retried(client: TestClient, use) -> None:
    flights = Fake("Flights", ProviderTimeout)
    use(flights)
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]
    flights.behaviour = "ok"

    body = client.post(f"{SEARCHES}/{search_id}/retry").json()

    assert statuses(body) == {("Flights", "outbound"): "ok"}


def test_unknown_search_is_404(client: TestClient) -> None:
    assert client.post(f"{SEARCHES}/999/retry").json()["error"]["code"] == "search_not_found"


def test_a_retry_counts_for_the_hourly_limit(client: TestClient, use, app: FastAPI) -> None:
    use(Fake("Flights", ProviderTimeout))
    app.state.search_limiter = RateLimiter(1)
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]

    response = client.post(f"{SEARCHES}/{search_id}/retry")

    assert response.status_code == 429


def test_nothing_to_retry_asks_nobody_and_is_free(client: TestClient, use, app: FastAPI) -> None:
    flights = Fake("Flights")
    use(flights)
    app.state.search_limiter = RateLimiter(1)
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]

    response = client.post(f"{SEARCHES}/{search_id}/retry")

    assert response.status_code == 200
    assert flights.calls == ["outbound"]


def test_a_search_whose_date_has_passed_can_still_be_retried(
    client: TestClient, use, monkeypatch: pytest.MonkeyPatch
) -> None:
    flights = Fake("Flights", ProviderTimeout)
    use(flights)
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 3, 1))
    flights.behaviour = "ok"

    assert client.post(f"{SEARCHES}/{search_id}/retry").status_code == 200


def test_retry_is_in_the_api_docs(client: TestClient) -> None:
    operation = client.get("/openapi.json").json()["paths"][f"{SEARCHES}/{{search_id}}/retry"]["post"]

    assert {"404", "422", "429"} <= set(operation["responses"])


# --- collect_options on its own ---


def test_only_limits_the_calls_to_the_given_pairs() -> None:
    a, b = Fake("A"), Fake("B")
    search = SearchRequest.model_validate(ROUND_TRIP)

    collected = asyncio.run(collect_options(search, (a, b), only={("B", "return")}))

    assert (a.calls, b.calls) == ([], ["return"])
    assert collected.statuses == [{"provider": "B", "direction": "return", "status": "ok"}]


# --- SerpApi's own failures ---


def serpapi(respond) -> SerpApiProvider:  # noqa: ANN001
    return SerpApiProvider("key", transport=httpx2.MockTransport(respond))


@pytest.mark.parametrize(
    ("response", "status"),
    [
        (httpx2.Response(200, json={"error": "Your account has run out of searches."}), "quota_exhausted"),
        (httpx2.Response(429, json={"error": "Too many requests per hour."}), "quota_exhausted"),
        (httpx2.Response(401, json={"error": "Invalid API key."}), "error"),
    ],
)
def test_serpapi_errors_have_their_status(response: httpx2.Response, status: str) -> None:
    provider = serpapi(lambda _request: response)

    with pytest.raises(ProviderError) as raised:
        asyncio.run(provider.search(SearchRequest.model_validate(ONE_WAY), "outbound"))

    assert raised.value.status == status


def test_serpapi_timeout_is_a_timeout() -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    with pytest.raises(ProviderTimeout):
        asyncio.run(serpapi(slow).search(SearchRequest.model_validate(ONE_WAY), "outbound"))
