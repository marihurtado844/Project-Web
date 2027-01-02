"""The trip assistant (#55): the facts Python computes, the Groq stream, and the endpoint.
Groq is never called: a fake answers with server-sent events."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import schemas
from app.models import Search, TravelOption
from app.routers.searches import STREAM_ERROR, STREAM_ERROR_MESSAGE
from app.services.recommendation import GROQ_URL, GroqClient, facts, messages

SEARCHES = "/api/searches"
PASSWORD = "correct horse battery"
ROUND_TRIP = {
    "origin_city": "zaragoza",
    "destination_city": "munich",
    "trip_type": "round_trip",
    "departure_date": "2027-02-10",
    "return_date": "2027-02-17",
    "adults": 2,
    "children": 1,
}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(schemas, "today", lambda: date(2027, 1, 10))
    yield


# ---- Facts -------------------------------------------------------------------------------


def option(id: int, direction: str, mode: str, depart: str, arrive: str, minutes: int, **kw) -> TravelOption:
    return TravelOption(
        id=id, direction=direction, mode=mode, provider=kw.pop("provider", "Google Flights"),
        carrier=kw.pop("carrier", None), origin_place=kw.pop("origin", "ZAZ"),
        destination_place=kw.pop("destination", "MUC"),
        depart_at=datetime.fromisoformat(depart).replace(tzinfo=UTC),
        arrive_at=datetime.fromisoformat(arrive).replace(tzinfo=UTC),
        duration_min=minutes, stops=kw.pop("stops", 0),
        price_total_eur=kw.pop("price", None), fare_basis=kw.pop("basis", "unknown"),
        booking_url=kw.pop("booking_url", "https://www.google.com/travel/flights?secret=1"),
        quoted_at=datetime(2027, 1, 10, tzinfo=UTC), is_demo=kw.pop("demo", False),
    )


def trip() -> Search:
    search = Search(
        id=1, user_id=7, origin_city="zaragoza", destination_city="munich",
        trip_type="round_trip", departure_date=date(2027, 2, 10), return_date=date(2027, 2, 17),
        adults=2, children=1, infants=0,
        provider_status=[
            {"provider": "BlaBlaCar Bus", "direction": "outbound", "status": "not_published"},
            {"provider": "Google Flights", "direction": "outbound", "status": "ok"},
        ],
    )
    search.options = [
        # Times in UTC; Spain and Germany are UTC+1 in February.
        option(1, "outbound", "flight", "2027-02-10T05:00", "2027-02-10T09:30", 270,
               carrier="Vueling", stops=1, price=Decimal("300.00"), basis="group_total"),
        option(2, "outbound", "flight", "2027-02-10T15:00", "2027-02-10T17:20", 140,
               carrier="Lufthansa", origin="BCN", price=Decimal("150.00"), basis="per_person"),
        option(3, "outbound", "train", "2027-02-10T08:10", "2027-02-11T09:49", 1539,
               provider="Transitous", carrier="AVE 03073 · ICE 267", stops=9,
               origin="Zaragoza Delicias", destination="München Hbf", booking_url=None),
        option(4, "return", "flight", "2027-02-17T10:00", "2027-02-17T12:30", 150,
               carrier="Iberia", price=Decimal("280.50"), basis="group_total"),
        option(5, "return", "coach", "2027-02-17T07:00", "2027-02-18T07:30", 1470,
               provider="Demo data", carrier="Demo Bus", price=Decimal("90.00"), basis="unknown",
               demo=True),
    ]
    return search


def test_python_computes_the_comparisons() -> None:
    summary = facts(trip())

    assert summary["trip"] == {
        "from": "Zaragoza", "to": "Munich", "type": "round trip",
        "outbound_date": "Wed 10 Feb 2027", "travellers": "2 adults, 1 child (3 travellers)",
        "return_date": "Wed 17 Feb 2027",
    }
    outbound, back = summary["directions"]
    chosen = {o["id"]: o for o in outbound["chosen_options"]}
    # The Vueling group total (€300) beats Lufthansa's €150 per person (€450 for 3).
    assert outbound["cheapest"] == "O1"
    assert chosen["O1"]["carrier"] == "Vueling"
    assert chosen["O1"]["price"] == {"group_total": "€300.00", "per_traveller": "€100.00"}
    assert chosen["O1"]["departs"] == "Wed 10 Feb 2027 06:00"  # Local time.
    assert chosen["O1"]["changes"] == "1 stop"
    assert outbound["fastest"] == "O2"
    assert chosen["O2"]["price"] == {"group_total": "€450.00", "per_traveller": "€150.00"}
    assert outbound["fastest_vs_cheapest"] == [
        "O2 takes 2 h 10 min less than O1",
        "O2 costs €150.00 more for the group than O1",
    ]
    train = chosen["O3"]
    assert train["price"] == "unknown"
    assert train["arrives"] == "Thu 11 Feb 2027 10:49 (+1 day)"
    assert train["duration"] == "25 h 39 min" and train["changes"] == "9 changes"
    assert outbound["without_price"] == {"train": 1}

    # The return: the coach's price has no confirmed basis, so the flight is the cheapest.
    assert back["cheapest"] == "R1"
    coach = next(o for o in back["chosen_options"] if o["mode"] == "coach")
    assert coach["price"] == {"amount": "€90.00", "note": "not confirmed whether per person or for the group"}
    assert coach["demo_data"] is True
    assert back["price_basis_not_confirmed"] == 1

    assert summary["cheapest_round_trip"] == {
        "outbound": "O1", "return": "R1", "group_total": "€580.50", "per_traveller": "€193.50",
    }
    assert summary["missing_sources"] == [
        "BlaBlaCar Bus has not published its timetable for this date yet (outbound)"
    ]
    assert "not real" in summary["demo_data"]


def test_the_model_gets_no_personal_data_or_links() -> None:
    chat = messages(trip())
    assert [m["role"] for m in chat] == ["system", "user"]
    assert "Never calculate" in chat[0]["content"]
    sent = chat[1]["content"]
    assert "https://" not in sent and "secret" not in sent
    assert "user_id" not in sent and "@" not in sent
    json.loads(sent)  # Plain JSON.


def test_estimates_are_marked_as_such_and_never_the_cheapest() -> None:
    search = trip()
    search.options.append(
        TravelOption(
            id=6, direction="outbound", mode="train", provider="Transitous", carrier="AVE",
            origin_place="Zaragoza Delicias", destination_place="München Hbf",
            depart_at=datetime(2027, 2, 10, 9, tzinfo=UTC), arrive_at=datetime(2027, 2, 11, 8, tzinfo=UTC),
            duration_min=1380, stops=2, price_total_eur=None, fare_basis="estimated",
            price_low_eur=Decimal("40"), price_high_eur=Decimal("70"),
            booking_url="https://www.renfe.com", quoted_at=datetime(2027, 1, 10, tzinfo=UTC),
        )
    )
    outbound = facts(search)["directions"][0]
    # It is the fastest train, so it is among the chosen options.
    train = next(o for o in outbound["chosen_options"] if o["mode"] == "train")

    assert train["price"] == {
        "estimated_range_for_group": "€40.00 to €70.00",
        "note": "an estimate from fixed rules, not a quote",
    }
    assert outbound["cheapest"] == "O1"  # An estimate never counts as the cheapest option.
    assert outbound["with_estimated_price"] == {"train": 1}
    assert outbound["without_price"] == {"train": 1}  # The other train still has no price at all.
    assert train["where_to_buy"] == "Renfe"
    assert "price_basis_not_confirmed" not in outbound


def test_options_say_where_they_can_be_bought() -> None:
    outbound = facts(trip())["directions"][0]
    chosen = {o["id"]: o for o in outbound["chosen_options"]}

    assert chosen["O1"]["where_to_buy"] == "Google Flights"
    assert "where_to_buy" not in chosen["O3"]  # No booking link: nothing to say.
    sent = messages(trip())[1]["content"]
    assert "https://" not in sent  # The site's name, never its address.


def test_the_prompt_explains_estimates_and_where_to_buy() -> None:
    prompt = messages(trip())[0]["content"]

    assert "estimated_range_for_group" in prompt and "is not a quote" in prompt
    assert "where_to_buy" in prompt and "Never invent a website" in prompt


def test_the_recommended_train_is_flagged_even_when_it_is_not_the_fastest() -> None:
    search = trip()
    search.options.append(
        TravelOption(
            id=7, direction="outbound", mode="train", provider="Transitous", carrier="Alvia",
            origin_place="Zaragoza Delicias", destination_place="München Hbf",
            depart_at=datetime(2027, 2, 10, 9, tzinfo=UTC), arrive_at=datetime(2027, 2, 11, 12, tzinfo=UTC),
            duration_min=1800, stops=0, price_total_eur=None, fare_basis="unknown",
            booking_url=None, quoted_at=datetime(2027, 1, 10, tzinfo=UTC),
        )
    )
    chosen = facts(search)["directions"][0]["chosen_options"]
    flagged = [o for o in chosen if o.get("recommended_journey")]

    # Direct but slower beats a shorter journey with changes.
    assert len(flagged) == 1 and flagged[0]["mode"] == "train" and flagged[0]["changes"] == "direct"
    assert all("recommended_journey" not in o for o in chosen if o["mode"] == "flight")


def test_the_prompt_guides_trains_and_coaches_without_prices() -> None:
    prompt = messages(trip())[0]["content"]

    assert "recommended_journey" in prompt
    assert "Do not call a train or coach cheap or expensive" in prompt
    assert "check its price at the seller" in prompt


# ---- Groq stream -------------------------------------------------------------------------


def sse(*pieces: str, done: bool = True, error: str | None = None) -> bytes:
    lines = [json.dumps({"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]})]
    lines += [json.dumps({"choices": [{"index": 0, "delta": {"content": p}}]}) for p in pieces]
    if error:
        lines.append(json.dumps({"error": {"message": error}}))
    if done:
        lines.append(json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}))
        lines.append("[DONE]")
    return "".join(f"data: {line}\n\n" for line in lines).encode()


class FakeGroq:
    def __init__(self, respond: Callable[[httpx2.Request], httpx2.Response] | None = None) -> None:
        self.requests: list[httpx2.Request] = []
        self._respond = respond or (lambda request: httpx2.Response(
            200, content=sse("Take the ", "Vueling flight."),
            headers={"content-type": "text/event-stream"},
        ))

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._respond(request)

    def client(self, model: str = "openai/gpt-oss-20b") -> GroqClient:
        return GroqClient("test-key", model, transport=httpx2.MockTransport(self.handler))


def test_the_request_to_groq() -> None:
    fake = FakeGroq()
    import asyncio

    async def read() -> str:
        return "".join([piece async for piece in fake.client().stream(messages(trip()))])

    assert asyncio.run(read()) == "Take the Vueling flight."
    [sent] = fake.requests
    assert str(sent.url) == GROQ_URL
    assert sent.headers["Authorization"] == "Bearer test-key"
    body = json.loads(sent.content)
    assert body["model"] == "openai/gpt-oss-20b" and body["stream"] is True
    assert body["reasoning_effort"] == "low" and body["include_reasoning"] is False
    assert "reasoning_effort" not in FakeGroq().client("other-model").body([])


# ---- Endpoint ----------------------------------------------------------------------------


def sign_in(client: TestClient, email: str) -> None:
    client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200


def create(client: TestClient, body: dict = ROUND_TRIP) -> int:
    response = client.post(SEARCHES, json=body)
    assert response.status_code == 201
    return response.json()["search_id"]


def recommend(client: TestClient, search_id: int) -> httpx2.Response:
    return client.post(f"{SEARCHES}/{search_id}/recommendation")


@pytest.fixture
def groq(app: FastAPI) -> FakeGroq:
    fake = FakeGroq()
    app.state.assistant = fake.client()
    return fake


def test_owner_gets_a_streamed_answer_that_is_saved(client: TestClient, groq: FakeGroq) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)

    response = recommend(client, search_id)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "Take the Vueling flight."
    assert client.get(f"{SEARCHES}/{search_id}").json()["recommendation"] == "Take the Vueling flight."
    # Asking again shows the saved text without calling the model.
    assert recommend(client, search_id).text == "Take the Vueling flight."
    assert len(groq.requests) == 1


def test_only_the_owner_may_ask(client: TestClient, groq: FakeGroq) -> None:
    anonymous = create(client)
    assert recommend(client, anonymous).json()["error"]["code"] == "not_logged_in"

    sign_in(client, "ana@example.com")
    assert recommend(client, anonymous).status_code == 404  # Made without an account.
    mine = create(client)
    client.post("/api/auth/logout")
    sign_in(client, "ben@example.com")
    assert recommend(client, mine).status_code == 404
    assert groq.requests == []


def test_without_a_key_the_assistant_is_unavailable(client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    response = recommend(client, create(client))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "assistant_unavailable"


def test_a_search_without_options_has_nothing_to_explain(
    app: FastAPI, client: TestClient, groq: FakeGroq
) -> None:
    class Nothing:
        name = "Nothing"
        cacheable = False

        async def search(self, search, direction):
            return []

    app.state.providers = (Nothing(),)
    sign_in(client, "ana@example.com")
    response = recommend(client, create(client))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_options"


def test_a_stream_that_stops_is_marked_and_not_saved(
    app: FastAPI, client: TestClient, groq: FakeGroq
) -> None:
    broken = FakeGroq(lambda request: httpx2.Response(200, content=sse("Take the ", done=False)))
    app.state.assistant = broken.client()
    sign_in(client, "ana@example.com")
    search_id = create(client)

    response = recommend(client, search_id)

    assert response.status_code == 200
    assert response.text == "Take the " + STREAM_ERROR + STREAM_ERROR_MESSAGE
    assert client.get(f"{SEARCHES}/{search_id}").json()["recommendation"] is None
    # Trying again works.
    app.state.assistant = groq.client()
    assert recommend(client, search_id).text == "Take the Vueling flight."


def test_an_error_event_in_the_stream_is_marked(app: FastAPI, client: TestClient) -> None:
    app.state.assistant = FakeGroq(
        lambda request: httpx2.Response(200, content=sse("Take", error="overloaded", done=False))
    ).client()
    sign_in(client, "ana@example.com")
    assert recommend(client, create(client)).text.endswith(STREAM_ERROR + STREAM_ERROR_MESSAGE)


def test_failures_before_the_first_words_are_json_errors(app: FastAPI, client: TestClient) -> None:
    sign_in(client, "ana@example.com")
    search_id = create(client)

    app.state.assistant = FakeGroq(lambda request: httpx2.Response(
        429, json={"error": {"message": "Rate limit reached"}}, headers={"retry-after": "7"}
    )).client()
    busy = recommend(client, search_id)
    assert busy.status_code == 429
    assert busy.json()["error"]["code"] == "assistant_busy"
    assert busy.headers["Retry-After"] == "7"

    app.state.assistant = FakeGroq(lambda request: httpx2.Response(500, text="oops")).client()
    assert recommend(client, search_id).json()["error"]["code"] == "assistant_unavailable"

    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    app.state.assistant = FakeGroq(slow).client()
    assert recommend(client, search_id).status_code == 503


def test_each_user_has_an_hourly_limit(app: FastAPI, client: TestClient, groq: FakeGroq) -> None:
    sign_in(client, "ana@example.com")
    limit = app.state.recommendation_limiter.limit
    for _ in range(limit):
        assert recommend(client, create(client)).status_code == 200
    response = recommend(client, create(client))
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "too_many_recommendations"
    assert "Retry-After" in response.headers


def test_results_page_has_the_assistant_hidden_by_default(client: TestClient) -> None:
    page = client.get("/results").text
    assert 'id="assistant"' in page and 'id="assistant-button"' in page
    section = page[page.index('id="assistant"') - 60: page.index('id="assistant"') + 200]
    assert "hidden" in section


def test_new_options_from_a_retry_clear_the_saved_answer(
    app: FastAPI, client: TestClient, groq: FakeGroq
) -> None:
    from app.providers.base import ProviderTimeout
    from app.providers.demo import DemoProvider

    class Flaky:
        name = "Flaky"
        cacheable = False
        fail = True

        async def search(self, search, direction):
            if Flaky.fail:
                raise ProviderTimeout(self.name, "slow")
            return await DemoProvider(modes=["train"]).search(search, direction)

    app.state.providers = (Flaky(), DemoProvider(modes=["flight"]))
    sign_in(client, "ana@example.com")
    search_id = create(client)
    recommend(client, search_id)
    assert client.get(f"{SEARCHES}/{search_id}").json()["recommendation"] is not None

    Flaky.fail = False
    assert client.post(f"{SEARCHES}/{search_id}/retry").status_code == 200
    assert client.get(f"{SEARCHES}/{search_id}").json()["recommendation"] is None
    recommend(client, search_id)
    assert len(groq.requests) == 2
