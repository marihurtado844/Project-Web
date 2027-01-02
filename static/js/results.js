// The results page. It shows one search: ?id=<n> is read from the API (owners only);
// without it, the last search made in this tab, which the form keeps in sessionStorage.
import { api, whileBusy } from "./api.js";
import {
  LOCALE, TIME_ZONE, datesText, formatDay, plural, routeText, travellersText, tripTypeText,
} from "./format.js";
import { currentUser } from "./nav.js";

const LAST_SEARCH_KEY = "lastSearch";
// Said after the page reloads with a retry's answer.
const RETRY_NOTICE_KEY = "retryNotice";

const MODES = { flight: "Flight", coach: "Coach", train: "Train" };

const $ = (selector) => document.querySelector(selector);

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------

const timeFormat = new Intl.DateTimeFormat(LOCALE, {
  hour: "2-digit", minute: "2-digit", timeZone: TIME_ZONE,
});
const quoteFormat = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: TIME_ZONE,
});
const dateKey = new Intl.DateTimeFormat("en-CA", { timeZone: TIME_ZONE }); // YYYY-MM-DD
const euros = new Intl.NumberFormat(LOCALE, { style: "currency", currency: "EUR" });

function formatDuration(minutes) {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest} min`;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/** A flight makes stops; on a coach or a train the traveller changes vehicle. */
function formatStops(stops, mode) {
  if (stops === 0) return "Direct";
  return mode === "flight" ? plural(stops, "stop", "stops") : plural(stops, "change", "changes");
}

/** How many calendar days after departure the trip arrives, in local time. */
function daysLater(departAt, arriveAt) {
  const day = (iso) => Date.parse(`${dateKey.format(new Date(iso))}T00:00:00Z`);
  return Math.round((day(arriveAt) - day(departAt)) / 86400000);
}

// ---------------------------------------------------------------------------
// Group price. Fares differ by age, so the group total is the main figure and the
// average per traveller is only a guide. fare_basis says what the provider's number is:
//   group_total  the whole group      -> average = total / travellers
//   per_person   one traveller        -> total = price x travellers
//   unknown      not verified         -> shown as given, left out of comparisons
//   estimated    a range from our rules, no quote -> labelled, left out of comparisons
// ---------------------------------------------------------------------------

function travellerCount(search) {
  return search.adults + search.children + search.infants;
}

/**
 * {total, average, comparable} for an option, or null when it has no price. An estimate has
 * a range instead: {estimate: true, low, high, comparable: false}, with no total.
 */
function groupPrice(option, travellers) {
  if (option.fare_basis === "estimated") {
    return { estimate: true, low: option.price_low_eur, high: option.price_high_eur, comparable: false };
  }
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

/** 0 = comparable, 1 = price with an unknown basis, 2 = estimate, 3 = no price. */
function priceRank(option) {
  if (!option.group) return 3;
  if (option.group.estimate) return 2;
  return option.group.comparable ? 0 : 1;
}

/** "€40–€70": the range of an estimate, or one amount when both ends round the same. */
function rangeText(group) {
  const low = euros.format(group.low);
  const high = euros.format(group.high);
  return low === high ? low : `${low}–${high}`;
}

const byDeparture = (a, b) => Date.parse(a.depart_at) - Date.parse(b.depart_at);

// Fewest changes first, then the shortest journey: how trains and coaches are ordered.
const easiest = (a, b) => a.stops - b.stops || a.duration_min - b.duration_min || byDeparture(a, b);

const SORTS = {
  // The train and coach we suggest come first, then flights by price, then the other
  // trains and coaches from the easiest journey.
  recommended: (a, b) =>
    Number(b.recommended) - Number(a.recommended) ||
    priceRank(a) - priceRank(b) ||
    (a.group?.total != null && b.group?.total != null ? a.group.total - b.group.total : 0) ||
    easiest(a, b),
  cheapest: (a, b) =>
    priceRank(a) - priceRank(b) ||
    (a.group?.total != null && b.group?.total != null ? a.group.total - b.group.total : 0) ||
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
    // Coaches and trains have no fare in any open source: send the traveller to the seller.
    const timetable = option.mode === "coach" || option.mode === "train";
    price.append(el("p", "amount unavailable", timetable ? "Price not available" : "Fare unavailable"));
    if (timetable) {
      const site = option.booking_site || option.provider;
      price.append(el("p", "price-note", `Check the price at ${site} when you buy.`));
    }
    return price;
  }
  if (group.estimate) {
    price.append(el("span", "chip estimated", "Estimated"));
    price.append(el("p", "amount estimated", rangeText(group)));
    price.append(
      el(
        "p",
        "price-note",
        `Estimated total for ${plural(travellers, "traveller", "travellers")} from distance, ` +
          "date and season. Not a quote, and left out of the price comparison. " +
          "Check the real fare with the operator.",
      ),
    );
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

/** "Flight, Demo Air, 10:05 BCN → 12:10 MUC": names an option in one line. */
function describe(option) {
  return (
    `${MODES[option.mode] ?? option.mode}${option.carrier ? `, ${option.carrier}` : ""}, ` +
    `${timeFormat.format(new Date(option.depart_at))} ${option.origin_place} → ` +
    `${timeFormat.format(new Date(option.arrive_at))} ${option.destination_place}`
  );
}

/** Moves to an option's card, whichever tab its column shows (every tab lists every option). */
function focusCard(option) {
  const target = document.querySelector(`#option-${option.id}`);
  target.scrollIntoView({ block: "center" });
  target.focus({ preventScroll: true });
}

function linkToCard(option) {
  const link = el("a", "", describe(option));
  link.href = `#option-${option.id}`;
  link.addEventListener("click", (event) => {
    event.preventDefault();
    focusCard(option);
  });
  return link;
}

function card(option, travellers, picker) {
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
  if (option.recommended) article.append(el("span", "chip recommended", "Recommended"));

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
    el("p", "facts", `${formatDuration(option.duration_min)} · ${formatStops(option.stops, option.mode)}`),
  );

  article.append(priceBlock(option, travellers));

  const source = el("p", "source");
  source.append(`Source: ${option.provider} · Quoted `);
  const quoted = el("time", "", quoteFormat.format(new Date(option.quoted_at)));
  quoted.dateTime = option.quoted_at;
  source.append(quoted);
  // Only web links: the URL comes from a provider.
  if (/^https:\/\//.test(option.booking_url ?? "")) {
    // The site the link goes to (Renfe, FlixBus, Google Flights...), not the data source.
    const site = option.booking_site || option.provider;
    const book = el("a", "book", `Buy at ${site}`);
    book.href = option.booking_url;
    book.target = "_blank";
    book.rel = "noopener noreferrer";
    book.setAttribute("aria-label", `Buy at ${site} (opens in a new tab): ${describe(option)}`);
    source.append(" · ", book);
  }
  article.append(source);

  if (picker) {
    // A toggle: pressing the chosen option again un-chooses it.
    const choose = el("button", "choose secondary", "Choose");
    choose.type = "button";
    choose.dataset.optionId = option.id;
    choose.setAttribute("aria-label", `Choose ${option.direction}: ${describe(option)}`);
    choose.addEventListener("click", () => picker.toggle(option));
    article.append(choose);
    picker.paint(article, choose, option);
  }

  item.append(article);
  return item;
}

const DIRECTIONS = { outbound: "Outbound", return: "Return" };

/**
 * One column: a heading, Recommended / Cheapest / Fastest / All tabs (ARIA tabs pattern, automatic
 * activation) and the sorted list. Each column sorts on its own.
 */
function column(direction, options, travellers, picker) {
  const section = $("#column-template").content.firstElementChild.cloneNode(true);
  const title = section.querySelector(".direction-title");
  const tabs = [...section.querySelectorAll("[role=tab]")];
  const panel = section.querySelector("[role=tabpanel]");
  const count = plural(options.length, "option", "options");

  title.id = `title-${direction}`;
  if (picker) {
    title.textContent = `${DIRECTIONS[direction]} · ${count}`;
  } else {
    // A one-way search has a single list, so the heading is for screen readers only.
    title.textContent = count;
    title.classList.add("visually-hidden");
  }
  section.querySelector("[role=tablist]").setAttribute(
    "aria-label", picker ? `Sort ${direction} options` : "Sort options",
  );
  panel.id = `panel-${direction}`;
  for (const tab of tabs) {
    tab.id = `tab-${direction}-${tab.dataset.sort}`;
    tab.setAttribute("aria-controls", panel.id);
  }

  function select(tab, focus) {
    for (const other of tabs) {
      const selected = other === tab;
      other.setAttribute("aria-selected", String(selected));
      other.tabIndex = selected ? 0 : -1;
    }
    panel.setAttribute("aria-labelledby", tab.id);
    const list = el("ol", "option-list");
    list.append(...[...options].sort(SORTS[tab.dataset.sort]).map((o) => card(o, travellers, picker)));
    panel.replaceChildren(list);
    if (focus) tab.focus();
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => select(tab, false));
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
  return section;
}

function cheapestOf(options) {
  return options.filter((option) => option.group?.comparable).sort(SORTS.cheapest)[0] ?? null;
}

/**
 * Round trip: one chosen option per direction, and the sticky summary of the pair.
 * Until both are chosen, the cheapest comparable option fills the empty side.
 */
function createPicker(byDirection, travellers) {
  const chosen = { outbound: null, return: null };
  const who = plural(travellers, "traveller", "travellers");

  function paint(article, button, option) {
    const isChosen = chosen[option.direction]?.id === option.id;
    button.setAttribute("aria-pressed", String(isChosen));
    article.classList.toggle("chosen", isChosen);
  }

  function repaint(direction) {
    for (const button of document.querySelectorAll(`#panel-${direction} .choose`)) {
      const option = byDirection[direction].find((o) => String(o.id) === button.dataset.optionId);
      paint(button.closest(".option-card"), button, option);
    }
  }

  function leg(direction) {
    const line = $(`#pair-${direction}`);
    const option = chosen[direction] ?? cheapestOf(byDirection[direction]);
    line.replaceChildren(el("strong", "", DIRECTIONS[direction]));
    if (!option) {
      line.append(` · No priced ${direction} option. Choose one below.`);
      return option;
    }
    line.append(el("span", "pair-tag", chosen[direction] ? " · chosen · " : " · cheapest · "));
    line.append(linkToCard(option));
    const group = option.group;
    let price = "Fare unavailable";
    if (group?.estimate) price = `${rangeText(group)} (estimated)`;
    else if (group) price = group.comparable ? euros.format(group.total) : `${euros.format(group.total)} (basis not confirmed)`;
    line.append(el("span", "pair-price", ` · ${price}`));
    return option;
  }

  function render() {
    const anyChosen = Boolean(chosen.outbound || chosen.return);
    $("#pair-title").textContent = anyChosen ? "Your trip" : "Cheapest pair";
    const outbound = leg("outbound");
    const back = leg("return");
    const total = $("#pair-total");
    if (outbound?.group?.comparable && back?.group?.comparable) {
      const sum = outbound.group.total + back.group.total;
      total.replaceChildren(
        el("span", "pair-amount", euros.format(sum)),
        el("span", "pair-note", ` total for ${who}`),
      );
      if (travellers > 1) {
        total.append(el("span", "pair-note", `, average ${euros.format(sum / travellers)} per traveller`));
      }
    } else if (outbound && back) {
      const missing = [outbound, back].find((option) => !option.group?.comparable);
      total.textContent = missing.group?.estimate
        ? `No combined total: the ${missing.direction} price is only an estimate.`
        : missing.group
          ? `No combined total: the ${missing.direction} price basis is not confirmed.`
          : `No combined total: the ${missing.direction} option has no fare.`;
    } else {
      total.textContent = "No combined total yet.";
    }
    $("#pair-clear").hidden = !anyChosen;
  }

  function toggle(option) {
    const direction = option.direction;
    chosen[direction] = chosen[direction]?.id === option.id ? null : option;
    repaint(direction);
    render();
  }

  $("#pair-clear").addEventListener("click", () => {
    chosen.outbound = null;
    chosen.return = null;
    repaint("outbound");
    repaint("return");
    render();
    // The button hides itself, so keep the keyboard focus nearby.
    $("#pair-title").tabIndex = -1;
    $("#pair-title").focus();
  });

  return { paint, toggle, render };
}

function renderResults(options, travellers, roundTrip) {
  const results = $("#results");
  if (!roundTrip) {
    results.replaceChildren(column("outbound", options, travellers, null));
    return;
  }
  const byDirection = {
    outbound: options.filter((option) => option.direction === "outbound"),
    return: options.filter((option) => option.direction === "return"),
  };
  const picker = createPicker(byDirection, travellers);
  results.classList.add("two-columns");
  results.replaceChildren(
    column("outbound", byDirection.outbound, travellers, picker),
    column("return", byDirection.return, travellers, picker),
  );
  picker.render();
  const summary = $("#pair-summary");
  summary.hidden = false;
  // Keep focused cards and buttons above the sticky summary, never under it.
  const reserve = () => {
    document.documentElement.style.scrollPaddingBottom = `${summary.offsetHeight + 16}px`;
  };
  new ResizeObserver(reserve).observe(summary);
  document.querySelector("main").classList.add("extra-wide");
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
  $("#summary-route").textContent = routeText(search, cityNames);
  $("#summary-details").textContent =
    ` · ${datesText(search)} · ${travellersText(search)} · ${tripTypeText(search)}`;
  $("#edit-link").href = editUrl(search);
  $("#empty-link").href = editUrl(search);
  $("#summary").hidden = false;
  document.title = `${name(search.origin_city)} to ${name(search.destination_city)} · Project-Web`;
}

/** One way: the cheapest option whose group total can be compared. A round trip shows
 * the cheapest pair in its summary instead. */
function renderCheapest(options, travellers) {
  const banner = $("#cheapest-banner");
  const best = cheapestOf(options);
  banner.hidden = !best;
  if (!best) return;
  const line = el("p");
  line.append(el("strong", "", "Cheapest option: "));
  line.append(`${euros.format(best.group.total)} for ${plural(travellers, "traveller", "travellers")}`);
  if (travellers > 1) line.append(` (average ${euros.format(best.group.average)})`);
  line.append(" · ", linkToCard(best));
  banner.replaceChildren(line);
}

// ---------------------------------------------------------------------------
// Save search (favourites). Only searches made while logged in belong to an account,
// so only those can be saved; a visitor is asked to log in first.
// ---------------------------------------------------------------------------

/** Puts a message, with an optional link, in the live region under the summary. */
function saveMessage(text, link) {
  const message = $("#save-message");
  // Cleared first so the same message twice in a row is announced again.
  message.replaceChildren();
  window.setTimeout(() => {
    message.append(text);
    if (link) {
      const a = el("a", "", link.text);
      a.href = link.href;
      message.append(" ", a);
    }
  }, 50);
}

function loginLink() {
  const here = window.location.pathname + window.location.search;
  return { text: "Log in", href: `/login?next=${encodeURIComponent(here)}` };
}

function setupSave(result, fromStorage) {
  const button = $("#save-button");
  let saved = Boolean(result.search.is_saved);
  button.setAttribute("aria-pressed", String(saved));

  button.addEventListener("click", () => {
    whileBusy(button, saved ? "Removing…" : "Saving…", async () => {
      let user = null;
      try {
        user = await currentUser;
      } catch {
        // The server could not say who is logged in; the PATCH below will tell.
        user = {};
      }
      if (!user) {
        saveMessage("You need to log in to save searches.", loginLink());
        return;
      }
      try {
        const search = await api(`/api/searches/${result.search_id}`, {
          method: "PATCH",
          body: { is_saved: !saved },
        });
        saved = search.is_saved;
        button.setAttribute("aria-pressed", String(saved));
        saveMessage(saved ? "Saved to your favourites." : "Removed from your favourites.");
        if (fromStorage) {
          // Keep the stored copy in step, so a reload shows the right state.
          result.search.is_saved = saved;
          sessionStorage.setItem(LAST_SEARCH_KEY, JSON.stringify(result));
        }
      } catch (error) {
        if (error.status === 401) {
          saveMessage("You need to log in to save searches.", loginLink());
        } else if (error.status === 404) {
          saveMessage(
            "This search was made before you logged in, so it cannot be saved. " +
              "Search again while logged in to save it.",
            { text: "Search again", href: editUrl(result.search) },
          );
        } else {
          saveMessage(error.message);
        }
      }
    });
  });
}

// ---------------------------------------------------------------------------
// Trip assistant: signed-in users ask for an explanation, streamed as plain text.
// A stream that fails half-way ends with NUL and a message (see the API docs).
// ---------------------------------------------------------------------------

const STREAM_ERROR = "\u0000";
const INTERRUPTED = "The trip assistant stopped before finishing. Please try again.";

async function setupAssistant(result, fromStorage) {
  let user = null;
  try {
    user = await currentUser;
  } catch {
    return; // Cannot tell who is logged in: leave the assistant out.
  }
  if (!user) return;
  const section = $("#assistant");
  const button = $("#assistant-button");
  const output = $("#assistant-text");
  const message = $("#assistant-message");
  section.hidden = false;
  if (result.recommendation) {
    output.textContent = result.recommendation;
    output.hidden = false;
    button.hidden = true;
    return;
  }

  let failedOnce = false;
  function fail(text) {
    message.textContent = text;
    failedOnce = true;
  }

  button.addEventListener("click", async () => {
    await whileBusy(button, "Thinking…", async () => {
      message.textContent = "";
      output.textContent = "";
      let response;
      try {
        response = await fetch(`/api/searches/${result.search_id}/recommendation`, {
          method: "POST",
          credentials: "same-origin",
        });
      } catch {
        fail("Could not reach the server. Check your connection and try again.");
        return;
      }
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        if (response.status === 404) {
          fail("This search was made before you logged in. Search again while logged in to use the trip assistant.");
        } else {
          fail(data?.error?.message ?? "Something went wrong. Please try again.");
        }
        return;
      }
      // Announced once, when the whole text is there, not word by word.
      output.hidden = false;
      output.setAttribute("aria-busy", "true");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let text = "";
      let failed = false;
      try {
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          text += decoder.decode(value, { stream: true });
          const cut = text.indexOf(STREAM_ERROR);
          if (cut !== -1) {
            failed = true;
            output.textContent = text.slice(0, cut);
            fail(text.slice(cut + 1) || INTERRUPTED);
            break;
          }
          output.textContent = text;
        }
        text += decoder.decode();
      } catch {
        failed = true;
        fail(INTERRUPTED);
      } finally {
        output.removeAttribute("aria-busy");
      }
      if (failed) return;
      output.textContent = text.trim();
      button.hidden = true;
      result.recommendation = text.trim();
      if (fromStorage) sessionStorage.setItem(LAST_SEARCH_KEY, JSON.stringify(result));
    });
    // After whileBusy, which puts the old label back.
    if (failedOnce) button.textContent = "Try again";
  });
}

// ---------------------------------------------------------------------------
// Provider status: a short line for each provider that found nothing, with
// "Try again" for the ones that may answer next time (timeout, error).
// ---------------------------------------------------------------------------

const RETRYABLE = new Set(["timeout", "error"]);
const STATUS_TEXT = {
  timeout: (p, d) => `${p} did not answer in time${d}.`,
  error: (p, d) => `${p} could not be reached${d}.`,
  quota_exhausted: (p, d) =>
    `${p} has used up its searches for this month${d}, so its options are missing.`,
  budget_spent: (p, d) =>
    `${p} has reached this site's monthly limit${d}, so demo data is shown instead.`,
  no_coverage: (p, d) => `${p} does not cover this route${d}.`,
  not_published: (p, d, until) =>
    `${p} has published its timetable only until ${until ? formatDay(until) : "a closer date"}${d}. ` +
    "Search an earlier date to see its options.",
  no_results: (p, d) => `${p} found no options${d}.`,
};

/** [{provider, status, directions}] for every status but "ok", one entry per provider
 * and status, in the order the API gave them. */
function problems(statuses) {
  const grouped = new Map();
  for (const { provider, direction, status, until } of statuses ?? []) {
    if (status === "ok" || !STATUS_TEXT[status]) continue;
    const key = `${provider}\u0000${status}`;
    if (!grouped.has(key)) grouped.set(key, { provider, status, until, directions: [] });
    grouped.get(key).directions.push(direction);
  }
  return [...grouped.values()];
}

function directionText(directions, roundTrip) {
  // Said only when one direction of a round trip is affected.
  if (!roundTrip || directions.length !== 1) return "";
  return directions[0] === "return" ? " for the return" : " for the outbound";
}

function renderProviderStatus(result, fromStorage) {
  const list = problems(result.providers);
  $("#provider-status").hidden = list.length === 0;
  const roundTrip = result.search.trip_type === "round_trip";
  $("#provider-status-list").replaceChildren(
    ...list.map(({ provider, status, until, directions }) => {
      const item = el("li", `status-${status}`);
      const text = STATUS_TEXT[status](provider, directionText(directions, roundTrip), until);
      item.append(el("span", "", text));
      if (RETRYABLE.has(status)) {
        const retry = el("button", "secondary retry", "Try again");
        retry.type = "button";
        retry.setAttribute("aria-label", `Ask ${provider} again`);
        retry.addEventListener("click", () => retrySearch(retry, result, fromStorage));
        item.append(retry);
      }
      return item;
    }),
  );
  return list;
}

function retrySearch(button, result, fromStorage) {
  // whileBusy ignores clicks while the request is on its way: no duplicate requests.
  whileBusy(button, "Asking…", async () => {
    $("#retry-message").textContent = "";
    try {
      const updated = await api(`/api/searches/${result.search_id}/retry`, { method: "POST" });
      const added = updated.options.length - result.options.length;
      const stillFailing = problems(updated.providers).some((p) => RETRYABLE.has(p.status));
      sessionStorage.setItem(
        RETRY_NOTICE_KEY,
        added > 0
          ? `Asked again: ${plural(added, "new option", "new options")} added.`
          : stillFailing
            ? "Asked again, but the source still did not answer. Try again later."
            : "Asked again: no new options.",
      );
      if (fromStorage) sessionStorage.setItem(LAST_SEARCH_KEY, JSON.stringify(updated));
      // The simplest way to show the new options everywhere: draw the page again.
      window.location.reload();
    } catch (error) {
      $("#retry-message").textContent = error.message;
    }
  });
}

function showRetryNotice() {
  const notice = sessionStorage.getItem(RETRY_NOTICE_KEY);
  if (!notice) return;
  sessionStorage.removeItem(RETRY_NOTICE_KEY);
  const alert = $("#page-alert");
  alert.className = "alert success";
  alert.textContent = notice;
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

/** {result, fromStorage} for the search to show, or null when there is none.
 * Throws ApiError when the API says no. */
async function loadResult() {
  const id = new URLSearchParams(window.location.search).get("id");
  if (id !== null) return { result: await api(`/api/searches/${encodeURIComponent(id)}`), fromStorage: false };
  const stored = sessionStorage.getItem(LAST_SEARCH_KEY);
  if (!stored) return null;
  try {
    const result = JSON.parse(stored);
    // Older or broken entries are ignored rather than shown half.
    return result?.search && Array.isArray(result.options) ? { result, fromStorage: true } : null;
  } catch {
    return null;
  }
}

const ERROR_TEXT = {
  401: "Log in to see this saved search.",
  404: "This search does not exist or belongs to another account.",
};

async function main() {
  let loaded;
  // City names for the summary; the ids are shown if the list cannot be loaded.
  const cityNames = api("/api/cities")
    .then((cities) => Object.fromEntries(cities.map((c) => [c.id, c.name])))
    .catch(() => ({}));
  try {
    loaded = await loadResult();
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

  if (!loaded) {
    showEmpty("No search yet", "Search for a trip to see the options here.", "Search trips");
    $("#empty-link").href = "/";
    return;
  }

  const { result, fromStorage } = loaded;
  renderSummary(result.search, await cityNames);
  setupSave(result, fromStorage);
  showRetryNotice();
  const failing = renderProviderStatus(result, fromStorage).some((p) => RETRYABLE.has(p.status));
  if (result.options.length === 0) {
    showEmpty(
      "No options found",
      failing
        ? "Some sources did not answer. Try them again above, or change the search."
        : "No flights, coaches or trains were found for this trip. Try another date or route.",
      "Change search",
    );
    return;
  }
  setupAssistant(result, fromStorage);
  const travellers = travellerCount(result.search);
  const options = result.options.map((option) => ({
    ...option,
    group: groupPrice(option, travellers),
  }));
  const demo = options.filter((option) => option.is_demo).length;
  $("#demo-banner").hidden = demo === 0;
  // Real providers replace the demo one mode at a time, so a search can mix both.
  $("#demo-banner-text").textContent = demo === options.length
    ? "These options are invented for the demo. Prices and times are not real."
    : "Options marked Demo data are invented for the demo. The others are real quotes.";
  $("#train-attribution").hidden = !options.some((option) => option.provider === "Transitous");
  const roundTrip = result.search.trip_type === "round_trip";
  if (!roundTrip) renderCheapest(options, travellers);
  $("#results").hidden = false;
  renderResults(options, travellers, roundTrip);
}

main();
