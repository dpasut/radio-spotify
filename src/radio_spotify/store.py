"""SQLite storage: plays, which days have been fetched, and the Spotify search cache."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import indie
from .common import Play

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
    station   TEXT    NOT NULL,
    played_at INTEGER NOT NULL,          -- unix seconds
    artist    TEXT    NOT NULL,
    song      TEXT    NOT NULL,
    source    TEXT    NOT NULL DEFAULT 'feed',  -- 'feed' or 'legacy' (pre-2026 import)
    PRIMARY KEY (station, played_at, artist, song)
);
CREATE INDEX IF NOT EXISTS plays_by_time ON plays (station, played_at);

-- Days whose archive was complete when fetched; these are never fetched again.
CREATE TABLE IF NOT EXISTS fetched_days (
    station    TEXT    NOT NULL,
    day        TEXT    NOT NULL,         -- YYYY-MM-DD, Toronto local
    play_count INTEGER NOT NULL,
    fetched_at INTEGER NOT NULL,
    PRIMARY KEY (station, day)
);

-- Spotify search results keyed on the station's spelling. spotify_id NULL = not found.
CREATE TABLE IF NOT EXISTS track_cache (
    artist      TEXT    NOT NULL,
    song        TEXT    NOT NULL,
    spotify_id  TEXT,
    searched_at INTEGER NOT NULL,
    search_version INTEGER NOT NULL DEFAULT 1,  -- results from older search rules are redone
    PRIMARY KEY (artist, song)
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(track_cache)")}
    if "search_version" not in columns:  # databases from before 1.2
        with conn:
            conn.execute(
                "ALTER TABLE track_cache ADD COLUMN search_version INTEGER NOT NULL DEFAULT 1"
            )
    return conn


def add_plays(
    conn: sqlite3.Connection, station: str, plays: Iterable[Play], source: str = "feed"
) -> int:
    before = conn.total_changes
    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO plays (station, played_at, artist, song, source)"
            " VALUES (?, ?, ?, ?, ?)",
            [(station, p.played_at, p.artist, p.song, source) for p in plays],
        )
    return conn.total_changes - before


def fetched_days(conn: sqlite3.Connection, station: str) -> set[str]:
    rows = conn.execute("SELECT day FROM fetched_days WHERE station = ?", (station,))
    return {r[0] for r in rows}


def mark_fetched(conn: sqlite3.Connection, station: str, day: str, play_count: int) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO fetched_days VALUES (?, ?, ?, ?)",
            (station, day, play_count, int(time.time())),
        )


def play_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM plays").fetchone()[0]


@dataclass(frozen=True)
class Ranked:
    artist: str
    song: str
    plays: int


def _tiebreak(artist: str, song: str, now: float) -> int:
    # Songs with equal play counts are shuffled, but stably within a week.
    week = int(now // 604800)
    return int(hashlib.md5(f"{artist}\x00{song}\x00{week}".encode()).hexdigest()[:8], 16)


def rank(
    conn: sqlite3.Connection,
    station: str,
    start: int,
    end: int,
    limit: int | None = 300,
    now: float | None = None,
) -> list[Ranked]:
    """Most-played songs with start <= played_at < end."""
    now = time.time() if now is None else now
    rows = conn.execute(
        # Case-insensitive, so the 2018 data's "ARKELLS" counts with "Arkells"; max() picks
        # the mixed-case spelling for display.
        "SELECT max(artist), max(song), count(*) FROM plays"
        " WHERE station = ? AND played_at >= ? AND played_at < ?"
        " GROUP BY artist COLLATE NOCASE, song COLLATE NOCASE",
        (station, start, end),
    ).fetchall()
    rows.sort(key=lambda r: (-r[2], _tiebreak(r[0], r[1], now)))
    return [Ranked(*r) for r in rows[:limit]]


@dataclass(frozen=True)
class Combined:
    artist: str
    song: str
    plays: int
    by_station: dict[str, int]


def _display_name(spellings: list[str]) -> str:
    """Prefer a mixed-case spelling ("Jack White") over an all-caps one ("JACK WHITE")."""
    return next((s for s in spellings if not s.isupper()), spellings[0])


def combine(
    per_station: dict[str, list[Ranked]], now: float | None = None, limit: int | None = None
) -> list[Combined]:
    """Add up each song's plays across stations, matching names case-insensitively."""
    now = time.time() if now is None else now
    groups: dict[tuple[str, str], list[tuple[str, Ranked]]] = {}
    for station, ranked in per_station.items():
        for r in ranked:
            groups.setdefault((r.artist.casefold(), r.song.casefold()), []).append((station, r))
    out = []
    for entries in groups.values():
        by_station: dict[str, int] = {}
        for station, r in entries:
            by_station[station] = by_station.get(station, 0) + r.plays
        out.append(
            Combined(
                _display_name([r.artist for _, r in entries]),
                _display_name([r.song for _, r in entries]),
                sum(by_station.values()),
                by_station,
            )
        )
    out.sort(key=lambda c: (-c.plays, _tiebreak(c.artist.casefold(), c.song.casefold(), now)))
    return out[:limit] if limit is not None else out


# --- Spotify search cache -------------------------------------------------


def load_track_cache(
    conn: sqlite3.Connection,
) -> dict[tuple[str, str], tuple[str | None, int, int]]:
    """(artist, song) -> (spotify_id or None, searched_at, search_version)."""
    rows = conn.execute(
        "SELECT artist, song, spotify_id, searched_at, search_version FROM track_cache"
    )
    return {(a, s): (sid, at, version) for a, s, sid, at, version in rows}


def save_track(
    conn: sqlite3.Connection, artist: str, song: str, spotify_id: str | None, version: int = 1
) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO track_cache"
            " (artist, song, spotify_id, searched_at, search_version) VALUES (?, ?, ?, ?, ?)",
            (artist, song, spotify_id, int(time.time()), version),
        )


# --- Import from the 2017-2019 Python 2 version's data.db ------------------


def import_legacy(conn: sqlite3.Connection, legacy_path: str | Path) -> dict[str, int]:
    """Copy plays out of the old raw_data table.

    Old Edge timestamps are approximate: the Python 2 script dated each day one day early,
    read PM times as AM, and shifted morning plays back a day. The original clock strings
    weren't stored, so they can't be repaired; counts per song are unaffected.
    """
    old = sqlite3.connect(f"file:{Path(legacy_path).resolve()}?mode=ro", uri=True)
    try:
        rows = old.execute("SELECT station, data FROM raw_data").fetchall()
    finally:
        old.close()

    plays: dict[str, list[Play]] = {}
    for station, blob in rows:
        data = json.loads(blob)
        if station == "edge":
            for s in data.get("data", {}).get("songs", []):
                if s.get("artist_name") and s.get("song_name") and s.get("last_played"):
                    plays.setdefault(station, []).append(
                        Play(
                            int(s["last_played"]), s["artist_name"].strip(), s["song_name"].strip()
                        )
                    )
        elif station == "indie":
            for e in data.get("events", []):
                ts = e.get("id")
                if (
                    e.get("artist")
                    and e.get("title")
                    and ts
                    and indie.is_song(e["artist"], e["title"])
                ):
                    ts = int(float(ts))  # e.g. "1375329773.577328"
                    ts = ts // 1000 if ts > 10**11 else ts  # tolerate milliseconds
                    plays.setdefault(station, []).append(
                        Play(ts, e["artist"].strip(), e["title"].strip())
                    )
        else:
            log.warning("ignoring unknown legacy station %r", station)

    return {st: add_plays(conn, st, ps, source="legacy") for st, ps in plays.items()}
