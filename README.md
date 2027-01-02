# Project-Web — Compare travel options between Spain and Germany

Project-Web helps small groups plan a one-way or round trip between selected Spanish and German cities. Enter an origin, a destination, the dates and who travels (adults, children and infants). The app compares real flight fares in euros with the real timetables of coaches and trains. It labels any price that is only an estimate, and an assistant explains the trade-offs and says where to buy each ticket. Every data source is free, needs no card and is used through its documented API or open data, without scraping. Zaragoza → Munich is the first demo scenario to validate.

**What it is, and what it is not.** Only flights have a price from an open source today. Coach and train operators publish timetables as open data but no fares, so the app does not claim to find the cheapest trip across every mode. It shows real prices for flights, real timetables for trains and coaches, recommends the journey that is easiest to make and sends the user to the operator to buy, where the price is checked. A general chat assistant can suggest where to look, but it cannot return a verified fare or a timetable that exists. This app can, and its assistant explains those verified results.

## Run locally

From the repository root, create a virtual environment with Python 3.13, install the dependencies and start the development server.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
alembic upgrade head
(cd frontend && npm ci && npm run build)  # React bundle for the results page, needs Node 24
uvicorn app.main:app --reload
```

Before starting the server, fill in `.env`. Set `DATABASE_URL` to `sqlite:///./dev.db` and `SESSION_SECRET` to a long random string. Leave `ENV` empty or set it to `development`. The app stops with a message naming any required variable that is missing. `alembic upgrade head` creates or updates the database schema from the same `DATABASE_URL`; run it again after pulling new migrations. Create a new migration after changing `app/models.py` with `alembic revision --autogenerate -m "describe the change"`. All configuration comes from environment variables; `.env` is ignored by git.

In another terminal, check that the app is running.

```sh
curl -i http://127.0.0.1:8000/api/health
```

The endpoint returns HTTP 200 with the JSON body `{"status":"ok"}`. Open the interactive API documentation at <http://127.0.0.1:8000/docs>. To use the app in the browser, create an account at <http://127.0.0.1:8000/register> or log in at <http://127.0.0.1:8000/login>; both take you to the protected start page at <http://127.0.0.1:8000/>.

Run the tests from the repository root with the virtual environment active.

```sh
python -m pytest
```

The database tests run on SQLite by default. To also run them on PostgreSQL, start a throwaway container and point `TEST_POSTGRES_URL` at it. The tests create and drop the tables in that database.

```sh
docker run -d --rm --name pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 postgres:17
TEST_POSTGRES_URL=postgresql://postgres:test@localhost:55432/postgres python -m pytest
docker stop pg-test
```

## Deploy

The app runs at <https://project-web-ansc.onrender.com> on Render, with a Neon PostgreSQL database. Every merge into `main` deploys automatically. [docs/deploy.md](docs/deploy.md) lists the current settings and how to set both up from scratch.

> **Project design.** Features marked *planned* belong to the next stage and are not built yet. The rest is built and runs on the public URL. Provider coverage and sample routes are verified during implementation.

## 1. What we will build

| Feature | What the user gets |
| --- | --- |
| Accounts | Searching needs no account, and the home page is public. An account is needed to keep a search history and favourites and to use the AI recommendation. Each account sees only its own searches. |
| Search | Choose a one-way or round trip, two supported cities from a closed list with autocomplete, the departure date (and the return date for a round trip) and the travellers: adults (12+), children (2–11) and infants (under 2). At least one adult is required and infants cannot outnumber adults. Each city has coordinates, a set of reachable airports and a coach stop. |
| Round trip | A round trip is two one-way searches shown side by side, Outbound and Return, with a sticky summary of the chosen pair and the combined group total. Outbound and return can use different modes. |
| Flights | See the available departure and arrival airports, local times, airlines, duration, stops and quoted EUR prices when returned. Show the source and quote timestamp. |
| Coaches | See coach timetables for the selected date: BlaBlaCar Bus and FlixBus (the FlixBus file is built once with `scripts/build_flixbus_feed.py`, see `data/flixbus/README.md`), with departure and arrival times and transfers. Open timetables carry no fares, so each coach shows “Price not available”, the seller to check it at and a link to the operator (a labelled estimate only when the estimates are switched on, see below). Show the source and the timetable date. |
| Trains | See scheduled departure and arrival times, routes and transfers when the timetable provider returns them. Show “Price not available” and the link to the seller for these journeys. The train or coach with the fewest changes, then the shortest journey, is marked “Recommended” in each direction. |
| Airport access (not built) | When coverage permits, show scheduled links from the origin city to the departure airport and from the arrival airport to the destination city. Allow time for check-in and transfers when combining legs. Display flight-only duration when a connection cannot be verified, and label the fare “Flight only”. |
| Comparison | Rank numeric flight quotes by price. The group total is the main figure and the average per traveller is shown as a secondary figure, because fares differ by age. Show the cheapest priced flight among returned quotes. Estimated prices are never mixed into that ranking. Compare duration only for options with the same scope, such as city centre to city centre, and keep unpriced options visible. |
| AI recommendation | Stream an explanation of the available options, prices and timings, and say which operator or site to open to buy each option. For trains and coaches it describes the recommended journey (changes, duration, where to buy) and sends the traveller to the seller for the price; it never calls them cheap or expensive. Python calculates the comparisons and sends the model the relevant options and missing data. The model explains those facts and leaves unknown prices and timings unspecified. |
| History and favourites | Signed-in users get a general history with every search they ran, and a favourites list with the searches they marked with “Save search”. Searches made without an account are not listed anywhere. |
| Estimated prices (*off by default*) | When `PRICE_ESTIMATES_ENABLED` is true, for coaches and trains, a price range for the group computed from fixed rules: a rate per kilometre on the straight line between the cities, the days before the trip and the season. It is stored with `fare_basis = estimated` and never replaces a quote. The results page shows it with an “Estimated” badge and a note on how it is computed. |
| Route map (*planned*) | The results page shows an interactive map. Each option is a line from origin to destination with its transport icon, and selecting an option in the list or on the map highlights both. Coaches and trains use their real stop positions where the timetable gives them. Flights use a dashed line labelled “Approximate route”. The list stays usable if the map does not load. |
| Failures | Distinguish no results from provider downtime, missing coverage and quota exhaustion. Keep results from the provider that answered. |

## 2. Data sources and request budget

| Role | Source | First-version use |
| --- | --- | --- |
| Flights | [SerpApi Google Flights API](https://serpapi.com/google-flights-api) · [Free plan](https://serpapi.com/pricing) | Primary source. The free plan lists 250 searches per month and 50 per hour. Ask for one-way results in EUR for the selected date and travellers (adults, children and infants). Identical provider-cache hits within one hour are free. |
| Flight backup | [Ignav flight API](https://ignav.com/) · [pricing](https://ignav.com/pricing) | Backup selected on the server when SerpApi fails or its quota is exhausted. 1,000 free requests in total (not per month), no card. One-way fares with carrier, segments, duration, baggage information and booking links. Enable it after checking route coverage and the fare basis. |
| Coaches | [BlaBlaCar Bus open timetable (GTFS)](https://transport.data.gouv.fr/datasets/horaires-theoriques-du-reseau-europeen-de-blablabus-ouibus-gtfs) · [FlixBus Europe timetable (GTFS, ODbL)](https://transport.data.gouv.fr/resources/11681) | Timetables without fares. The BlaBlaCar Bus API is documented as free with a key, but its page has no sign-up link, and BlaBlaCar announced in April 2026 that it would end BlaBlaBus. Its timetable covers about ten days and stays as a secondary source. FlixBus publishes its whole European network (about 52 MB), which must be reduced to the supported cities before it is loaded (*planned*). |
| Train schedules and airport links | [Transitous MOTIS API](https://transitous.org/api/) | Use the public API at `https://api.transitous.org/api/` for schedules, modes and transfers, with no API key. Results depend on available feeds, modes and routing horizons. Start with one city-to-city query and look up airport access only for a selected flight. |
| Car estimate (second sprint, if time allows) | [openrouteservice](https://openrouteservice.org/) · [EU Weekly Oil Bulletin](https://energy.ec.europa.eu/data-and-analysis/weekly-oil-bulletin_en) | Driving distance × consumption × fuel price, shared by the group. Free key, no card. Shown as computed, without tolls or parking. |
| Flight emissions (optional) | [Google Travel Impact Model API](https://developers.google.com/travel/impact-model) | Free CO₂ estimate per flight, shown next to the fare. |
| AI recommendation | [Groq](https://console.groq.com/) free plan | Streamed explanation of the options. The model never computes or looks up prices. |
| Route map (*planned*) | [Leaflet](https://leafletjs.com/) · OpenStreetMap tiles · [Lucide](https://lucide.dev/) icons | Leaflet draws the map. OpenStreetMap tiles with visible attribution, following the [tile usage policy](https://operations.osmfoundation.org/policies/tiles/), are enough for the demo and light use. Coordinates come from the city list, from the stops of the timetables and, for flights, from the airport table in `app/airports.py` ([OurAirports](https://ourairports.com/data/), public domain). |
| Timetable datasets | [Renfe Data](https://data.renfe.com/dataset/horarios-de-alta-velocidad-larga-distancia-y-media-distancia) · [SNCF Open Data](https://data.sncf.com/explore/dataset/horaires-sncf/information/) · [German DELFI GTFS](https://data.gov.de/suche/daten/delfi-timetable-gtfs) | Open timetable files for checking coverage or building a future offline prototype. A local router would need service calendars, transfers and cross-border feed coverage. GTFS ingestion and route calculation are outside the first version. |

A one-way search makes one SerpApi request for the selected date, using the configured airport codes. Coach and train timetables come from public files and a public API and use no paid quota. A round trip makes two SerpApi requests, one per direction, so it uses two of the 250 monthly SerpApi searches. Cache successful lookups by provider, airport set, date, travellers and currency, and share the non-personal lookup cache across accounts. Keep provider metadata and the original quote time visible when serving saved results. Give each provider a timeout and keep repeated clicks from issuing duplicate requests. A three-day search would take up to three uncached flight searches with the same airport set, so the first version searches a single date. Confirm plan access and quota with a test account before deployment. Because searching needs no account, limit the number of searches per IP address per hour so that anonymous visitors cannot use up the monthly quota. Count the real provider calls of each month in the database. When the monthly budget is spent (200 of the 250 SerpApi searches, keeping a reserve for the defence), searches fall back to the demo data instead of failing. Use recorded fixtures during development so that the 250 monthly SerpApi searches are kept for validation and the demo. A demo provider returns those fixtures in the same format as the real providers, labels every option “Demo data” and is replaced by the real providers one at a time.

Sources considered and not used: Ryanair, Google Flights and FlixBus internal endpoints (unofficial, can be blocked), FlightPowers (50 requests per month), Amadeus Self-Service (closed in July 2026), Google Maps Routes (requires a billing account with a card) the BlaBlaCar Bus API (no sign-up link, and the service is ending), the FlixBus partner API, Busbud, Omio and Distribusion (partner or business-only access), paid scrapers of those sites, and LLM web search as a price source (prices cannot be traced to a seller).

The repository is public under the MIT licence, as Transitous requires for open-source, non-commercial projects. Follow the provider’s usage policy. Send a `User-Agent` with the app name, version and a contact URL or email. Keep query volume low and preserve the applicable source attributions.

## 3. What to validate before the demo

1. Test one-way SerpApi searches for one and three adults, and for a group with one child and one infant, on a specific date. Check that the selected airports and EUR amounts are correct. Verify whether each returned amount is a group total or a per-person price before deriving the other figure. If the basis cannot be verified, label the quote accordingly and exclude it from group-price comparisons. Prices reflect the lookup and may change before booking.
2. Test the full Zaragoza → Munich ground journey on a specific date. If coverage or routing limits prevent a full result, show that status and demonstrate Transitous using a separately verified corridor, such as an airport link or a shorter cross-border journey. Check date changes across midnight and preserve local departure and arrival times.
3. Check the coach timetables: confirm that Zaragoza and Munich (or the nearest stops) appear in the BlaBlaCar timetable and, once added, in the FlixBus one, and compare one journey with the operator’s website. Fares cannot be tested because neither timetable has them (see validation tests 3 and 4).
4. Test Ignav for the same route and date as SerpApi: check that it covers the route, the currency and whether fares are per person or per group, before enabling it as the backup.
5. Test the deployed app with an empty result, a provider timeout and a quota error. Use recorded or synthetic fixtures for repeatable tests and label any fixture shown in a demo.
6. Rehearse registration, streaming, persistence, isolation between accounts and an input error on the public URL.

## 4. Architecture

FastAPI serves keyboard-accessible HTML, CSS and JavaScript. In the next stage the route map is built as a small React component (Vite) that the results page mounts. The cards, the assistant and the other pages stay as plain JavaScript, and the two share the selected option. The built files are served from `static/`, so the deployment needs no Node step (to be confirmed on Render). The browser calls the app API with a session cookie. FastAPI validates input, checks search ownership, fetches provider data and saves normalized options using SQLAlchemy and Alembic. Use SQLite locally and Neon PostgreSQL on Render. Hash passwords with Argon2 and serve the deployed site over HTTPS.

| Page | API | Behaviour |
| --- | --- | --- |
| Register and sign in | `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout` | Create or end a session. |
| Search and results | `POST /api/searches`, `GET /api/searches/{id}` | Validate input and fetch results. Anyone can search; the search is linked to the account only when signed in. Reading a saved search needs its owner. |
| History and favourites | `GET /api/searches`, `GET /api/searches?saved=true`, `PATCH /api/searches/{id}` | List the signed-in user’s searches, or only the favourites, and mark or unmark one as saved (`is_saved`). |
| Cities and map | `GET /api/cities` | Closed city list for the autocomplete and the map, with each city’s latitude and longitude. |
| Recommendation | `POST /api/searches/{id}/recommendation` | After the ownership check, send normalized options to Groq, stream the answer to the browser and save it upon completion. |

The relational model centres on four tables. A `User` owns many `Search` records. A `Search` has many `TravelOption` records and at most one saved `Recommendation`. Two more tables support the providers: `ProviderCache`, the shared provider answers (decision 19), and `ProviderUsage`, the monthly count of real calls (decision 25).

| Table | Main fields |
| --- | --- |
| `User` | id, email, password_hash, created_at |
| `Search` | id, user_id (empty for anonymous searches), origin_city, destination_city, trip_type (`one_way` or `round_trip`), departure_date, return_date (empty for one way), adults, children, infants, is_saved, created_at |
| `TravelOption` | id, search_id, direction (`outbound` or `return`), mode (`flight`, `coach` or `train`), provider, carrier, origin_place, destination_place, depart_at, arrive_at, duration_min, stops, price_total_eur (empty when unknown), fare_basis (`group_total`, `per_person`, `unknown` or `estimated`), price_low_eur and price_high_eur (only for an estimate, where price_total_eur is empty), co2_kg, booking_url, quoted_at, is_demo, origin_latitude, origin_longitude, destination_latitude and destination_longitude (the start and end stop, station or airport; empty for demo options) |
| `Recommendation` | id, search_id, text, created_at |

The provider’s total for the whole group is stored as returned. Per-traveller figures are derived from it. An attempt to access another user’s search returns 404. FastAPI exposes OpenAPI documentation at `/docs` and uses a consistent error format. Stream failures produce an explicit UI message and allow retry.

Keep settings in environment variables, including `DATABASE_URL`, `SESSION_SECRET`, `SERPAPI_API_KEY`, `IGNAV_API_KEY`, `GROQ_API_KEY` and the optional `ORS_API_KEY` and `TIM_API_KEY`. Provider requests and secrets stay on the backend. The LLM only receives the itinerary details needed for the recommendation.

## 5. Delivery and defence

| Date | Deliverable |
| --- | --- |
| Fri 11 Dec 2026 | M2. A public HTTPS URL with login and one working page. Prioritize this deployment before adding transport providers. |
| Tue 15 or Wed 16 Dec 2026 | English defence. Ten minutes with the live demo, then five minutes of individual questions. Open the public site ahead of the slot and start signed out. |
| Tue 22 Dec 2026, 23:59 | Submit the repository URL, public URL and English PDF report of at most eight pages in the PDU. |
| Tue 12 Jan 2027 | Defence of the current version, including search, results and history. |

For the live demo, run a search without signing in, then register at the deployed URL, run a round-trip search, mark it as a favourite and stream a recommendation. Log out and back in to show saved data. Sign in with a second account and show that the first account’s data is private. Finish with a clear error, such as a validation message for invalid input. Prepare the second account in advance.

Planned order of work for the 12 January defence:

1. Done: search and results on demo data, accounts, history and favourites.
2. Done: real flights from SerpApi, with the cache, the per-IP limit, the monthly budget and the provider status.
3. Done: coach timetables from BlaBlaCar Bus (GTFS), train timetables from Transitous and the trip assistant.
4. Honest comparison and guidance: links to the operators, the recommended train and coach, and the assistant are built. The price estimates are built but off by default. The FlixBus timetable is next, then the front end and the route map.
5. Next, front end: a shared visual style, a clearer search form and page states, the route map as a React component on the results page (levels 1 and 2).
6. Last: README and report, rehearsals of the demo, the MIT licence and a check for secrets before the repository is public. No new features in the last days.

| Member | Owns | Reviews |
| --- | --- | --- |
| A | Accounts, database, error format and deployment | Front end |
| B | Providers, normalization, cache and coverage checks | AI service |
| C | Pages, accessibility, browser streaming and AI service | Providers |

Each member reviews the others’ code and can explain it during the defence. The report includes an architecture diagram, three design decisions and their alternatives, median and 95th-percentile latency across 20 model calls, estimated paid-plan cost per request, two-week improvements, contributions and the declaration of AI use.

## 6. Future work

Password recovery and email verification come last, once the rest works. They need a service that sends email, and Brevo is the choice (free plan, no card, sent through its HTTPS API because free hosting may block SMTP). Verification will not block login.

A fare-by-day view for dates actually searched and a wider city list can follow once the first version works. A city-to-city cost comparison would require reliable prices for airport transfers and train journeys.

A table of observed prices (mode, route, travel date, observation date, price per adult and source) fed by real flight searches would let the estimates learn from data. It was left out for now: it would fill up only for flights, and slowly, and prices that users declare can be wrong and would be too few to train on. Level 3 of the route map, itineraries with several legs (train, flight and a transfer on foot), also needs the backend to return ordered legs with coordinates.

The current [design](docs/design.md), [validation tests](docs/validation.md), [decision log](docs/decisions.md) and [deployment notes](docs/deploy.md) match this README. The first design notes, written before the provider revision, are kept in [docs/archive/](docs/archive/).

## 7. Licence

MIT, see [LICENSE](LICENSE). The open data used keeps its own licence: the FlixBus timetable is under ODbL and needs attribution (see the data sources page).
