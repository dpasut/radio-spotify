"""The stations this project follows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from types import ModuleType

from . import edge, indie
from .common import TORONTO


@dataclass(frozen=True)
class Station:
    key: str  # stored in plays.station
    name: str  # used in playlist names
    feed: ModuleType  # module with fetch_day(session, day) -> list[Play] | None
    lookback_days: int  # how far back each ingest looks for missing days
    retention: str  # for the "gap in history" warning
    # First full day from the current feed. "All Time" counts from here, so the 2013-2018
    # history (followed by a long gap) doesn't swamp it; that history is in the year playlists.
    feed_start: date

    @property
    def all_time_start(self) -> int:
        return int(datetime(*self.feed_start.timetuple()[:3], tzinfo=TORONTO).timestamp())


STATIONS = {
    s.key: s
    for s in [
        Station("edge", "102.1 The Edge", edge, 14, "about 9 days", date(2026, 11, 22)),
        Station("indie", "Indie88", indie, 35, "about 30 days", date(2026, 11, 2)),
    ]
}
