"""The raw SerpApi answers saved by scripts/serpapi_price_basis.py (validation test 1, #49).

They are the offline data for the SerpApi provider's tests. These tests keep the finding
that decided its fare_basis: the price is the total for the whole group.
"""

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "serpapi"
GROUPS = {"1-adult": 1, "3-adults": 3, "1-adult-1-child-1-infant": 3}


def load(group: str) -> dict:
    return json.loads((FIXTURES / f"zaz-muc-2027-02-10-{group}.json").read_text())


def prices(answer: dict) -> dict[str, int]:
    """Price of each itinerary, keyed by its flight numbers and departure time."""
    return {
        " + ".join(f"{leg['flight_number']} {leg['departure_airport']['time']}" for leg in result["flights"]): result["price"]
        for result in answer["best_flights"] + answer["other_flights"]
    }


@pytest.mark.parametrize("group", GROUPS)
def test_fixture_is_a_successful_one_way_search_in_euros(group: str) -> None:
    answer = load(group)

    assert answer["search_metadata"]["status"] == "Success"
    parameters = answer["search_parameters"]
    assert parameters["type"] == "2"
    assert parameters["currency"] == "EUR"
    assert (parameters["departure_id"], parameters["arrival_id"]) == ("ZAZ,BCN,MAD", "MUC,FMM")
    assert answer["best_flights"] + answer["other_flights"]


@pytest.mark.parametrize("group", GROUPS)
def test_fixture_holds_no_api_key(group: str) -> None:
    text = (FIXTURES / f"zaz-muc-2027-02-10-{group}.json").read_text()

    assert "api_key" not in text


def test_the_price_is_the_total_for_the_group() -> None:
    one, three, mixed = (prices(load(group)) for group in GROUPS)
    same = set(one) & set(three) & set(mixed)
    assert len(same) >= 10

    for itinerary in same:
        # Three adults pay about three times one adult: a total, not a price per person.
        assert 2.8 <= three[itinerary] / one[itinerary] <= 3.3, itinerary
        # A child and an infant on a lap cost less than two more adults, but more than nothing.
        assert 1.5 <= mixed[itinerary] / one[itinerary] < 3, itinerary
