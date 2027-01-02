"""Trains from Transitous (#54), on answers saved from the real API on 27 December 2026.
No network.

Saved answers (tests/fixtures/transitous/), from main station to main station:
- zaragoza-munich-2027-01-15: the full corridor is covered, with changes in Spain, France
  and Switzerland or Germany; every journey arrives the next day or later.
- munich-zaragoza-2027-01-22: the return.
- frankfurt-munich-2027-01-15: a short German corridor, mostly direct ICEs, with one that
  arrives after midnight and night trains that leave after it.
- outside-window-2027-09-15: the error for a date past the loaded timetables.
"""

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import schemas
from app.config import Settings
from app.providers.base import NotPublished, ProviderError, ProviderTimeout
from app.providers.demo import DemoProvider
from app.providers.transitous import (
    DEFAULT_CONTACT,
    PLAN_URL,
    TransitousProvider,
    journeys,
    main_legs,
    trains,
)
from app.routers.searches import build_providers
from app.schemas import TRIP_TIMEZONE, SearchRequest

FIXTURES = Path(__file__).parent / "fixtures" / "transitous"
TODAY = date(2026, 12, 27)
NOW = datetime(2026, 12, 27, 18, 0, tzinfo=UTC)


def saved(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: TODAY)
    yield


class Api:
    """Answers plan requests with saved responses, by origin, and records them."""

    def __init__(self, respond: Callable[[httpx2.Request], httpx2.Response] | None = None) -> None:
        self.requests: list[httpx2.Request] = []
        self._respond = respond

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self._respond is not None:
            return self._respond(request)
        params = parse_qs(urlsplit(str(request.url)).query)
        day = params["time"][0][:10]
        origin = params["fromPlace"][0]
        name = {
            ("41.6586,-0.9117", "2027-01-15"): "zaragoza-munich-2027-01-15",
            ("48.1399,11.5575", "2027-01-22"): "munich-zaragoza-2027-01-22",
            ("50.1063,8.662", "2027-01-15"): "frankfurt-munich-2027-01-15",
        }.get((origin, day))
        if name is None:
            return httpx2.Response(400, json=saved("outside-window-2027-09-15"))
        return httpx2.Response(200, json=saved(name))

    def provider(self, timeout: float = 15.0) -> TransitousProvider:
        return TransitousProvider(
            timeout=timeout, transport=httpx2.MockTransport(self.handler), clock=lambda: NOW
        )


def request(**changes: object) -> SearchRequest:
    data = {
        "origin_city": "zaragoza",
        "destination_city": "munich",
        "trip_type": "one_way",
        "departure_date": "2027-01-15",
        "adults": 1,
    } | changes
    return SearchRequest.model_validate(data)


def search(provider: TransitousProvider, req: SearchRequest, direction: str = "outbound"):
    return asyncio.run(provider.search(req, direction))  # type: ignore[arg-type]


def local(moment: datetime) -> datetime:
    return moment.astimezone(TRIP_TIMEZONE)


# ---- The request ---------------------------------------------------------------------


def test_request_names_the_app_and_a_contact_and_asks_the_whole_day() -> None:
    api = Api()
    search(api.provider(), request())

    [sent] = api.requests
    assert str(sent.url).startswith(PLAN_URL + "?")
    agent = sent.headers["User-Agent"]
    assert agent.startswith("Project-Web/") and DEFAULT_CONTACT in agent
    params = {key: values[0] for key, values in parse_qs(urlsplit(str(sent.url)).query).items()}
    # From Zaragoza Delicias to München Hbf, from local midnight, for 24 hours.
    assert params["fromPlace"] == "41.6586,-0.9117"
    assert params["toPlace"] == "48.1399,11.5575"
    assert params["time"] == "2027-01-15T00:00:00+01:00"
    assert params["searchWindow"] == "86400"
    assert "HIGHSPEED_RAIL" in params["transitModes"] and "COACH" not in params["transitModes"]


def test_the_contact_can_be_changed() -> None:
    api = Api()
    provider = TransitousProvider(
        contact="trains@example.org", transport=httpx2.MockTransport(api.handler)
    )
    search(provider, request())
    assert api.requests[0].headers["User-Agent"].endswith("(+trains@example.org)")


def test_the_return_asks_from_the_destination() -> None:
    api = Api()
    search(api.provider(), request(trip_type="round_trip", return_date="2027-01-22"), "return")
    params = parse_qs(urlsplit(str(api.requests[0].url)).query)
    assert params["fromPlace"] == ["48.1399,11.5575"]
    assert params["time"] == ["2027-01-22T00:00:00+01:00"]


# ---- Mapping to options --------------------------------------------------------------


def test_zaragoza_munich_is_covered_and_mapped_without_a_price() -> None:
    options = search(Api().provider(), request())

    assert len(options) == 9
    for option in options:
        assert option.mode == "train" and option.provider == "Transitous"
        assert option.price_total_eur is None and option.fare_basis == "unknown"
        # A timetable has no deep link: the home page of the first train's company (#89).
        assert option.booking_url == "https://www.renfe.com" and not option.is_demo
        assert option.quoted_at == NOW
        assert "Zaragoza" in option.origin_place and "Delicias" in option.origin_place
        assert option.destination_place in {"München Hbf", "Munich"}
        assert option.duration_min == (option.arrive_at - option.depart_at).total_seconds() // 60
        # It takes a day or more: every journey arrives on a later date.
        assert local(option.arrive_at).date() > date(2027, 1, 15)
    first = options[0]
    # Local times: the AVE leaves Zaragoza Delicias at 09:10 and the train arrives at
    # München Hbf at 10:49 the next morning.
    assert local(first.depart_at).strftime("%d %H:%M") == "15 09:10"
    assert local(first.arrive_at).strftime("%d %H:%M") == "16 10:49"
    assert first.stops == 9
    assert first.carrier == "AVE 03073 · R11 · TER 86992 · +6 more"


def test_options_are_sorted_by_departure_and_none_is_worse_than_another() -> None:
    options = search(Api().provider(), request())
    keys = [(o.depart_at, o.arrive_at, o.stops) for o in options]
    assert keys == sorted(keys)
    for a in keys:
        for b in keys:
            assert not (b != a and b[0] >= a[0] and b[1] <= a[1] and b[2] <= a[2])


def test_the_return_is_mapped_too() -> None:
    options = search(
        Api().provider(), request(trip_type="round_trip", return_date="2027-01-22"), "return"
    )
    assert len(options) == 16
    assert {o.direction for o in options} == {"return"}
    assert all("Zaragoza" in o.destination_place for o in options)


def test_a_covered_german_corridor_keeps_local_times_across_midnight() -> None:
    options = search(
        Api().provider(), request(origin_city="frankfurt", destination_city="munich")
    )

    assert len(options) == 43
    direct = [o for o in options if o.stops == 0]
    assert direct and all(o.carrier.startswith("ICE ") for o in direct)
    # Every journey leaves on the 15th, local time, also those before 01:00 UTC+1...
    assert {local(o.depart_at).date() for o in options} == {date(2027, 1, 15)}
    assert local(options[0].depart_at).strftime("%H:%M") == "01:17"
    # ... and the 20:57 ICE 821 arrives at 00:34 the next day.
    late = next(o for o in options if o.carrier == "ICE 821")
    assert local(late.depart_at).strftime("%d %H:%M") == "15 20:57"
    assert local(late.arrive_at).strftime("%d %H:%M") == "16 00:34"
    assert late.duration_min == 3 * 60 + 37


def test_journeys_that_leave_the_next_day_are_left_out() -> None:
    data = saved("frankfurt-munich-2027-01-15")
    # The answer also has journeys whose first train leaves on the 16th (local time).
    starts = {
        local(datetime.fromisoformat(main_legs(it)[0]["startTime"])).date()
        for it in data["itineraries"]
    }
    assert date(2027, 1, 16) in starts
    assert journeys(data, date(2027, 1, 16))  # They belong to the next day's search.


def test_city_legs_at_either_end_are_cut_off() -> None:
    def leg(mode: str, start: str, end: str, name: str, frm: str, to: str) -> dict:
        return {
            "mode": mode, "startTime": f"2027-01-15T{start}:00Z", "endTime": f"2027-01-15T{end}:00Z",
            "displayName": name, "from": {"name": frm}, "to": {"name": to},
        }

    itinerary = {"legs": [
        leg("WALK", "07:00", "07:05", "", "START", "Hauptwache"),
        leg("SUBURBAN", "07:05", "07:20", "S8", "Hauptwache", "Flughafen"),
        leg("HIGHSPEED_RAIL", "07:30", "10:30", "ICE 1", "Flughafen", "Paris Est"),
        leg("SUBWAY", "10:40", "11:00", "4", "Gare de l'Est", "Montparnasse"),
        leg("HIGHSPEED_RAIL", "11:30", "15:00", "TGV 2", "Montparnasse", "Hendaye"),
        leg("REGIONAL_RAIL", "15:05", "15:15", "Short hop", "Hendaye", "Irun"),
        leg("WALK", "15:15", "15:20", "", "Irun", "END"),
    ]}
    legs = main_legs(itinerary)
    assert [leg["displayName"] for leg in legs] == ["ICE 1", "4", "TGV 2"]
    # The metro across Paris is a change, but not named.
    assert trains(legs) == "ICE 1 · TGV 2"


def test_an_empty_answer_has_no_options() -> None:
    api = Api(lambda request: httpx2.Response(200, json={"itineraries": [], "direct": []}))
    assert search(api.provider(), request()) == []


# ---- Failures ------------------------------------------------------------------------


def test_a_date_past_the_loaded_timetables_is_not_published() -> None:
    with pytest.raises(NotPublished) as raised:
        search(Api().provider(), request(departure_date="2027-09-15"))
    # The window ends at 17 March 2027 (not included).
    assert raised.value.until == date(2027, 3, 16)


def test_other_errors_and_timeouts() -> None:
    bad = Api(lambda request: httpx2.Response(400, json={"error": "no match for fromPlace"}))
    with pytest.raises(ProviderError) as raised:
        search(bad.provider(), request())
    assert raised.value.status == "error"

    html = Api(lambda request: httpx2.Response(502, text="<html>Bad gateway</html>"))
    with pytest.raises(ProviderError):
        search(html.provider(), request())

    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    with pytest.raises(ProviderTimeout):
        search(Api(slow).provider(), request())


# ---- In the app ----------------------------------------------------------------------


def test_trains_replace_the_demo_trains_when_turned_on() -> None:
    base = {"database_url": "sqlite://", "session_secret": "x"}
    on = build_providers(Settings(**base, transitous_trains=True, blablacar_timetable=False))
    assert [type(p) for p in on] == [TransitousProvider, DemoProvider]
    assert "train" not in on[-1].modes
    off = build_providers(Settings(**base, transitous_trains=False, blablacar_timetable=False))
    assert [type(p) for p in off] == [DemoProvider]
    assert "train" in off[-1].modes


def test_search_shows_trains_and_their_status(app: FastAPI, client: TestClient, estimates_on: None) -> None:
    api = Api()
    app.state.providers = (api.provider(), DemoProvider(modes=["flight", "coach"]))

    response = client.post("/api/searches", json={
        "origin_city": "zaragoza", "destination_city": "munich", "trip_type": "round_trip",
        "departure_date": "2027-01-15", "return_date": "2027-09-15", "adults": 2,
    })

    assert response.status_code == 201
    body = response.json()
    trains_out = [o for o in body["options"] if o["mode"] == "train"]
    assert len(trains_out) == 9 and all(o["direction"] == "outbound" for o in trains_out)
    # A timetable has no fare: each journey carries a labelled estimate (#87).
    assert all(o["price_total_eur"] is None and o["fare_basis"] == "estimated" for o in trains_out)
    assert all(0 < o["price_low_eur"] <= o["price_high_eur"] for o in trains_out)
    statuses = {(s["provider"], s["direction"]): s for s in body["providers"]}
    assert statuses[("Transitous", "outbound")]["status"] == "ok"
    assert statuses[("Transitous", "return")]["status"] == "not_published"
    assert statuses[("Transitous", "return")]["until"] == "2027-03-16"


def test_answers_are_cached_between_searches(app: FastAPI, client: TestClient) -> None:
    api = Api()
    app.state.providers = (api.provider(),)
    trip = {
        "origin_city": "frankfurt", "destination_city": "munich", "trip_type": "one_way",
        "departure_date": "2027-01-15", "adults": 1,
    }
    assert client.post("/api/searches", json=trip).status_code == 201
    assert client.post("/api/searches", json=trip | {"adults": 1}).status_code == 201
    assert len(api.requests) == 1


def test_results_page_links_the_data_sources(client: TestClient) -> None:
    page = client.get("/results").text
    assert 'id="train-attribution"' in page
    assert "https://transitous.org/sources/" in page
    assert "https://www.openstreetmap.org/copyright" in page
    script = client.get("/static/js/results.js").text
    assert '"Transitous"' in script and "#train-attribution" in script

