"""FlixBus coach timetable: the builder and the provider (#86)."""

import io
import json
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.cities import CITIES_BY_ID
from app.config import Settings
from app.providers.base import NoCoverage, NotPublished
from app.providers import blablacar_gtfs
from app.providers.flixbus import FlixBusTimetableProvider, available
from app.providers.flixbus_feed import build, city_of_stops
from app.routers.searches import build_providers
from app.schemas import SearchRequest

Z, M, B = CITIES_BY_ID["zaragoza"], CITIES_BY_ID["munich"], CITIES_BY_ID["barcelona"]


def feed(*, timezone="Europe/Berlin", end="20270331") -> bytes:
    """A small made-up feed: Zaragoza - Barcelona - Munich, plus a stop in Paris and a far trip."""
    files = {
        "agency.txt": f"agency_id,agency_name,agency_url,agency_timezone\n1,FlixBus,https://flixbus.com?x=1,{timezone}\n",
        "routes.txt": "route_id,agency_id\nr1,1\nr2,1\n",
        "stops.txt": (
            "stop_id,stop_name,stop_lat,stop_lon\n"
            f"z1,Zaragoza Delicias,{Z.latitude + 0.01},{Z.longitude}\n"
            f"z2,Zaragoza Airport,{Z.latitude - 0.05},{Z.longitude - 0.05}\n"
            f"b1,Barcelona Nord,{B.latitude},{B.longitude}\n"
            f"m1,Munich ZOB,{M.latitude},{M.longitude + 0.01}\n"
            "p1,Paris Bercy,48.83,2.38\n"
            f"v1,Village far from Zaragoza,{Z.latitude + 1.0},{Z.longitude}\n"
        ),
        "trips.txt": "route_id,service_id,trip_id\nr1,s1,direct\nr1,s1,leg1\nr2,s1,leg2\nr2,s1,other\nr2,s2,dead\n",
        "stop_times.txt": (
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "direct,08:00:00,08:00:00,z1,1\n"
            "direct,09:00:00,09:00:00,p1,2\n"
            "direct,20:30:00,20:30:00,m1,3\n"
            "leg1,09:00:00,09:00:00,z1,1\n"
            "leg1,12:00:00,12:00:00,b1,2\n"
            "leg2,12:30:00,12:40:00,b1,1\n"
            "leg2,23:59:00,23:59:00,m1,2\n"
            "other,10:00:00,10:00:00,p1,1\n"
            "other,12:00:00,12:00:00,v1,2\n"
            "dead,07:00:00,07:00:00,z1,1\n"
            "dead,19:00:00,19:00:00,m1,2\n"
        ),
        "calendar.txt": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            f"s1,1,1,1,1,1,1,1,20270101,{end}\n"
            "s2,1,1,1,1,1,1,1,20260101,20260131\n"
        ),
        "calendar_dates.txt": "service_id,date,exception_type\ns1,20270320,2\n",
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


def search(**kw) -> SearchRequest:
    data = {"origin_city": "zaragoza", "destination_city": "munich", "trip_type": "one_way",
            "departure_date": "2027-03-10", "adults": 1}
    return SearchRequest(**{**data, **kw})


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    build(feed(), tmp_path)
    return tmp_path


def test_the_builder_keeps_the_trips_that_call_at_a_supported_city(data_dir: Path) -> None:
    stops = json.loads((data_dir / "city_stops.json").read_text())
    assert stops == {"barcelona": ["b1"], "munich": ["m1"], "zaragoza": ["z1"]}  # z2 has no trips
    with zipfile.ZipFile(data_dir / "flixbus.zip") as z:
        kept = z.read("stops.txt").decode()
        times = z.read("stop_times.txt").decode()
    assert "p1" in kept  # Paris is where a change can happen, so the trip keeps its call there
    assert "v1" not in kept and "other" not in times  # a trip that never calls at our cities is out
    info = json.loads((data_dir / "info.json").read_text())
    assert info["trips"] == 4 and info["licence"] == "ODbL" and info["last_service_day"] == "20270331"


def test_a_stop_belongs_to_its_nearest_city_inside_the_radius() -> None:
    with zipfile.ZipFile(io.BytesIO(feed())) as z:
        assert city_of_stops(z) == {"z1": "zaragoza", "z2": "zaragoza", "b1": "barcelona", "m1": "munich"}


def test_the_builder_refuses_other_time_zones() -> None:
    with pytest.raises(ValueError, match="time zones"):
        build(feed(timezone="America/New_York"), Path("/tmp/flixbus-never"))


def test_the_builder_keeps_utc_times_as_utc(tmp_path: Path) -> None:
    """The real feed declares UTC; the output must keep it so the departures stay correct."""
    build(feed(timezone="UTC"), tmp_path)
    with zipfile.ZipFile(tmp_path / "flixbus.zip") as z:
        assert "UTC" in z.read("agency.txt").decode()
    timetable = blablacar_gtfs.parse_feed((tmp_path / "flixbus.zip").read_bytes())
    assert str(timetable.timezone) == "UTC"


def test_the_builder_refuses_a_feed_with_no_supported_city(tmp_path: Path) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\nx,Nowhere,0,0\n")
    with pytest.raises(ValueError, match="near a supported city"):
        build(out.getvalue(), tmp_path)


@pytest.mark.anyio
async def test_direct_and_one_change_journeys(data_dir: Path) -> None:
    options = await FlixBusTimetableProvider(data_dir).search(search(), "outbound")

    assert [o.stops for o in options] == [0, 1]  # by departure: the direct at 8:00, then the change at 9:00
    direct = next(o for o in options if o.stops == 0)
    changing = next(o for o in options if o.stops == 1)
    assert direct.provider == "FlixBus" and direct.mode == "coach" and direct.carrier == "FlixBus"
    assert direct.price_total_eur is None and direct.fare_basis == "unknown"
    assert direct.origin_place == "Zaragoza Delicias" and direct.destination_place == "Munich ZOB"
    assert direct.duration_min == 750 and direct.booking_url.startswith("https://shop.flixbus.es/search?departureCity=")
    assert changing.duration_min == 899 and changing.origin_place == "Zaragoza Delicias"
    assert all(o.depart_at.tzinfo is not None for o in options)


@pytest.mark.anyio
async def test_a_date_with_no_service_returns_nothing_and_a_late_date_is_not_published(data_dir: Path) -> None:
    provider = FlixBusTimetableProvider(data_dir)
    assert await provider.search(search(departure_date="2027-03-20"), "outbound") == []  # cancelled day
    with pytest.raises(NotPublished):
        await provider.search(search(departure_date="2027-06-01"), "outbound")


@pytest.mark.anyio
async def test_a_city_without_flixbus_stops_has_no_coverage(data_dir: Path) -> None:
    with pytest.raises(NoCoverage):
        await FlixBusTimetableProvider(data_dir).search(search(destination_city="hamburg"), "outbound")


@pytest.mark.anyio
async def test_a_missing_file_is_a_provider_error(tmp_path: Path) -> None:
    from app.providers.base import ProviderError

    with pytest.raises(ProviderError):
        await FlixBusTimetableProvider(tmp_path).search(search(), "outbound")


def test_the_provider_is_used_only_when_the_file_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.routers.searches as module

    base = {"database_url": "sqlite://", "session_secret": "x" * 40, "blablacar_timetable": False,
            "transitous_trains": False, "serpapi_api_key": None, "flixbus_timetable": True}
    monkeypatch.setattr(module, "flixbus_available", lambda: False)
    assert "FlixBus" not in [p.name for p in build_providers(Settings(**base))]
    monkeypatch.setattr(module, "flixbus_available", lambda: True)
    names = [p.name for p in build_providers(Settings(**base))]
    assert "FlixBus" in names
    assert "FlixBus" not in [p.name for p in build_providers(Settings(**{**base, "flixbus_timetable": False}))]
    assert available(tmp_path) is False


@pytest.mark.anyio
async def test_a_utc_timetable_is_searched_by_local_day(tmp_path: Path) -> None:
    """23:30 UTC on 9 March is 00:30 on 10 March in Spain: it belongs to the 10th."""
    source = io.BytesIO(feed(timezone="UTC"))
    out = io.BytesIO()
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            text = src.read(name).decode()
            if name == "stop_times.txt":
                text = text.replace("direct,08:00:00,08:00:00,z1,1", "direct,23:30:00,23:30:00,z1,1")
                text = text.replace("direct,09:00:00,09:00:00,p1,2", "direct,24:30:00,24:30:00,p1,2")
                text = text.replace("direct,20:30:00,20:30:00,m1,3", "direct,40:30:00,40:30:00,m1,3")
            dst.writestr(name, text)
    build(out.getvalue(), tmp_path)
    options = await FlixBusTimetableProvider(tmp_path).search(search(departure_date="2027-03-10"), "outbound")
    direct = [o for o in options if o.stops == 0]
    assert direct
    local = direct[0].depart_at.astimezone(ZoneInfo("Europe/Madrid"))
    assert (local.day, local.hour, local.minute) == (10, 0, 30)


def test_every_supported_city_has_a_flixbus_identifier() -> None:
    from app.cities import CITIES
    from app.providers.flixbus_links import FLIXBUS_CITY_IDS

    assert {c.id for c in CITIES} == set(FLIXBUS_CITY_IDS)


def test_the_link_opens_flixbus_results_for_the_same_journey() -> None:
    from app.providers.flixbus_links import search_url

    url = search_url("zaragoza", "munich", date(2027, 1, 15), 2, 1)
    assert url == (
        "https://shop.flixbus.es/search?departureCity=885a9019-ff58-4229-ad2c-4b63a5baf6a2"
        "&arrivalCity=40d901a5-8646-11e6-9066-549f350fcb0c&rideDate=15.01.2027&adult=2&children=1&_locale=es"
    )
    assert "children" not in search_url("zaragoza", "munich", date(2027, 1, 15), 1, 0)
    assert search_url("zaragoza", "paris", date(2027, 1, 15), 1, 0) is None


@pytest.mark.anyio
async def test_a_result_links_to_the_flixbus_search_of_its_journey(data_dir: Path) -> None:
    options = await FlixBusTimetableProvider(data_dir).search(search(adults=2), "outbound")
    assert options
    assert all("rideDate=10.03.2027" in (o.booking_url or "") and "adult=2" in (o.booking_url or "") for o in options)


@pytest.mark.anyio
async def test_a_change_can_happen_at_a_stop_outside_our_cities(tmp_path: Path) -> None:
    """Zaragoza to Paris, then Paris to Munich: the change is in Paris, which is not one of ours."""
    source = io.BytesIO(feed())
    out = io.BytesIO()
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            text = src.read(name).decode()
            if name == "trips.txt":
                text += "r1,s1,toparis\nr2,s1,fromparis\n"
            if name == "stop_times.txt":
                text += (
                    "toparis,09:30:00,09:30:00,z1,1\ntoparis,10:00:00,10:00:00,p1,2\n"
                    "fromparis,10:45:00,10:45:00,p1,1\nfromparis,11:30:00,11:30:00,m1,2\n"
                )
            dst.writestr(name, text)
    build(out.getvalue(), tmp_path)
    options = await FlixBusTimetableProvider(tmp_path).search(search(), "outbound")
    berlin = ZoneInfo("Europe/Berlin")
    via_paris = [o for o in options if o.depart_at.astimezone(berlin).strftime("%H:%M") == "09:30"]
    assert via_paris and via_paris[0].stops == 1
    assert via_paris[0].arrive_at.astimezone(berlin).strftime("%H:%M") == "11:30"


def test_the_committed_timetable_stays_small_in_memory() -> None:
    """Render's free instance has 512 MB for the whole app: the timetable must stay well under 60 MB."""
    import gc
    import tracemalloc

    from app.providers.blablacar_gtfs import parse_feed
    from app.providers.flixbus import DATA_DIR

    if not (DATA_DIR / "flixbus.zip").is_file():
        pytest.skip("the timetable has not been built")
    data = (DATA_DIR / "flixbus.zip").read_bytes()
    tracemalloc.start()
    table = parse_feed(data)
    gc.collect()
    size, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert table.trips and size < 60_000_000
