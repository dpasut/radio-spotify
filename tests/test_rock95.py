from datetime import date, datetime
from pathlib import Path

import pytest

from radio_spotify import buffer, rock95
from radio_spotify.common import TORONTO, Play, make_session

FIXTURE = Path(__file__).parent / "fixtures" / "rock95_history.xml"


def test_parse_history_fixture():
    plays = rock95.parse_history(FIXTURE.read_text())
    assert len(plays) == 48  # 50 entries; "Layla" and "Ohio" have no artist
    assert plays[0] == Play(1796235008, "Nickelback", "How You Remind Me")
    times = [p.played_at for p in plays]
    assert times == sorted(times, reverse=True)
    assert "Layla" not in {p.song for p in plays}


def test_artist_aliases():
    plays = rock95.parse_history(FIXTURE.read_text())
    assert ("Creedence Clearwater Revival", "Run Through the Jungle") in {
        (p.artist, p.song) for p in plays
    }


def test_parse_history_rejects_non_xml():
    with pytest.raises(Exception):  # noqa: B017 - any parse error
        rock95.parse_history("<html>Not Found")


class FakeResponse:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class FakeSession:
    def get(self, url, timeout):
        assert url == rock95.HISTORY_URL
        return FakeResponse(FIXTURE.read_text())


def test_fetch_recent():
    assert len(rock95.fetch_recent(FakeSession())) == 48


def test_fetch_day_reads_one_local_day_from_the_buffer(monkeypatch, tmp_path):
    monkeypatch.setenv("RADIO_BUFFER_DIR", str(tmp_path))
    assert rock95.fetch_day(None, date(2026, 12, 1)) is None  # no buffer yet

    def at(*ymdh):
        return int(datetime(*ymdh, tzinfo=TORONTO).timestamp())

    plays = [
        Play(at(2026, 11, 30, 23, 59), "A", "late"),
        Play(at(2026, 12, 1, 0, 0), "B", "midnight"),
        Play(at(2026, 12, 1, 23, 59), "C", "end"),
        Play(at(2026, 12, 2, 0, 1), "D", "next day"),
    ]
    buffer.merge(buffer.path_for("rock95"), plays, now=at(2026, 12, 2, 12))
    got = rock95.fetch_day(None, date(2026, 12, 1))
    assert got is not None
    assert [p.song for p in got] == ["midnight", "end"]


def test_real_session_fits_the_protocol():
    # Checked by ty: a real requests.Session must satisfy rock95.Session.
    session: rock95.Session = make_session()
    assert session is not None
