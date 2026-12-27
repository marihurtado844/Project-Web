"""Validation rules of SearchRequest, checked through a route so the tests also cover the
JSON error the browser receives."""

from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import schemas
from app.errors import register_error_handlers
from app.schemas import SearchRequest

TODAY = date(2027, 1, 10)
ONE_WAY = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "one_way",
    "departure_date": "2027-02-01",
    "adults": 2,
}
ROUND_TRIP = {**ONE_WAY, "trip_type": "round_trip", "return_date": "2027-02-08"}


@pytest.fixture
def search_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(schemas, "today", lambda: TODAY)
    app = FastAPI()
    register_error_handlers(app)

    @app.post("/search")
    def search(body: SearchRequest) -> SearchRequest:
        return body

    with TestClient(app) as client:
        yield client


def test_one_way_defaults(search_client: TestClient) -> None:
    response = search_client.post("/search", json=ONE_WAY)

    assert response.status_code == 200
    assert response.json() == {**ONE_WAY, "return_date": None, "children": 0, "infants": 0}


@pytest.mark.parametrize(
    "payload",
    [
        ROUND_TRIP,
        {**ROUND_TRIP, "return_date": ROUND_TRIP["departure_date"]},
        {**ONE_WAY, "return_date": None},
        {**ONE_WAY, "departure_date": TODAY.isoformat()},
        {**ONE_WAY, "adults": 9},
        {**ONE_WAY, "adults": 3, "children": 3, "infants": 3},
    ],
    ids=["round-trip", "same-day-return", "null-return", "today", "nine-adults", "nine-mixed"],
)
def test_valid_searches(search_client: TestClient, payload: dict) -> None:
    assert search_client.post("/search", json=payload).status_code == 200


NOT_IN_LIST = "Choose a city from the list."


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({**ONE_WAY, "origin_city": "paris"}, f"origin_city: {NOT_IN_LIST}"),
        ({**ONE_WAY, "destination_city": "Munich"}, f"destination_city: {NOT_IN_LIST}"),
        (
            {**ONE_WAY, "destination_city": "zaragoza"},
            "destination_city: The destination must be different from the origin.",
        ),
        (
            {**ONE_WAY, "trip_type": "multi_city"},
            "trip_type: Input should be 'one_way' or 'round_trip'.",
        ),
        (
            {**ONE_WAY, "departure_date": "2027-01-09"},
            "departure_date: The departure date must be today or later.",
        ),
        (
            {**ONE_WAY, "trip_type": "round_trip"},
            "return_date: A round trip needs a return date.",
        ),
        (
            {**ROUND_TRIP, "return_date": "2027-01-31"},
            "return_date: The return date must be on or after the departure date.",
        ),
        (
            {**ONE_WAY, "return_date": "2027-02-08"},
            "return_date: A one-way trip has no return date.",
        ),
        ({**ONE_WAY, "adults": 0}, "adults: Input should be greater than or equal to 1."),
        ({**ONE_WAY, "children": -1}, "children: Input should be greater than or equal to 0."),
        ({**ONE_WAY, "infants": -1}, "infants: Input should be greater than or equal to 0."),
        ({**ONE_WAY, "infants": 3}, "infants: There cannot be more infants than adults."),
        ({**ONE_WAY, "children": 8}, "A search can have at most 9 travellers."),
        # Several mistakes are reported together.
        (
            {**ONE_WAY, "origin_city": "paris", "departure_date": "2020-01-01"},
            f"origin_city: {NOT_IN_LIST} departure_date: The departure date must be today or later.",
        ),
    ],
)
def test_invalid_searches(search_client: TestClient, payload: dict, message: str) -> None:
    response = search_client.post("/search", json=payload)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "validation_error", "message": message}}


def test_today_is_the_date_in_spain_and_germany(monkeypatch: pytest.MonkeyPatch) -> None:
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return datetime(2027, 1, 9, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(schemas, "datetime", FrozenDatetime)

    assert schemas.today() == date(2027, 1, 10)
