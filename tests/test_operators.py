"""Booking links (#89): every option links to the company that sells the ticket."""

import json
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from app.operators import DEUTSCHE_BAHN, RENFE, SBB, SNCF, site_name, train_operator
from app.providers.transitous import _booking_url, journeys
from app.schemas import TravelOptionOut

FIXTURES = Path(__file__).parent / "fixtures" / "transitous"


@pytest.mark.parametrize(
    ("agency", "country", "expected"),
    [
        ("RENFE OPERADORA", "ES", RENFE),
        ("Renfe Cercanias", "ES", RENFE),
        ("SNCF VOYAGEURS", "ES", SNCF),
        ("DB Fernverkehr AG", "DE", DEUTSCHE_BAHN),
        ("DB Regio AG Mitte Region Südwest", "DE", DEUTSCHE_BAHN),
        ("Schweizerische Bundesbahnen SBB", "DE", SBB),
        ("SBB", "DE", SBB),
        # An agency the table does not know: the national operator of the origin country.
        ("Some Regional Railway", "ES", RENFE),
        (None, "DE", DEUTSCHE_BAHN),
    ],
)
def test_the_first_trains_agency_picks_the_operator(agency, country, expected) -> None:
    assert train_operator(agency, country) == expected


def test_no_operator_for_an_unknown_agency_in_an_unknown_country() -> None:
    assert train_operator("Unknown", "FR") is None
    assert _booking_url([{"agencyName": "Unknown"}], "FR") is None


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://www.google.com/travel/flights?tfs=abc", "Google Flights"),
        ("https://www.renfe.com", "Renfe"),
        ("https://www.bahn.com/en", "Deutsche Bahn"),
        ("https://www.sncf-connect.com", "SNCF Connect"),
        ("https://www.blablacar.co.uk/bus", "BlaBlaCar Bus"),
        ("https://www.flixbus.com", "FlixBus"),
        ("https://www.example.org/book", "example.org"),
    ],
)
def test_the_site_name_comes_from_the_link(url: str, name: str) -> None:
    assert site_name(url) == name


@pytest.mark.parametrize("url", ["http://www.renfe.com", "javascript:alert(1)", "ftp://x.org", ""])
def test_only_https_links_have_a_site_name(url: str) -> None:
    assert site_name(url) is None


def test_the_api_option_carries_the_site_name() -> None:
    fields = dict(
        id=1, direction="outbound", mode="train", provider="Transitous", carrier="AVE 1",
        origin_place="A", destination_place="B", depart_at="2027-01-15T08:00:00Z",
        arrive_at="2027-01-15T10:00:00Z", duration_min=120, stops=0, price_total_eur=None,
        fare_basis="unknown", price_low_eur=None, price_high_eur=None, co2_kg=None, quoted_at="2026-12-29T10:00:00Z", is_demo=False,
    )
    assert TravelOptionOut(**fields, booking_url="https://www.renfe.com").booking_site == "Renfe"
    assert TravelOptionOut(**fields, booking_url=None).booking_site is None


@pytest.mark.parametrize(
    ("name", "day", "country", "allowed"),
    [
        ("zaragoza-munich-2027-01-15", date(2027, 1, 15), "ES", {RENFE.url, SNCF.url, SBB.url}),
        ("frankfurt-munich-2027-01-15", date(2027, 1, 15), "DE", {DEUTSCHE_BAHN.url}),
    ],
)
def test_every_saved_journey_links_to_its_operators_home_page(name, day, country, allowed) -> None:
    data = json.loads((FIXTURES / f"{name}.json").read_text())
    found = journeys(data, day)
    assert found
    for legs in found:
        url = _booking_url(legs, country)
        assert url in allowed | {DEUTSCHE_BAHN.url, RENFE.url}
        # A home page: no query or fragment that could carry tracking.
        assert urlsplit(url).query == "" and urlsplit(url).fragment == ""
