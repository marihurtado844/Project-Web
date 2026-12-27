// The search form on the home page. Public: no account is needed to search.
import { api, formErrors, whileBusy } from "./api.js";
import { currentUser } from "./nav.js";

const form = document.querySelector("#search-form");
const alert = document.querySelector("#page-alert");
const errors = formErrors(form, alert);
const submit = form.querySelector("button[type=submit]");

// Mirrors MAX_TRAVELLERS in app/schemas.py; the API checks it again.
const MAX_TRAVELLERS = 9;

currentUser.catch((error) => errors.showAlert(error.message));

/** Removes one field's error once the visitor changes that field. */
function clearFieldError(id) {
  const control = form.querySelector(`#${id}`);
  control?.removeAttribute("aria-invalid");
  const message = form.querySelector(`#${id}-error`);
  if (message) message.textContent = "";
}
form.addEventListener("input", (event) => clearFieldError(event.target.id));
form.addEventListener("change", (event) => clearFieldError(event.target.id));

// ---------------------------------------------------------------------------
// City autocomplete: the ARIA combobox pattern with a listbox popup.
// The input shows the city name; the chosen city id is kept in input.dataset.cityId.
// ---------------------------------------------------------------------------

let cities = [];

/** Lower case without accents, so "koln" or "munchen" style typing still matches. */
function fold(text) {
  return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
}

const COUNTRY = { ES: "Spain", DE: "Germany" };

function combobox(input) {
  const list = document.querySelector(`#${input.getAttribute("aria-controls")}`);
  let matches = [];
  let active = -1;

  function choose(city) {
    input.value = city.name;
    input.dataset.cityId = city.id;
    clearFieldError(input.id);
    showMap();
    close();
  }

  function close() {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  }

  function highlight(index) {
    active = index;
    for (const [i, item] of [...list.children].entries()) {
      item.setAttribute("aria-selected", String(i === index));
    }
    if (index >= 0) {
      const item = list.children[index];
      input.setAttribute("aria-activedescendant", item.id);
      item.scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function open() {
    const query = fold(input.value);
    // Names that start with the text first, then names that contain it.
    matches = cities
      .filter((city) => fold(city.name).includes(query))
      .sort((a, b) => fold(b.name).startsWith(query) - fold(a.name).startsWith(query));
    list.replaceChildren(
      ...matches.map((city, i) => {
        const item = document.createElement("li");
        item.id = `${list.id}-${city.id}`;
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", "false");
        item.textContent = city.name;
        const country = document.createElement("span");
        country.className = "hint";
        country.textContent = ` ${COUNTRY[city.country] ?? city.country}`;
        item.append(country);
        // mousedown, not click: it runs before the input loses focus.
        item.addEventListener("mousedown", (event) => {
          event.preventDefault();
          choose(matches[i]);
        });
        return item;
      }),
    );
    if (matches.length === 0) {
      const empty = document.createElement("li");
      empty.className = "combo-empty";
      empty.textContent = "No matching city. Choose one from the list.";
      list.replaceChildren(empty);
    }
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    highlight(-1);
  }

  input.addEventListener("input", () => {
    delete input.dataset.cityId;
    showMap();
    open();
  });
  input.addEventListener("focus", () => {
    if (!input.dataset.cityId) open();
  });
  input.addEventListener("click", open);
  input.addEventListener("blur", () => {
    // Typing a full name without picking it from the list still counts.
    if (!input.dataset.cityId) {
      const exact = cities.find((city) => fold(city.name) === fold(input.value));
      if (exact) choose(exact);
    }
    close();
  });
  input.addEventListener("keydown", (event) => {
    const isOpen = !list.hidden && matches.length > 0;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (list.hidden) open();
      if (matches.length) highlight((active + 1) % matches.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (list.hidden) open();
      if (matches.length) highlight(active <= 0 ? matches.length - 1 : active - 1);
    } else if (event.key === "Enter" && isOpen && active >= 0) {
      event.preventDefault(); // Pick the city instead of submitting the form.
      choose(matches[active]);
    } else if (event.key === "Escape" && !list.hidden) {
      event.preventDefault();
      close();
    } else if (event.key === "Tab" && isOpen && active >= 0) {
      choose(matches[active]);
    }
  });
}

const origin = form.querySelector("#origin");
const destination = form.querySelector("#destination");
combobox(origin);
combobox(destination);

const citiesLoaded = api("/api/cities")
  .then((list) => {
    cities = list;
  })
  .catch((error) => errors.showAlert(error.message));

/** Sets a city field from a city id; an unknown id leaves the field empty. */
function setCity(input, id) {
  const city = cities.find((c) => c.id === id);
  input.value = city?.name ?? "";
  if (city) input.dataset.cityId = city.id;
  else delete input.dataset.cityId;
}

// The swap button: the destination becomes the origin and the other way round.
form.querySelector("#swap").addEventListener("click", () => {
  const from = { value: origin.value, cityId: origin.dataset.cityId };
  const put = (input, { value, cityId }) => {
    input.value = value;
    if (cityId) input.dataset.cityId = cityId;
    else delete input.dataset.cityId;
    clearFieldError(input.id);
  };
  put(origin, { value: destination.value, cityId: destination.dataset.cityId });
  put(destination, from);
  showMap();
});

// The route map in the hero is decorative (aria-hidden). Each dot shows the city
// chosen in that country, or the country's name while none is chosen.
const mapLabels = {
  ES: { element: document.querySelector("#map-origin"), country: "Spain" },
  DE: { element: document.querySelector("#map-destination"), country: "Germany" },
};

function showMap() {
  const chosen = {};
  for (const input of [origin, destination]) {
    const city = cities.find((c) => c.id === input.dataset.cityId);
    if (city) chosen[city.country] ??= city.name;
  }
  for (const [code, { element, country }] of Object.entries(mapLabels)) {
    if (element) element.textContent = (chosen[code] ?? country).toUpperCase();
  }
}

// ---------------------------------------------------------------------------
// Trip type and dates
// ---------------------------------------------------------------------------

const departure = form.querySelector("#departure");
const returnDate = form.querySelector("#return");
const returnField = form.querySelector("#return-field");

/** Today as YYYY-MM-DD in the visitor's own time zone. */
function today() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function tripType() {
  return form.querySelector("input[name=trip_type]:checked").value;
}

function showTripType() {
  const oneWay = tripType() !== "round_trip";
  returnField.hidden = oneWay;
  form.classList.toggle("one-way", oneWay);
}

for (const radio of form.querySelectorAll("input[name=trip_type]")) {
  radio.addEventListener("change", showTripType);
}
departure.min = today();
returnDate.min = today();
departure.addEventListener("change", () => {
  // The return cannot be before the departure; the date picker follows.
  returnDate.min = departure.value || today();
});
showTripType();

// ---------------------------------------------------------------------------
// Travellers: a button that opens a panel with three steppers.
// The limits match the API: at least 1 adult, infants <= adults, at most 9 in total.
// ---------------------------------------------------------------------------

const travellers = { adults: 1, children: 0, infants: 0 };
const travellersButton = form.querySelector("#travellers-button");
const travellersPanel = form.querySelector("#travellers-panel");

function plural(count, one, many) {
  return `${count} ${count === 1 ? one : many}`;
}

function canStep(kind, step) {
  const next = { ...travellers, [kind]: travellers[kind] + step };
  const total = next.adults + next.children + next.infants;
  return (
    next.adults >= 1 && next.children >= 0 && next.infants >= 0 &&
    next.infants <= next.adults && total <= MAX_TRAVELLERS
  );
}

function renderTravellers() {
  for (const stepper of travellersPanel.querySelectorAll(".stepper")) {
    const kind = stepper.dataset.kind;
    stepper.querySelector("output").textContent = travellers[kind];
    for (const button of stepper.querySelectorAll(".step")) {
      // aria-disabled, not disabled: a disabled button would drop the keyboard focus.
      button.setAttribute("aria-disabled", String(!canStep(kind, Number(button.dataset.step))));
    }
  }
  const parts = [plural(travellers.adults, "adult", "adults")];
  if (travellers.children) parts.push(plural(travellers.children, "child", "children"));
  if (travellers.infants) parts.push(plural(travellers.infants, "infant", "infants"));
  form.querySelector("#travellers-value").textContent = parts.join(", ");
}

function setPanel(open) {
  travellersPanel.hidden = !open;
  travellersButton.setAttribute("aria-expanded", String(open));
}

travellersButton.addEventListener("click", () => setPanel(travellersPanel.hidden));
form.querySelector("#travellers-done").addEventListener("click", () => {
  setPanel(false);
  travellersButton.focus();
});
travellersPanel.addEventListener("click", (event) => {
  const button = event.target.closest(".step");
  if (!button || button.getAttribute("aria-disabled") === "true") return;
  const kind = button.closest(".stepper").dataset.kind;
  travellers[kind] += Number(button.dataset.step);
  clearFieldError("travellers-button");
  renderTravellers();
});
travellersPanel.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    event.preventDefault();
    setPanel(false);
    travellersButton.focus();
  }
});
// Close the panel when the focus or a click leaves it.
document.addEventListener("click", (event) => {
  if (!event.target.closest(".travellers")) setPanel(false);
});
form.addEventListener("focusin", (event) => {
  if (!event.target.closest(".travellers")) setPanel(false);
});
renderTravellers();

// ---------------------------------------------------------------------------
// Prefill: the results page links back here with the search in the query
// ("Edit search"). Values that do not fit the form are left out.
// ---------------------------------------------------------------------------

async function prefill() {
  const params = new URLSearchParams(window.location.search);
  if (![...params.keys()].length) return;
  const isDate = (value) => /^\d{4}-\d{2}-\d{2}$/.test(value ?? "");

  const type = params.get("trip_type");
  if (type === "one_way" || type === "round_trip") {
    form.querySelector(`input[name=trip_type][value=${type}]`).checked = true;
    showTripType();
  }
  if (isDate(params.get("departure"))) {
    departure.value = params.get("departure");
    returnDate.min = departure.value;
  }
  if (isDate(params.get("return"))) returnDate.value = params.get("return");

  const count = (name, fallback) => {
    const value = Number(params.get(name) ?? fallback);
    return Number.isInteger(value) ? value : NaN;
  };
  const group = { adults: count("adults", 1), children: count("children", 0), infants: count("infants", 0) };
  const total = group.adults + group.children + group.infants;
  if (group.adults >= 1 && group.children >= 0 && group.infants >= 0 &&
      group.infants <= group.adults && total <= MAX_TRAVELLERS) {
    Object.assign(travellers, group);
    renderTravellers();
  }

  await citiesLoaded;
  if (params.has("origin")) setCity(origin, params.get("origin"));
  if (params.has("destination")) setCity(destination, params.get("destination"));
  showMap();
}
prefill();

// ---------------------------------------------------------------------------
// Submit
// ---------------------------------------------------------------------------

/** API field name -> id of the form control that shows its error ("" = the alert). */
const FIELDS = {
  origin_city: "origin",
  destination_city: "destination",
  departure_date: "departure",
  return_date: "return",
  trip_type: "", // The radios cannot be wrong; shown with the general message if it happens.
  adults: "travellers-button",
  children: "travellers-button",
  infants: "travellers-button",
};

/**
 * The API joins its problems in one message: "return_date: The return date must be ....
 * destination_city: ...". Split it back into one message per field of this form.
 * Problems that name no field of the form are returned under "".
 */
function splitApiMessage(message) {
  const names = Object.keys(FIELDS).join("|");
  const pattern = new RegExp(`(?:^|\\s)(${names}): `, "g");
  const marks = [...message.matchAll(pattern)];
  const problems = {};
  const lead = message.slice(0, marks[0]?.index ?? message.length).trim();
  if (lead) problems[""] = lead;
  const add = (id, text) => {
    // Two problems for the same place (e.g. adults and infants) are shown together.
    if (text) problems[id] = [problems[id], text].filter(Boolean).join(" ");
  };
  marks.forEach((mark, i) => {
    const start = mark.index + mark[0].length;
    const end = marks[i + 1]?.index ?? message.length;
    const text = message.slice(start, end).trim();
    // Each field problem is one sentence. What follows it, up to the next field, is a
    // problem with no field (such as the group size), so it goes to the alert.
    const cut = text.search(/\.\s/);
    add(FIELDS[mark[1]], cut === -1 ? text : text.slice(0, cut + 1));
    add("", cut === -1 ? "" : text.slice(cut + 1).trim());
  });
  return problems;
}

/** The same rules as the API, checked first so the visitor gets an answer at once. */
function check(body) {
  const problems = {};
  if (!body.origin_city) problems.origin = "Choose a city from the list.";
  if (!body.destination_city) problems.destination = "Choose a city from the list.";
  else if (body.destination_city === body.origin_city) {
    problems.destination = "The destination must be different from the origin.";
  }
  if (!body.departure_date) problems.departure = "Choose a departure date.";
  else if (body.departure_date < today()) {
    problems.departure = "The departure date must be today or later.";
  }
  if (body.trip_type === "round_trip") {
    if (!body.return_date) problems.return = "Choose a return date.";
    else if (body.departure_date && body.return_date < body.departure_date) {
      problems.return = "The return date must be on or after the departure date.";
    }
  }
  return problems;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  errors.clear();
  setPanel(false);

  const roundTrip = tripType() === "round_trip";
  const body = {
    origin_city: origin.dataset.cityId ?? "",
    destination_city: destination.dataset.cityId ?? "",
    trip_type: tripType(),
    departure_date: departure.value,
    return_date: roundTrip ? returnDate.value : null,
    ...travellers,
  };

  const problems = check(body);
  if (Object.keys(problems).length > 0) {
    errors.showFieldErrors(problems);
    return;
  }

  whileBusy(submit, "Searching…", async () => {
    try {
      const result = await api("/api/searches", { method: "POST", body });
      // The results page shows it without asking the API again.
      sessionStorage.setItem("lastSearch", JSON.stringify(result));
      window.location.assign("/results");
    } catch (error) {
      if (error.code !== "validation_error") {
        errors.showAlert(error.message);
        return;
      }
      const { "": general, ...byField } = splitApiMessage(error.message);
      if (Object.keys(byField).length > 0) {
        errors.showFieldErrors(byField);
        // Replaces the "Please fix ..." alert, so both are said.
        if (general) errors.showAlert(`${general} Please also fix the fields marked below.`);
      } else {
        errors.showAlert(error.message);
      }
    }
  });
});
