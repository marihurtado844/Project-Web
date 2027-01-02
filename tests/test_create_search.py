from collections.abc import Iterator
from datetime import date, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import schemas
from app.models import Search, TravelOption
from app.providers.base import Direction, ProviderOption
from app.providers.demo import DemoProvider
from app.routers.searches import get_providers
from app.schemas import SearchRequest

SEARCHES = "/api/searches"
REGISTER = "/api/auth/register"
LOGIN = "/api/auth/login"
EMAIL = "ana@example.com"
PASSWORD = "correct horse battery"

ROUND_TRIP = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "round_trip",
    "departure_date": "2027-02-10",
    "return_date": "2027-02-17",
    "adults": 2,
    "children": 1,
}
ONE_WAY = {**ROUND_TRIP, "trip_type": "one_way", "return_date": None}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 1, 10))
    yield


def count(factory: sessionmaker[Session], model: type) -> int:
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model)) or 0


def test_visitor_search_is_saved_without_a_user(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    response = client.post(SEARCHES, json=ONE_WAY)

    assert response.status_code == 201
    body = response.json()
    with db_session_factory() as db:
        search = db.get(Search, body["search_id"])
        assert search is not None
        assert search.user_id is None
        assert search.adults == 2 and search.children == 1
        saved_ids = {option.id for option in search.options}
    assert saved_ids == {option["id"] for option in body["options"]}
    # The search comes back too, for the summary line of the results page.
    assert body["search"]["id"] == body["search_id"]
    assert body["search"]["origin_city"] == "zaragoza"
    assert body["search"]["return_date"] is None


def test_signed_in_search_is_linked_to_the_user(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    user = client.post(REGISTER, json={"email": EMAIL, "password": PASSWORD}).json()
    client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})

    response = client.post(SEARCHES, json=ONE_WAY)

    assert response.status_code == 201
    with db_session_factory() as db:
        assert db.get(Search, response.json()["search_id"]).user_id == user["id"]


def test_one_way_has_only_outbound_options(client: TestClient) -> None:
    options = client.post(SEARCHES, json=ONE_WAY).json()["options"]

    assert options
    assert {option["direction"] for option in options} == {"outbound"}
    assert {option["depart_at"][:10] for option in options} == {"2027-02-10"}


def test_round_trip_tags_each_direction(client: TestClient) -> None:
    options = client.post(SEARCHES, json=ROUND_TRIP).json()["options"]

    directions = [option["direction"] for option in options]
    assert set(directions) == {"outbound", "return"}
    # Outbound first, so the page can split the list without sorting it.
    assert directions == sorted(directions, key=["outbound", "return"].index)
    for option in options:
        day = "2027-02-10" if option["direction"] == "outbound" else "2027-02-17"
        # Demo departures are local daytime times, so the UTC date is still the travel date.
        assert option["depart_at"].startswith(day)


def test_options_use_the_shared_format(client: TestClient) -> None:
    options = client.post(SEARCHES, json=ONE_WAY).json()["options"]

    expected = set(TravelOption.__table__.columns.keys()) - {"search_id"}
    for option in options:
        # booking_site is worked out from booking_url when the option is sent, not stored.
        assert set(option) == expected | {"booking_site", "recommended"}
        assert option["is_demo"] is True
        assert option["provider"] == DemoProvider.name
        assert datetime.fromisoformat(option["depart_at"]).utcoffset() is not None
        if option["fare_basis"] == "group_total":
            assert isinstance(option["price_total_eur"], (int, float))
        else:
            assert option["price_total_eur"] is None


def test_route_without_fixtures_saves_a_search_with_no_options(client: TestClient) -> None:
    response = client.post(
        SEARCHES, json={**ONE_WAY, "origin_city": "berlin", "destination_city": "hamburg"}
    )

    assert response.status_code == 201
    assert response.json()["options"] == []


def test_invalid_search_is_rejected_and_not_saved(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    response = client.post(SEARCHES, json={**ROUND_TRIP, "return_date": "2027-02-01"})

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "validation_error",
            "message": "return_date: The return date must be on or after the departure date.",
        }
    }
    assert count(db_session_factory, Search) == 0


def test_every_provider_is_asked_once_per_direction(app: FastAPI, client: TestClient) -> None:
    calls: list[tuple[str, Direction]] = []

    class Recorder:
        def __init__(self, name: str) -> None:
            self.name = name

        async def search(self, search: SearchRequest, direction: Direction) -> list[ProviderOption]:
            calls.append((self.name, direction))
            return []

    app.dependency_overrides[get_providers] = lambda: (Recorder("a"), Recorder("b"))

    client.post(SEARCHES, json=ROUND_TRIP)

    assert sorted(calls) == [("a", "outbound"), ("a", "return"), ("b", "outbound"), ("b", "return")]
