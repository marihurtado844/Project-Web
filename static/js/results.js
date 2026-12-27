// The results page. It shows one search: ?id=<n> is read from the API (owners only);
// without it, the last search made in this tab, which the form keeps in sessionStorage.
import { api } from "./api.js";

const LAST_SEARCH_KEY = "lastSearch";
// Every city is in Spain or Germany, which share this time zone (see TRIP_TIMEZONE).
const TIME_ZONE = "Europe/Madrid";
const LOCALE = "en-GB";

const MODES = { flight: "Flight", coach: "Coach", train: "Train" };

const $ = (selector) => document.querySelector(selector);

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------

const timeFormat = new Intl.DateTimeFormat(LOCALE, {
  hour: "2-digit", minute: "2-digit", timeZone: TIME_ZONE,
});
const dayFormat = new Intl.DateTimeFormat(LOCALE, {
  weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: TIME_ZONE,
});
const quoteFormat = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: TIME_ZONE,
});
const dateKey = new Intl.DateTimeFormat("en-CA", { timeZone: TIME_ZONE }); // YYYY-MM-DD
const euros = new Intl.NumberFormat(LOCALE, { style: "currency", currency: "EUR" });

function plural(count, one, many) {
  return `${count} ${count === 1 ? one : many}`;
}

/** A plain date from the API ("2027-02-10") shown as "Wed, 10 Feb 2027". */
function formatDay(isoDate) {
  // Noon UTC is the same calendar day in Europe, whatever the season.
  return dayFormat.format(new Date(`${isoDate}T12:00:00Z`));
}

function formatDuration(minutes) {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest} min`;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

function formatStops(stops) {
  return stops === 0 ? "Direct" : plural(stops, "stop", "stops");
}

/** How many calendar days after departure the trip arrives, in local time. */
function daysLater(departAt, arriveAt) {
  const day = (iso) => Date.parse(`${dateKey.format(new Date(iso))}T00:00:00Z`);
  return Math.round((day(arriveAt) - day(departAt)) / 86400000);
}

function travellersText(search) {
  const parts = [plural(search.adults, "adult", "adults")];
  if (search.children) parts.push(plural(search.children, "child", "children"));
  if (search.infants) parts.push(plural(search.infants, "infant", "infants"));
  return parts.join(", ");
}

// ---------------------------------------------------------------------------
// Group price. Fares differ by age, so the group total is the main figure and the
// average per traveller is only a guide. fare_basis says what the provider's number is:
//   group_total  the whole group      -> average = total / travellers
//   per_person   one traveller        -> total = price x travellers
//   unknown      not verified         -> shown as given, left out of comparisons
// ---------------------------------------------------------------------------

function travellerCount(search) {
  return search.adults + search.children + search.infants;
}

/** {total, average, comparable} for an option, or null when it has no price. */
function groupPrice(option, travellers) {
  const price = option.price_total_eur;
  if (price === null) return null;
  if (option.fare_basis === "group_total") {
    return { total: price, average: price / travellers, comparable: true };
  }
  if (option.fare_basis === "per_person") {
    return { total: price * travellers, average: price, comparable: true };
  }
  return { total: price, average: null, comparable: false };
}

// ---------------------------------------------------------------------------
// Sorting by price: comparable group totals first, then prices whose basis is not
// confirmed, then options with no price. Every option stays in the list.
// ---------------------------------------------------------------------------

/** 0 = comparable, 1 = price with an unknown basis, 2 = no price. */
function priceRank(option) {
  if (!option.group) return 2;
  return option.group.comparable ? 0 : 1;
}

const byDeparture = (a, b) => Date.parse(a.depart_at) - Date.parse(b.depart_at);

const SORTS = {
  cheapest: (a, b) =>
    priceRank(a) - priceRank(b) ||
    (a.group && b.group ? a.group.total - b.group.total : 0) ||
    byDeparture(a, b),
  fastest: (a, b) => a.duration_min - b.duration_min || byDeparture(a, b),
  all: byDeparture,
};

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

/** Small helper: an element with a class and text, both optional. */
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function priceBlock(option, travellers) {
  const price = el("div", "price");
  const group = option.group;
  if (!group) {
    price.append(el("p", "amount unavailable", "Fare unavailable"));
    return price;
  }
  if (!group.comparable) {
    price.append(el("p", "amount unverified", euros.format(group.total)));
    price.append(
      el("p", "price-note", "Price basis not confirmed. Left out of the price comparison."),
    );
    return price;
  }
  price.append(el("p", "amount", euros.format(group.total)));
  const who = plural(travellers, "traveller", "travellers");
  price.append(el("p", "price-note", `Total for ${who}`));
  // One traveller: the average is the total, so it would only repeat it.
  if (travellers > 1) {
    price.append(el("p", "price-note", `Average ${euros.format(group.average)} per traveller`));
  }
  return price;
}

function card(option, travellers) {
  const item = el("li");
  const article = el("article", `option-card mode-${option.mode}`);
  // The cheapest banner links here.
  article.id = `option-${option.id}`;
  article.tabIndex = -1;
  // The heading gives each card a name in the screen reader's list of headings.
  const heading = el("h3", "option-title");
  heading.append(el("span", "mode", MODES[option.mode] ?? option.mode));
  if (option.carrier) heading.append(el("span", "carrier", ` · ${option.carrier}`));
  article.append(heading);

  if (option.is_demo) article.append(el("span", "chip demo", "Demo data"));

  const times = el("p", "times");
  const later = daysLater(option.depart_at, option.arrive_at);
  times.append(
    el("time", "time", timeFormat.format(new Date(option.depart_at))),
    el("span", "place", ` ${option.origin_place}`),
    el("span", "arrow", " → "),
    el("time", "time", timeFormat.format(new Date(option.arrive_at))),
    el("span", "place", ` ${option.destination_place}`),
  );
  times.querySelectorAll("time")[0].dateTime = option.depart_at;
  times.querySelectorAll("time")[1].dateTime = option.arrive_at;
  if (later > 0) {
    times.append(el("span", "next-day", ` +${plural(later, "day", "days")}`));
  }
  article.append(times);

  article.append(
    el("p", "facts", `${formatDuration(option.duration_min)} · ${formatStops(option.stops)}`),
  );

  article.append(priceBlock(option, travellers));

  const source = el("p", "source");
  source.append(`Source: ${option.provider} · Quoted `);
  const quoted = el("time", "", quoteFormat.format(new Date(option.quoted_at)));
  quoted.dateTime = option.quoted_at;
  source.append(quoted);
  article.append(source);

  item.append(article);
  return item;
}

const DIRECTIONS = { outbound: "Outbound", return: "Return" };

function renderOptions(options, sort, travellers) {
  const panel = $("#options-panel");
  const directions = [...new Set(options.map((option) => option.direction))];
  const sections = directions.map((direction) => {
    const list = options.filter((option) => option.direction === direction).sort(SORTS[sort]);
    const section = el("section", "direction");
    // A one-way search has a single list, so it needs no direction heading.
    if (directions.length > 1) {
      section.append(el("h2", "", `${DIRECTIONS[direction]} · ${plural(list.length, "option", "options")}`));
    } else {
      section.append(el("h2", "visually-hidden", plural(list.length, "option", "options")));
    }
    const ol = el("ol", "option-list");
    ol.append(...list.map((option) => card(option, travellers)));
    section.append(ol);
    return section;
  });
  panel.replaceChildren(...sections);
}

function setupTabs(options, travellers) {
  const tabs = [...document.querySelectorAll("[role=tab]")];
  const panel = $("#options-panel");

  function select(tab, focus) {
    for (const other of tabs) {
      const selected = other === tab;
      other.setAttribute("aria-selected", String(selected));
      other.tabIndex = selected ? 0 : -1;
    }
    panel.setAttribute("aria-labelledby", tab.id);
    renderOptions(options, tab.dataset.sort, travellers);
    if (focus) tab.focus();
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => select(tab, false));
    // Arrow keys, Home and End move between tabs (ARIA tabs pattern, automatic activation).
    tab.addEventListener("keydown", (event) => {
      const index = tabs.indexOf(tab);
      const next = {
        ArrowRight: tabs[(index + 1) % tabs.length],
        ArrowLeft: tabs[(index - 1 + tabs.length) % tabs.length],
        Home: tabs[0],
        End: tabs[tabs.length - 1],
      }[event.key];
      if (next) {
        event.preventDefault();
        select(next, true);
      }
    });
  }
  select(tabs[0], false);
}

/** The form's values as query parameters, so the form can fill itself in again. */
function editUrl(search) {
  const params = new URLSearchParams({
    origin: search.origin_city,
    destination: search.destination_city,
    trip_type: search.trip_type,
    departure: search.departure_date,
    adults: search.adults,
    children: search.children,
    infants: search.infants,
  });
  if (search.return_date) params.set("return", search.return_date);
  return `/?${params}`;
}

function renderSummary(search, cityNames) {
  const name = (id) => cityNames[id] ?? id;
  const roundTrip = search.trip_type === "round_trip";
  $("#summary-route").textContent =
    `${name(search.origin_city)} ${roundTrip ? "⇄" : "→"} ${name(search.destination_city)}`;
  const dates = roundTrip
    ? `${formatDay(search.departure_date)} – ${formatDay(search.return_date)}`
    : formatDay(search.departure_date);
  $("#summary-details").textContent =
    ` · ${dates} · ${travellersText(search)} · ${roundTrip ? "Round trip" : "One way"}`;
  $("#edit-link").href = editUrl(search);
  $("#empty-link").href = editUrl(search);
  $("#summary").hidden = false;
  document.title = `${name(search.origin_city)} to ${name(search.destination_city)} · Project-Web`;
}

/** One line per direction: the cheapest option whose group total can be compared. */
function renderCheapest(options, travellers) {
  const banner = $("#cheapest-banner");
  const directions = [...new Set(options.map((option) => option.direction))];
  const lines = [];
  for (const direction of directions) {
    const best = options
      .filter((option) => option.direction === direction && option.group?.comparable)
      .sort(SORTS.cheapest)[0];
    if (!best) continue;
    const line = el("p");
    const label = directions.length > 1 ? `Cheapest ${direction}: ` : "Cheapest option: ";
    line.append(el("strong", "", label));
    line.append(`${euros.format(best.group.total)} for ${plural(travellers, "traveller", "travellers")}`);
    if (travellers > 1) line.append(` (average ${euros.format(best.group.average)})`);
    line.append(" · ");
    const link = el(
      "a",
      "",
      `${MODES[best.mode] ?? best.mode}${best.carrier ? `, ${best.carrier}` : ""}, ` +
        `${timeFormat.format(new Date(best.depart_at))} ${best.origin_place} → ` +
        `${timeFormat.format(new Date(best.arrive_at))} ${best.destination_place}`,
    );
    link.href = `#option-${best.id}`;
    // The card is in the current tab whatever the sort, since every tab shows every option.
    link.addEventListener("click", (event) => {
      event.preventDefault();
      const target = document.querySelector(`#option-${best.id}`);
      target.scrollIntoView({ block: "center" });
      target.focus({ preventScroll: true });
    });
    line.append(link);
    lines.push(line);
  }
  banner.replaceChildren(...lines);
  banner.hidden = lines.length === 0;
}

function showEmpty(title, text, linkText) {
  $("#empty-title").textContent = title;
  $("#empty-text").textContent = text;
  if (linkText) $("#empty-link").textContent = linkText;
  $("#empty").hidden = false;
}

// ---------------------------------------------------------------------------
// Loading
// ---------------------------------------------------------------------------

/** The search to show, or null when there is none. Throws ApiError when the API says no. */
async function loadResult() {
  const id = new URLSearchParams(window.location.search).get("id");
  if (id !== null) return api(`/api/searches/${encodeURIComponent(id)}`);
  const stored = sessionStorage.getItem(LAST_SEARCH_KEY);
  if (!stored) return null;
  try {
    const result = JSON.parse(stored);
    // Older or broken entries are ignored rather than shown half.
    return result?.search && Array.isArray(result.options) ? result : null;
  } catch {
    return null;
  }
}

const ERROR_TEXT = {
  401: "Log in to see this saved search.",
  404: "This search does not exist or belongs to another account.",
};

async function main() {
  let result;
  // City names for the summary; the ids are shown if the list cannot be loaded.
  const cityNames = api("/api/cities")
    .then((cities) => Object.fromEntries(cities.map((c) => [c.id, c.name])))
    .catch(() => ({}));
  try {
    result = await loadResult();
  } catch (error) {
    $("#loading").hidden = true;
    const alert = $("#page-alert");
    alert.className = "alert error";
    alert.textContent = ERROR_TEXT[error.status] ?? error.message;
    if (error.status === 401) {
      // The login page brings the visitor back to this search afterwards.
      const here = window.location.pathname + window.location.search;
      showEmpty("Results not available", "This search is saved in an account.", "Log in");
      $("#empty-link").href = `/login?next=${encodeURIComponent(here)}`;
    } else {
      showEmpty("Results not available", "Start a new search to see options.", "New search");
      $("#empty-link").href = "/";
    }
    return;
  }
  $("#loading").hidden = true;

  if (!result) {
    showEmpty("No search yet", "Search for a trip to see the options here.", "Search trips");
    $("#empty-link").href = "/";
    return;
  }

  renderSummary(result.search, await cityNames);
  if (result.options.length === 0) {
    showEmpty(
      "No options found",
      "No flights, coaches or trains were found for this trip. Try another date or route.",
      "Change search",
    );
    return;
  }
  const travellers = travellerCount(result.search);
  const options = result.options.map((option) => ({
    ...option,
    group: groupPrice(option, travellers),
  }));
  $("#demo-banner").hidden = !options.some((option) => option.is_demo);
  renderCheapest(options, travellers);
  $("#results").hidden = false;
  setupTabs(options, travellers);
}

main();
