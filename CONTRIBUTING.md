# Contributing

## Adding a radio station

A station needs three things:
- a **feed module** that fetches one day of plays;
- an **entry** in `src/radio_spotify/stations.py`;
- **tests** that use a saved day of real data.

Everything else follows from the entry: ingesting, ranking, `--station`, the playlists and their
names, and the daily GitHub Actions run.

### 1. Find the station's play history

Most stations show a "recently played" or "playlist" page. Open it with your browser's developer
tools on the **Network** tab and look for the request that returns the song list, usually JSON or
JSONP. The existing stations are examples:

| Station | Source | History kept |
|---|---|---|
| 102.1 the Edge, Q107 | one JSONP file per day on S3: `CFNYFM_pl_YYYY-MM-DD.js` | about 9 days |
| Indie88 | `indie88.com/api/v1/music/broadcastHistory?day=N` (N = days ago) | about 30 days |
| CHUM 104.5 | iHeartRadio: `us.api.iheart.com/api/v3/live-meta/stream/6270/trackHistory` | about 7 days |

**Corus stations** (102.1 the Edge, Q107 and others) all share one feed. Find the station's call
sign on its music page, in URLs like `.../fm-playlist/results/CILQFM_pl.js`, then copy `q107.py`
with that call sign and skip to step 3.

**Bell Media stations** (CHUM 104.5 and others) use iHeartRadio. Find the station's iHeart id in
its site's HTML (`"stationId":"6270"` on CHUM's), then copy `chum.py` with that id and skip to
step 3.

Before writing any code, check:
- **Can you ask for a specific day?** A "last 20 songs" widget only works if something polls it
  all day, which this project doesn't do.
- **How far back does it go?** Try older and older days. The daily run has to fetch more often
  than that, and it backfills up to that far on its first run.
- **What does the time look like?** A Unix timestamp is easiest. A clock time like `06:06PM`
  needs the station's time zone and careful AM/PM handling; see `edge.parse_clock`.
- **What isn't a song?** Ads, station IDs, and show segments often appear as if they were songs
  (Indie88 has `INDIE SWAP-YES COMMERCIAL SPOT – MUSZZZZ`). Look at a few days of data for
  entries that repeat suspiciously often.
- **Are names cut off?** Indie88 cuts artist and title at 30 characters. The Spotify search
  already drops a cut-off last word at that length; other limits need a change in
  `spotify.TRUNCATED_AT`.

**If the source only shows recent songs** (a "last 50 songs" list, like Rock 95's), you can still
add it as long as each entry has a time: see "Stations that only show recent songs" below.

Feeds like these are unofficial. Fetch at most a few requests a day, and identify yourself with
the shared `User-Agent` from `common.make_session()`.

### 2. Write the feed module

Create `src/radio_spotify/<key>.py`. The only requirement is a `fetch_day` function:

```python
def fetch_day(session: requests.Session, day: date) -> list[Play] | None: ...
```

- `day` is a date in the **station's** time zone.
- Return that day's plays, in any order, with ads and station IDs removed.
- Return `None` if the source has no data for that day (for example, older than it keeps).
- Return `[]` if the day exists but is empty. Empty days are checked again on later runs, in case
  the station fills them in.
- Raise an exception if something is wrong: an unexpected response, or data for a different day.
  The run logs it, carries on with the other stations, and is marked as failed so you notice.

Keep parsing separate from fetching, so tests don't need the network. A template:

```python
"""Fetch <Station Name>'s play history.

Describe the source: URL, format, how many days it keeps, and anything odd about it.
"""

from __future__ import annotations

import logging
import re
from datetime import date

import requests

from .common import Play

log = logging.getLogger(__name__)

API_URL = "https://example.com/api/recently-played"

_NOT_SONG = re.compile(r"(?i)commercial|station id|^promo\b")


def is_song(artist: str, song: str) -> bool:
    return not (_NOT_SONG.search(artist) or _NOT_SONG.search(song))


def parse_day(payload: dict, day: date) -> list[Play]:
    """Turn one day's response into plays. No network, so it's easy to test."""
    if payload.get("date") != day.isoformat():
        raise ValueError(f"asked for {day} but got {payload.get('date')}")
    plays = []
    for entry in payload.get("songs", []):
        artist = (entry.get("artist") or "").strip()
        song = (entry.get("title") or "").strip()
        ts = entry.get("timestamp")  # unix seconds
        if not artist or not song or not ts:
            log.warning("skipping malformed entry on %s: %r", day, entry)
            continue
        if is_song(artist, song):
            plays.append(Play(int(ts), artist, song))
    return plays


def fetch_day(session: requests.Session, day: date) -> list[Play] | None:
    resp = session.get(API_URL, params={"date": day.isoformat()}, timeout=20)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return parse_day(resp.json(), day)
```

If the source only gives clock times, build each timestamp from `day` and the clock time in the
station's time zone, as `edge.parse_day` does: `datetime(day.year, day.month, day.day, hour,
minute, tzinfo=ZoneInfo("America/Vancouver"))`.

### 3. Register it

Add an entry to `STATIONS` in `src/radio_spotify/stations.py`:

```python
Station(
    key="example",  # short id: stored in the database, used with --station
    name="Example 99.9",  # playlist names: "Top 100 This Week on Example 99.9"
    feed=example,  # the module from step 2 (import it at the top)
    lookback_days=14,  # a few days more than the source keeps
    retention="about 10 days",  # for the "gap in history" warning
    feed_start=date(2027, 3, 1),  # first full day of data
    timezone="America/Vancouver",  # defaults to America/Toronto
)
```

`feed_start` controls three things:
- "All Time" counts plays from that day on.
- "All Time" first appears 90 days after it.
- The year playlist for that year is skipped, since it would only cover part of the year.

Set it to the first **full** day the source still has when you first run it.

`key` is stored with every play, so don't change it later.

### 4. Test it

- Save one real day of data, cut down to the fields you use, as `tests/fixtures/<key>_<date>.json`.
- Add `tests/test_<key>.py`. `tests/test_indie.py` is a good model. Check that:
  - the fixture parses to the right number of plays;
  - every timestamp falls inside that day in the station's time zone;
  - each kind of non-song entry is dropped, and real songs with similar words in them
    ("The Weather Station") are kept;
  - a response for a different day raises, and a missing day returns `None`.
- Tests must not use the network. `tests/test_cli.py` replaces every registered station's
  `fetch_day` automatically, so the command tests never reach your feed.

Then try it for real:

```sh
uv run pytest
uv run radio-spotify --db /tmp/test.db ingest --station example
uv run radio-spotify --db /tmp/test.db rank --station example -n 20
```

Look for leftover ads or station IDs near the top of the ranking. If you have Spotify set up,
`sync --dry-run --station example` shows how many songs match.

## Stations that only show recent songs

Rock 95's feed (`rock95.py`) only holds its last 50 songs, 3½ to 12 hours. Stations like that
are polled instead:

- The feed module has `fetch_recent(session) -> list[Play]`, which returns whatever the feed
  shows now, and a `fetch_day` that reads one day from the station's buffer with `buffer.load`.
- Its `Station` entry sets `polled=True`.
- `radio-spotify poll` (run every hour by `.github/workflows/poll.yml`) adds new songs to
  `buffers/<key>.jsonl`, kept for 14 days. The poll workflow keeps that file as `<key>.jsonl`
  on the `data` release, and the daily update downloads it before ingesting. Both workflows
  only handle `rock95.jsonl` so far, so add your station's file to them.
- Ingest keeps a polled station's day open for 2 days instead of 3 hours, so songs that a late
  poll adds to yesterday still get stored.
- The poll interval has to be comfortably shorter than what the feed holds, so a delayed or
  skipped scheduled run doesn't lose songs.

## Development

```sh
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run ty check
```

CI runs the same checks on Python 3.12 and 3.13.
