"""Price estimates for coaches and trains (#87)."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.cities import CITIES_BY_ID
from app.config import Settings
from app.providers.base import ProviderOption
from app.schemas import SearchRequest
from app.services.estimates import (
    EstimateRules,
    days_factor,
    distance_km,
    estimate,
    season_factor,
    with_estimates,
)

RULES = EstimateRules()
NOW = date(2027, 1, 20)


def search(**kw) -> SearchRequest:
    data = {
        "origin_city": "zaragoza", "destination_city": "munich", "trip_type": "one_way",
        "departure_date": "2027-03-10", "adults": 1,
    }
    return SearchRequest.model_construct(**{**SearchRequest(**data).model_dump(), **kw})


def option(**kw) -> ProviderOption:
    data = {
        "direction": "outbound", "mode": "coach", "provider": "BlaBlaCar Bus",
        "origin_place": "Zaragoza", "destination_place": "Munich",
        "depart_at": datetime(2027, 3, 10, 8, tzinfo=UTC),
        "arrive_at": datetime(2027, 3, 10, 20, tzinfo=UTC),
        "duration_min": 720, "stops": 1, "quoted_at": datetime(2027, 1, 20, tzinfo=UTC),
    }
    return ProviderOption(**{**data, **kw})


def test_distance_is_the_straight_line() -> None:
    km = distance_km(CITIES_BY_ID["zaragoza"], CITIES_BY_ID["munich"])
    assert 1200 < km < 1400
    assert distance_km(CITIES_BY_ID["munich"], CITIES_BY_ID["munich"]) == pytest.approx(0)


@pytest.mark.parametrize(
    ("days", "factor"), [(90, 0.85), (60, 0.85), (59, 0.95), (30, 0.95), (14, 1.0), (7, 1.15), (6, 1.35), (0, 1.35), (-1, 1.35)]
)
def test_the_nearer_the_trip_the_dearer(days: int, factor: float) -> None:
    assert days_factor(RULES, days) == factor


@pytest.mark.parametrize(
    ("day", "factor"),
    [(date(2027, 7, 1), 1.2), (date(2027, 8, 31), 1.2), (date(2027, 9, 1), 1.0),
     (date(2026, 12, 24), 1.2), (date(2027, 1, 6), 1.2), (date(2027, 1, 7), 1.0), (date(2027, 3, 10), 1.0)],
)
def test_season_factor(day: date, factor: float) -> None:
    assert season_factor(RULES, day) == factor


def test_a_season_can_cross_the_new_year() -> None:
    rules = EstimateRules(seasons=[{"start": "12-20", "end": "01-06", "factor": 1.3}])
    assert season_factor(rules, date(2026, 12, 30)) == 1.3
    assert season_factor(rules, date(2027, 1, 3)) == 1.3
    assert season_factor(rules, date(2027, 2, 1)) == 1.0


def test_a_coach_without_a_price_gets_a_range() -> None:
    result = estimate(option(), search(), RULES, NOW)

    assert result.fare_basis == "estimated" and result.price_total_eur is None
    assert 0 < result.price_low_eur < result.price_high_eur
    assert result.price_low_eur == result.price_low_eur.to_integral_value()


def test_the_group_pays_for_adults_and_children_but_not_infants() -> None:
    one = estimate(option(), search(adults=1), RULES, NOW)
    family = estimate(option(), search(adults=2, children=1, infants=3), RULES, NOW)

    assert family.price_low_eur == pytest.approx(one.price_low_eur * 3, abs=3)


def test_a_train_costs_more_than_a_coach() -> None:
    coach = estimate(option(), search(), RULES, NOW)
    train = estimate(option(mode="train", provider="Transitous"), search(), RULES, NOW)
    assert train.price_low_eur > coach.price_low_eur


def test_the_return_leg_uses_its_own_date_and_direction() -> None:
    trip = search(trip_type="round_trip", return_date=date(2027, 7, 15))
    out = estimate(option(), trip, RULES, NOW)
    back = estimate(
        option(direction="return", origin_place="Munich", destination_place="Zaragoza"), trip, RULES, NOW
    )
    assert back.price_low_eur > out.price_low_eur  # Summer and fewer days of notice cost more


@pytest.mark.parametrize(
    "changes",
    [{"mode": "flight", "price_total_eur": Decimal("90"), "fare_basis": "group_total"},
     {"mode": "flight"},
     {"is_demo": True},
     {"price_total_eur": Decimal("30"), "fare_basis": "per_person"}],
)
def test_flights_demo_data_and_real_prices_are_left_alone(changes: dict) -> None:
    original = option(**changes)
    assert estimate(original, search(), RULES, NOW) == original


def test_with_estimates_keeps_the_order() -> None:
    options = [option(mode="flight"), option(), option(mode="train")]
    result = with_estimates(options, search(), RULES)
    assert [o.mode for o in result] == ["flight", "coach", "train"]
    assert [o.fare_basis for o in result] == ["unknown", "estimated", "estimated"]


def test_an_estimate_needs_a_range_and_no_price() -> None:
    with pytest.raises(ValidationError):
        option(fare_basis="estimated")
    with pytest.raises(ValidationError):
        option(fare_basis="estimated", price_low_eur=10, price_high_eur=20, price_total_eur=15)
    with pytest.raises(ValidationError):
        option(fare_basis="estimated", price_low_eur=30, price_high_eur=20)
    with pytest.raises(ValidationError):
        option(price_low_eur=10, price_high_eur=20)


def test_rules_can_be_replaced_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SESSION_SECRET", "x" * 40)
    monkeypatch.setenv("PRICE_ESTIMATE_RULES", '{"rate_per_km": {"coach": [0.5, 0.6]}}')
    rules = Settings().price_estimate_rules

    assert rules.rate_per_km == {"coach": (0.5, 0.6)}
    assert rules.days_ahead == EstimateRules().days_ahead


def test_estimates_are_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import create_app

    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SESSION_SECRET", "x" * 40)
    assert Settings().price_estimates_enabled is False
    assert create_app(Settings()).state.estimate_rules is None
    monkeypatch.setenv("PRICE_ESTIMATES_ENABLED", "true")
    assert isinstance(create_app(Settings()).state.estimate_rules, EstimateRules)


def test_without_estimates_a_timetable_option_has_no_price_at_all(app, client: TestClient) -> None:
    from app.providers.demo import DemoProvider

    app.state.providers = (DemoProvider(modes=["flight", "coach", "train"]),)
    body = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "munich", "trip_type": "one_way",
        "departure_date": "2027-03-10", "adults": 2,
    }).json()

    assert all(o["fare_basis"] != "estimated" for o in body["options"])
    assert all(o["price_low_eur"] is None and o["price_high_eur"] is None for o in body["options"])


def test_a_search_shows_labelled_estimates_and_keeps_them_out_of_the_stored_quote(
    client: TestClient, estimates_on: None,
) -> None:
    body = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "munich", "trip_type": "one_way",
        "departure_date": "2027-03-10", "adults": 2,
    }).json()

    estimated = [o for o in body["options"] if o["fare_basis"] == "estimated"]
    for item in estimated:
        assert item["mode"] in ("coach", "train")
        assert item["price_total_eur"] is None and item["price_low_eur"] <= item["price_high_eur"]
    for item in body["options"]:
        if item["fare_basis"] != "estimated":
            assert item["price_low_eur"] is None and item["price_high_eur"] is None
