"""The stations this project follows. To add one, see CONTRIBUTING.md."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from types import ModuleType
from zoneinfo import ZoneInfo

from . import chum, edge, indie, q107, rock95


@dataclass(frozen=True)
class Station:
    key: str  # short id, stored in plays.station and used with --station
    name: str  # used in playlist names: "Top 100 This Week on <name>"
    feed: ModuleType  # module with fetch_day(session, day) -> list[Play] | None
    lookback_days: int  # how many days back each ingest checks; a bit more than the feed keeps
    retention: str  # how long the feed keeps history, for the "gap in history" warning
    # First full day from the current feed. "All Time" counts from here, and the year
    # playlist for this year is skipped (it would only cover part of the year).
    feed_start: date
    # The station's local time zone. Days and years are split at its midnight, and feed
    # modules get dates in it.
    timezone: str = "America/Toronto"
    # The feed only shows recent songs, so `poll` collects them into a buffer every couple of
    # hours (the feed module also has fetch_recent(session) -> list[Play]). See buffer.py.
    polled: bool = False

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def local_date(self, now: datetime) -> date:
        return now.astimezone(self.tz).date()

    def midnight(self, day: date) -> datetime:
        return datetime(day.year, day.month, day.day, tzinfo=self.tz)

    @property
    def all_time_start(self) -> int:
        return int(self.midnight(self.feed_start).timestamp())


STATIONS = {
    s.key: s
    for s in [
        Station(
            key="edge",
            name="102.1 The Edge",
            feed=edge,
            lookback_days=14,
            retention="about 9 days",
            feed_start=date(2026, 11, 22),
        ),
        Station(
            key="indie",
            name="Indie88",
            feed=indie,
            lookback_days=35,
            retention="about 30 days",
            feed_start=date(2026, 11, 2),
        ),
        Station(
            key="q107",
            name="Q107",
            feed=q107,
            lookback_days=14,
            retention="about 9 days",
            feed_start=date(2026, 11, 24),
        ),
        Station(
            key="rock95",
            name="Rock 95",
            feed=rock95,
            lookback_days=14,
            retention="its last 50 songs, collected every hour",
            # Nov 27 - Dec 2 were imported once from Online Radio Box (source 'onlineradiobox');
            # polling took over from Dec 3.
            feed_start=date(2026, 11, 27),
            polled=True,
        ),
        Station(
            key="chum",
            name="CHUM 104.5",
            feed=chum,
            lookback_days=9,
            retention="about 7 days",
            # The first full day the iHeart history still had when this station was added
            feed_start=date(2026, 11, 28),
        ),
    ]
}
