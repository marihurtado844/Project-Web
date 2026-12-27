"""The closed list of supported cities.

To add a city, append a City to CITIES. Nothing else needs to change.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class City:
    id: str  # Stable: saved searches refer to it, so never rename one.
    name: str
    country: str  # ISO 3166-1 alpha-2
    latitude: float
    longitude: float
    # IATA codes a traveller would realistically use, the preferred one first.
    airports: tuple[str, ...]
    # stop_id in the BlaBlaCar Bus open timetable (GTFS):
    # https://transport.data.gouv.fr/datasets/blablacar-bus-horaires-theoriques-et-temps-reel-du-reseau-europeen
    # Issue #52 must check it against the stops list of the fares API, which needs a key.
    coach_stop: str


CITIES: tuple[City, ...] = (
    # Spain
    City("alicante", "Alicante", "ES", 38.3452, -0.4810, ("ALC",), "ABT"),
    City("barcelona", "Barcelona", "ES", 41.3874, 2.1686, ("BCN", "GRO", "REU"), "XBC"),
    City("bilbao", "Bilbao", "ES", 43.2630, -2.9350, ("BIO", "SDR"), "BLB"),
    City("madrid", "Madrid", "ES", 40.4168, -3.7038, ("MAD",), "MDS"),
    City("valencia", "Valencia", "ES", 39.4699, -0.3763, ("VLC",), "ABS"),
    # Few flights leave from ZAZ; Barcelona and Madrid are the usual alternatives.
    City("zaragoza", "Zaragoza", "ES", 41.6488, -0.8891, ("ZAZ", "BCN", "MAD"), "ACX"),
    # Germany
    # The Berlin stop had no scheduled trips in the timetable of 26 December 2026.
    City("berlin", "Berlin", "DE", 52.5200, 13.4050, ("BER",), "BER"),
    City("cologne", "Cologne", "DE", 50.9375, 6.9603, ("CGN", "DUS"), "QKU"),
    City("frankfurt", "Frankfurt", "DE", 50.1109, 8.6821, ("FRA", "HHN"), "AFR"),
    City("hamburg", "Hamburg", "DE", 53.5511, 9.9937, ("HAM",), "HAM"),
    City("munich", "Munich", "DE", 48.1374, 11.5755, ("MUC", "FMM"), "MUZ"),
    City("stuttgart", "Stuttgart", "DE", 48.7758, 9.1829, ("STR", "FKB"), "ATT"),
)

CITIES_BY_ID: dict[str, City] = {city.id: city for city in CITIES}
