import re

import pytest
from fastapi.testclient import TestClient

from app.cities import CITIES, CITIES_BY_ID, City

# Rough bounding boxes (min lat, max lat, min lon, max lon): catch swapped or mistyped numbers.
BOUNDS = {"ES": (36.0, 43.9, -9.4, 4.4), "DE": (47.2, 55.1, 5.8, 15.1)}


def test_list_size_and_demo_cities() -> None:
    assert 10 <= len(CITIES) <= 15
    assert {city.country for city in CITIES} == {"ES", "DE"}
    assert CITIES_BY_ID["zaragoza"].country == "ES"
    assert CITIES_BY_ID["munich"].country == "DE"


def test_ids_names_and_coach_stops_are_unique() -> None:
    for field in ("id", "name", "coach_stop"):
        assert len({getattr(city, field) for city in CITIES}) == len(CITIES), field


@pytest.mark.parametrize("city", CITIES, ids=lambda city: city.id)
def test_city_is_complete(city: City) -> None:
    assert re.fullmatch(r"[a-z]+(-[a-z]+)*", city.id)
    assert city.name
    min_lat, max_lat, min_lon, max_lon = BOUNDS[city.country]
    assert min_lat <= city.latitude <= max_lat
    assert min_lon <= city.longitude <= max_lon
    # A tuple check, because ("MAD") without the comma is just a string.
    assert isinstance(city.airports, tuple) and city.airports
    assert all(re.fullmatch(r"[A-Z]{3}", code) for code in city.airports)
    assert len(set(city.airports)) == len(city.airports)
    assert re.fullmatch(r"[A-Z]{3}", city.coach_stop)


def test_get_cities_is_public_and_returns_the_whole_list(client: TestClient) -> None:
    response = client.get("/api/cities")

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": city.id,
            "name": city.name,
            "country": city.country,
            "latitude": city.latitude,
            "longitude": city.longitude,
        }
        for city in CITIES
    ]


def test_every_city_has_coordinates_in_spain_or_germany() -> None:
    # A swapped latitude and longitude would put a city in the sea off Africa or in Asia.
    for city in CITIES:
        assert 35 < city.latitude < 56, city.id
        assert -10 < city.longitude < 16, city.id


def test_cities_do_not_expose_airports_or_stops(client: TestClient) -> None:
    fields = set(client.get("/api/cities").json()[0])

    assert not {"airports", "coach_stop", "train_station"} & fields
