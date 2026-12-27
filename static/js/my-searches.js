// My searches: every search the signed-in user ran, newest first. Each one opens the
// results page with its saved options. Visitors go to the login page and come back here.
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
  li.append(link);
  return li;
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

  const cityNames = api("/api/cities")
    .then((cities) => Object.fromEntries(cities.map((city) => [city.id, city.name])))
    .catch(() => ({})); // The ids are shown if the list cannot be loaded.
  let searches;
  try {
    searches = await api("/api/searches");
  } catch (error) {
    $("#loading").hidden = true;
    // The session may have ended since the page loaded.
    if (error.status === 401) goToLogin();
    else showError(error.message);
    return;
  }
  $("#loading").hidden = true;

  if (searches.length === 0) {
    $("#empty").hidden = false;
    return;
  }
  const names = await cityNames;
  $("#history-count").textContent = `${plural(searches.length, "search", "searches")}, newest first.`;
  $("#history-list").replaceChildren(...searches.map((search) => item(search, names)));
  $("#history").hidden = false;
}

main();
