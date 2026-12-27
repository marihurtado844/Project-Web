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

All pages are plain HTML, CSS and JavaScript served by FastAPI. Every control is a real button, link, input or label, so the app works with the keyboard.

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
- `fare_basis` says what the number means: `group_total`, `per_person` or `unknown`. See validation test 1.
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
| `GET /api/cities` | Public | Closed city list for the autocomplete. |
| `POST /api/searches` | Public | The answer lists each provider's status per direction (`ok`, `no_results`, `no_coverage`, `timeout`, `quota_exhausted`, `error`). Rate limited: `SEARCH_LIMIT_PER_HOUR` (default 20) per visitor IP, or per user when signed in. Past it: 429 `too_many_searches` in the standard error format, with a `Retry-After` header and a message saying how many minutes to wait. |
| `GET /api/searches/{id}` | Owner | 404 for other users and for anonymous searches. |
| `GET /api/searches` | Signed in | `?saved=true` returns favourites only. |
| `PATCH /api/searches/{id}` | Owner | Body `{"is_saved": true}`. |
| `POST /api/searches/{id}/retry` | Owner, or anyone for a search without an account | Asks again the providers whose status is `timeout` or `error`, adds their options and updates their status. Counts for the hourly limit. |
| `POST /api/searches/{id}/recommendation` | Owner | Streams the trip assistant's explanation as `text/plain` and saves it when it completes. Asking again streams the saved text. A stream that stops half-way ends with a NUL character and a message, and nothing is saved. Errors: 404, 409 `no_options`, 429 `too_many_recommendations` or `assistant_busy`, 503 `assistant_unavailable`. |

## Providers

Every provider implements one interface: it takes a search and a direction and returns normalized options. The demo provider reads fixtures. The real providers (SerpApi, BlaBlaCar Bus, Transitous) replace it one at a time. BlaBlaCar Bus comes from its open GTFS timetable, without prices (decision 22). A cache keyed by provider, places, date, direction, travellers and currency sits in front of them so repeated searches do not use the quota. It is the `provider_cache` table (decision 19): a provider is asked only for the directions without a fresh answer, and a round trip can reuse a cached outbound.

## Errors

Every error uses `{"error": {"code": "...", "message": "..."}}`. Provider problems are reported per provider (ok, no results, no coverage, timeout, quota exhausted) and never fail the whole search.
