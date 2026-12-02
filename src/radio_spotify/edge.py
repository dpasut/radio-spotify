"""102.1 the Edge (CFNY-FM, Toronto).

Its play history comes from the shared Corus feed; see corus.py.
"""

from __future__ import annotations

from datetime import date

from . import corus
from .common import Play

CALLSIGN = "CFNYFM"


def fetch_day(session: corus.Session, day: date) -> list[Play] | None:
    return corus.fetch_day(session, day, CALLSIGN)
