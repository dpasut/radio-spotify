"""Play history from iHeartRadio, used by Bell Media stations (CHUM 104.5, ...).

Their sites' "Recently Played" pages load from iHeart's public track-history API:
    https://us.api.iheart.com/api/v3/live-meta/stream/<station id>/trackHistory?limit=100
which returns about a week of songs, 100 per page, newest first (give or take a few minutes),
with unix start times. Each page links to the next with a pageKey. A station's iHeart id is in
its site's HTML as "stationId" (e.g. "6270" for CHUM 104.5).
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from .common import TORONTO, Play

log = logging.getLogger(__name__)

API_URL = "https://us.api.iheart.com/api/v3/live-meta/stream/{station_id}/trackHistory"
PAGE_SIZE = 100
PAGE_DELAY = 0.5  # seconds between page requests, to go easy on the API
ORDER_SLACK = 15 * 60  # entries can be a few minutes out of order; page a little further
MAX_PAGES = 40  # about 4,000 songs, well past the week the API keeps


class Session(Protocol):
    """What fetch_day needs from a requests.Session."""

    def get(self, url: str, /, *, params: dict[str, Any], timeout: float) -> Any: ...


def parse_page(payload: dict) -> tuple[list[Play], str | None]:
    """A page's plays, and the key for the next (older) page if there is one."""
    plays = []
    for item in payload.get("data") or []:
        artist = (item.get("artist") or "").strip()
        title = (item.get("title") or "").strip()
        start = item.get("startTime")
        if not artist or not title or not start:
            log.warning("skipping incomplete entry: %r", item)
            continue
        plays.append(Play(int(start), artist, title))
    return plays, (payload.get("links") or {}).get("next") or None


# One walk back through each station's history per run, shared by the days being fetched
_cache: dict[str, dict[str, Any]] = {}


def _history_since(session: Session, station_id: str, since: int) -> tuple[list[Play], bool]:
    """Plays back to `since` (fetching more pages if needed), and whether the history ran out."""
    state = _cache.setdefault(station_id, {"plays": [], "next": "", "done": False, "pages": 0})
    while not state["done"] and (
        not state["plays"] or min(p.played_at for p in state["plays"]) > since - ORDER_SLACK
    ):
        if state["pages"]:
            time.sleep(PAGE_DELAY)
        params: dict[str, Any] = {"limit": PAGE_SIZE}
        if state["next"]:
            params["pageKey"] = state["next"]
        resp = session.get(API_URL.format(station_id=station_id), params=params, timeout=20)
        resp.raise_for_status()
        plays, next_key = parse_page(resp.json())
        state["plays"].extend(plays)
        state["pages"] += 1
        state["next"] = next_key
        if not next_key or not plays or state["pages"] >= MAX_PAGES:
            state["done"] = True
    return state["plays"], state["done"]


def fetch_day(session: Session, day: date, station_id: str) -> list[Play] | None:
    """One Toronto-local day's plays, or None if the day is older than the API keeps."""
    start = datetime(day.year, day.month, day.day, tzinfo=TORONTO)
    end = start + timedelta(days=1)
    plays, exhausted = _history_since(session, station_id, int(start.timestamp()))
    day_plays = [p for p in plays if start.timestamp() <= p.played_at < end.timestamp()]
    if not day_plays and exhausted:
        oldest = min((p.played_at for p in plays), default=None)
        if oldest is None or oldest >= end.timestamp():
            return None  # the whole day is older than the API keeps
    return day_plays
