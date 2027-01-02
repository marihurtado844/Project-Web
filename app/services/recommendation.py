"""The trip assistant: Python compares the options, Groq explains the comparison.

Every figure the model may mention (prices, times, durations, differences) is computed
here and sent as text, so the model only has to explain them. It receives no personal
data: no names, emails or booking links, only the trip and a few chosen options per
direction (the cheapest and the fastest of each mode).
"""

import json
import logging
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx2

from app.cities import CITIES_BY_ID
from app.models import Search, TravelOption
from app.operators import site_name
from app.services.journeys import recommended_ids
from app.schemas import TRIP_TIMEZONE

logger = logging.getLogger(__name__)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_TOKENS = 1200

SYSTEM_PROMPT = """You are the trip assistant of Project-Web, a site that compares flights, \
coaches and trains between Spain and Germany for small groups.

You receive a JSON summary of one search. Every comparison is already computed in it.
Write a short recommendation in English for the travellers:
- At most 150 words, plain text, no Markdown, no headings, no tables. Short paragraphs or \
a few lines starting with "- " are fine.
- Start with the option you would suggest and why, then mention one or two alternatives.
- Flights are compared on price. For trains and coaches the site has no fares, so guide \
the traveller to the option marked "recommended_journey": say how the journey goes \
(direct or the number of changes, and the duration) and where to buy it. Do not call a \
train or coach cheap or expensive, and tell the traveller to check its price at the seller.
- Use only the prices, times, durations and differences written in the summary, exactly \
as written. Never calculate, estimate or round a figure, and never invent an option, a \
price, a time, a carrier or a station.
- The ids (O1, R2, ...) are only for reading the summary. Never write them: name an \
option by its mode, carrier and departure, for example "the 10:05 Vueling flight".
- When a price is "unknown", say that the fare is not available and is checked at the \
seller; do not guess it.
- A price with "estimated_range_for_group" is not a quote: it comes from fixed rules \
(distance, date and season). Say it is an estimate, give the range exactly as written and \
tell the traveller to check the real fare. Never present it as the cheapest option, and \
never add it to or compare it with a quote.
- When an option has "where_to_buy", say it can be bought there, using that name exactly. \
Never invent a website or a booking link.
- If the summary says some options are demo data, say that their prices and times are \
not real.
- If the summary lists missing sources, mention briefly that some options may be missing.
- Times are local times in Spain and Germany. Do not give booking advice beyond the summary."""


class AssistantError(Exception):
    """Groq could not answer. `busy` is its own rate limit (HTTP 429)."""

    def __init__(self, reason: str, *, busy: bool = False, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.busy = busy
        self.retry_after = retry_after


# ---- Facts -------------------------------------------------------------------------------


def _utc(moment: datetime) -> datetime:
    # SQLite gives back naive datetimes; they were saved in UTC.
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


def _local(moment: datetime) -> datetime:
    return _utc(moment).astimezone(TRIP_TIMEZONE)


def _euros(amount: Decimal) -> str:
    return f"€{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def _duration(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return f"{rest} min"
    return f"{hours} h" if rest == 0 else f"{hours} h {rest} min"


def _day(moment: datetime) -> str:
    return f"{moment:%a} {moment.day} {moment:%b %Y}"


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


@dataclass(frozen=True)
class Priced:
    """An option's price for the whole group, as the results page shows it."""

    total: Decimal | None  # None: no price.
    per_traveller: Decimal | None  # None: no price, or the basis is not confirmed.
    estimate: tuple[Decimal, Decimal] | None = None  # An estimated range, never a quote.

    @property
    def comparable(self) -> bool:
        return self.per_traveller is not None


def priced(option: TravelOption, travellers: int) -> Priced:
    """The same rule as groupPrice() in static/js/results.js."""
    if option.fare_basis == "estimated" and option.price_low_eur is not None and option.price_high_eur is not None:
        return Priced(None, None, (Decimal(option.price_low_eur), Decimal(option.price_high_eur)))
    price = option.price_total_eur
    if price is None:
        return Priced(None, None)
    price = Decimal(price)
    if option.fare_basis == "group_total":
        return Priced(price, price / travellers)
    if option.fare_basis == "per_person":
        return Priced(price * travellers, price)
    return Priced(price, None)


def _travellers(search: Search) -> str:
    parts = [_plural(search.adults, "adult", "adults")]
    if search.children:
        parts.append(_plural(search.children, "child", "children"))
    if search.infants:
        parts.append(_plural(search.infants, "infant", "infants"))
    return ", ".join(parts)


def _describe(label: str, option: TravelOption, price: Priced, recommended: bool = False) -> dict[str, Any]:
    depart, arrive = _local(option.depart_at), _local(option.arrive_at)
    days_later = (arrive.date() - depart.date()).days
    later = f" (+{_plural(days_later, 'day', 'days')})" if days_later > 0 else ""
    if price.estimate is not None:
        low, high = price.estimate
        price_text: Any = {
            "estimated_range_for_group": _euros(low) if low == high else f"{_euros(low)} to {_euros(high)}",
            "note": "an estimate from fixed rules, not a quote",
        }
    elif price.total is None:
        price_text = "unknown"
    elif price.comparable:
        assert price.per_traveller is not None
        price_text = {
            "group_total": _euros(price.total),
            "per_traveller": _euros(price.per_traveller),
        }
    else:
        price_text = {"amount": _euros(price.total), "note": "not confirmed whether per person or for the group"}
    changes_word = ("stop", "stops") if option.mode == "flight" else ("change", "changes")
    return {
        "id": label,
        "mode": option.mode,
        "carrier": option.carrier or option.provider,
        "from": option.origin_place,
        "to": option.destination_place,
        "departs": f"{_day(depart)} {depart:%H:%M}",
        "arrives": f"{_day(arrive)} {arrive:%H:%M}{later}",
        "duration": _duration(option.duration_min),
        "changes": "direct" if option.stops == 0 else _plural(option.stops, *changes_word),
        "price": price_text,
        "source": option.provider,
        **({"recommended_journey": True} if recommended else {}),
        **({"where_to_buy": site} if (site := option.booking_url and site_name(option.booking_url)) else {}),
        **({"demo_data": True} if option.is_demo else {}),
    }


def _costs(label: str, price: Priced, other_label: str, other: Priced) -> str | None:
    """'R3 costs €30.00 more for the group than R1', or None if a price is not comparable."""
    if not (price.comparable and other.comparable):
        return None
    assert price.total is not None and other.total is not None
    gap = price.total - other.total
    if gap == 0:
        return f"{label} costs the same as {other_label}"
    return f"{label} costs {_euros(abs(gap))} {'more' if gap > 0 else 'less'} for the group than {other_label}"


def _direction_facts(
    name: str, options: list[TravelOption], travellers: int, prefix: str
) -> tuple[dict[str, Any], dict[int, str], TravelOption | None]:
    """The facts of one direction, the labels given to options, and its cheapest option."""
    prices = {option.id: priced(option, travellers) for option in options}
    comparable = [o for o in options if prices[o.id].comparable]

    def cheapest_of(group: Iterable[TravelOption]) -> TravelOption | None:
        group = [o for o in group if prices[o.id].comparable]
        return min(group, key=lambda o: (prices[o.id].total, o.duration_min, _utc(o.depart_at)), default=None)

    def fastest_of(group: Iterable[TravelOption]) -> TravelOption | None:
        return min(group, key=lambda o: (o.duration_min, _utc(o.depart_at)), default=None)

    chosen: list[TravelOption] = []

    def pick(option: TravelOption | None) -> None:
        if option is not None and option not in chosen:
            chosen.append(option)

    cheapest = cheapest_of(options)
    fastest = fastest_of(options)
    pick(cheapest)
    pick(fastest)
    # The train and coach recommended on the site (fewest changes, then duration).
    recommended = recommended_ids(options)
    for option in options:
        if option.id in recommended:
            pick(option)
    modes = sorted({o.mode for o in options}, key=["flight", "train", "coach"].index)
    for mode in modes:
        of_mode = [o for o in options if o.mode == mode]
        pick(cheapest_of(of_mode))
        pick(fastest_of(of_mode))

    labels = {option.id: f"{prefix}{n}" for n, option in enumerate(chosen, start=1)}
    facts: dict[str, Any] = {
        "direction": name,
        "number_of_options": len(options),
        "options_by_mode": {mode: sum(o.mode == mode for o in options) for mode in modes},
        "chosen_options": [
            _describe(labels[o.id], o, prices[o.id], recommended=o.id in recommended) for o in chosen
        ],
    }
    if cheapest is not None:
        facts["cheapest"] = labels[cheapest.id]
    else:
        facts["cheapest"] = "no option has a confirmed group price"
    if fastest is not None:
        facts["fastest"] = labels[fastest.id]
    if cheapest is not None and fastest is not None and cheapest is not fastest:
        f, c = labels[fastest.id], labels[cheapest.id]
        saved = cheapest.duration_min - fastest.duration_min
        cost = _costs(f, prices[fastest.id], c, prices[cheapest.id])
        facts["fastest_vs_cheapest"] = [
            f"{f} takes {_duration(saved)} less than {c}" if saved else f"{f} takes as long as {c}",
            cost or f"the price of {f} cannot be compared with {c}",
        ]
    for mode in modes:
        of_mode = [o for o in options if o.mode == mode]
        best = cheapest_of(of_mode)
        if best is not None and cheapest is not None and best is not cheapest:
            facts.setdefault("cheapest_by_mode", {})[mode] = _costs(
                labels[best.id], prices[best.id], labels[cheapest.id], prices[cheapest.id]
            )
    estimated = [o for o in options if prices[o.id].estimate is not None]
    unpriced = [o for o in options if prices[o.id].total is None and prices[o.id].estimate is None]
    if estimated:
        facts["with_estimated_price"] = {
            mode: sum(o.mode == mode for o in estimated) for mode in modes if any(o.mode == mode for o in estimated)
        }
    if unpriced:
        facts["without_price"] = {
            mode: sum(o.mode == mode for o in unpriced) for mode in modes if any(o.mode == mode for o in unpriced)
        }
    unconfirmed = len(options) - len(comparable) - len(unpriced) - len(estimated)
    if unconfirmed:
        facts["price_basis_not_confirmed"] = unconfirmed
    return facts, labels, cheapest


STATUS_TEXT = {
    "timeout": "did not answer in time",
    "error": "could not be reached",
    "quota_exhausted": "has used up its searches for this month",
    "no_coverage": "does not cover this route",
    "not_published": "has not published its timetable for this date yet",
    "no_results": "found no options",
}


def facts(search: Search) -> dict[str, Any]:
    """Everything the model may say, computed and written out."""
    travellers = search.adults + search.children + search.infants
    origin = CITIES_BY_ID[search.origin_city].name
    destination = CITIES_BY_ID[search.destination_city].name
    round_trip = search.trip_type == "round_trip"
    trip: dict[str, Any] = {
        "from": origin,
        "to": destination,
        "type": "round trip" if round_trip else "one way",
        "outbound_date": _day(datetime.combine(search.departure_date, datetime.min.time())),
        "travellers": f"{_travellers(search)} ({_plural(travellers, 'traveller', 'travellers')})",
    }
    if round_trip and search.return_date is not None:
        trip["return_date"] = _day(datetime.combine(search.return_date, datetime.min.time()))

    summary: dict[str, Any] = {"trip": trip, "directions": []}
    cheapest: dict[str, tuple[TravelOption, str]] = {}
    directions = ["outbound", "return"] if round_trip else ["outbound"]
    for direction, prefix in zip(directions, ["O", "R"]):
        options = [o for o in search.options if o.direction == direction]
        if not options:
            summary["directions"].append({"direction": direction, "number_of_options": 0})
            continue
        part, labels, best = _direction_facts(direction, options, travellers, prefix)
        summary["directions"].append(part)
        if best is not None:
            cheapest[direction] = (best, labels[best.id])

    if round_trip and len(cheapest) == 2:
        (out, out_label), (back, back_label) = cheapest["outbound"], cheapest["return"]
        total = priced(out, travellers).total + priced(back, travellers).total  # type: ignore[operator]
        summary["cheapest_round_trip"] = {
            "outbound": out_label,
            "return": back_label,
            "group_total": _euros(total),
            "per_traveller": _euros(total / travellers),
        }

    missing = [
        f"{s['provider']} {STATUS_TEXT[s['status']]} ({s['direction']})"
        for s in search.provider_status or []
        if s["status"] in STATUS_TEXT
    ]
    if missing:
        summary["missing_sources"] = missing
    if any(o.is_demo for o in search.options):
        summary["demo_data"] = (
            "Options marked demo_data are invented for the demo: their prices and times are not real."
        )
    return summary


def messages(search: Search) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(facts(search), ensure_ascii=False, indent=1)},
    ]


# ---- Groq --------------------------------------------------------------------------------


class GroqClient:
    """Streams a chat completion from Groq's OpenAI-compatible API."""

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self._timeout = timeout
        self._transport = transport  # Tests answer with saved streams instead of the network.

    def body(self, chat: list[dict[str, str]]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": chat,
            "stream": True,
            "temperature": 0.3,
            "max_completion_tokens": MAX_TOKENS,
        }
        if self.model.startswith("openai/gpt-oss"):
            # A reasoning model: little reasoning is needed, and none of it is shown.
            body["reasoning_effort"] = "low"
            body["include_reasoning"] = False
        return body

    async def stream(self, chat: list[dict[str, str]]) -> AsyncIterator[str]:
        """The answer's text, piece by piece. Raises AssistantError on any failure,
        also when the stream stops before Groq says it is complete."""
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            async with httpx2.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                async with client.stream("POST", GROQ_URL, json=self.body(chat), headers=headers) as response:
                    if response.status_code != 200:
                        await response.aread()
                        raise self._http_error(response)
                    done = False
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line.removeprefix("data:").strip()
                        if data == "[DONE]":
                            done = True
                            break
                        chunk = json.loads(data)
                        if "error" in chunk:
                            raise AssistantError(f"error in the stream: {chunk['error']}")
                        for choice in chunk.get("choices", []):
                            text = (choice.get("delta") or {}).get("content")
                            if text:
                                yield text
                    if not done:
                        raise AssistantError("the stream ended before it was complete")
        except httpx2.TimeoutException:
            raise AssistantError("Groq did not answer in time") from None
        except httpx2.HTTPError as error:
            raise AssistantError(f"Groq not reachable ({type(error).__name__})") from None
        except ValueError as error:  # A chunk that is not JSON.
            raise AssistantError(f"unreadable stream ({type(error).__name__})") from None

    @staticmethod
    def _http_error(response: httpx2.Response) -> AssistantError:
        try:
            message = response.json().get("error", {}).get("message", "")
        except ValueError:
            message = ""
        logger.warning("Groq answered %s: %s", response.status_code, message[:200])
        if response.status_code == 429:
            try:
                retry_after = float(response.headers.get("retry-after", ""))
            except ValueError:
                retry_after = None
            return AssistantError("Groq rate limit", busy=True, retry_after=retry_after)
        return AssistantError(f"HTTP {response.status_code}")
