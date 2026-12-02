"""Things shared by the station feeds."""

from __future__ import annotations

from dataclasses import dataclass
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

TORONTO = ZoneInfo("America/Toronto")
USER_AGENT = "radio-spotify (+https://github.com/dpasut/radio-spotify)"


@dataclass(frozen=True)
class Play:
    played_at: int  # unix seconds
    artist: str
    song: str


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    retry = Retry(total=4, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session
