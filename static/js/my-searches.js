// My searches: two tabs, History (every search of the signed-in user) and Favourites
// (the saved ones), newest first. Each search opens the results page with its saved
// options. Visitors go to the login page and come back here.
import { api } from "./api.js";
import {
  LOCALE, TIME_ZONE, datesText, routeText, travellersText, tripTypeText, plural,
} from "./format.js";
import { currentUser, goToLogin } from "./nav.js";

const $ = (selector) => document.querySelector(selector);

const searchedFormat = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  timeZone: TIME_ZONE,
});

function showError(message) {
  const alert = $("#page-alert");
  alert.className = "alert error";
  alert.textContent = message;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function item(search, cityNames) {
  const li = el("li");
  // The whole row is one link, so its name says everything: route, dates, travellers.
  const link = el("a", "history-item");
  link.href = `/results?id=${search.id}`;
  // The parts sit on separate lines; the hidden commas keep screen readers from running
  // them together ("Madrid ⇄ FrankfurtMon, 1 Mar").
  const pause = () => el("span", "visually-hidden", ", ");
  link.append(el("span", "history-route", routeText(search, cityNames)), pause());
  link.append(
    el("span", "history-details",
      `${datesText(search)} · ${travellersText(search)} · ${tripTypeText(search)}`),
    pause(),
  );
  const when = el("time", "history-when", `Searched ${searchedFormat.format(new Date(search.created_at))}`);
  when.dateTime = search.created_at;
  link.append(when);
  if (search.is_saved) {
    link.append(pause(), el("span", "chip saved", "★ Favourite"));
  }
  li.append(link);
  return li;
}

const LISTS = {
  history: {
    path: "/api/searches",
    count: (n) => `${plural(n, "search", "searches")}, newest first.`,
    emptyTitle: "No searches yet",
    emptyText: "Searches you make while logged in appear here, newest first.",
  },
  favourites: {
    path: "/api/searches?saved=true",
    count: (n) => `${plural(n, "favourite", "favourites")}, newest first.`,
    emptyTitle: "No favourites yet",
    emptyText: "Open a search and press Save search to keep it here.",
  },
};

let cityNames = {};
let loadId = 0;

/** Loads one list from the API and shows it in the panel. */
async function showList(name) {
  const list = LISTS[name];
  const thisLoad = ++loadId;
  $("#list-count").textContent = "Loading…";
  let searches;
  try {
    searches = await api(list.path);
  } catch (error) {
    if (thisLoad !== loadId) return;
    $("#list-count").textContent = "";
    // The session may have ended since the page loaded.
    if (error.status === 401) goToLogin();
    else showError(error.message);
    return;
  }
  // A quicker click on the other tab wins.
  if (thisLoad !== loadId) return;
  $("#history-list").replaceChildren(...searches.map((search) => item(search, cityNames)));
  $("#list-count").textContent = searches.length ? list.count(searches.length) : "";
  $("#empty-title").textContent = list.emptyTitle;
  $("#empty-text").textContent = list.emptyText;
  $("#empty").hidden = searches.length > 0;
}

/** History and Favourites tabs (ARIA tabs pattern, automatic activation). */
function setupTabs() {
  const tabs = [...document.querySelectorAll("[role=tab]")];
  const panel = $("#list-panel");

  function select(tab, focus) {
    for (const other of tabs) {
      const selected = other === tab;
      other.setAttribute("aria-selected", String(selected));
      other.tabIndex = selected ? 0 : -1;
    }
    panel.setAttribute("aria-labelledby", tab.id);
    // #favourites in the address opens that tab, so it can be linked and reloaded.
    const hash = tab.dataset.list === "favourites" ? "#favourites" : "";
    window.history.replaceState(null, "", window.location.pathname + window.location.search + hash);
    if (focus) tab.focus();
    showList(tab.dataset.list);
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
  const start = window.location.hash === "#favourites" ? tabs[1] : tabs[0];
  select(start, false);
}

async function main() {
  let user;
  try {
    user = await currentUser;
  } catch (error) {
    showError(error.message);
    return;
  }
  if (!user) {
    goToLogin();
    return;
  }
  $("#content").hidden = false;
  // City names for the routes; the ids are shown if the list cannot be loaded.
  cityNames = await api("/api/cities")
    .then((cities) => Object.fromEntries(cities.map((city) => [city.id, city.name])))
    .catch(() => ({}));
  $("#loading").hidden = true;
  $("#lists").hidden = false;
  setupTabs();
}

main();
