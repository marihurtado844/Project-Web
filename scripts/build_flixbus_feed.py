"""Downloads the FlixBus GTFS feed and writes the small file the app reads (#86).

    python scripts/build_flixbus_feed.py            # downloads the feed
    python scripts/build_flixbus_feed.py feed.zip   # uses a feed you already have

Run it from the repository root, then commit data/flixbus/. Needs only the standard library
and the app's own code; it is not run on Render.
"""

import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.providers.flixbus_feed import FEED_URL, build  # noqa: E402


def main() -> None:
    if len(sys.argv) > 1:
        source: Path | bytes = Path(sys.argv[1])
    else:
        print(f"Downloading {FEED_URL} (about 52 MB)...")
        with urllib.request.urlopen(FEED_URL, timeout=300) as response:  # noqa: S310
            source = response.read()
    info = build(source, ROOT / "data" / "flixbus")
    print("Written to data/flixbus/:")
    for key, value in info.items():
        print(f"  {key}: {value}")
    print("Commit the three files in data/flixbus/.")


if __name__ == "__main__":
    main()
