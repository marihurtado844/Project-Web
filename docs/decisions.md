# Design decisions

For the report and the defence. Back to [README](../README.md) · Design: [design.md](design.md) · Tests: [validation.md](validation.md)

## Decisions taken

| # | Decision | Alternative rejected | Why |
| --- | --- | --- | --- |
| 1 | Python computes every comparison. The model only explains. | Ask the model to find or compare prices. | Models invent numbers. A price must be traceable to a source. |
| 2 | Only free sources with a documented API, no card. | Unofficial endpoints, paid plans. | The project must stay free and must not scrape. |
| 3 | Providers run at the same time, each with a timeout. Partial results are allowed. | Call them one after another and fail if one fails. | One slow or broken source must not break the whole search. |
| 4 | The answer is streamed with `StreamingResponse` and a `fetch` reader. | WebSockets or an SSE library. | Simplest thing that works over plain HTTP on Render. |
| 5 | Signed session cookie holding only the user id. | A sessions table, or a token kept in JavaScript. | No extra table or query per request, and the token stays out of JavaScript. |
| 6 | Another user's search returns 404, not 403. | 403. | Does not reveal that the search exists. |
| 7 | Login is optional. Searching and the home page are public. An account is needed for history, favourites and the AI recommendation. | Login required from the first page. | Most travel apps work this way, and visitors can try the product before registering. The account protects what is personal and what costs quota. |
| 8 | A cache, a per-IP limit and a monthly budget protect the quota. | No protection. | Anonymous visitors could use up the 250 monthly SerpApi searches. |
| 9 | Age groups: adults 12+, children 2-11, infants under 2. | Adults only. | Matches the usual flight search tools, and providers price each group. |
| 10 | The provider's group total is stored as returned. The page shows the group total first and an average per traveller. | Store a price per person. | Fares differ by age, so a per-person figure is not exact. |
| 11 | A round trip is two one-way searches shown side by side. | A provider round-trip fare. | Works for every provider and allows mixed modes. It costs two searches. |
| 12 | Every search is saved for signed-in users. Favourites are a flag (`is_saved`). | Save only what the user marks. | Gives a full history and a favourites list with one table. |
| 13 | Closed city list with autocomplete. | Free text. | Each provider needs identifiers (airport codes, coach stops) that a list can carry. |
| 14 | A demo provider with fixtures is built first. Real providers replace it one at a time. | Wait for the APIs before building the pages. | The pages can be built in parallel, the quota is saved, and there is always something to show. |
| 15 | The repository is public under the MIT licence. | Private repository. | Transitous requires an open-source, non-commercial project. |
| 16 | A monthly budget counts real provider calls. When it is spent, searches return demo data labelled "Demo data". | Show an error, or cap searches per user. | The app keeps working for everyone and the reserve is left for the defence. A per-IP limit alone cannot protect a monthly total. |
| 17 | One rate limit for everyone (per IP, or per user when signed in). | A different limit for each session type. | The monthly budget is the real protection, so a second limit adds work and little safety. |
| 18 | The search limit counts in memory, in a one-hour sliding window. The visitor's IP comes from Cloudflare's `CF-Connecting-IP` header, or the connection's address when it is missing. | A table of hits in the database, or the first entry of `X-Forwarded-For`. | The app runs as one process, so memory is enough, and a restart only gives everyone a new hour. Render only appends to `X-Forwarded-For`, so a visitor can write its first entry and dodge the limit. Several processes would each need a shared store. |
| 19 | Provider answers are cached in a database table for one hour (`PROVIDER_CACHE_TTL_MINUTES`). The key is provider, cities, date, direction, travellers and currency. Each option keeps the `quoted_at` the provider gave. Failed calls are not cached; empty answers are. The demo provider is not cached. | An in-memory cache. | Render's free instance sleeps after a few idle minutes, so an in-memory cache would be lost and the quota used again. The key holds only the trip, so one answer is shared by every visitor and user without personal data. |
| 20 | Flights come from SerpApi when `SERPAPI_API_KEY` is set; the demo provider keeps answering for coaches and trains. Each flight's booking link is the search's Google Flights page. SerpApi gets 15 s; a provider that fails or times out adds no options and the search goes on (decision 3). | A booking link per flight; failing the whole search. | A link per flight needs one more paid request per option (`booking_token`). SerpApi took 3.7-6.8 s to process a search in validation test 1, so a shorter timeout would drop real answers that have already used the quota. |
| 21 | Each search saves every provider's status per direction. The results page shows a line for each provider without options. `timeout` and `error` get a "Try again" button that calls `POST /api/searches/{id}/retry`: it asks only those providers again and adds their options to the same search. Every provider gets `PROVIDER_TIMEOUT_SECONDS` (20) per direction. | Re-running the whole search; no status. | A retry does not add a second search to the history, and providers that answered are not asked again. Anyone may retry a search made without an account, because it has no owner. The retry only asks failed providers, counts for the hourly limit, and its result goes to a search no other visitor sees. |
| 22 | Coaches come from BlaBlaCar Bus's open GTFS timetable, without prices. The app downloads it (about 130 KB), keeps it in memory and downloads it again at most once a day; if that fails, it keeps the old copy. Journeys are direct or with one change at the same stop (30 min to 12 h). A date after the published days gets the status `not_published` with the last day. | Wait for the BlaBlaCar Bus API; invent fares; guess future timetables from the published week. | The API is inactive. The open timetable is official and real, and shows which routes exist and how long they take. Prices and later dates are left out rather than guessed. Render's free instance sleeps, so it may download the feed a few times a day, which is harmless for a public file of this size. |

## Open decisions

| Decision | Options | What decides it | Status |
| --- | --- | --- | --- |
| Flight backup | Ignav or none. | Validation tests 2 and 6. | Open |
| Trains and the trip assistant in the first version | Include or leave as future work. | Time left after the flights and coaches. | Open |
| Password recovery and email verification | Brevo through its HTTPS API, or none. Verification does not block login. | Time left at the end. | Last, if time allows |
| Several dates in one search | Single date or a fare-by-day view. | Quota left after the first version. | Future work |
