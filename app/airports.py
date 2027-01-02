"""Where the airports of the supported cities are, for the map (#95).

SerpApi gives each flight's airports by IATA code but not their coordinates, so they are
kept here for every code in app/cities.py. A flight only ever starts or ends at one of
them, because the search asks SerpApi for exactly those airports.

Source: OurAirports (https://ourairports.com/data/, public domain), airports.csv
downloaded on 2 January 2027. Latitude and longitude of the airport's reference point, in
WGS 84 degrees. When a city gets a new airport, add its row from the same file.
"""

AIRPORT_COORDINATES: dict[str, tuple[float, float]] = {
    # Spain
    "ALC": (38.2822, -0.558156),  # Alicante-Elche Miguel Hernández
    "BCN": (41.2971, 2.07846),  # Josep Tarradellas Barcelona-El Prat
    "BIO": (43.301102, -2.91061),  # Bilbao
    "GRO": (41.904639, 2.761774),  # Girona-Costa Brava
    "MAD": (40.493407, -3.572249),  # Adolfo Suárez Madrid-Barajas
    "REU": (41.147509, 1.168354),  # Reus
    "SDR": (43.427101, -3.82001),  # Seve Ballesteros-Santander
    "VLC": (39.489162, -0.480961),  # Valencia
    "ZAZ": (41.666199, -1.04155),  # Zaragoza
    # Germany
    "BER": (52.361738, 13.502341),  # Berlin Brandenburg
    "CGN": (50.865898, 7.14274),  # Cologne Bonn
    "DUS": (51.289501, 6.76678),  # Düsseldorf
    "FKB": (48.7794, 8.0805),  # Karlsruhe Baden-Baden
    "FMM": (47.988092, 10.238248),  # Memmingen Allgäu
    "FRA": (50.026706, 8.55835),  # Frankfurt Main
    "HAM": (53.630402, 9.98823),  # Hamburg Helmut Schmidt
    "HHN": (49.946353, 7.261734),  # Frankfurt-Hahn
    "MUC": (48.353802, 11.7861),  # Munich
    "STR": (48.689899, 9.22196),  # Stuttgart
}
