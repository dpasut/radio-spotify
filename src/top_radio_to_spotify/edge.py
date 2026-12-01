"""Fetch and parse 102.1 the Edge's daily play history.

edge.ca publishes one JSONP file per day on S3, for roughly the last nine days:
    plCallback({"songs": [{"artist": ..., "song": ..., "date": "11:57PM", ...}, ...]})
Entries are newest first and the clock time is Toronto local time.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

log = logging.getLogger(__name__)

STATION = "edge"
CALLSIGN = "CFNYFM"
TORONTO = ZoneInfo("America/Toronto")
ARCHIVE_URL = (
    "https://globalnewselection.s3.amazonaws.com/fm-playlist/results/{callsign}_pl_{day}.js"
)
USER_AGENT = "top-radio-to-spotify (+https://github.com/dpasut/Top-Radio-to-spotify)"

_JSONP = re.compile(r"^\s*[\w$.]+\((.*)\)\s*;?\s*$", re.S)
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})\s*([AP]M)$")


@dataclass(frozen=True)
class Play:
    played_at: int  # unix seconds
    artist: str
    song: str


def parse_jsonp(text: str) -> dict:
    m = _JSONP.match(text)
    if not m:
        raise ValueError("unexpected playlist payload (not JSONP)")
    return json.loads(m.group(1))


def parse_clock(label: str) -> tuple[int, int] | None:
    """'06:06PM' -> (18, 6). The feed writes midnight as '00:15AM' and noon as '12:01PM'."""
    m = _CLOCK.match(label.strip().upper())
    if not m:
        return None
    hour, minute = int(m[1]), int(m[2])
    if hour > 12 or minute > 59:
        return None
    return hour % 12 + (12 if m[3] == "PM" else 0), minute


def parse_day(payload: dict, day: date) -> list[Play]:
    plays = []
    for entry in payload.get("songs", []):
        hm = parse_clock(entry.get("date", ""))
        artist = (entry.get("artist") or "").strip()
        song = (entry.get("song") or "").strip()
        if hm is None or not artist or not song:
            log.warning("skipping malformed entry on %s: %r", day, entry)
            continue
        ts = datetime(day.year, day.month, day.day, *hm, tzinfo=TORONTO)
        plays.append(Play(int(ts.timestamp()), artist, song))
    return plays


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    retry = Retry(total=4, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def fetch_day(session: requests.Session, day: date) -> list[Play] | None:
    """Plays for one Toronto-local day, or None if the archive no longer has it."""
    url = ARCHIVE_URL.format(callsign=CALLSIGN, day=day.isoformat())
    resp = session.get(url, timeout=20)
    if resp.status_code in (403, 404):  # S3 answers 403 for missing keys
        return None
    resp.raise_for_status()
    return parse_day(parse_jsonp(resp.text), day)
