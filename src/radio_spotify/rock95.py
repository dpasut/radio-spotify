"""Rock 95 (CFJB-FM, Barrie).

rock95.com's player loads https://xml.leanplayer.com/CFJBFM/history.xml from Leanstream, its
streaming provider. It only holds the last 50 songs (3.5 to 12 hours, depending on the time of
day), with unix timestamps, so the "poll" workflow reads it every hour into a buffer (see
buffer.py), and fetch_day reads
whole days from that buffer.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from datetime import date, datetime
from typing import Any, Protocol

from . import buffer
from .common import TORONTO, Play

log = logging.getLogger(__name__)

STATION = "rock95"
HISTORY_URL = "https://xml.leanplayer.com/CFJBFM/history.xml"

# Short names the station uses that Spotify's artist check wouldn't match
ARTIST_ALIASES = {"ccr": "Creedence Clearwater Revival"}


class Session(Protocol):
    """What fetch_recent needs from a requests.Session."""

    def get(self, url: str, /, *, timeout: float) -> Any: ...


def parse_history(xml_text: str) -> list[Play]:
    root = ET.fromstring(xml_text)
    plays = []
    for song in root.iterfind("./songs/song"):
        artist = (song.findtext("artist") or "").strip()
        title = (song.findtext("songtitle") or "").strip()
        ts = (song.findtext("timestamp") or "").strip()
        if not artist or not title or not ts.isdigit():
            # A few entries have no artist ("Layla"); the Spotify search needs one.
            log.debug("skipping incomplete entry: %r - %r at %r", artist, title, ts)
            continue
        artist = ARTIST_ALIASES.get(artist.lower(), artist)
        plays.append(Play(int(ts), artist, title))
    return plays


def fetch_recent(session: Session) -> list[Play]:
    """The songs currently in the station's history (the last 50 or so)."""
    resp = session.get(HISTORY_URL, timeout=20)
    resp.raise_for_status()
    return parse_history(resp.text)


def fetch_day(session: Any, day: date) -> list[Play] | None:
    """One Toronto-local day's plays from the buffer, or None if there's no buffer yet."""
    plays = buffer.load(buffer.path_for(STATION))
    if plays is None:
        log.warning(
            "no Rock 95 buffer at %s; run `radio-spotify poll` first", buffer.path_for(STATION)
        )
        return None
    return [p for p in plays if datetime.fromtimestamp(p.played_at, TORONTO).date() == day]
