"""The search flow through the real routes, so it keeps working while providers change (#47).

The rules themselves are listed in test_search_request.py; here each one is sent to
POST /api/searches, which must refuse it before asking any provider or saving anything.
"""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import schemas
from app.models import Search
from app.providers.base import Direction, ProviderOption
from app.routers.searches import get_providers
from app.schemas import SearchRequest
from tests.test_search_request import INVALID_SEARCHES, ONE_WAY, ROUND_TRIP, TODAY, VALID_SEARCHES

SEARCHES = "/api/searches"
PASSWORD = "correct horse battery"
NOT_FOUND = {"error": {"code": "search_not_found", "message": "Search not found."}}
MIXED = {**ROUND_TRIP, "adults": 2, "children": 3, "infants": 1}


class Recorder:
    """A provider that remembers every request and returns no options."""

    name = "recorder"

    def __init__(self) -> None:
        self.calls: list[tuple[SearchRequest, Direction]] = []

    async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
        self.calls.append((search, direction))
        return []


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: TODAY)
    yield


@pytest.fixture
def recorder(app: FastAPI) -> Recorder:
    provider = Recorder()
    app.dependency_overrides[get_providers] = lambda: (provider,)
    return provider


def searches_saved(factory: sessionmaker[Session]) -> int:
    with factory() as db:
        return db.scalar(select(func.count()).select_from(Search)) or 0


def sign_in(client: TestClient, email: str) -> None:
    account = {"email": email, "password": PASSWORD}
    assert client.post("/api/auth/register", json=account).status_code == 201
    assert client.post("/api/auth/login", json=account).status_code == 200


def log_out(client: TestClient) -> None:
    assert client.post("/api/auth/logout").status_code == 204


# --- Validation, on the real route ---


@pytest.mark.parametrize(("payload", "message"), INVALID_SEARCHES)
def test_every_rule_is_checked_before_any_provider_or_save(
    client: TestClient,
    recorder: Recorder,
    db_session_factory: sessionmaker[Session],
    payload: dict,
    message: str,
) -> None:
    response = client.post(SEARCHES, json=payload)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "validation_error", "message": message}}
    assert recorder.calls == []
    assert searches_saved(db_session_factory) == 0


@pytest.mark.parametrize("payload", VALID_SEARCHES)
def test_every_valid_search_is_saved_as_sent(client: TestClient, payload: dict) -> None:
    response = client.post(SEARCHES, json=payload)

    assert response.status_code == 201
    search = response.json()["search"]
    expected = {"return_date": None, "children": 0, "infants": 0, **payload}
    assert {key: search[key] for key in expected} == expected


# --- One way and round trip ---


def test_one_way_asks_the_providers_for_the_outbound_only(
    client: TestClient, recorder: Recorder
) -> None:
    response = client.post(SEARCHES, json=ONE_WAY)

    assert response.status_code == 201
    assert [direction for _, direction in recorder.calls] == ["outbound"]
    assert response.json()["search"]["return_date"] is None


def test_round_trip_asks_for_both_directions_with_the_same_search(
    client: TestClient, recorder: Recorder
) -> None:
    client.post(SEARCHES, json=ROUND_TRIP)

    assert sorted(direction for _, direction in recorder.calls) == ["outbound", "return"]
    sent = {search.model_dump_json() for search, _ in recorder.calls}
    assert len(sent) == 1


def test_demo_round_trip_returns_options_for_both_directions(client: TestClient) -> None:
    options = client.post(SEARCHES, json=ROUND_TRIP).json()["options"]

    directions = [option["direction"] for option in options]
    assert set(directions) == {"outbound", "return"}
    # Outbound first, as the results page expects.
    assert directions == sorted(directions, key=["outbound", "return"].index)


# --- Mixed travellers ---


def test_mixed_travellers_reach_the_providers_and_are_saved(
    client: TestClient, recorder: Recorder
) -> None:
    response = client.post(SEARCHES, json=MIXED)

    for search, _ in recorder.calls:
        assert (search.adults, search.children, search.infants) == (2, 3, 1)
    saved = response.json()["search"]
    assert (saved["adults"], saved["children"], saved["infants"]) == (2, 3, 1)


def test_mixed_travellers_are_kept_when_the_search_is_read_again(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = client.post(SEARCHES, json=MIXED).json()["search_id"]

    search = client.get(f"{SEARCHES}/{search_id}").json()["search"]

    assert (search["adults"], search["children"], search["infants"]) == (2, 3, 1)


# --- Anonymous searches ---


def test_anonymous_search_works_and_is_in_no_history(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    anonymous = client.post(SEARCHES, json=ROUND_TRIP)
    assert anonymous.status_code == 201
    assert anonymous.json()["options"]
    search_id = anonymous.json()["search_id"]

    # Neither the visitor, nor the account they create next, nor anyone else sees it.
    assert client.get(SEARCHES).status_code == 401
    for email in ("ana@example.com", "ben@example.com"):
        sign_in(client, email)
        assert client.get(SEARCHES).json() == []
        assert client.get(f"{SEARCHES}?saved=true").json() == []
        assert client.get(f"{SEARCHES}/{search_id}").json() == NOT_FOUND
        log_out(client)
    assert searches_saved(db_session_factory) == 1


# --- Ownership ---


def test_another_users_search_is_404_for_every_route(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = client.post(SEARCHES, json=ONE_WAY).json()["search_id"]
    log_out(client)
    sign_in(client, "ben@example.com")

    assert client.get(f"{SEARCHES}/{search_id}").json() == NOT_FOUND
    assert client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": True}).json() == NOT_FOUND
    assert client.get(SEARCHES).json() == []
    log_out(client)

    # The owner's search is unchanged.
    client.post("/api/auth/login", json={"email": "ana@example.com", "password": PASSWORD})
    assert client.get(f"{SEARCHES}/{search_id}").json()["search"]["is_saved"] is False


# --- The whole flow, as the smoke test on the public URL runs it ---


def test_search_register_search_again_favourite_and_find_it(client: TestClient) -> None:
    anonymous_id = client.post(SEARCHES, json=ROUND_TRIP).json()["search_id"]

    sign_in(client, "ana@example.com")
    mine = client.post(SEARCHES, json=MIXED).json()
    assert mine["search"]["is_saved"] is False

    saved = client.patch(f"{SEARCHES}/{mine['search_id']}", json={"is_saved": True})
    assert saved.status_code == 200

    history = client.get(SEARCHES).json()
    favourites = client.get(f"{SEARCHES}?saved=true").json()
    assert [s["id"] for s in history] == [mine["search_id"]]
    assert [s["id"] for s in favourites] == [mine["search_id"]]
    assert anonymous_id not in {s["id"] for s in history}
    assert client.get("/my-searches").status_code == 200


def test_the_search_limit_applies_to_the_flow(app: FastAPI, client: TestClient) -> None:
    from app.rate_limit import RateLimiter

    app.state.search_limiter = RateLimiter(2)
    for _ in range(2):
        assert client.post(SEARCHES, json=ONE_WAY).status_code == 201

    refused = client.post(SEARCHES, json=ONE_WAY)

    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "too_many_searches"

