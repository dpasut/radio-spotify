"""Play buffers for stations whose feed only shows recent songs.

Some stations (Rock 95) only publish their last few hours of songs. A scheduled job polls them
every couple of hours and appends what it sees to a small JSON-lines file per station. The
daily ingest then reads whole days out of the buffer, like any other feed.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable
from pathlib import Path

from .common import Play

KEEP_SECONDS = 14 * 86400  # older plays are dropped; the daily ingest has them by then


def path_for(station_key: str) -> Path:
    return Path(os.environ.get("RADIO_BUFFER_DIR", "buffers")) / f"{station_key}.jsonl"


def load(path: Path) -> list[Play] | None:
    """The buffered plays, or None if there's no buffer file."""
    if not path.exists():
        return None
    plays = []
    for line in path.read_text().splitlines():
        if line.strip():
            d = json.loads(line)
            plays.append(Play(int(d["played_at"]), d["artist"], d["song"]))
    return plays


def merge(path: Path, new: Iterable[Play], now: float | None = None) -> tuple[int, int]:
    """Add new plays (skipping ones already there), drop old ones, and save.

    Returns (plays added, plays now in the buffer).
    """
    now = time.time() if now is None else now
    existing = load(path) or []
    seen = {(p.played_at, p.artist, p.song) for p in existing}
    added = [p for p in new if (p.played_at, p.artist, p.song) not in seen]
    keep = [p for p in existing + added if p.played_at >= now - KEEP_SECONDS]
    keep.sort(key=lambda p: p.played_at)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "".join(
            json.dumps({"played_at": p.played_at, "artist": p.artist, "song": p.song}) + "\n"
            for p in keep
        )
    )
    tmp.replace(path)
    return len(added), len(keep)
