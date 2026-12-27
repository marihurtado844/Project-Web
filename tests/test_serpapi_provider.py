"""The SerpApi Google Flights provider (#50), on the answers saved by #49. No network."""

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import schemas
from app.config import Settings
from app.models import ProviderCacheEntry
from app.providers.base import ProviderError
from app.providers.demo import DemoProvider
from app.providers.serpapi import SerpApiProvider, to_options
from app.routers.searches import build_providers
from app.schemas import SearchRequest

FIXTURES = Path(__file__).parent / "fixtures" / "serpapi"
KEY = "test-key-0123456789"
TODAY = date(2027, 1, 10)
ONE_WAY = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "one_way",
    "departure_date": "2027-02-10",
    "adults": 1,
}
ROUND_TRIP = {**ONE_WAY, "trip_type": "round_trip", "return_date": "2027-02-17"}


def fixture(group: str = "1-adult") -> dict:
    return json.loads((FIXTURES / f"zaz-muc-2027-02-10-{group}.json").read_text())


def results(answer: dict) -> list[dict]:
    return answer["best_flights"] + answer["other_flights"]


class FakeSerpApi:
    """Stands in for serpapi.com: records each request and answers with `respond`."""

    def __init__(self, respond: Callable[[httpx2.Request], httpx2.Response] | None = None) -> None:
        self.requests: list[httpx2.Request] = []
        self.respond = respond or (lambda _request: httpx2.Response(200, json=fixture()))

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.respond(request)

    def provider(self, timeout: float = 8.0) -> SerpApiProvider:
        return SerpApiProvider(KEY, timeout=timeout, transport=httpx2.MockTransport(self.handler))


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: TODAY)
    yield


def search_of(payload: dict) -> SearchRequest:
    return SearchRequest.model_validate(payload)


def run(provider: SerpApiProvider, payload: dict = ONE_WAY, direction: str = "outbound"):
    return asyncio.run(provider.search(search_of(payload), direction))  # type: ignore[arg-type]


# --- The request ---


def test_request_is_one_way_in_euros_for_the_cities_airports_and_the_group() -> None:
    search = search_of({**ONE_WAY, "adults": 2, "children": 3, "infants": 1})

    assert FakeSerpApi().provider().params(search, "outbound") == {
        "engine": "google_flights",
        "type": 2,
        "departure_id": "ZAZ,BCN,MAD",
        "arrival_id": "MUC,FMM",
        "outbound_date": "2027-02-10",
        "currency": "EUR",
        "hl": "en",
        "gl": "es",
        "adults": 2,
        "children": 3,
        "infants_on_lap": 1,
    }


def test_the_return_swaps_the_airports_and_uses_the_return_date() -> None:
    params = FakeSerpApi().provider().params(search_of(ROUND_TRIP), "return")

    assert (params["departure_id"], params["arrival_id"]) == ("MUC,FMM", "ZAZ,BCN,MAD")
    assert params["outbound_date"] == "2027-02-17"
    assert params["type"] == 2


def test_the_key_is_sent_to_serpapi_only_in_the_request() -> None:
    fake = FakeSerpApi()
    provider = fake.provider()

    run(provider)

    (request,) = fake.requests
    assert request.url.host == "serpapi.com"
    assert request.url.scheme == "https"
    assert request.url.params["api_key"] == KEY
    assert KEY not in json.dumps(provider.params(search_of(ONE_WAY), "outbound"))


# --- Mapping the answer ---


def test_every_result_becomes_an_option() -> None:
    options = run(FakeSerpApi().provider())

    assert len(options) == len(results(fixture())) == 16
    assert {o.mode for o in options} == {"flight"}
    assert {o.provider for o in options} == {"Google Flights"}
    assert not any(o.is_demo for o in options)


def test_a_direct_flight_is_mapped_field_by_field() -> None:
    answer = fixture()
    direct = next(r for r in results(answer) if r["flights"][0]["flight_number"] == "UX 1515")

    (option,) = to_options({**answer, "best_flights": [direct], "other_flights": []},
                           "outbound", "Google Flights")

    assert option.carrier == "Air Europa"
    assert (option.origin_place, option.destination_place) == ("MAD", "MUC")
    # 07:05 in Madrid in February is 06:05 UTC.
    assert option.depart_at == datetime(2027, 2, 10, 6, 5, tzinfo=UTC)
    assert option.duration_min == direct["total_duration"]
    assert option.stops == 0
    assert option.price_total_eur == Decimal("75")
    assert option.fare_basis == "group_total"
    assert option.co2_kg == direct["carbon_emissions"]["this_flight"] / 1000
    assert option.booking_url == answer["search_metadata"]["google_flights_url"]
    assert option.quoted_at == datetime(2026, 12, 27, 17, 11, 14, tzinfo=UTC)
    assert option.direction == "outbound"


def test_a_flight_with_a_night_layover_arrives_the_next_day() -> None:
    answer = fixture()
    overnight = next(r for r in results(answer) if r["flights"][0]["flight_number"] == "JU 585")

    (option,) = to_options({**answer, "best_flights": [overnight], "other_flights": []},
                           "outbound", "Google Flights")

    assert (option.origin_place, option.destination_place) == ("BCN", "MUC")
    assert option.stops == 1
    assert option.carrier == "Air Serbia"
    assert option.depart_at == datetime(2027, 2, 10, 19, 35, tzinfo=UTC)
    assert option.arrive_at == datetime(2027, 2, 11, 7, 45, tzinfo=UTC)
    assert option.duration_min == 730


def test_legs_with_different_airlines_name_both() -> None:
    # None of the saved answers mixes airlines, so one KLM leg is sold by Air Europa here.
    answer = fixture()
    klm = next(r for r in results(answer) if r["flights"][0]["flight_number"] == "KL 1500")
    mixed = {**klm, "flights": [klm["flights"][0], {**klm["flights"][1], "airline": "Air Europa"}]}

    (option,) = to_options({**answer, "best_flights": [mixed], "other_flights": []},
                           "outbound", "Google Flights")

    assert option.carrier == "KLM · Air Europa"


def test_the_price_of_a_group_is_its_total() -> None:
    # #49: three adults pay about three times one adult; the total is kept as given.
    one = to_options(fixture("1-adult"), "outbound", "Google Flights")
    three = to_options(fixture("3-adults"), "outbound", "Google Flights")

    assert {o.fare_basis for o in three} == {"group_total"}
    assert min(o.price_total_eur for o in three) > min(o.price_total_eur for o in one) * 2


def test_a_result_without_a_price_is_kept_as_unknown() -> None:
    answer = fixture()
    first = {k: v for k, v in results(answer)[0].items() if k != "price"}

    (option,) = to_options({**answer, "best_flights": [first], "other_flights": []},
                           "outbound", "Google Flights")

    assert option.price_total_eur is None
    assert option.fare_basis == "unknown"


def test_a_result_that_does_not_fit_is_skipped() -> None:
    answer = fixture()
    good = results(answer)[0]
    broken = {**good, "flights": []}
    no_time = {**good, "total_duration": None}

    options = to_options({**answer, "best_flights": [broken, good, no_time], "other_flights": []},
                         "outbound", "Google Flights")

    assert len(options) == 1


# --- Failures ---


def test_a_route_without_flights_is_an_empty_answer() -> None:
    fake = FakeSerpApi(lambda _r: httpx2.Response(200, json={
        "search_metadata": {"status": "Success"},
        "error": "Google Flights hasn't returned any results for this query.",
    }))

    assert run(fake.provider()) == []


def test_an_api_error_is_a_provider_error_without_the_key() -> None:
    fake = FakeSerpApi(lambda _r: httpx2.Response(401, json={"error": "Invalid API key."}))

    with pytest.raises(ProviderError) as raised:
        run(fake.provider())

    assert raised.value.provider == "Google Flights"
    assert "Invalid API key" in raised.value.reason
    assert KEY not in str(raised.value)


def test_a_timeout_is_a_provider_error() -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("timed out", request=request)

    with pytest.raises(ProviderError, match="no answer within 3 s"):
        run(FakeSerpApi(slow).provider(timeout=3))


def test_a_network_error_never_shows_the_url_with_the_key() -> None:
    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"cannot connect to {request.url}", request=request)

    with pytest.raises(ProviderError) as raised:
        run(FakeSerpApi(down).provider())

    assert KEY not in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__


def test_an_answer_that_is_not_json_is_a_provider_error() -> None:
    fake = FakeSerpApi(lambda _r: httpx2.Response(502, text="<html>Bad gateway</html>"))

    with pytest.raises(ProviderError, match="request failed"):
        run(fake.provider())


# --- Through the search route ---


@pytest.fixture
def fake(app: FastAPI) -> FakeSerpApi:
    """The app's providers as with a key: SerpApi (faked) for flights, demo for the rest."""
    fake = FakeSerpApi()
    app.state.providers = (fake.provider(), DemoProvider(modes=("coach", "train")))
    return fake


def test_a_round_trip_makes_two_calls_one_per_direction(client: TestClient, fake: FakeSerpApi) -> None:
    response = client.post("/api/searches", json=ROUND_TRIP)

    assert response.status_code == 201
    calls = sorted((r.url.params["outbound_date"], r.url.params["departure_id"]) for r in fake.requests)
    assert calls == [("2027-02-10", "ZAZ,BCN,MAD"), ("2027-02-17", "MUC,FMM")]


def test_real_flights_replace_the_demo_flights(client: TestClient, fake: FakeSerpApi) -> None:
    options = client.post("/api/searches", json=ONE_WAY).json()["options"]

    flights = [o for o in options if o["mode"] == "flight"]
    assert len(flights) == 16
    assert not any(o["is_demo"] for o in flights)
    assert {o["fare_basis"] for o in flights} == {"group_total"}
    # Coaches and trains still come from the demo provider.
    assert {o["mode"] for o in options if o["is_demo"]} <= {"coach", "train"}
    assert any(o["is_demo"] for o in options)


def test_a_second_identical_search_uses_the_cache(
    client: TestClient, fake: FakeSerpApi, db_session_factory: sessionmaker[Session]
) -> None:
    client.post("/api/searches", json=ONE_WAY)
    client.post("/api/searches", json=ONE_WAY)

    assert len(fake.requests) == 1
    with db_session_factory() as db:
        keys = list(db.scalars(select(ProviderCacheEntry.key)))
    assert keys == ["Google Flights|zaragoza>munich|2027-02-10|outbound|a1c0i0|EUR"]


def test_when_serpapi_fails_the_search_still_answers(
    app: FastAPI,
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing = FakeSerpApi(lambda _r: httpx2.Response(500, json={"error": "Something broke."}))
    app.state.providers = (failing.provider(), DemoProvider(modes=("coach", "train")))

    response = client.post("/api/searches", json=ONE_WAY)

    assert response.status_code == 201
    assert {o["mode"] for o in response.json()["options"]} <= {"coach", "train"}
    with db_session_factory() as db:
        assert list(db.scalars(select(ProviderCacheEntry))) == []
    # The failure is logged (Render's logs), without the key.
    assert "Google Flights: HTTP 500: Something broke." in caplog.text
    assert KEY not in caplog.text


# --- Which providers the app uses ---


def settings(**values: object) -> Settings:
    return Settings(database_url="sqlite://", session_secret="x", **values)


def test_without_a_key_the_demo_provider_answers_everything() -> None:
    (provider,) = build_providers(settings())

    assert isinstance(provider, DemoProvider)
    assert provider.modes == {"flight", "coach", "train"}


def test_with_a_key_serpapi_takes_the_flights() -> None:
    flights, demo = build_providers(settings(serpapi_api_key=KEY, serpapi_timeout_seconds=5))

    assert isinstance(flights, SerpApiProvider)
    assert flights._timeout == 5
    assert isinstance(demo, DemoProvider)
    assert demo.modes == {"coach", "train"}


def test_the_key_is_hidden_in_the_settings() -> None:
    config = settings(serpapi_api_key=KEY)

    assert isinstance(config.serpapi_api_key, SecretStr)
    assert KEY not in repr(config) and KEY not in str(config.model_dump())


def test_the_key_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SERPAPI_API_KEY", KEY)

    assert settings().serpapi_api_key.get_secret_value() == KEY  # type: ignore[union-attr]


def test_tests_never_use_the_real_api(app: FastAPI) -> None:
    # conftest ignores the developer's .env, so the app under test has no SerpApi key,
    # and every test starts with the providers built from those settings.
    from app.config import get_settings

    assert get_settings().serpapi_api_key is None
    assert settings().serpapi_api_key is None
    assert all(isinstance(p, DemoProvider) for p in app.state.providers)
