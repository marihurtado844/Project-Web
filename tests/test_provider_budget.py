"""The monthly budget of real provider calls (#58)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import ProviderCacheEntry, ProviderUsage
from app.routers.searches import get_provider_budget, get_provider_cache, get_providers
from app.services.provider_budget import ProviderBudget
from app.services.provider_cache import ProviderCache
from tests.test_provider_cache import (  # noqa: F401  (fixtures and helpers)
    HOUR,
    ONE_WAY,
    ROUND_TRIP,
    SEARCHES,
    Clock,
    Counting,
    clock,
    fixed_today,
)

BUDGET = 2
DEMO = "Demo data"  # what the demo provider puts in each option


@pytest.fixture
def paid(app: FastAPI, clock: Clock) -> Counting:  # noqa: F811
    provider = Counting(clock)
    app.dependency_overrides[get_providers] = lambda: (provider,)
    return provider


@pytest.fixture
def limited_app(
    app: FastAPI, clock: Clock, db_session_factory: sessionmaker[Session]  # noqa: F811
) -> FastAPI:
    """The search route with a cache and a budget of two calls a month for 'paid'."""

    def cache() -> Iterator[ProviderCache]:
        with db_session_factory() as db:
            yield ProviderCache(db, HOUR, clock=clock)

    def budget() -> Iterator[ProviderBudget]:
        with db_session_factory() as db:
            yield ProviderBudget(db, {"paid": BUDGET}, clock=clock)

    app.dependency_overrides[get_provider_cache] = cache
    app.dependency_overrides[get_provider_budget] = budget
    return app


def one_way_on(day: int) -> dict:
    return {**ONE_WAY, "departure_date": f"2027-02-{day:02d}"}


def providers_of(response_json: dict) -> set[str]:
    return {option["provider"] for option in response_json["options"]}


# --- The counter on its own ---


def test_calls_are_allowed_until_the_budget_is_spent(
    db_session_factory: sessionmaker[Session], clock: Clock  # noqa: F811
) -> None:
    with db_session_factory() as db:
        budget = ProviderBudget(db, {"paid": 3}, clock=clock)

        assert [budget.reserve("paid") for _ in range(5)] == [True, True, True, False, False]
        assert budget.used("paid") == 3


def test_a_provider_without_a_budget_is_never_limited_or_counted(
    db_session_factory: sessionmaker[Session], clock: Clock  # noqa: F811
) -> None:
    with db_session_factory() as db:
        budget = ProviderBudget(db, {"paid": 1}, clock=clock)

        assert all(budget.reserve("free") for _ in range(10))
        assert db.scalars(select(ProviderUsage)).all() == []


def test_a_budget_of_zero_allows_nothing(
    db_session_factory: sessionmaker[Session], clock: Clock  # noqa: F811
) -> None:
    with db_session_factory() as db:
        assert ProviderBudget(db, {"paid": 0}, clock=clock).reserve("paid") is False


def test_each_provider_has_its_own_count(
    db_session_factory: sessionmaker[Session], clock: Clock  # noqa: F811
) -> None:
    with db_session_factory() as db:
        budget = ProviderBudget(db, {"a": 1, "b": 1}, clock=clock)

        assert budget.reserve("a") is True
        assert budget.reserve("a") is False
        assert budget.reserve("b") is True


def test_a_new_month_starts_again(
    db_session_factory: sessionmaker[Session], clock: Clock  # noqa: F811
) -> None:
    clock.now = datetime(2027, 1, 31, 23, 59, tzinfo=UTC)
    with db_session_factory() as db:
        budget = ProviderBudget(db, {"paid": 1}, clock=clock)
        assert budget.reserve("paid") is True
        assert budget.reserve("paid") is False

        clock.now += timedelta(minutes=2)  # 1 February

        assert budget.reserve("paid") is True
        assert budget.used("paid") == 1
        assert sorted(u.month for u in db.scalars(select(ProviderUsage))) == ["2027-01", "2027-02"]


def test_settings_default_to_200_serpapi_calls_and_accept_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SESSION_SECRET", "x" * 40)
    assert Settings().provider_monthly_budgets == {"Google Flights": 200}

    monkeypatch.setenv("PROVIDER_MONTHLY_BUDGETS", '{"Google Flights": 150, "Ignav": 50}')
    assert Settings().provider_monthly_budgets == {"Google Flights": 150, "Ignav": 50}


# --- Through the search route ---


def test_searches_use_the_provider_until_the_budget_is_spent(
    limited_app: FastAPI, client: TestClient, paid: Counting
) -> None:
    first = client.post(SEARCHES, json=one_way_on(10))
    second = client.post(SEARCHES, json=one_way_on(11))
    third = client.post(SEARCHES, json=one_way_on(12))

    assert [r.status_code for r in (first, second, third)] == [201, 201, 201]
    assert providers_of(first.json()) == providers_of(second.json()) == {"paid"}
    assert len(paid.calls) == BUDGET


def test_when_the_budget_is_spent_the_answer_is_demo_data_not_an_error(
    limited_app: FastAPI, client: TestClient, paid: Counting
) -> None:
    client.post(SEARCHES, json=one_way_on(10))
    client.post(SEARCHES, json=one_way_on(11))

    response = client.post(SEARCHES, json=one_way_on(12))

    body = response.json()
    assert response.status_code == 201
    assert body["options"] and all(option["is_demo"] for option in body["options"])
    assert providers_of(body) == {DEMO}


def test_the_status_says_the_budget_is_spent_so_the_page_can_tell_the_visitor(
    limited_app: FastAPI, client: TestClient, paid: Counting
) -> None:
    client.post(SEARCHES, json=one_way_on(10))
    client.post(SEARCHES, json=one_way_on(11))

    spent = client.post(SEARCHES, json=one_way_on(12)).json()["providers"]
    normal = client.post(SEARCHES, json=one_way_on(10)).json()["providers"]

    assert [(s["provider"], s["status"]) for s in spent] == [("paid", "budget_spent")]
    assert [(s["provider"], s["status"]) for s in normal] == [("paid", "ok")]


def test_a_round_trip_counts_as_two_calls(
    limited_app: FastAPI, client: TestClient, paid: Counting
) -> None:
    assert providers_of(client.post(SEARCHES, json=ROUND_TRIP).json()) == {"paid"}
    assert len(paid.calls) == 2

    assert providers_of(client.post(SEARCHES, json=one_way_on(12)).json()) == {DEMO}
    assert len(paid.calls) == 2


def test_a_round_trip_can_be_half_real_and_half_demo(
    limited_app: FastAPI, client: TestClient, paid: Counting
) -> None:
    client.post(SEARCHES, json=one_way_on(12))  # One call used, one left.

    body = client.post(SEARCHES, json=ROUND_TRIP).json()

    by_direction = {o["direction"]: o["provider"] for o in body["options"]}
    assert by_direction == {"outbound": "paid", "return": DEMO}


def test_answers_from_the_cache_do_not_use_the_budget(
    limited_app: FastAPI, client: TestClient, paid: Counting, db_session_factory: sessionmaker[Session]  # noqa: F811
) -> None:
    for _ in range(5):
        assert providers_of(client.post(SEARCHES, json=ONE_WAY).json()) == {"paid"}

    assert len(paid.calls) == 1
    with db_session_factory() as db:
        assert db.scalar(select(ProviderUsage.calls)) == 1


def test_demo_data_is_not_cached_as_if_it_were_the_real_answer(
    limited_app: FastAPI,
    client: TestClient,
    paid: Counting,
    clock: Clock,  # noqa: F811
    db_session_factory: sessionmaker[Session],  # noqa: F811
) -> None:
    client.post(SEARCHES, json=one_way_on(10))
    client.post(SEARCHES, json=one_way_on(11))
    client.post(SEARCHES, json=one_way_on(12))  # Spent: demo data.

    with db_session_factory() as db:
        assert len(db.scalars(select(ProviderCacheEntry)).all()) == BUDGET

    # Next month the same search reaches the real provider, not a stored demo answer.
    clock.now = datetime(2027, 2, 1, 9, 0, tzinfo=UTC)
    assert providers_of(client.post(SEARCHES, json=one_way_on(12)).json()) == {"paid"}


def test_the_demo_takes_over_only_the_modes_of_the_spent_provider(
    limited_app: FastAPI, client: TestClient, paid: Counting
) -> None:
    from app.providers.demo import DemoProvider

    paid.modes = frozenset({"flight"})
    limited_app.dependency_overrides[get_providers] = lambda: (
        paid,
        DemoProvider(modes=("coach", "train")),
    )
    client.post(SEARCHES, json=one_way_on(10))
    client.post(SEARCHES, json=one_way_on(11))

    options = client.post(SEARCHES, json=one_way_on(12)).json()["options"]

    seen = [(o["mode"], o["carrier"], o["origin_place"], o["depart_at"]) for o in options]
    assert {o["mode"] for o in options} >= {"flight", "coach"}
    assert len(seen) == len(set(seen)), "no option appears twice"


def test_a_failing_provider_still_counts_its_call(
    limited_app: FastAPI, client: TestClient, paid: Counting, db_session_factory: sessionmaker[Session]  # noqa: F811
) -> None:
    paid.fail = True

    with pytest.raises(RuntimeError):
        TestClient(limited_app, raise_server_exceptions=True).post(SEARCHES, json=ONE_WAY)

    with db_session_factory() as db:
        assert db.scalar(select(ProviderUsage.calls)) == 1


def test_the_demo_provider_is_not_limited(client: TestClient) -> None:
    for day in range(10, 20):
        assert client.post(SEARCHES, json=one_way_on(day)).status_code == 201
