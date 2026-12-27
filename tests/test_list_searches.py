from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app import schemas
from app.models import Search

SEARCHES = "/api/searches"
REGISTER = "/api/auth/register"
LOGIN = "/api/auth/login"
LOGOUT = "/api/auth/logout"
PASSWORD = "correct horse battery"

ONE_WAY = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "one_way",
    "departure_date": "2027-02-10",
    "adults": 2,
    "children": 1,
}
ROUND_TRIP = {
    **ONE_WAY,
    "origin_city": "madrid",
    "destination_city": "frankfurt",
    "trip_type": "round_trip",
    "return_date": "2027-02-17",
    "children": 0,
}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 1, 10))
    yield


def sign_in(client: TestClient, email: str) -> None:
    client.post(REGISTER, json={"email": email, "password": PASSWORD})
    assert client.post(LOGIN, json={"email": email, "password": PASSWORD}).status_code == 200


def create(client: TestClient, body: dict) -> int:
    response = client.post(SEARCHES, json=body)
    assert response.status_code == 201
    return response.json()["search_id"]


def test_lists_the_users_searches_newest_first(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    first = create(client, ONE_WAY)
    second = create(client, ROUND_TRIP)

    response = client.get(SEARCHES)

    assert response.status_code == 200
    body = response.json()
    assert [search["id"] for search in body] == [second, first]
    newest = body[0]
    assert {key: newest[key] for key in ROUND_TRIP} == ROUND_TRIP
    assert newest["infants"] == 0
    assert newest["is_saved"] is False
    assert "options" not in newest


def test_newest_first_uses_the_creation_time(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    sign_in(client, "ana@example.com")
    older = create(client, ONE_WAY)
    newer = create(client, ROUND_TRIP)
    # Swap the times: the order must follow created_at, not the id.
    with db_session_factory() as db:
        db.get(Search, older).created_at = datetime(2027, 1, 9, tzinfo=UTC)
        db.get(Search, newer).created_at = datetime(2027, 1, 8, tzinfo=UTC)
        db.commit()

    assert [search["id"] for search in client.get(SEARCHES).json()] == [older, newer]


def test_anonymous_and_other_users_searches_never_appear(client: TestClient) -> None:
    create(client, ONE_WAY)  # anonymous
    sign_in(client, "ben@example.com")
    create(client, ONE_WAY)
    client.post(LOGOUT)
    sign_in(client, "ana@example.com")
    mine = create(client, ROUND_TRIP)

    assert [search["id"] for search in client.get(SEARCHES).json()] == [mine]


def test_no_searches_is_an_empty_list(client: TestClient) -> None:
    sign_in(client, "ana@example.com")

    response = client.get(SEARCHES)

    assert response.status_code == 200
    assert response.json() == []


def test_not_signed_in_is_401(client: TestClient) -> None:
    create(client, ONE_WAY)

    response = client.get(SEARCHES)

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "not_logged_in", "message": "Not logged in."}}
