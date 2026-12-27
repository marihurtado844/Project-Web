from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import schemas

SEARCHES = "/api/searches"
REGISTER = "/api/auth/register"
LOGIN = "/api/auth/login"
LOGOUT = "/api/auth/logout"
PASSWORD = "correct horse battery"
NOT_FOUND = {"error": {"code": "search_not_found", "message": "Search not found."}}
NOT_LOGGED_IN = {"error": {"code": "not_logged_in", "message": "Not logged in."}}

ONE_WAY = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "one_way",
    "departure_date": "2027-02-10",
    "adults": 1,
}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 1, 10))
    yield


def sign_in(client: TestClient, email: str) -> None:
    client.post(REGISTER, json={"email": email, "password": PASSWORD})
    assert client.post(LOGIN, json={"email": email, "password": PASSWORD}).status_code == 200


def create(client: TestClient) -> int:
    response = client.post(SEARCHES, json=ONE_WAY)
    assert response.status_code == 201
    return response.json()["search_id"]


def saved_ids(client: TestClient) -> list[int]:
    response = client.get(SEARCHES, params={"saved": "true"})
    assert response.status_code == 200
    return [search["id"] for search in response.json()]


def test_owner_marks_and_unmarks_a_favourite(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)

    response = client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": True})

    assert response.status_code == 200
    assert response.json()["id"] == search_id
    assert response.json()["is_saved"] is True
    assert client.get(f"{SEARCHES}/{search_id}").json()["search"]["is_saved"] is True

    response = client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": False})

    assert response.json()["is_saved"] is False
    assert saved_ids(client) == []


def test_saving_twice_is_harmless(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)

    client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": True})
    response = client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": True})

    assert response.status_code == 200
    assert saved_ids(client) == [search_id]


def test_saved_true_returns_only_favourites_newest_first(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    first, middle, last = create(client), create(client), create(client)
    client.patch(f"{SEARCHES}/{first}", json={"is_saved": True})
    client.patch(f"{SEARCHES}/{last}", json={"is_saved": True})

    assert saved_ids(client) == [last, first]
    # Without the filter, the history still has every search.
    assert [s["id"] for s in client.get(SEARCHES).json()] == [last, middle, first]


def test_another_users_search_is_404_and_unchanged(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)
    client.post(LOGOUT)
    sign_in(client, "ben@example.com")

    response = client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": True})

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert saved_ids(client) == []
    client.post(LOGOUT)
    client.post(LOGIN, json={"email": "ana@example.com", "password": PASSWORD})
    assert saved_ids(client) == []


def test_anonymous_search_cannot_be_saved_even_after_logging_in(client: TestClient) -> None:
    # The decision for #45: only searches made while logged in can be saved.
    search_id = create(client)
    sign_in(client, "ana@example.com")

    response = client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": True})

    assert response.status_code == 404
    assert response.json() == NOT_FOUND


def test_not_signed_in_is_401(client: TestClient) -> None:
    search_id = create(client)

    response = client.patch(f"{SEARCHES}/{search_id}", json={"is_saved": True})

    assert response.status_code == 401
    assert response.json() == NOT_LOGGED_IN
    assert client.get(SEARCHES, params={"saved": "true"}).status_code == 401


@pytest.mark.parametrize(
    "body",
    [{}, {"is_saved": "yes"}, {"is_saved": 1}, {"is_saved": True, "origin_city": "madrid"}],
)
def test_invalid_body_is_422(client: TestClient, body: dict) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)

    response = client.patch(f"{SEARCHES}/{search_id}", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert saved_ids(client) == []
