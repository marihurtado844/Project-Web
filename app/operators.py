"""Where a ticket can be bought: the operator's own site, never a tracking or affiliate link.

Timetables (coaches and trains) carry no booking link of their own, so a journey links to
the home page of the company that runs it. Flights keep the Google Flights page that
SerpApi returns.
"""

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Operator:
    name: str
    url: str


RENFE = Operator("Renfe", "https://www.renfe.com")
DEUTSCHE_BAHN = Operator("Deutsche Bahn", "https://www.bahn.com/en")
SNCF = Operator("SNCF Connect", "https://www.sncf-connect.com")
SBB = Operator("SBB", "https://www.sbb.ch/en")

# The name of the transport agency in a timetable, in lower case, to the operator.
_AGENCIES = (
    ("renfe", RENFE),
    ("sncf", SNCF),
    ("schweizerische bundesbahnen", SBB),
    ("sbb", SBB),
    ("deutsche bahn", DEUTSCHE_BAHN),
    ("db ", DEUTSCHE_BAHN),
)
# With an agency the table does not know, the national operator of the country the journey
# starts in.
_BY_COUNTRY = {"ES": RENFE, "DE": DEUTSCHE_BAHN}


def train_operator(agency: str | None, origin_country: str) -> Operator | None:
    """The company to buy a train journey from: its first train's agency, else its country."""
    name = (agency or "").strip().lower()
    for key, operator in _AGENCIES:
        if name.startswith(key) or (key != "db " and key in name):
            return operator
    return _BY_COUNTRY.get(origin_country)


# Host to the name shown in "Buy at ...". A host that is not here shows as itself.
_SITES = {
    "www.renfe.com": "Renfe",
    "www.bahn.com": "Deutsche Bahn",
    "www.sncf-connect.com": "SNCF Connect",
    "www.sbb.ch": "SBB",
    "www.flixbus.com": "FlixBus",
    "global.flixbus.com": "FlixBus",
    "shop.flixbus.es": "FlixBus",
    "www.blablacar.co.uk": "BlaBlaCar Bus",
    "www.blablacar.com": "BlaBlaCar Bus",
}


def site_name(url: str) -> str | None:
    """The short name of the site a booking link goes to, or None when it is not a web link."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if host in ("www.google.com", "google.com") and parts.path.startswith("/travel/flights"):
        return "Google Flights"
    if host in _SITES:
        return _SITES[host]
    if host.startswith("www.blablacar."):
        return "BlaBlaCar Bus"
    return host.removeprefix("www.")
