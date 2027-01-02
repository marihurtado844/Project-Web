"""Builds the small FlixBus timetable the app reads (#86).

FlixBus publishes one GTFS feed for its whole European network (ODbL licence, about 52 MB).
The free Render instance has 512 MB, so the app never loads it. This module reads the
feed once, on a developer's computer, and keeps only what a search between the supported
cities needs:

- the stops within a few kilometres of each supported city,
- the trips that call at two or more of those stops, with only those calls,
- the calendar of those trips.

The result (a zip in the same GTFS format, plus the list of stops of each city) is a few
MB and is committed to the repository. Run scripts/build_flixbus_feed.py to refresh it.

Source: https://transport.data.gouv.fr/datasets/flixbus-horaires-theoriques-du-reseau-europeen
Licence: Open Database Licence (ODbL), attribution required.
"""

import csv
import io
import json
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.cities import CITIES, City
from app.services.estimates import distance_km

FEED_URL = "https://transport.data.gouv.fr/resources/11681/download"
# A stop counts as part of a city when it is this close to the city's centre. It keeps the
# main station and a coach stop at the airport, and leaves out the villages around.
RADIUS_KM = 12.0
# The real feed declares UTC: its times are UTC instants, and the timetable reader adds them to
# midnight of that zone, so UTC is kept as it is. A local zone is accepted only when it is
# central European (Spain and Germany share the same time). Anything else stops the build.
ACCEPTED_ZONES = {"UTC", "Europe/Berlin", "Europe/Madrid", "Europe/Paris", "Europe/Brussels", "Europe/Amsterdam", "Europe/Vienna", "Europe/Zurich", "Europe/Rome", "Europe/Prague", "Europe/Warsaw", "CET", "CEST"}
BOOKING_URL = "https://www.flixbus.com"
ZIP_NAME = "flixbus.zip"
STOPS_NAME = "city_stops.json"
INFO_NAME = "info.json"


@dataclass(frozen=True)
class Point:
    """What distance_km needs from a city."""

    latitude: float
    longitude: float


def _rows(feed: zipfile.ZipFile, name: str):
    if name not in feed.namelist():
        return
    with feed.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))


def _csv(rows: list[dict[str, str]], columns: list[str]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def city_of_stops(feed: zipfile.ZipFile, cities: tuple[City, ...] = CITIES) -> dict[str, str]:
    """stop_id -> city id, for the stops inside the radius of a city (the nearest city wins)."""
    found: dict[str, str] = {}
    for row in _rows(feed, "stops.txt"):
        try:
            here = Point(float(row["stop_lat"]), float(row["stop_lon"]))
        except (KeyError, ValueError):
            continue
        nearest = min(cities, key=lambda c: distance_km(here, c))
        if distance_km(here, nearest) <= RADIUS_KM:
            found[row["stop_id"]] = nearest.id
    return found


def build(source: Path | bytes, out_dir: Path, cities: tuple[City, ...] = CITIES) -> dict:
    """Writes flixbus.zip, city_stops.json and info.json into out_dir; returns the numbers."""
    raw = io.BytesIO(source) if isinstance(source, bytes) else source
    with zipfile.ZipFile(raw) as feed:
        stop_city = city_of_stops(feed, cities)
        if not stop_city:
            raise ValueError("no stop of the feed is near a supported city")
        # Every trip that calls at one of our cities is kept with all its calls: a journey with
        # a change can meet the second trip at any stop, not only in one of our cities.
        calls: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in _rows(feed, "stop_times.txt"):
            calls[row["trip_id"]].append(row)
        calls = {
            trip: rows for trip, rows in calls.items()
            if len(rows) >= 2 and any(r["stop_id"] in stop_city for r in rows)
        }
        if not calls:
            raise ValueError("no trip calls at two supported cities")
        used = {r["stop_id"] for rows in calls.values() for r in rows}
        stop_rows = {r["stop_id"]: r for r in _rows(feed, "stops.txt") if r["stop_id"] in used}

        trips = {r["trip_id"]: r for r in _rows(feed, "trips.txt") if r["trip_id"] in calls}
        routes = {r["route_id"]: r for r in _rows(feed, "routes.txt")}
        agencies = {r.get("agency_id", ""): r for r in _rows(feed, "agency.txt")}
        zones = set()
        for trip in trips.values():
            agency = agencies.get(routes.get(trip.get("route_id", ""), {}).get("agency_id", ""))
            agency = agency or next(iter(agencies.values()), {})
            zones.add(agency.get("agency_timezone", ""))
        if not zones <= ACCEPTED_ZONES:
            raise ValueError(f"the trips use time zones that are neither UTC nor central European: {sorted(zones)}")
        if len(zones) != 1:
            raise ValueError(f"the trips mix time zones, so their times cannot be read together: {sorted(zones)}")
        (timezone,) = zones

        services = {t["service_id"] for t in trips.values()}
        calendar = [r for r in _rows(feed, "calendar.txt") if r["service_id"] in services]
        exceptions = [r for r in _rows(feed, "calendar_dates.txt") if r["service_id"] in services]

    stop_columns = ["stop_id", "stop_name", "stop_lat", "stop_lon"]
    time_columns = ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"]
    cal_columns = ["service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "start_date", "end_date"]
    files = {
        "agency.txt": _csv(
            [{"agency_id": "flixbus", "agency_name": "FlixBus", "agency_url": BOOKING_URL, "agency_timezone": timezone}],
            ["agency_id", "agency_name", "agency_url", "agency_timezone"],
        ),
        "stops.txt": _csv(list(stop_rows.values()), stop_columns),
        "trips.txt": _csv([{"trip_id": t["trip_id"], "service_id": t["service_id"]} for t in trips.values()], ["trip_id", "service_id"]),
        "stop_times.txt": _csv([r for rows in calls.values() for r in rows], time_columns),
        "calendar.txt": _csv(calendar, cal_columns),
        "calendar_dates.txt": _csv(exceptions, ["service_id", "date", "exception_type"]),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_dir / ZIP_NAME, "w", zipfile.ZIP_DEFLATED) as out:
        for name, text in files.items():
            out.writestr(name, text)

    by_city: dict[str, list[str]] = defaultdict(list)
    for stop_id, city in stop_city.items():
        if stop_id in stop_rows and any(stop_id == r["stop_id"] for rows in calls.values() for r in rows):
            by_city[city].append(stop_id)
    (out_dir / STOPS_NAME).write_text(json.dumps({c: sorted(s) for c, s in sorted(by_city.items())}, indent=1) + "\n")

    last = max((r["end_date"] for r in calendar), default="")
    info = {
        "source": FEED_URL,
        "licence": "ODbL",
        "built_on": date.today().isoformat(),
        "stops": len(stop_rows),
        "trips": len(calls),
        "cities": sorted(by_city),
        "last_service_day": last,
        "zip_bytes": (out_dir / ZIP_NAME).stat().st_size,
    }
    (out_dir / INFO_NAME).write_text(json.dumps(info, indent=1) + "\n")
    return info


def read_in_chunks(path: Path) -> Counter:
    """How many rows each file of a feed has; a quick look at a downloaded feed."""
    with zipfile.ZipFile(path) as feed:
        return Counter({name: sum(1 for _ in _rows(feed, name)) for name in feed.namelist()})
