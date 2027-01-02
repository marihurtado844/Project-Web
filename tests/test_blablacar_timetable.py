"""Coaches from BlaBlaCar Bus's open GTFS timetable (#52), on a saved copy of the feed and
on small feeds written here. No network."""

import asyncio
import io
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import schemas
from app.cities import CITIES
from app.config import Settings
from app.providers.base import NoCoverage, ProviderError, ProviderTimeout
from app.providers.blablacar_gtfs import (
    BlaBlaCarTimetableProvider,
    NotPublished,
    journeys,
    parse_feed,
)
from app.providers.demo import DemoProvider
from app.routers.searches import build_providers
from app.schemas import TRIP_TIMEZONE, SearchRequest

FEED = (Path(__file__).parent / "fixtures" / "blablacar" / "gtfs-2026-12-27.zip").read_bytes()
TODAY = date(2026, 12, 27)


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: TODAY)
    yield


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 27, 8, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Server:
    """Serves a feed and counts the downloads."""

    def __init__(self, data: bytes = FEED) -> None:
        self.data = data
        self.downloads = 0
        self.fail: Exception | None = None

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.downloads += 1
        if self.fail is not None:
            raise self.fail
        return httpx2.Response(200, content=self.data)

    def provider(self, clock: Clock | None = None) -> BlaBlaCarTimetableProvider:
        return BlaBlaCarTimetableProvider(
            transport=httpx2.MockTransport(self.handler), clock=clock or Clock()
        )


def trip(origin: str, destination: str, day: str, *, trip_type: str = "one_way") -> SearchRequest:
    return SearchRequest.model_validate({
        "origin_city": origin, "destination_city": destination, "trip_type": trip_type,
        "departure_date": day, "adults": 1,
        **({"return_date": day} if trip_type == "round_trip" else {}),
    })


def local(moment: datetime) -> str:
    return moment.astimezone(TRIP_TIMEZONE).strftime("%Y-%m-%d %H:%M")


# --- The saved feed (validation test 3) ---


def test_every_city_has_its_coach_stop_in_the_feed() -> None:
    table = parse_feed(FEED)

    assert {city.coach_stop for city in CITIES} <= set(table.stops)


def test_berlin_has_no_coach_service_in_this_feed() -> None:
    table = parse_feed(FEED)

    unserved = {city.id for city in CITIES if not table.serves(city.coach_stop)}
    assert unserved == {"berlin"}


def test_the_feed_covers_about_ten_days() -> None:
    table = parse_feed(FEED)

    assert table.last_day == date(2027, 1, 5)
    assert table.timezone.key == "Europe/Paris"


def test_the_booking_link_has_no_tracking_parameters() -> None:
    assert parse_feed(FEED).booking_url == "https://www.blablacar.co.uk/bus"


# --- Searches on the saved feed ---


def test_a_direct_coach_is_mapped_field_by_field() -> None:
    (option,) = asyncio.run(Server().provider().search(trip("zaragoza", "frankfurt", "2026-12-30"), "outbound"))

    assert option.mode == "coach"
    assert option.provider == option.carrier == "BlaBlaCar Bus"
    assert (option.origin_place, option.destination_place) == ("Zaragoza", "Frankfurt - Main Bus Station")
    assert (local(option.depart_at), local(option.arrive_at)) == ("2026-12-30 12:45", "2026-12-31 13:20")
    assert option.duration_min == 24 * 60 + 35
    assert option.stops == 0
    assert option.price_total_eur is None
    assert option.fare_basis == "unknown"
    assert option.booking_url == "https://www.blablacar.co.uk/bus"
    assert option.quoted_at == datetime(2026, 12, 27, 8, 0, tzinfo=UTC)  # When it was downloaded.
    assert not option.is_demo


def test_a_journey_with_one_change() -> None:
    options = asyncio.run(Server().provider().search(trip("zaragoza", "munich", "2026-12-30"), "outbound"))

    assert [(local(o.depart_at), local(o.arrive_at), o.stops) for o in options] == [
        ("2026-12-30 17:15", "2026-12-31 22:05", 1)
    ]


def test_the_return_swaps_the_stops() -> None:
    search = trip("barcelona", "munich", "2026-12-30", trip_type="round_trip")

    options = asyncio.run(Server().provider().search(search, "return"))

    assert {(o.origin_place, o.destination_place) for o in options} == {
        ("Munich - Bus Station", "Barcelona - North Bus Station")
    }
    assert {o.direction for o in options} == {"return"}


def test_a_city_without_service_is_no_coverage() -> None:
    with pytest.raises(NoCoverage) as raised:
        asyncio.run(Server().provider().search(trip("zaragoza", "berlin", "2026-12-30"), "outbound"))

    assert raised.value.status == "no_coverage"


def test_a_date_after_the_timetable_is_not_published() -> None:
    with pytest.raises(NotPublished) as raised:
        asyncio.run(Server().provider().search(trip("zaragoza", "munich", "2027-02-10"), "outbound"))

    assert raised.value.status == "not_published"
    assert raised.value.until == date(2027, 1, 5)


# --- Download and refresh ---


def test_the_feed_is_downloaded_once_a_day_at_most() -> None:
    server, clock = Server(), Clock()
    provider = server.provider(clock)
    search = trip("zaragoza", "frankfurt", "2026-12-30")

    asyncio.run(provider.search(search, "outbound"))
    clock.now += timedelta(hours=23)
    asyncio.run(provider.search(search, "outbound"))
    assert server.downloads == 1

    clock.now += timedelta(hours=1)
    asyncio.run(provider.search(search, "outbound"))
    assert server.downloads == 2


def test_two_searches_at_once_download_once() -> None:
    server = Server()
    provider = server.provider()

    async def both() -> None:
        search = trip("zaragoza", "frankfurt", "2026-12-30")
        await asyncio.gather(provider.search(search, "outbound"), provider.search(search, "outbound"))

    asyncio.run(both())

    assert server.downloads == 1


def test_a_failed_refresh_keeps_the_old_timetable() -> None:
    server, clock = Server(), Clock()
    provider = server.provider(clock)
    search = trip("zaragoza", "frankfurt", "2026-12-30")
    asyncio.run(provider.search(search, "outbound"))
    server.fail = httpx2.ConnectError("down")
    clock.now += timedelta(days=2)

    options = asyncio.run(provider.search(search, "outbound"))

    assert len(options) == 1
    assert options[0].quoted_at == datetime(2026, 12, 27, 8, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx2.ReadTimeout("slow"), ProviderTimeout),
        (httpx2.ConnectError("down"), ProviderError),
    ],
)
def test_without_any_timetable_the_provider_fails(failure: Exception, error: type) -> None:
    server = Server()
    server.fail = failure

    with pytest.raises(error):
        asyncio.run(server.provider().search(trip("zaragoza", "munich", "2026-12-30"), "outbound"))


def test_a_file_that_is_not_a_feed_is_an_error() -> None:
    with pytest.raises(ProviderError) as raised:
        asyncio.run(Server(b"<html>maintenance</html>").provider().search(
            trip("zaragoza", "munich", "2026-12-30"), "outbound"))

    assert raised.value.status == "error"


# --- Journeys on small feeds ---


def feed(stop_times: str, calendar: str = "S,1,1,1,1,1,1,1,20261228,20270110", dates: str = "") -> bytes:
    """A GTFS zip with stops A, B, C and the given trips (trip_id,arrival,departure,stop,seq)."""
    trips = {line.split(",")[0] for line in stop_times.strip().splitlines()}
    files = {
        "agency.txt": "agency_id,agency_name,agency_url,agency_timezone\n0,Coach,https://example.com/bus?utm=x,Europe/Paris\n",
        "stops.txt": "stop_id,stop_name\nA,Alpha\nB,Bravo\nC,Charlie\n",
        "trips.txt": "route_id,service_id,trip_id\n" + "".join(f"r,S,{t}\n" for t in sorted(trips)),
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + stop_times.strip() + "\n",
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n" + calendar + "\n",
        "calendar_dates.txt": "service_id,date,exception_type\n" + dates,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def found(data: bytes, day: date = date(2026, 12, 30), origin: str = "A", destination: str = "C"):
    return [
        [(r.trip_id, local(r.depart), local(r.arrive)) for r in journey]
        for journey in journeys(parse_feed(data), origin, destination, day)
    ]


def test_times_past_midnight_belong_to_the_previous_service_day() -> None:
    # Leaves at 25:30 on the service day of the 29th: 01:30 on the 30th.
    data = feed("t,25:30:00,25:30:00,A,1\nt,30:00:00,30:00:00,C,2")

    assert found(data) == [[("t", "2026-12-30 01:30", "2026-12-30 06:00")]]


def test_a_change_needs_thirty_minutes() -> None:
    data = feed(
        "x,08:00:00,08:00:00,A,1\nx,10:00:00,10:00:00,B,2\n"
        "short,10:20:00,10:20:00,B,1\nshort,12:00:00,12:00:00,C,2\n"
        "ok,10:30:00,10:30:00,B,1\nok,13:00:00,13:00:00,C,2"
    )

    assert found(data) == [[("x", "2026-12-30 08:00", "2026-12-30 10:00"),
                            ("ok", "2026-12-30 10:30", "2026-12-30 13:00")]]


def test_a_change_waits_at_most_twelve_hours() -> None:
    data = feed(
        "x,08:00:00,08:00:00,A,1\nx,09:00:00,09:00:00,B,2\n"
        "late,21:30:00,21:30:00,B,1\nlate,23:00:00,23:00:00,C,2"
    )

    assert found(data) == []


def test_a_journey_that_is_never_better_is_dropped() -> None:
    # "pointless" leaves before "early" and arrives after it; "worse" leaves with "fast"
    # and arrives later. Waiting for the other coach is always better, so both go.
    data = feed(
        "pointless,06:00:00,06:00:00,A,1\npointless,13:00:00,13:00:00,C,2\n"
        "early,07:00:00,07:00:00,A,1\nearly,11:30:00,11:30:00,C,2\n"
        "fast,09:00:00,09:00:00,A,1\nfast,12:00:00,12:00:00,C,2\n"
        "worse,09:00:00,09:00:00,A,1\nworse,15:00:00,15:00:00,C,2"
    )

    assert [j[0][0] for j in found(data)] == ["early", "fast"]


def test_a_direct_coach_beats_a_change_with_the_same_times() -> None:
    data = feed(
        "direct,08:00:00,08:00:00,A,1\ndirect,09:00:00,09:00:00,B,2\ndirect,12:00:00,12:00:00,C,3\n"
        "other,09:30:00,09:30:00,B,1\nother,12:00:00,12:00:00,C,2"
    )

    assert found(data) == [[("direct", "2026-12-30 08:00", "2026-12-30 12:00")]]


def test_calendar_exceptions_add_and_remove_days() -> None:
    data = feed(
        "t,08:00:00,08:00:00,A,1\nt,10:00:00,10:00:00,C,2",
        calendar="S,0,0,0,0,0,0,0,20261228,20270110",
        dates="S,20261230,1\n",
    )
    removed = feed(
        "t,08:00:00,08:00:00,A,1\nt,10:00:00,10:00:00,C,2",
        dates="S,20261230,2\n",
    )

    assert len(found(data)) == 1
    assert found(data, day=date(2026, 12, 31)) == []
    assert found(removed) == []


def test_a_trip_going_the_other_way_is_not_used() -> None:
    data = feed("t,08:00:00,08:00:00,C,1\nt,10:00:00,10:00:00,A,2")

    assert found(data) == []


# --- Through the search route ---


@pytest.fixture
def coaches(app: FastAPI) -> Server:
    server = Server()
    app.state.providers = (server.provider(), DemoProvider(modes=("flight", "train")))
    return server


def test_real_coaches_replace_the_demo_coaches(client: TestClient, coaches: Server, estimates_on: None) -> None:
    body = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "frankfurt", "trip_type": "one_way",
        "departure_date": "2026-12-30", "adults": 2,
    }).json()

    coach = [o for o in body["options"] if o["mode"] == "coach"]
    assert len(coach) == 1 and not coach[0]["is_demo"]
    # A timetable has no fare: the price is an estimate and says so (#87).
    assert coach[0]["price_total_eur"] is None and coach[0]["fare_basis"] == "estimated"
    assert 0 < coach[0]["price_low_eur"] <= coach[0]["price_high_eur"]
    assert {"provider": "BlaBlaCar Bus", "direction": "outbound", "status": "ok", "until": None} in body["providers"]


def test_a_later_date_says_until_when_the_timetable_goes(client: TestClient, coaches: Server) -> None:
    body = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "munich", "trip_type": "one_way",
        "departure_date": "2027-02-10", "adults": 1,
    }).json()

    assert {"provider": "BlaBlaCar Bus", "direction": "outbound", "status": "not_published",
            "until": "2027-01-05"} in body["providers"]


# --- Which providers the app uses ---


def test_the_timetable_takes_the_coaches_from_the_demo() -> None:
    providers = build_providers(Settings(database_url="sqlite://", session_secret="x", blablacar_timetable=True))

    assert [type(p).__name__ for p in providers] == ["BlaBlaCarTimetableProvider", "DemoProvider"]
    assert providers[-1].modes == {"flight", "train"}


def test_tests_never_download_the_timetable() -> None:
    from app.config import get_settings

    assert get_settings().blablacar_timetable is False
