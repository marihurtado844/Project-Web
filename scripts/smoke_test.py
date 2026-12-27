"""Smoke test of the search flow on a running app, such as the public URL after a deploy.

    python scripts/smoke_test.py https://project-web-ansc.onrender.com

Steps (validation test 8 in docs/validation.md): search signed out, register, log in,
search a round trip again, mark it as a favourite and find it in My searches (the API and
the page). The signed-out search must not appear there. Then log out and back in, and check
that a second account cannot see or change the first account's search. Uses only the
standard library, so it runs without the project's virtualenv.

It creates two real accounts (smoke-...@example.com and smoke-other-...@example.com) and
two searches in that app's database, and uses two searches of this machine's hourly limit.
"""

import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from http.cookiejar import CookieJar
from typing import Any

TIMEOUT = 60  # seconds; a Render free instance can take ~50 s to wake up.


class SmokeTestFailed(Exception):
    pass


class Client:
    """A tiny HTTP client that keeps the session cookie, like a browser."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def request(self, method: str, path: str, body: Any = None) -> tuple[int, Any, str]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=TIMEOUT) as response:
                status, raw, kind = response.status, response.read(), response.headers.get_content_type()
        except urllib.error.HTTPError as error:
            status, raw, kind = error.code, error.read(), error.headers.get_content_type()
        text = raw.decode("utf-8", "replace")
        payload = json.loads(text) if kind == "application/json" and text else None
        return status, payload, text


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeTestFailed(message)


def expect(client: Client, method: str, path: str, status: int, body: Any = None) -> Any:
    got, payload, text = client.request(method, path, body)
    check(got == status, f"{method} {path}: expected {status}, got {got}: {text[:300]}")
    return payload


def run(base_url: str, log=print) -> None:  # noqa: ANN001
    """Runs every step; raises SmokeTestFailed at the first one that fails."""
    client = Client(base_url)
    trip = {
        "origin_city": "zaragoza",
        "destination_city": "munich",
        "trip_type": "round_trip",
        "departure_date": (date.today() + timedelta(days=30)).isoformat(),
        "return_date": (date.today() + timedelta(days=37)).isoformat(),
        "adults": 2,
        "children": 1,
        "infants": 1,
    }

    def step(text: str) -> None:
        log(f"- {text}")

    health = expect(client, "GET", "/api/health", 200)
    check(health == {"status": "ok"}, f"health: {health}")
    step("health check: ok")

    page = expect(client, "GET", "/", 200)
    check(page is None, "home page did not return HTML")
    cities = {city["id"] for city in expect(client, "GET", "/api/cities", 200)}
    check({"zaragoza", "munich"} <= cities, "the city list lacks Zaragoza or Munich")
    step("home page and city list: ok")

    anonymous = expect(client, "POST", "/api/searches", 201, trip)
    directions = {option["direction"] for option in anonymous["options"]}
    check(anonymous["search"]["adults"] == 2 and anonymous["search"]["infants"] == 1,
          f"the travellers were not kept: {anonymous['search']}")
    check(directions <= {"outbound", "return"}, f"unexpected directions: {directions}")
    step(f"signed-out search #{anonymous['search_id']}: {len(anonymous['options'])} options")

    expect(client, "GET", "/api/searches", 401)
    expect(client, "PATCH", f"/api/searches/{anonymous['search_id']}", 401, {"is_saved": True})
    step("signed out: no history and no favourites (401)")

    account = {"email": f"smoke-{int(time.time())}-{secrets.token_hex(3)}@example.com",
               "password": secrets.token_urlsafe(18)}
    expect(client, "POST", "/api/auth/register", 201, account)
    expect(client, "POST", "/api/auth/login", 200, account)
    me = expect(client, "GET", "/api/auth/me", 200)
    check(me["email"] == account["email"], f"logged in as {me.get('email')}")
    step(f"registered and logged in as {account['email']}")

    check(expect(client, "GET", "/api/searches", 200) == [],
          "a new account's history is not empty: the signed-out search was added to it")
    expect(client, "GET", f"/api/searches/{anonymous['search_id']}", 404)
    step("the signed-out search is in no history (404)")

    mine = expect(client, "POST", "/api/searches", 201, trip)
    search_id = mine["search_id"]
    check(mine["search"]["is_saved"] is False, "a new search is already a favourite")
    step(f"signed-in search #{search_id}: {len(mine['options'])} options")

    saved = expect(client, "PATCH", f"/api/searches/{search_id}", 200, {"is_saved": True})
    check(saved["is_saved"] is True, "PATCH did not mark the favourite")
    step("marked as a favourite")

    history = expect(client, "GET", "/api/searches", 200)
    favourites = expect(client, "GET", "/api/searches?saved=true", 200)
    check([s["id"] for s in history] == [search_id], f"history: {[s['id'] for s in history]}")
    check([s["id"] for s in favourites] == [search_id], f"favourites: {[s['id'] for s in favourites]}")
    check(expect(client, "GET", f"/api/searches/{search_id}", 200)["search"]["is_saved"] is True,
          "the saved search is not a favourite when read again")
    for path in ("/my-searches", f"/results?id={search_id}"):
        expect(client, "GET", path, 200)
    step("found in My searches, in the history and the favourites")

    expect(client, "POST", "/api/auth/logout", 204)
    expect(client, "GET", "/api/searches", 401)
    expect(client, "POST", "/api/auth/login", 200, account)
    favourites = expect(client, "GET", "/api/searches?saved=true", 200)
    check([s["id"] for s in favourites] == [search_id], "the favourite is gone after logging in again")
    step("logged out and back in: the favourite is still there")

    other = {"email": account["email"].replace("smoke-", "smoke-other-"),
             "password": secrets.token_urlsafe(18)}
    expect(client, "POST", "/api/auth/logout", 204)
    expect(client, "POST", "/api/auth/register", 201, other)
    expect(client, "POST", "/api/auth/login", 200, other)
    check(expect(client, "GET", "/api/searches", 200) == [], "a second account sees searches")
    expect(client, "GET", f"/api/searches/{search_id}", 404)
    expect(client, "PATCH", f"/api/searches/{search_id}", 404, {"is_saved": False})
    step(f"a second account ({other['email']}) cannot see or change the first one's search (404)")

    expect(client, "POST", "/api/auth/logout", 204)
    step("logged out")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("base_url", help="e.g. https://project-web-ansc.onrender.com")
    args = parser.parse_args()
    print(f"Smoke test of {args.base_url}")
    try:
        run(args.base_url)
    except SmokeTestFailed as error:
        print(f"FAILED: {error}")
        return 1
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"FAILED: cannot reach {args.base_url}: {error}")
        return 1
    print("PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
