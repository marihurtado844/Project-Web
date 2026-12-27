// Formatting shared by the pages that show searches (results, My searches).

// Every city is in Spain or Germany, which share this time zone (see TRIP_TIMEZONE).
export const TIME_ZONE = "Europe/Madrid";
export const LOCALE = "en-GB";

const dayFormat = new Intl.DateTimeFormat(LOCALE, {
  weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: TIME_ZONE,
});

export function plural(count, one, many) {
  return `${count} ${count === 1 ? one : many}`;
}

/** A plain date from the API ("2027-02-10") shown as "Wed, 10 Feb 2027". */
export function formatDay(isoDate) {
  // Noon UTC is the same calendar day in Europe, whatever the season.
  return dayFormat.format(new Date(`${isoDate}T12:00:00Z`));
}

/** "2 adults, 1 child". */
export function travellersText(search) {
  const parts = [plural(search.adults, "adult", "adults")];
  if (search.children) parts.push(plural(search.children, "child", "children"));
  if (search.infants) parts.push(plural(search.infants, "infant", "infants"));
  return parts.join(", ");
}

export function isRoundTrip(search) {
  return search.trip_type === "round_trip";
}

/** "Zaragoza → Munich", or "Zaragoza ⇄ Munich" for a round trip. */
export function routeText(search, cityNames) {
  const name = (id) => cityNames[id] ?? id;
  const arrow = isRoundTrip(search) ? "⇄" : "→";
  return `${name(search.origin_city)} ${arrow} ${name(search.destination_city)}`;
}

/** "Wed, 10 Feb 2027", or "Wed, 10 Feb 2027 – Wed, 17 Feb 2027" for a round trip. */
export function datesText(search) {
  const departure = formatDay(search.departure_date);
  return isRoundTrip(search) ? `${departure} – ${formatDay(search.return_date)}` : departure;
}

export function tripTypeText(search) {
  return isRoundTrip(search) ? "Round trip" : "One way";
}
