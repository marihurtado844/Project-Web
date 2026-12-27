import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import schemas
from app.cities import CITIES_BY_ID
from app.models import Search, TravelOption
from app.providers.base import Direction, ProviderOption, TravelProvider, leg_of
from app.providers.demo import FIXTURES_DIR, DemoProvider
from app.schemas import TRIP_TIMEZONE, SearchRequest

ROUTES = [
    ("zaragoza", "munich"),
    ("munich", "zaragoza"),
    ("madrid", "frankfurt"),
    ("frankfurt", "madrid"),
]


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 1, 10))
    yield


def make_request(**overrides: object) -> SearchRequest:
    values: dict[str, object] = {
        "origin_city": "zaragoza",
        "destination_city": "munich",
        "trip_type": "round_trip",
        "departure_date": date(2027, 2, 10),
        "return_date": date(2027, 2, 17),
        "adults": 1,
    }
    values.update(overrides)
    return SearchRequest(**values)


def run(search: SearchRequest, direction: Direction = "outbound") -> list[ProviderOption]:
    provider: TravelProvider = DemoProvider()
    return asyncio.run(provider.search(search, direction))


def test_option_has_the_travel_option_columns() -> None:
    columns = set(TravelOption.__table__.columns.keys()) - {"id", "search_id"}

    assert set(ProviderOption.model_fields) == columns


@pytest.mark.parametrize(("origin", "destination"), ROUTES)
def test_every_route_has_the_three_modes_marked_as_demo(origin: str, destination: str) -> None:
    options = run(make_request(origin_city=origin, destination_city=destination))

    assert {option.mode for option in options} == {"flight", "coach", "train"}
    for option in options:
        assert option.is_demo
        assert option.provider == "Demo data"
        assert option.direction == "outbound"
        assert option.arrive_at - option.depart_at == timedelta(minutes=option.duration_min)
        if option.mode == "train":
            assert (option.price_total_eur, option.fare_basis) == (None, "unknown")
        else:
            assert option.price_total_eur > 0
            assert option.fare_basis == "group_total"


def test_flights_use_the_airports_of_the_city_list() -> None:
    for origin, destination in ROUTES:
        for option in run(make_request(origin_city=origin, destination_city=destination)):
            if option.mode == "flight":
                assert option.origin_place in CITIES_BY_ID[origin].airports
                assert option.destination_place in CITIES_BY_ID[destination].airports


def test_every_fixture_file_is_a_tested_route() -> None:
    # A misspelt file name would silently mean "no results".
    assert {path.stem for path in FIXTURES_DIR.iterdir()} == {f"{o}-{d}" for o, d in ROUTES}


def test_price_is_the_total_for_the_whole_group() -> None:
    [option] = [
        option
        for option in run(make_request(adults=2, children=1, infants=1))
        if option.origin_place == "BCN"
    ]

    # 2 x 74.90 + 66.50 + 28.00
    assert option.price_total_eur == Decimal("244.30")


def test_return_swaps_the_cities_and_uses_the_return_date() -> None:
    options = run(make_request(), "return")

    assert options
    for option in options:
        assert option.direction == "return"
        assert option.depart_at.astimezone(TRIP_TIMEZONE).date() == date(2027, 2, 17)
        if option.mode == "flight":
            assert option.origin_place == "MUC"


def test_one_way_search_has_no_return_direction() -> None:
    with pytest.raises(ValueError, match="no return direction"):
        leg_of(make_request(trip_type="one_way", return_date=None), "return")


def test_route_without_fixtures_has_no_options() -> None:
    assert run(make_request(origin_city="bilbao", destination_city="berlin")) == []


def test_duration_is_right_when_the_clocks_change() -> None:
    def overnight_coach(day: date) -> ProviderOption:
        options = run(make_request(departure_date=day, return_date=day))
        return next(option for option in options if option.mode == "coach")

    normal = overnight_coach(date(2027, 3, 20))
    spring_forward = overnight_coach(date(2027, 3, 27))  # Clocks change on 28 March 2027.

    assert spring_forward.duration_min == normal.duration_min - 60


def test_times_are_converted_to_utc() -> None:
    [option, *_] = run(make_request())
    local = datetime(2027, 2, 10, 8, 0, tzinfo=timezone(timedelta(hours=1)))
    copy = ProviderOption(**{**option.model_dump(), "depart_at": local})

    assert copy.depart_at.tzinfo == UTC
    assert copy.depart_at.hour == 7


def test_options_can_be_saved(db_session_factory: sessionmaker[Session]) -> None:
    request = make_request()
    options = run(request)
    with db_session_factory() as db:
        search = Search(**request.model_dump())
        search.options = [TravelOption(**option.model_dump()) for option in options]
        db.add(search)
        db.commit()
        db.expire_all()
        saved = db.scalars(select(TravelOption).order_by(TravelOption.id)).all()

        assert [row.price_total_eur for row in saved] == [o.price_total_eur for o in options]
        # SQLite returns naive datetimes; they must be the UTC ones.
        assert [row.depart_at.replace(tzinfo=UTC) for row in saved] == [
            o.depart_at for o in options
        ]
