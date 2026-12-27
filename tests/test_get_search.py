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

ROUND_TRIP = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "round_trip",
    "departure_date": "2027-02-10",
    "return_date": "2027-02-17",
    "adults": 2,
    "infants": 1,
}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 1, 10))
    yield


def sign_in(client: TestClient, email: str) -> None:
    client.post(REGISTER, json={"email": email, "password": PASSWORD})
    assert client.post(LOGIN, json={"email": email, "password": PASSWORD}).status_code == 200


def create(client: TestClient) -> dict:
    response = client.post(SEARCHES, json=ROUND_TRIP)
    assert response.status_code == 201
    return response.json()


def test_owner_gets_the_search_and_its_options(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    created = create(client)

    response = client.get(f"{SEARCHES}/{created['search_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["search_id"] == created["search_id"]
    # Same options, same order (outbound first), same values as when the search was made.
    assert body["options"] == created["options"]
    search = body["search"]
    assert search["id"] == created["search_id"]
    assert {key: search[key] for key in ROUND_TRIP} == ROUND_TRIP
    assert search["children"] == 0
    assert search["is_saved"] is False
    assert search["created_at"].endswith("Z") or "+00:00" in search["created_at"]


def test_another_users_search_is_404(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)["search_id"]
    client.post(LOGOUT)
    sign_in(client, "ben@example.com")

    response = client.get(f"{SEARCHES}/{search_id}")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND


def test_anonymous_search_is_404_even_when_signed_in(client: TestClient) -> None:
    search_id = create(client)["search_id"]
    sign_in(client, "ana@example.com")

    response = client.get(f"{SEARCHES}/{search_id}")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND


def test_unknown_search_is_404(client: TestClient) -> None:
    sign_in(client, "ana@example.com")

    response = client.get(f"{SEARCHES}/999")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND


def test_not_signed_in_is_401(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)["search_id"]
    client.post(LOGOUT)

    response = client.get(f"{SEARCHES}/{search_id}")

    assert response.status_code == 401
    assert response.json() == NOT_LOGGED_IN


def test_not_signed_in_is_401_for_an_unknown_search(client: TestClient) -> None:
    # 401 before any lookup, so a visitor cannot probe which ids exist.
    assert client.get(f"{SEARCHES}/999").status_code == 401


def test_id_that_is_not_a_number_is_422(client: TestClient) -> None:
    sign_in(client, "ana@example.com")

    response = client.get(f"{SEARCHES}/abc")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
