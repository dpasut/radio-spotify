import json
from datetime import date, datetime
from pathlib import Path

import pytest

from radio_spotify import indie
from radio_spotify.common import TORONTO

FIXTURE = Path(__file__).parent / "fixtures" / "indie88_2026-12-01.json"
DAY = date(2026, 12, 1)


def load():
    return json.loads(FIXTURE.read_text())


def test_parse_history_fixture():
    plays = indie.parse_history(load(), DAY)
    assert len(plays) == 336 - 11  # 11 ads and station IDs dropped
    start = datetime(2026, 12, 1, tzinfo=TORONTO).timestamp()
    end = datetime(2026, 12, 2, tzinfo=TORONTO).timestamp()
    assert all(start <= p.played_at < end for p in plays)
    assert plays[0].artist == "MOONRIIVR" and plays[0].song == "FLOWERS DOWN A FIRE ESCAPE"
    assert all(indie.is_song(p.artist, p.song) for p in plays)


@pytest.mark.parametrize(
    ("artist", "song", "expected"),
    [
        ("INDIE SWAP-YES COMMERCIAL SPOT", "MUSZZZZ", False),
        ("Indie88 Choose Canada Splitter", "Lana", False),
        ("Indie88 Electric Ballroom", "Segment #61", False),
        ("DAMHNAIT DOYLE", "READY NOW (LIVE IN INDIE88 STU", True),
        ("THE WEATHER STATION", "AIRPORT", True),
        ("TWO HOURS TRAFFIC", "NOISEMAKER", True),
        ("THE NEIGHBOURHOOD", "SWEATER WEATHER", True),
    ],
)
def test_is_song(artist, song, expected):
    assert indie.is_song(artist, song) is expected


def test_parse_history_rejects_wrong_day():
    with pytest.raises(ValueError, match="asked Indie88 for 2026-11-30"):
        indie.parse_history(load(), date(2026, 11, 30))


def test_parse_history_rejects_errors():
    with pytest.raises(ValueError):
        indie.parse_history({"status": "error", "data": None}, DAY)


def test_parse_history_empty_day():
    payload = {"status": "success", "data": {"date": "October 03, 2026", "songs": []}}
    assert indie.parse_history(payload, date(2026, 10, 3)) == []


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payload):
        self.payload, self.params = payload, None

    def get(self, url, params, timeout):
        self.params = params
        return FakeResponse(self.payload)


def test_fetch_day_asks_for_days_ago(monkeypatch):
    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 2, 10, tzinfo=TORONTO)

    monkeypatch.setattr(indie, "datetime", FakeDatetime)
    session = FakeSession(load())
    plays = indie.fetch_day(session, DAY)
    assert plays is not None and len(plays) == 325
    assert session.params == {"day": 1, "playerID": "3446", "tz": "America/Toronto"}


def test_real_session_fits_the_protocol():
    # Checked by ty: a real requests.Session must satisfy indie.Session.
    from radio_spotify.common import make_session

    session: indie.Session = make_session()
    assert session is not None
