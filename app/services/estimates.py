"""Price estimates for coaches and trains (#87, decision 27).

No open source gives a coach or train fare, so a fare cannot be looked up. What can be done
honestly is a range from fixed rules, always marked "estimated" and never mixed with a quote:

    group price = rate per km x straight-line distance
                  x (adults + children)            infants travel free
                  x factor for the days before the trip
                  x factor for the season

The rates come from fares published on operators' pages (sources and limits in
docs/design.md, "Estimated prices") and can be replaced with the PRICE_ESTIMATE_RULES setting
(JSON). The train rate is the least supported: see the note there.
"""

import math
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from pydantic import BaseModel, Field

from app.cities import City
from app.providers.base import ProviderOption, leg_of
from app.schemas import SearchRequest, today

ESTIMATED_MODES = ("coach", "train")


class Season(BaseModel):
    """A stretch of every year, from "MM-DD" to "MM-DD" inclusive, with its price factor."""

    start: str = Field(pattern=r"^\d{2}-\d{2}$")
    end: str = Field(pattern=r"^\d{2}-\d{2}$")
    factor: float = Field(gt=0)


class EstimateRules(BaseModel):
    # (low, high) euros per kilometre for one adult, on the straight line between the cities.
    rate_per_km: dict[str, tuple[float, float]] = {
        "coach": (0.10, 0.16),
        "train": (0.12, 0.25),
    }
    # (days before the trip at least, factor), checked from the first: later trips are cheaper.
    days_ahead: list[tuple[int, float]] = [(60, 0.85), (30, 0.95), (14, 1.0), (7, 1.15), (0, 1.35)]
    seasons: list[Season] = [
        Season(start="07-01", end="08-31", factor=1.2),  # Summer holidays
        Season(start="12-20", end="12-31", factor=1.2),  # Christmas
        Season(start="01-01", end="01-06", factor=1.2),  # New Year to Epiphany
    ]


def distance_km(a: City, b: City) -> float:
    """Straight-line distance between two cities (haversine)."""
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    dlat = lat2 - lat1
    dlon = math.radians(b.longitude - a.longitude)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def days_factor(rules: EstimateRules, days: int) -> float:
    for at_least, factor in rules.days_ahead:
        if days >= at_least:
            return factor
    return rules.days_ahead[-1][1]


def season_factor(rules: EstimateRules, day: date) -> float:
    stamp = f"{day.month:02d}-{day.day:02d}"
    factor = 1.0
    for season in rules.seasons:
        if season.start <= season.end:
            inside = season.start <= stamp <= season.end
        else:  # A stretch that crosses the new year.
            inside = stamp >= season.start or stamp <= season.end
        if inside:
            factor = max(factor, season.factor)
    return factor


def estimate(
    option: ProviderOption, search: SearchRequest, rules: EstimateRules, now: date | None = None
) -> ProviderOption:
    """The option with a price range when it has no price; any other option unchanged."""
    if (
        option.mode not in ESTIMATED_MODES
        or option.is_demo
        or option.price_total_eur is not None
        or option.mode not in rules.rate_per_km
    ):
        return option
    leg = leg_of(search, option.direction)
    low_rate, high_rate = rules.rate_per_km[option.mode]
    payers = search.adults + search.children
    factor = days_factor(rules, (leg.date - (now or today())).days) * season_factor(rules, leg.date)
    km = Decimal(str(distance_km(leg.origin, leg.destination) * payers * factor))
    low = (km * Decimal(str(low_rate))).to_integral_value(rounding=ROUND_FLOOR)
    high = (km * Decimal(str(high_rate))).to_integral_value(rounding=ROUND_CEILING)
    return option.model_copy(
        update={"fare_basis": "estimated", "price_low_eur": low, "price_high_eur": max(high, low)}
    )


def with_estimates(
    options: list[ProviderOption], search: SearchRequest, rules: EstimateRules
) -> list[ProviderOption]:
    return [estimate(option, search, rules) for option in options]
