from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db import create_db_engine
from app.models import Search, TravelOption, User
from tests.test_models import migrated_url, run_alembic  # noqa: F401  (fixtures)


@pytest.fixture
def session(migrated_url: str) -> Iterator[Session]:  # noqa: F811
    engine = create_db_engine(migrated_url)
    with sessionmaker(bind=engine)() as db:
        yield db
    engine.dispose()


def make_search(**overrides: object) -> Search:
    values: dict[str, object] = {
        "origin_city": "Zaragoza",
        "destination_city": "Munich",
        "trip_type": "one_way",
        "departure_date": date(2027, 2, 10),
        "adults": 2,
    }
    values.update(overrides)
    return Search(**values)


def make_option(search: Search | None = None, **overrides: object) -> TravelOption:
    values: dict[str, object] = {
        "direction": "outbound",
        "mode": "flight",
        "provider": "demo",
        "origin_place": "ZAZ",
        "destination_place": "MUC",
        "depart_at": datetime(2027, 2, 10, 8, 30, tzinfo=UTC),
        "arrive_at": datetime(2027, 2, 10, 11, 0, tzinfo=UTC),
        "duration_min": 150,
        "quoted_at": datetime(2026, 12, 26, 12, 0, tzinfo=UTC),
    }
    values.update(overrides)
    option = TravelOption(**values)
    if search is not None:
        option.search = search
    return option


def test_migration_creates_both_tables(migrated_url: str) -> None:  # noqa: F811
    engine = create_db_engine(migrated_url)
    inspector = inspect(engine)
    searches = {c["name"] for c in inspector.get_columns("searches")}
    options = {c["name"] for c in inspector.get_columns("travel_options")}
    engine.dispose()

    assert searches == {
        "id", "user_id", "origin_city", "destination_city", "trip_type", "departure_date",
        "return_date", "adults", "children", "infants", "is_saved", "created_at", "provider_status",
    }
    assert options == {
        "id", "search_id", "direction", "mode", "provider", "carrier", "origin_place",
        "destination_place", "depart_at", "arrive_at", "duration_min", "stops",
        "price_total_eur", "fare_basis", "price_low_eur", "price_high_eur", "co2_kg", "booking_url",
        "quoted_at", "is_demo", "origin_latitude", "origin_longitude", "destination_latitude",
        "destination_longitude",
    }


def test_anonymous_search_has_no_user_and_sensible_defaults(session: Session) -> None:
    search = make_search()
    session.add(search)
    session.commit()

    assert search.user_id is None
    assert (search.children, search.infants) == (0, 0)
    assert search.is_saved is False
    assert isinstance(search.created_at, datetime)


def test_search_belongs_to_a_user(session: Session) -> None:
    user = User(email="ana@example.com", password_hash="hash")
    session.add(user)
    session.flush()
    session.add(make_search(user_id=user.id))
    session.commit()

    assert session.scalar(select(Search.user_id)) == user.id


def test_search_with_unknown_user_is_rejected(session: Session) -> None:
    session.add(make_search(user_id=999))
    with pytest.raises(IntegrityError):
        session.commit()


def test_option_defaults_and_price_round_trip(session: Session) -> None:
    search = make_search()
    option = make_option(search, price_total_eur=Decimal("123.45"))
    session.add(search)
    session.commit()

    assert option.fare_basis == "unknown"
    assert option.is_demo is False
    assert option.stops == 0
    assert option.price_total_eur == Decimal("123.45")


def test_option_without_price_is_allowed(session: Session) -> None:
    search = make_search()
    make_option(search, mode="train", provider="transitous")
    session.add(search)
    session.commit()

    assert session.scalar(select(TravelOption.price_total_eur)) is None


def test_deleting_a_search_deletes_its_options(session: Session) -> None:
    search = make_search()
    make_option(search)
    make_option(search, direction="return")
    session.add(search)
    session.commit()

    session.delete(search)
    session.commit()

    assert session.scalars(select(TravelOption)).all() == []


def test_database_cascades_when_a_search_is_deleted_directly(session: Session) -> None:
    search = make_search()
    make_option(search)
    session.add(search)
    session.commit()

    session.execute(text("DELETE FROM searches"))
    session.commit()

    assert session.scalars(select(TravelOption)).all() == []


def test_deleting_a_user_deletes_their_searches(session: Session) -> None:
    user = User(email="ana@example.com", password_hash="hash")
    session.add(user)
    session.flush()
    session.add(make_search(user_id=user.id))
    session.add(make_search())  # anonymous, must stay
    session.commit()

    session.execute(text("DELETE FROM users"))
    session.commit()

    assert [s.user_id for s in session.scalars(select(Search))] == [None]


def test_option_without_search_is_rejected(session: Session) -> None:
    session.add(make_option(search_id=999))
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize(
    "overrides",
    [
        {"trip_type": "multi_city"},
        {"trip_type": "one_way", "return_date": date(2027, 2, 20)},
        {"trip_type": "round_trip", "return_date": None},
        {"trip_type": "round_trip", "return_date": date(2027, 2, 1)},
        {"adults": 0},
        {"children": -1},
        {"infants": -1},
        {"adults": 1, "infants": 2},
    ],
    ids=[
        "unknown-trip-type", "one-way-with-return", "round-trip-without-return",
        "return-before-departure", "no-adults", "negative-children", "negative-infants",
        "more-infants-than-adults",
    ],
)
def test_database_rejects_invalid_searches(session: Session, overrides: dict[str, object]) -> None:
    session.add(make_search(**overrides))
    with pytest.raises(IntegrityError):
        session.commit()


def test_round_trip_with_valid_return_date_is_accepted(session: Session) -> None:
    session.add(make_search(trip_type="round_trip", return_date=date(2027, 2, 17), adults=2, infants=1))
    session.commit()

    assert session.scalar(select(Search.return_date)) == date(2027, 2, 17)


@pytest.mark.parametrize(
    "overrides",
    [
        {"direction": "sideways"},
        {"mode": "boat"},
        {"fare_basis": "per_group"},
        {"duration_min": 0},
        {"stops": -1},
        {"price_total_eur": Decimal("-1.00")},
    ],
    ids=["direction", "mode", "fare-basis", "duration", "stops", "price"],
)
def test_database_rejects_invalid_options(session: Session, overrides: dict[str, object]) -> None:
    search = make_search()
    make_option(search, **overrides)
    session.add(search)
    with pytest.raises(IntegrityError):
        session.commit()


def test_downgrade_drops_search_tables_and_keeps_users(
    migrated_url: str, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    run_alembic(migrated_url, monkeypatch, "37448afc5c3b", up=False)
    engine = create_db_engine(migrated_url)
    tables = set(inspect(engine).get_table_names())
    engine.dispose()
    run_alembic(migrated_url, monkeypatch, "head")  # so the fixture teardown can downgrade again

    assert "users" in tables
    assert not {"searches", "travel_options"} & tables


@pytest.mark.parametrize(
    "overrides",
    [
        {"fare_basis": "estimated"},
        {"fare_basis": "estimated", "price_low_eur": Decimal("10"), "price_high_eur": Decimal("5")},
        {"fare_basis": "estimated", "price_low_eur": Decimal("5"), "price_high_eur": Decimal("10"),
         "price_total_eur": Decimal("7")},
        {"fare_basis": "per_person", "price_low_eur": Decimal("5"), "price_high_eur": Decimal("10")},
    ],
    ids=["no-range", "inverted-range", "range-and-price", "range-on-a-quote"],
)
def test_database_rejects_invalid_estimates(session: Session, overrides: dict[str, object]) -> None:
    search = make_search()
    make_option(search, **overrides)
    session.add(search)
    with pytest.raises(IntegrityError):
        session.commit()


def test_database_keeps_a_valid_estimate(session: Session) -> None:
    search = make_search()
    make_option(search, fare_basis="estimated", price_low_eur=Decimal("40"), price_high_eur=Decimal("70"))
    session.add(search)
    session.commit()

    stored = session.scalars(select(TravelOption)).one()
    assert (stored.price_low_eur, stored.price_high_eur, stored.price_total_eur) == (40, 70, None)


def test_downgrade_removes_estimates_and_their_columns(
    migrated_url: str, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    engine = create_db_engine(migrated_url)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO searches (origin_city, destination_city, trip_type, departure_date, adults,"
            " children, infants, is_saved, created_at, provider_status)"
            " VALUES ('zaragoza', 'munich', 'one_way', '2027-03-10', 1, 0, 0, FALSE, '2026-12-29', '[]')"
        ))
        conn.execute(text(
            "INSERT INTO travel_options (search_id, direction, mode, provider, origin_place,"
            " destination_place, depart_at, arrive_at, duration_min, stops, fare_basis, price_low_eur,"
            " price_high_eur, quoted_at, is_demo) VALUES (1, 'outbound', 'coach', 'x', 'a', 'b',"
            " '2027-03-10', '2027-03-10', 60, 0, 'estimated', 10, 20, '2026-12-29', FALSE)"
        ))
    engine.dispose()

    run_alembic(migrated_url, monkeypatch, "09ed8b045e63", up=False)
    engine = create_db_engine(migrated_url)
    columns = {c["name"] for c in inspect(engine).get_columns("travel_options")}
    with engine.connect() as conn:
        left = conn.execute(text("SELECT COUNT(*) FROM travel_options")).scalar()
    engine.dispose()
    run_alembic(migrated_url, monkeypatch, "head")

    assert not {"price_low_eur", "price_high_eur"} & columns
    assert left == 0
