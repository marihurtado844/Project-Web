"""Validation test 1 (#49): does SerpApi Google Flights return a group total or a price per
person? Runs the same Zaragoza to Munich one-way search for three groups and saves each
raw answer in tests/fixtures/serpapi/ for the provider's tests.

    python3 scripts/serpapi_price_basis.py 2027-02-10

Uses 3 of the 250 monthly SerpApi searches (repeating it within an hour is free: SerpApi
serves its own cache). Reads SERPAPI_API_KEY from the environment or from .env, and never
prints it or writes it to a file.
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "serpapi"
# Zaragoza's and Munich's airports, as in app/cities.py.
ROUTE = {"departure_id": "ZAZ,BCN,MAD", "arrival_id": "MUC,FMM"}
GROUPS = {
    "1-adult": {"adults": 1},
    "3-adults": {"adults": 3},
    "1-adult-1-child-1-infant": {"adults": 1, "children": 1, "infants_on_lap": 1},
}


def api_key() -> str:
    key = os.environ.get("SERPAPI_API_KEY", "")
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "SERPAPI_API_KEY":
                key = value.strip().strip("'\"")
    if not key:
        sys.exit("SERPAPI_API_KEY is not set (environment or .env).")
    return key


def search(key: str, day: str, group: dict) -> dict:
    params = {"engine": "google_flights", "type": 2, "outbound_date": day, "currency": "EUR",
              "hl": "en", "gl": "es", **ROUTE, **group, "api_key": key}
    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response)


def main() -> None:
    day = sys.argv[1] if len(sys.argv) > 1 else "2027-02-10"
    key = api_key()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, group in GROUPS.items():
        answer = search(key, day, group)
        text = json.dumps(answer, indent=2, ensure_ascii=False)
        if key in text:
            sys.exit(f"{name}: the answer contains the API key; not saved.")
        path = OUT / f"zaz-muc-{day}-{name}.json"
        path.write_text(text + "\n")
        flights = answer.get("best_flights", []) + answer.get("other_flights", [])
        meta = answer.get("search_metadata", {})
        print(f"{name}: status={meta.get('status')} results={len(flights)} -> {path.relative_to(ROOT)}")
        if "error" in answer:
            print(f"  error: {answer['error']}")


if __name__ == "__main__":
    main()
