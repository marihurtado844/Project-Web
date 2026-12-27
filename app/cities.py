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
    # (latitude, longitude) of the main railway station, where train journeys start and
    # end (Transitous, #54). From Transitous's geocoder on 27 December 2026.
    train_station: tuple[float, float]


CITIES: tuple[City, ...] = (
    # Spain
    City("alicante", "Alicante", "ES", 38.3452, -0.4810, ("ALC",), "ABT", (38.3447, -0.4955)),
    City("barcelona", "Barcelona", "ES", 41.3874, 2.1686, ("BCN", "GRO", "REU"), "XBC", (41.3794, 2.1406)),
    City("bilbao", "Bilbao", "ES", 43.2630, -2.9350, ("BIO", "SDR"), "BLB", (43.2601, -2.9286)),
    # Puerta de Atocha: the high-speed trains to Barcelona and France leave from there.
    City("madrid", "Madrid", "ES", 40.4168, -3.7038, ("MAD",), "MDS", (40.4064, -3.6909)),
    # Joaquín Sorolla: the high-speed station.
    City("valencia", "Valencia", "ES", 39.4699, -0.3763, ("VLC",), "ABS", (39.4592, -0.3831)),
    # Few flights leave from ZAZ; Barcelona and Madrid are the usual alternatives.
    City("zaragoza", "Zaragoza", "ES", 41.6488, -0.8891, ("ZAZ", "BCN", "MAD"), "ACX", (41.6586, -0.9117)),
    # Germany
    # The Berlin stop had no scheduled trips in the timetable of 26 December 2026.
    City("berlin", "Berlin", "DE", 52.5200, 13.4050, ("BER",), "BER", (52.5250, 13.3691)),
    City("cologne", "Cologne", "DE", 50.9375, 6.9603, ("CGN", "DUS"), "QKU", (50.9431, 6.9581)),
    City("frankfurt", "Frankfurt", "DE", 50.1109, 8.6821, ("FRA", "HHN"), "AFR", (50.1063, 8.6620)),
    City("hamburg", "Hamburg", "DE", 53.5511, 9.9937, ("HAM",), "HAM", (53.5524, 10.0075)),
    City("munich", "Munich", "DE", 48.1374, 11.5755, ("MUC", "FMM"), "MUZ", (48.1399, 11.5575)),
    City("stuttgart", "Stuttgart", "DE", 48.7758, 9.1829, ("STR", "FKB"), "ATT", (48.7848, 9.1832)),
)

CITIES_BY_ID: dict[str, City] = {city.id: city for city in CITIES}
