from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient


class FormParser(HTMLParser):
    """Collects the bits of a page the accessibility criteria talk about."""

    def __init__(self) -> None:
        super().__init__()
        self.label_for: set[str] = set()
        self.inputs: dict[str, dict[str, str | None]] = {}
        self.buttons: list[dict[str, str | None]] = []
        self.live_regions: list[dict[str, str | None]] = []
        self.html_lang: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "html":
            self.html_lang = a.get("lang")
        elif tag == "label" and a.get("for"):
            self.label_for.add(a["for"])
        elif tag == "input":
            self.inputs[a["id"]] = a
        elif tag == "button":
            self.buttons.append(a)
        if "aria-live" in a:
            self.live_regions.append(a)


def parse(client: TestClient, path: str) -> FormParser:
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    parser = FormParser()
    parser.feed(response.text)
    return parser


@pytest.mark.parametrize(
    ("path", "fields"),
    [
        ("/register", {"email": "email", "password": "password", "confirm": "password"}),
        ("/login", {"email": "email", "password": "password"}),
    ],
)
def test_auth_pages_have_labelled_fields_a_button_and_a_live_region(
    client: TestClient, path: str, fields: dict[str, str]
) -> None:
    page = parse(client, path)

    assert page.html_lang == "en"
    assert set(page.inputs) == set(fields)
    for field_id, field_type in fields.items():
        assert page.inputs[field_id]["type"] == field_type
        assert field_id in page.label_for, f"<input id={field_id}> has no <label for>"
        assert page.inputs[field_id].get("autocomplete")
    assert any(b.get("type") == "submit" for b in page.buttons)
    assert any(r.get("aria-live") == "polite" for r in page.live_regions)


@pytest.mark.parametrize("path", ["/", "/my-searches", "/results"])
def test_page_is_served_and_has_a_live_region(client: TestClient, path: str) -> None:
    page = parse(client, path)

    assert any(r.get("aria-live") == "polite" for r in page.live_regions)


@pytest.mark.parametrize("path", ["/", "/my-searches", "/results", "/login", "/register"])
def test_every_page_has_the_navigation_bar(client: TestClient, path: str) -> None:
    html = client.get(path).text

    assert '<nav class="site-nav" aria-label="Account">' in html
    for link in ('href="/login"', 'href="/register"', 'href="/my-searches"', 'id="logout"'):
        assert link in html, (path, link)
    assert '<script type="module" src="/static/js/nav.js"></script>' in html


def test_home_page_does_not_send_visitors_to_login(client: TestClient) -> None:
    # Only My searches redirects; the home page must work without an account.
    assert "goToLogin" not in client.get("/static/js/home.js").text
    assert "goToLogin()" in client.get("/static/js/my-searches.js").text


@pytest.mark.parametrize(
    "asset",
    ["/static/css/style.css", "/static/js/api.js", "/static/js/login.js",
     "/static/js/register.js", "/static/js/home.js", "/static/js/nav.js",
     "/static/js/my-searches.js", "/static/js/results.js", "/static/js/format.js"],
)
def test_static_assets_are_served(client: TestClient, asset: str) -> None:
    assert client.get(asset).status_code == 200


def test_fetch_sends_the_session_cookie(client: TestClient) -> None:
    assert 'credentials: "same-origin"' in client.get("/static/js/api.js").text


def test_css_has_visible_focus_styles(client: TestClient) -> None:
    assert ":focus-visible" in client.get("/static/css/style.css").text


def test_pages_are_not_in_the_api_docs(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert not {"/", "/my-searches", "/results", "/login", "/register"} & set(paths)


def test_search_form_has_a_label_for_every_field(client: TestClient) -> None:
    page = parse(client, "/")

    assert set(page.inputs) == {"trip-round", "trip-one-way", "origin", "destination",
                                "departure", "return"}
    for field_id in page.inputs:
        assert field_id in page.label_for, f"<input id={field_id}> has no <label for>"
    assert page.inputs["departure"]["type"] == page.inputs["return"]["type"] == "date"


def test_city_fields_are_comboboxes_with_a_list(client: TestClient) -> None:
    page = parse(client, "/")

    for field_id in ("origin", "destination"):
        field = page.inputs[field_id]
        assert field["role"] == "combobox"
        assert field["aria-controls"] == f"{field_id}-list"
        assert field["aria-expanded"] == "false"
        assert field["autocomplete"] == "off"


def test_travellers_dropdown_has_named_buttons(client: TestClient) -> None:
    page = parse(client, "/")
    names = {b.get("aria-label") for b in page.buttons}

    toggle = next(b for b in page.buttons if b.get("id") == "travellers-button")
    assert toggle["aria-expanded"] == "false"
    assert toggle["aria-controls"] == "travellers-panel"
    for kind in ("adults", "children", "infants"):
        assert {f"Fewer {kind}", f"More {kind}"} <= names


def test_home_has_a_swap_button_and_a_decorative_map(client: TestClient) -> None:
    page = parse(client, "/")
    html = client.get("/").text

    swap = next(b for b in page.buttons if b.get("id") == "swap")
    assert swap["type"] == "button"
    assert swap["aria-label"] == "Swap origin and destination"
    assert '<svg class="route-map" aria-hidden="true"' in html


def test_home_form_opens_the_results_page(client: TestClient) -> None:
    script = client.get("/static/js/home.js").text

    assert 'sessionStorage.setItem("lastSearch"' in script
    assert 'window.location.assign("/results")' in script
    # The results page's "Edit search" link fills the form in again.
    for name in ("origin", "destination", "trip_type", "departure", "return",
                 "adults", "children", "infants"):
        assert f'"{name}"' in script


def test_font_is_self_hosted(client: TestClient) -> None:
    # The CSP allows only 'self', so the font cannot come from a font service.
    css = client.get("/static/css/style.css").text
    font = client.get("/static/fonts/inter-latin.woff2")

    assert 'url("/static/fonts/inter-latin.woff2")' in css
    assert font.status_code == 200
    assert font.content[:4] == b"wOF2"
    assert "googleapis" not in css


def test_every_field_error_has_a_place_on_the_form(client: TestClient) -> None:
    # home.js shows the error of field X in #X-error, and links it with aria-describedby.
    html = client.get("/").text

    for control in ("origin", "destination", "departure", "return", "travellers-button"):
        assert f'id="{control}-error"' in html
        assert f'aria-describedby="{control}-error"' in html


def test_results_page_has_sort_tabs_and_an_edit_link(client: TestClient) -> None:
    html = client.get("/results").text
    page = parse(client, "/results")

    # The tabs are in the column template, cloned once per direction by results.js.
    assert '<template id="column-template">' in html
    assert 'role="tablist"' in html
    tabs = [b for b in page.buttons if b.get("role") == "tab"]
    assert [b["data-sort"] for b in tabs] == ["recommended", "cheapest", "fastest", "all"]
    # Only the selected tab is in the tab order; arrows move between the others.
    assert [b.get("tabindex") for b in tabs] == [None, "-1", "-1", "-1"]
    assert 'role="tabpanel"' in html
    assert 'id="edit-link"' in html


def test_results_page_has_a_sticky_pair_summary(client: TestClient) -> None:
    html = client.get("/results").text

    assert 'id="pair-summary"' in html
    # The combined total is announced when the chosen pair changes.
    assert 'id="pair-total" class="pair-total" aria-live="polite"' in html
    assert "position: sticky" in client.get("/static/css/style.css").text


def test_results_page_has_a_cheapest_banner(client: TestClient) -> None:
    html = client.get("/results").text

    assert 'id="cheapest-banner"' in html
    # Before the tabs, so it is read before the list.
    assert html.index('id="cheapest-banner"') < html.index('role="tablist"')


def test_my_searches_page_has_history_and_favourites_tabs(client: TestClient) -> None:
    html = client.get("/my-searches").text
    page = parse(client, "/my-searches")
    script = client.get("/static/js/my-searches.js").text

    tabs = [b for b in page.buttons if b.get("role") == "tab"]
    assert [b["data-list"] for b in tabs] == ["history", "favourites"]
    assert [b.get("tabindex") for b in tabs] == [None, "-1"]
    assert 'id="history-list"' in html
    assert 'id="empty"' in html
    assert '"/api/searches"' in script
    assert '"/api/searches?saved=true"' in script


def test_results_page_has_a_save_button(client: TestClient) -> None:
    page = parse(client, "/results")
    html = client.get("/results").text

    save = next(b for b in page.buttons if b.get("id") == "save-button")
    assert save["aria-pressed"] == "false"
    assert 'id="save-message" class="save-message" aria-live="polite"' in html


def test_results_cards_link_to_the_provider_safely(client: TestClient) -> None:
    script = client.get("/static/js/results.js").text

    assert "Buy at ${site}" in script
    assert "option.booking_site" in script
    assert 'rel = "noopener noreferrer"' in script
    assert "/^https:\\/\\//.test(option.booking_url" in script


def test_results_label_estimates_and_keep_them_out_of_the_comparison(client: TestClient) -> None:
    script = client.get("/static/js/results.js").text
    style = client.get("/static/css/style.css").text

    assert 'option.fare_basis === "estimated"' in script
    assert '"chip estimated", "Estimated"' in script
    assert "Not a quote, and left out of the price comparison." in script
    assert "comparable: false" in script  # an estimate is never comparable
    assert ".chip.estimated" in style


def test_demo_banner_says_when_only_some_options_are_demo(client: TestClient) -> None:
    assert 'id="demo-banner-text"' in client.get("/results").text
    assert "The others are real quotes." in client.get("/static/js/results.js").text


def test_results_page_shows_provider_status_with_retry(client: TestClient) -> None:
    html = client.get("/results").text
    script = client.get("/static/js/results.js").text

    assert 'id="provider-status"' in html and 'id="retry-message" class="retry-message" aria-live="polite"' in html
    assert "/retry`, { method: \"POST\" }" in script
    # Every status the API can give has a message; only timeout and error offer a retry.
    for status in ("timeout", "error", "quota_exhausted", "no_coverage", "no_results"):
        assert f"{status}: (p, d) =>" in script
    assert 'new Set(["timeout", "error"])' in script
    # A second click while the retry is on its way sends nothing.
    assert 'whileBusy(button, "Asking…"' in script


def test_results_page_says_until_when_a_timetable_is_published(client: TestClient) -> None:
    script = client.get("/static/js/results.js").text

    assert "not_published: (p, d, until) =>" in script
    assert "has published its timetable only until" in script


def test_results_page_mounts_the_react_placeholder(client: TestClient) -> None:
    html = client.get("/results").text

    assert '<div id="route-map"></div>' in html
    assert '<script type="module" src="/static/build/route-map.js"></script>' in html


@pytest.mark.parametrize("path", ["/", "/my-searches", "/login", "/register"])
def test_other_pages_do_not_load_the_react_bundle(client: TestClient, path: str) -> None:
    html = client.get(path).text

    assert "/static/build/" not in html
    assert 'id="route-map"' not in html


def test_a_timetable_option_without_a_price_sends_the_traveller_to_the_seller(client: TestClient) -> None:
    script = client.get("/static/js/results.js").text

    assert '"Price not available"' in script
    assert "Check the price at ${site} when you buy." in script


def test_results_recommend_the_easiest_train_and_coach_first(client: TestClient) -> None:
    script = client.get("/static/js/results.js").text

    assert 'el("span", "chip recommended", "Recommended")' in script
    assert "Number(b.recommended) - Number(a.recommended)" in script
    assert "a.stops - b.stops || a.duration_min - b.duration_min" in script


def test_the_stylesheet_takes_its_colours_and_shadows_from_tokens(client: TestClient) -> None:
    css = client.get("/static/css/style.css").text
    root_end = css.index("\n}\n", css.index(":root"))
    rules = css[root_end:]

    for token in ("--space-1", "--text-md", "--shadow-md", "--ok-ink", "--warn-ink", "--line-strong"):
        assert token in css[:root_end]
    # Below the tokens, the colours that several rules share are written once.
    for raw in ("#ffffff", "#d9dce1", "#eceef2", "#eff6ff", "rgb(0 0 0 / 12%)"):
        assert raw not in rules


@pytest.mark.parametrize("path", ["/", "/my-searches", "/results", "/login", "/register", "/sources"])
def test_every_page_has_a_footer_linking_to_the_data_sources(client: TestClient, path: str) -> None:
    html = client.get(path).text

    assert '<footer class="site-footer">' in html
    assert 'href="/sources"' in html


def test_the_data_sources_page_names_each_source_and_its_licence(client: TestClient) -> None:
    response = client.get("/sources")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text
    for name in ("Google Flights", "SerpApi", "FlixBus", "BlaBlaCar Bus", "Transitous", "OpenStreetMap contributors", "Groq"):
        assert name in html
    assert html.count("Open Database Licence (ODbL)") >= 2  # coaches and maps
    assert "https://www.openstreetmap.org/copyright" in html
    assert client.head("/sources").status_code == 200


def test_the_footer_links_open_in_a_safe_new_tab_when_they_leave_the_site(client: TestClient) -> None:
    for path in ("/", "/sources"):
        html = client.get(path).text
        footer = html[html.index('<footer class="site-footer">'):]
        assert 'target="_blank" rel="noopener noreferrer"' in footer
