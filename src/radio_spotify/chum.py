"""CHUM 104.5 (CHUM-FM, Toronto).

Its play history comes from iHeartRadio; see iheart.py.
"""

from __future__ import annotations

from datetime import date

from . import iheart
from .common import Play

STATION_ID = "6270"


def fetch_day(session: iheart.Session, day: date) -> list[Play] | None:
    return iheart.fetch_day(session, day, STATION_ID)
