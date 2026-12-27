# Validation

Back to [README](../README.md) · Design: [design.md](design.md) · Decisions: [decisions.md](decisions.md)

Some choices depend on what the providers really return. Each test has a question, how to run it, and what we do with each result. Fill in **Result** and **Date** when the test is done, and update [decisions.md](decisions.md) if it closes a decision.

Rules for every test:

- Run it from a laptop and from the deployed service. Some sources block cloud addresses.
- Save the real answers in `tests/fixtures/`. They become the offline test data.
- Write down numbers (prices, times, requests used), not impressions.
- SerpApi has 250 searches per month. Count every real search.

## Tests

| # | Question | How | If it works | If not | Result | Date |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Does SerpApi return a group total or a price per person? | Zaragoza to Munich, one way, same date: 1 adult, 3 adults, 1 adult + 1 child + 1 infant (3 searches). | Set `fare_basis` for the provider and derive the other figure. | Label the quote `unknown` and keep it out of group comparisons. | **Group total.** On 2027-02-10 (ZAZ,BCN,MAD to MUC,FMM, `type=2`, EUR), the 12 itineraries found in all three answers cost 2.89–3.20 times more for 3 adults than for 1 adult, and 1.97–2.61 times more for 1 adult + 1 child + 1 infant on a lap. So `price` is the total for everyone and the SerpApi provider uses `fare_basis = group_total`. The total is not exactly the price per person times the travellers, which supports storing it as returned (decision 10). Raw answers: `tests/fixtures/serpapi/`, made with `scripts/serpapi_price_basis.py`. 3 searches used. | 2026-12-27 |
| 2 | Do Ryanair flights appear in SerpApi results? | Look at the carriers returned by test 1 and by a second route with Ryanair service. | Nothing to change. | Check Ignav as a backup for those routes. | Partly checked. No Ryanair in the 3 answers of test 1 (Iberia, Vueling, Lufthansa, KLM, Air Europa, Air Serbia). No result left from Zaragoza (ZAZ) or reached Memmingen (FMM). A second route with Ryanair service is still to be checked. | |
| 3 | Are Zaragoza and Munich (or the nearest stops) in the BlaBlaCar Bus stops list? | Register for the API key and read the stops list. | Use the stops in the city list. | Choose the nearest covered stops and say so on the page. | The BlaBlaCar Bus API is inactive, so the stops were checked in the company's open GTFS timetable (transport.data.gouv.fr, feed of 2026-12-27). Every city's coach stop is in it. All have services except **Berlin (BER), which has none**, so a Berlin search shows "does not cover this route". The feed only publishes about ten days ahead (until 2027-01-05). Examples on 2026-12-30: Zaragoza to Frankfurt direct (24 h 35 min); Zaragoza, Madrid and Barcelona to Munich with one change. Saved in `tests/fixtures/blablacar/`. | 2026-12-27 |
| 4 | Does the BlaBlaCar Bus fare for 1 and 3 adults match the website? | One search each way, compare with the website. | Keep the search endpoint as the price source. | Record the difference and label the fare basis. | Not possible: the API that gives fares is inactive and the open timetable has no prices. Coaches are shown with "Fare unavailable" (`fare_basis = unknown`) and a link to BlaBlaCar Bus. Repeat this test if the API becomes available. | 2026-12-27 |
| 5 | Does Transitous return a full Zaragoza to Munich train journey? | One city-to-city query on a fixed date, including a journey that crosses midnight. | Show trains next to the other modes. | Show a coverage message and demonstrate a covered corridor. | | |
| 6 | Does Ignav cover the route and give the same basis as SerpApi? | Same route and date as test 1. | Enable it as the flight backup. | Leave it out of the first version. | | |
| 7 | Does the app behave when a provider fails? | Fixtures for an empty result, a timeout and a quota error. | The page shows a message per provider and keeps the other results. | Fix before the demo. | | |
| 8 | Does the full flow work on the public URL? | Search signed out, register, search a round trip, mark a favourite, find it in My searches, log out and back in, sign in with a second account and check that the first account's searches are not visible. | Ready for the demo. | Fix before the demo. | Passed. `scripts/smoke_test.py` on the public URL ran every step: a signed-out search and a signed-in round trip each returned 14 demo options; the signed-out search was in no history (404); the favourite was found in the history, the favourites and `/my-searches`, and was still there after logging in again; a second account got 404 for the first account's search. Run it again after each provider is added. | 2026-12-27 |
