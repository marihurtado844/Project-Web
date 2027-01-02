"""Which train and coach are recommended (#117)."""

from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.services.journeys import recommended_ids


def journey(id: int, *, mode="train", direction="outbound", stops=0, minutes=600, hour=9, day=10):
    return SimpleNamespace(
        id=id, mode=mode, direction=direction, stops=stops, duration_min=minutes,
        depart_at=datetime(2027, 3, day, hour, tzinfo=UTC),
    )


def test_fewest_changes_win_over_a_shorter_journey() -> None:
    options = [journey(1, stops=2, minutes=500), journey(2, stops=0, minutes=900), journey(3, stops=1, minutes=600)]
    assert recommended_ids(options) == {2}


def test_the_shorter_journey_wins_between_equal_changes() -> None:
    assert recommended_ids([journey(1, minutes=700), journey(2, minutes=650)]) == {2}


def test_a_departure_in_the_small_hours_loses_to_a_daytime_one_with_the_same_changes() -> None:
    night = journey(1, minutes=500, hour=2)  # 3:00 in Spain
    day = journey(2, minutes=700, hour=8)
    assert recommended_ids([night, day]) == {2}
    # It is still recommended when it is the only one, and changes still come first.
    assert recommended_ids([night]) == {1}
    assert recommended_ids([night, journey(3, stops=1, minutes=300, hour=8)]) == {1}


def test_the_earliest_departure_breaks_a_tie() -> None:
    assert recommended_ids([journey(1, hour=15), journey(2, hour=9)]) == {2}


def test_one_per_direction_and_mode_and_never_a_flight() -> None:
    options = [
        journey(1), journey(2, minutes=700),
        journey(3, mode="coach"), journey(4, mode="coach", stops=1),
        journey(5, direction="return"), journey(6, direction="return", stops=1),
        journey(7, mode="flight", minutes=120),
    ]
    assert recommended_ids(options) == {1, 3, 5}
    assert recommended_ids([]) == set()


def test_the_api_marks_the_recommended_journeys(client: TestClient, app) -> None:
    from app.providers.demo import DemoProvider

    app.state.providers = (DemoProvider(modes=["flight", "coach", "train"]),)
    body = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "munich", "trip_type": "round_trip",
        "departure_date": "2027-03-10", "return_date": "2027-03-20", "adults": 1,
    }).json()

    marked = [o for o in body["options"] if o["recommended"]]
    assert {o["mode"] for o in marked} <= {"train", "coach"}
    assert len({(o["direction"], o["mode"]) for o in marked}) == len(marked)
    assert marked  # The demo has a train and a coach in each direction
    assert not any(o["mode"] == "flight" and o["recommended"] for o in body["options"])
