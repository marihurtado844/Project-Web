"""Coordinates of cities and of the places where options start and end (#95). No network."""

import asyncio
import copy
import io
import zipfile
from collections.abc import Iterator
from types import SimpleNamespace
from datetime import UTC, date, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import schemas
from app.db import create_db_engine
from app.models import TravelOption
from app.providers.base import ProviderOption, coordinates
from app.providers.blablacar_gtfs import parse_feed
from app.providers.demo import DemoProvider
from app.providers.flixbus import FlixBusTimetableProvider
from app.providers.flixbus_feed import build
from app.schemas import TravelOptionOut
from tests.test_blablacar_timetable import Server, trip
from tests.test_flixbus import feed as flixbus_feed
from tests.test_flixbus import search as flixbus_search
from tests.test_models import migrated_url, run_alembic  # noqa: F401  (fixtures)
from tests.test_search_models import make_option, make_search, session  # noqa: F401  (fixtures)
from tests.test_transitous import Api, request, saved
from tests.test_transitous import search as transitous_search

COORDINATE_FIELDS = ("origin_latitude", "origin_longitude", "destination_latitude", "destination_longitude")


def option(**overrides: object) -> ProviderOption:
    values: dict[str, object] = {
        "direction": "outbound",
        "mode": "coach",
        "provider": "Test",
        "origin_place": "A",
        "destination_place": "B",
        "depart_at": datetime(2027, 3, 10, 8, 0, tzinfo=UTC),
        "arrive_at": datetime(2027, 3, 10, 10, 0, tzinfo=UTC),
        "duration_min": 120,
        "quoted_at": datetime(2027, 1, 2, 12, 0, tzinfo=UTC),
    }
    return ProviderOption(**(values | overrides))


# ---- The normalized option -----------------------------------------------------------


def test_an_option_has_no_coordinates_by_default() -> None:
    assert all(getattr(option(), name) is None for name in COORDINATE_FIELDS)


def test_an_option_keeps_both_coordinates_of_each_end() -> None:
    kept = option(origin_latitude=41.6, origin_longitude=-0.9, destination_latitude=48.1, destination_longitude=11.5)

    assert (kept.origin_latitude, kept.origin_longitude) == (41.6, -0.9)
    assert (kept.destination_latitude, kept.destination_longitude) == (48.1, 11.5)


@pytest.mark.parametrize(
    "overrides",
    [
        {"origin_latitude": 41.6},
        {"destination_longitude": 11.5},
        {"origin_latitude": 91.0, "origin_longitude": 0.0},
        {"destination_latitude": 0.0, "destination_longitude": -181.0},
    ],
    ids=["origin-latitude-only", "destination-longitude-only", "latitude-out-of-range", "longitude-out-of-range"],
)
def test_an_option_refuses_half_or_impossible_coordinates(overrides: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        option(**overrides)


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected"),
    [
        (41.6, -0.9, (41.6, -0.9)),
        (41, 0, (41.0, 0.0)),
        (None, -0.9, None),
        ("41.6", "-0.9", None),
        (True, 1.0, None),
        (95.0, 0.0, None),
        (0.0, 200.0, None),
    ],
)
def test_coordinates_accepts_only_real_numbers_in_range(latitude: object, longitude: object, expected: object) -> None:
    assert coordinates(latitude, longitude) == expected  # type: ignore[arg-type]


def test_the_api_adds_the_coordinates_without_changing_the_other_fields() -> None:
    fields = set(TravelOptionOut.model_fields)

    assert set(COORDINATE_FIELDS) <= fields
    assert {
        "id", "direction", "mode", "provider", "carrier", "origin_place", "destination_place",
        "depart_at", "arrive_at", "duration_min", "stops", "price_total_eur", "fare_basis",
        "price_low_eur", "price_high_eur", "co2_kg", "booking_url", "quoted_at", "is_demo", "recommended",
    } == fields - set(COORDINATE_FIELDS)


# ---- Coaches (GTFS) ------------------------------------------------------------------


@pytest.fixture
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2026, 12, 27))
    yield


def test_a_blablacar_coach_carries_the_coordinates_of_its_stops(fixed_today: None) -> None:
    (coach,) = asyncio.run(Server().provider().search(trip("zaragoza", "frankfurt", "2026-12-30"), "outbound"))

    # stops.txt of the saved feed: ACX Zaragoza and AFR Frankfurt - Main Bus Station.
    assert (coach.origin_latitude, coach.origin_longitude) == (41.659501, -0.911349)
    assert (coach.destination_latitude, coach.destination_longitude) == (50.104489, 8.662546)


def test_a_stop_with_missing_or_broken_coordinates_is_left_out() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("agency.txt", "agency_id,agency_name,agency_url,agency_timezone\n1,X,https://x.example,Europe/Paris\n")
        z.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\nA,A,41.6,-0.9\nB,B,,\nC,C,north,east\nD,D,120,0\n")
        z.writestr("trips.txt", "route_id,service_id,trip_id\nr,S,t\n")
        z.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\nt,08:00:00,08:00:00,A,1\n")

    assert parse_feed(out.getvalue()).stop_coords == {"A": (41.6, -0.9)}


@pytest.mark.anyio
async def test_a_flixbus_coach_carries_the_coordinates_of_its_stops(tmp_path: Path) -> None:
    build(flixbus_feed(), tmp_path)
    options = await FlixBusTimetableProvider(tmp_path).search(flixbus_search(), "outbound")
    stops = {o.origin_place: (o.origin_latitude, o.origin_longitude) for o in options}
    stops |= {o.destination_place: (o.destination_latitude, o.destination_longitude) for o in options}

    z1, m1 = stops["Zaragoza Delicias"], stops["Munich ZOB"]
    assert z1 is not None and m1 is not None
    assert z1 == pytest.approx((41.6588, -0.8891)) and m1 == pytest.approx((48.1374, 11.5855))


# ---- Trains (Transitous) -------------------------------------------------------------


def with_coordinates(data: dict) -> tuple[dict, dict[str, tuple[float, float]]]:
    """The saved answer with made-up lat/lon for every named place, as the real API sends."""
    data = copy.deepcopy(data)
    places: dict[str, tuple[float, float]] = {}
    for itinerary in data["itineraries"]:
        for leg in itinerary["legs"]:
            for place in (leg["from"], leg["to"]):
                point = places.setdefault(place["name"], (40.0 + len(places) / 10, 1.0 + len(places) / 10))
                place["lat"], place["lon"] = point
    return data, places


def test_a_train_carries_the_coordinates_of_its_first_and_last_station(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(schemas, "today", lambda: date(2026, 12, 27))
    data, places = with_coordinates(saved("zaragoza-munich-2027-01-15"))
    api = Api(lambda _: httpx2.Response(200, json=data))

    options = transitous_search(api.provider(), request())

    assert options
    for train in options:
        assert (train.origin_latitude, train.origin_longitude) == places[train.origin_place]
        assert (train.destination_latitude, train.destination_longitude) == places[train.destination_place]


def test_a_train_without_coordinates_in_the_answer_has_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schemas, "today", lambda: date(2026, 12, 27))

    options = transitous_search(Api().provider(), request())  # the saved answers have no lat/lon

    assert options and all(getattr(o, name) is None for o in options for name in COORDINATE_FIELDS)


# ---- The database --------------------------------------------------------------------


def test_the_migration_adds_nullable_coordinate_columns(migrated_url: str) -> None:  # noqa: F811
    engine = create_db_engine(migrated_url)
    columns = {c["name"]: c for c in inspect(engine).get_columns("travel_options")}
    engine.dispose()

    assert all(columns[name]["nullable"] for name in COORDINATE_FIELDS)


def test_the_database_keeps_coordinates(session: Session) -> None:  # noqa: F811
    search = make_search()
    make_option(search, origin_latitude=41.6586, origin_longitude=-0.9117,
                destination_latitude=48.1399, destination_longitude=11.5575)
    session.add(search)
    session.commit()

    stored = session.scalars(select(TravelOption)).one()
    assert (stored.origin_latitude, stored.origin_longitude) == pytest.approx((41.6586, -0.9117))
    assert (stored.destination_latitude, stored.destination_longitude) == pytest.approx((48.1399, 11.5575))


@pytest.mark.parametrize(
    "overrides",
    [
        {"origin_latitude": 41.6},
        {"destination_longitude": 11.5},
        {"origin_latitude": -91.0, "origin_longitude": 0.0},
        {"destination_latitude": 0.0, "destination_longitude": 181.0},
    ],
    ids=["origin-latitude-only", "destination-longitude-only", "latitude-out-of-range", "longitude-out-of-range"],
)
def test_the_database_refuses_half_or_impossible_coordinates(
    session: Session, overrides: dict[str, float]  # noqa: F811
) -> None:
    search = make_search()
    make_option(search, **overrides)
    session.add(search)
    with pytest.raises(IntegrityError):
        session.commit()


def test_downgrade_drops_the_coordinates_and_keeps_the_options(
    migrated_url: str, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    engine = create_db_engine(migrated_url)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO searches (origin_city, destination_city, trip_type, departure_date, adults,"
            " children, infants, is_saved, created_at, provider_status)"
            " VALUES ('zaragoza', 'munich', 'one_way', '2027-03-10', 1, 0, 0, FALSE, '2027-01-02', '[]')"
        ))
        conn.execute(text(
            "INSERT INTO travel_options (search_id, direction, mode, provider, origin_place,"
            " destination_place, depart_at, arrive_at, duration_min, stops, fare_basis, quoted_at, is_demo,"
            " origin_latitude, origin_longitude) VALUES (1, 'outbound', 'train', 'x', 'a', 'b',"
            " '2027-03-10', '2027-03-10', 60, 0, 'unknown', '2027-01-02', FALSE, 41.6, -0.9)"
        ))
    engine.dispose()

    run_alembic(migrated_url, monkeypatch, "7d2c91e4a5b8", up=False)
    engine = create_db_engine(migrated_url)
    columns = {c["name"] for c in inspect(engine).get_columns("travel_options")}
    with engine.connect() as conn:
        left = conn.execute(text("SELECT COUNT(*) FROM travel_options")).scalar()
    engine.dispose()
    run_alembic(migrated_url, monkeypatch, "head")  # so the fixture teardown can downgrade again

    assert not set(COORDINATE_FIELDS) & columns
    assert left == 1


# ---- Through the API -----------------------------------------------------------------


def test_a_search_returns_and_saves_the_coordinates(app: FastAPI, client: TestClient, fixed_today: None) -> None:
    app.state.providers = (Server().provider(), DemoProvider(modes=("flight", "train")))
    account = {"email": "coordinates@example.com", "password": "correct horse battery"}
    client.post("/api/auth/register", json=account)
    assert client.post("/api/auth/login", json=account).status_code == 200

    body = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "frankfurt", "trip_type": "one_way",
        "departure_date": "2026-12-30", "adults": 1,
    }).json()
    saved_body = client.get(f"/api/searches/{body['search_id']}").json()

    for answer in (body, saved_body):
        (coach,) = [o for o in answer["options"] if o["mode"] == "coach"]
        assert (coach["origin_latitude"], coach["origin_longitude"]) == (41.659501, -0.911349)
        assert (coach["destination_latitude"], coach["destination_longitude"]) == (50.104489, 8.662546)


def test_demo_options_have_the_fields_as_null(client: TestClient) -> None:
    body = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "munich", "trip_type": "one_way",
        "departure_date": "2027-03-10", "adults": 1,
    }).json()

    assert body["options"]
    assert all(o[name] is None for o in body["options"] for name in COORDINATE_FIELDS)


# ---- Flights (airports) --------------------------------------------------------------


def test_every_airport_of_a_city_has_coordinates_near_it() -> None:
    from app.airports import AIRPORT_COORDINATES
    from app.cities import CITIES
    from app.services.estimates import distance_km

    for city in CITIES:
        for code in city.airports:
            assert code in AIRPORT_COORDINATES, code
            latitude, longitude = AIRPORT_COORDINATES[code]
            # Zaragoza's alternatives, Barcelona and Madrid, are the farthest, about 270 km away.
            airport = SimpleNamespace(latitude=latitude, longitude=longitude)
            assert distance_km(city, airport) < 300, (city.id, code)  # type: ignore[arg-type]


def test_the_airport_table_has_only_the_cities_airports() -> None:
    from app.airports import AIRPORT_COORDINATES
    from app.cities import CITIES

    assert set(AIRPORT_COORDINATES) == {code for city in CITIES for code in city.airports}


def test_a_flight_carries_the_coordinates_of_its_airports() -> None:
    from app.airports import AIRPORT_COORDINATES
    from tests.test_serpapi_provider import FakeSerpApi
    from tests.test_serpapi_provider import run as serpapi_run

    flights = serpapi_run(FakeSerpApi().provider())

    assert flights
    for flight in flights:
        assert (flight.origin_latitude, flight.origin_longitude) == AIRPORT_COORDINATES[flight.origin_place]
        assert (flight.destination_latitude, flight.destination_longitude) == AIRPORT_COORDINATES[flight.destination_place]


def test_an_airport_missing_from_the_table_leaves_that_end_without_coordinates() -> None:
    from app.providers.serpapi import _airport_coordinates

    assert _airport_coordinates("XXX", "MUC") == {"destination_latitude": 48.353802, "destination_longitude": 11.7861}
