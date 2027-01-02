"""The link from a FlixBus result to FlixBus's own search for the same journey.

FlixBus names its cities by identifier. These are the 12 supported cities as its city search
lists them (its public autocomplete, read on 2 January 2027); they do not change. The link
opens the results already searched, where the user sees every departure with its price.
"""

from datetime import date

SEARCH_URL = "https://shop.flixbus.es/search"

FLIXBUS_CITY_IDS = {
    "alicante": "7972992d-33c7-446b-ae3b-eb07bce85ee3",
    "barcelona": "40e086ed-8646-11e6-9066-549f350fcb0c",
    "berlin": "40d8f682-8646-11e6-9066-549f350fcb0c",
    "bilbao": "40e087a9-8646-11e6-9066-549f350fcb0c",
    "cologne": "40d91025-8646-11e6-9066-549f350fcb0c",
    "frankfurt": "40d90407-8646-11e6-9066-549f350fcb0c",
    "hamburg": "40d91e53-8646-11e6-9066-549f350fcb0c",
    "madrid": "9a07bb38-3596-48eb-a857-18fd01199c62",
    "munich": "40d901a5-8646-11e6-9066-549f350fcb0c",
    "stuttgart": "40d90995-8646-11e6-9066-549f350fcb0c",
    "valencia": "fe6bf6e1-6198-4eec-8843-ab6001133840",
    "zaragoza": "885a9019-ff58-4229-ad2c-4b63a5baf6a2",
}


def search_url(origin_id: str, destination_id: str, day: date, adults: int, children: int) -> str | None:
    """FlixBus's results for this journey, or None when one of the cities is not known."""
    origin, destination = FLIXBUS_CITY_IDS.get(origin_id), FLIXBUS_CITY_IDS.get(destination_id)
    if origin is None or destination is None:
        return None
    query = f"departureCity={origin}&arrivalCity={destination}&rideDate={day:%d.%m.%Y}&adult={adults}"
    if children:
        query += f"&children={children}"
    return f"{SEARCH_URL}?{query}&_locale=es"
