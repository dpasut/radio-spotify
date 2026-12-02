"""Fetch Indie88's (CIND-FM, Toronto) play history.

indie88.com's "Recently Played" page loads one day at a time from
    /api/v1/music/broadcastHistory?day=N&playerID=3446&tz=America/Toronto
where N is days ago (0 = today). About 30 days are kept. Entries are newest first, with real
unix timestamps; artist and title are cut off at 30 characters.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import Any, Protocol

from .common import TORONTO, Play

log = logging.getLogger(__name__)

STATION = "indie"
API_URL = "https://www.indie88.com/api/v1/music/broadcastHistory"
PLAYER_ID = "3446"

# Ads, station IDs and show segments that show up in the history like songs
_NOT_SONG_ARTIST = re.compile(r"(?i)^indie ?88\b|commercial spot")
_NOT_SONG_TITLE = re.compile(r"(?i)^musz+$|^segment #\d+$")


def is_song(artist: str, song: str) -> bool:
    return not (_NOT_SONG_ARTIST.search(artist) or _NOT_SONG_TITLE.search(song))


def parse_history(payload: dict, day: date) -> list[Play]:
    if payload.get("status") != "success" or not isinstance(payload.get("data"), dict):
        raise ValueError(f"unexpected Indie88 response: {str(payload)[:200]}")
    data = payload["data"]
    returned = datetime.strptime(data["date"], "%B %d, %Y").date()
    if returned != day:
        raise ValueError(f"asked Indie88 for {day} but got {returned}")
    plays = []
    for s in data.get("songs") or []:
        artist = (s.get("artist_name") or "").strip()
        song = (s.get("song_name") or "").strip()
        ts = s.get("last_played")
        if not artist or not song or not ts:
            log.warning("skipping malformed entry on %s: %r", day, s)
            continue
        if is_song(artist, song):
            plays.append(Play(int(ts), artist, song))
    return plays


class Session(Protocol):
    """What fetch_day needs from a requests.Session."""

    def get(self, url: str, /, *, params: dict[str, Any], timeout: float) -> Any: ...


def fetch_day(session: Session, day: date) -> list[Play] | None:
    """Plays for one Toronto-local day. Empty once the day is older than ~30 days."""
    days_ago = (datetime.now(TORONTO).date() - day).days
    resp = session.get(
        API_URL,
        params={"day": days_ago, "playerID": PLAYER_ID, "tz": "America/Toronto"},
        timeout=20,
    )
    resp.raise_for_status()
    return parse_history(resp.json(), day)
