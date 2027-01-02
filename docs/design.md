# Design

Back to [README](../README.md) · Tests: [validation.md](validation.md) · Decisions: [decisions.md](decisions.md) · Deploy: [deploy.md](deploy.md)

This is the current design of the first version. The README holds the scope and the data sources. This file explains how the parts fit together. The first design is kept in [archive/](archive/).

## What a user can do

| Who | What |
| --- | --- |
| Anyone | Search a one-way or round trip, see the results, change the sorting and the price view. |
| Signed-in user | Everything above, plus a history of every search, a list of favourites and the trip assistant. |

Searching needs no account. Searches made without one are returned to the browser and are not listed anywhere.

## Pages

| Page | Purpose |
| --- | --- |
| Home | Search form: trip type, origin and destination (closed city list with autocomplete), dates, travellers (adults 12+, children 2-11, infants under 2). |
| Results | Option cards, tabs Cheapest, Fastest and All, price view, provider status, Save search button. A round trip shows Outbound and Return side by side with a sticky summary. |
| My searches | Two tabs, History and Favourites. |
| Register and login | Existing pages. |

All pages are plain HTML, CSS and JavaScript served by FastAPI. The route map on the results page is planned as a small React component (decision 28); the other pages stay as they are. Every control is a real button, link, input or label, so the app works with the keyboard.

## Search flow

1. The browser sends `POST /api/searches` with the form values.
2. FastAPI validates them: different cities from the list, a return date on or after the departure date for a round trip, at least one adult, infants not above adults.
3. The per-IP limit is checked, then the cache. On a cache miss, the monthly budget is checked: if it is spent, the demo provider answers.
4. The providers run at the same time, each with its own timeout, once per direction.
5. Their answers are normalized to `TravelOption`, saved with the search, and returned together with a status per provider.
6. The page renders the options and shows a message for any provider that did not answer.

A round trip is two one-way searches (`outbound` and `return`). The user picks one option of each and the page shows the sum.

## Prices

- The provider's price for the whole group is stored as returned in `price_total_eur`.
- `fare_basis` says what the number means: `group_total`, `per_person`, `unknown` or `estimated`. An estimate has no `price_total_eur`: it has `price_low_eur` and `price_high_eur`, and the database refuses any other combination. See validation test 1.
- The page shows the group total as the main figure and the average per traveller as secondary text, labelled as an average, because fares differ by age.
- Options with `unknown` basis stay visible and are left out of the comparison.
- Train options have no price and show "Fare unavailable".

## Data model

See the table in README section 4. Rules that are not obvious from the columns:

- `Search.user_id` is empty for anonymous searches.
- `Search.is_saved` marks favourites. History is every search of the user.
- `TravelOption.is_demo` is true for fixture data. The page must show a "Demo data" chip for it.
- `TravelOption.quoted_at` is the time the provider gave the quote, even when the answer came from the cache.

## API

| Route | Access | Notes |
| --- | --- | --- |
| `GET /api/cities` | Public | Closed city list for the autocomplete and the map, with each city centre's `latitude` and `longitude`. |
| `POST /api/searches` | Public | The answer lists each provider's status per direction (`ok`, `no_results`, `no_coverage`, `timeout`, `quota_exhausted`, `error`). Rate limited: `SEARCH_LIMIT_PER_HOUR` (default 20) per visitor IP, or per user when signed in. Past it: 429 `too_many_searches` in the standard error format, with a `Retry-After` header and a message saying how many minutes to wait. |
| `GET /api/searches/{id}` | Owner | 404 for other users and for anonymous searches. |
| `GET /api/searches` | Signed in | `?saved=true` returns favourites only. |
| `PATCH /api/searches/{id}` | Owner | Body `{"is_saved": true}`. |
| `POST /api/searches/{id}/retry` | Owner, or anyone for a search without an account | Asks again the providers whose status is `timeout` or `error`, adds their options and updates their status. Counts for the hourly limit. |
| `POST /api/searches/{id}/recommendation` | Owner | Streams the trip assistant's explanation as `text/plain` and saves it when it completes. Asking again streams the saved text. A stream that stops half-way ends with a NUL character and a message, and nothing is saved. Errors: 404, 409 `no_options`, 429 `too_many_recommendations` or `assistant_busy`, 503 `assistant_unavailable`. |

## Providers

Every provider implements one interface: it takes a search and a direction and returns normalized options. The demo provider reads fixtures. The real providers (SerpApi, BlaBlaCar Bus, Transitous, and FlixBus in the next stage) replace it one at a time. BlaBlaCar Bus comes from its open GTFS timetable, without prices (decision 22). A cache keyed by provider, places, date, direction, travellers and currency sits in front of them so repeated searches do not use the quota. It is the `provider_cache` table (decision 19): a provider is asked only for the directions without a fresh answer, and a round trip can reuse a cached outbound.

## Estimated prices (off by default)

They are switched on with `PRICE_ESTIMATES_ENABLED=true`. They are off because the evidence below is thin; the project guides the traveller to the easiest journey instead (`app/services/journeys.py`: fewest changes, then not leaving between midnight and 6:00, then the shortest time, then the earliest departure).

Coaches and trains have no fares in any open source. A rule table gives a price range from the distance (the straight line between the coordinates of the two cities; the stops of the timetable would be more exact but are not used yet), a rate per kilometre for each mode, a factor for the days before the trip and a factor for the season. The rates, the days-ahead tiers and the seasons live in configuration (`PRICE_ESTIMATE_RULES`, as JSON, in `app/services/estimates.py` by default), so they can be changed without touching the code. The group pays for adults and children; infants travel free. The estimate is worked out after the cache, so a stored answer never keeps an out-of-date estimate, and never for flights or demo data. The page shows the range with an "Estimated" badge and a short note on how it is computed. The option is stored with `fare_basis = estimated`, is never compared with a quote and is left out of the cheapest flight. See decision 27.

**Where the rates come from** (consulted 29 December 2026; the straight line from Zaragoza to Munich is 1,216 km):

| Mode | Evidence | Rate per adult | Limits |
| --- | --- | --- | --- |
| Coach | [FlixBus route page Zaragoza to Munich](https://global.flixbus.com/bus-routes/bus-zaragoza-munich): lowest fare 118.35 EUR. [FlixBus Munich to Zaragoza](https://global.flixbus.com/bus-routes/bus-munich-zaragoza): from 130.97 EUR. [Virail](https://virail.com/bus-munich-saragossa) (not official): 165.69 to 196.55 EUR. | Lowest fares are 0.10 to 0.11 EUR/km and the upper range is about 0.14 to 0.16 EUR/km, so the rate is 0.10 to 0.16 EUR/km. | One route only. "From" prices are the lowest fare found on the page, not an average. |
| Train | [Deutsche Bahn Super Sparpreis Europa](https://www.bahn.de/angebot/sparpreis-flexpreis/super-sparpreis-europa-frankreich): from 19.99 EUR (a floor, for short or promotional routes). Renfe fares are shown only after a search, so none is cited. [Omio](https://omio.com/travel/zaragoza/munich-gkh41) (not official, in USD): average train fare for Zaragoza to Munich about 320 USD, which is about 0.2 to 0.3 EUR/km. | 0.12 to 0.25 EUR/km is kept. | The weakest rate: no official page gives a fare for a whole Spain to Germany journey. Check it with validation test 9. |

Each rate is per adult and per kilometre on the straight line, so it also absorbs the difference between that line and the real route (the FlixBus route is 1,727 km by road). The days-ahead and season factors are our own assumption, based on the general rule that fares rise close to the trip date and in the holidays. No source gives their size, so they are the first thing to adjust when validation test 9 is done.

## Route map (planned)

The results page shows a Leaflet map next to the list of options. Level 1 draws one line per option between the two cities, using the coordinates the city list already has, with the icon of its mode, and links the line to its card in both directions. Level 2 uses the real positions of the stops from the coach and train timetables, and the route itself where the provider returns it. Flights are a dashed line labelled "Approximate route". If the map cannot load, the list still shows everything. Level 3, itineraries with several legs, needs the backend to return ordered legs and stays as future work. See decisions 28 and 29.

## Errors

Every error uses `{"error": {"code": "...", "message": "..."}}`. Provider problems are reported per provider (ok, no results, no coverage, timeout, quota exhausted) and never fail the whole search.
