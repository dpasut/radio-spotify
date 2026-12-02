from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from radio_spotify import edge

FIXTURE = Path(__file__).parent / "fixtures" / "CFNYFM_pl_2026-11-30.js"


def load_fixture() -> dict:
    return edge.parse_jsonp(FIXTURE.read_text())


def test_parse_jsonp_variants():
    assert edge.parse_jsonp('plCallback({"songs": []})') == {"songs": []}
    assert edge.parse_jsonp('plCallback({"songs": []});\n') == {"songs": []}
    with pytest.raises(ValueError):
        edge.parse_jsonp("<html>Access Denied</html>")


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("00:00AM", (0, 0)),
        ("00:15AM", (0, 15)),
        ("11:58AM", (11, 58)),
        ("12:01PM", (12, 1)),
        ("01:52PM", (13, 52)),
        ("06:06PM", (18, 6)),
        ("11:57PM", (23, 57)),
        (" 6:06 pm ", (18, 6)),
        ("25:00PM", None),
        ("10:61AM", None),
        ("noon", None),
        ("", None),
    ],
)
def test_parse_clock(label, expected):
    assert edge.parse_clock(label) == expected


def test_parse_day_fixture():
    day = date(2026, 11, 30)
    plays = edge.parse_day(load_fixture(), day)
    assert len(plays) == 289

    start = datetime(2026, 11, 30, tzinfo=edge.TORONTO).timestamp()
    end = datetime(2026, 12, 1, tzinfo=edge.TORONTO).timestamp()
    assert all(start <= p.played_at < end for p in plays)

    # Newest first: 11:57PM Toronto (EST, UTC-5) is 04:57 UTC the next day.
    assert plays[0].played_at == datetime(2026, 12, 1, 4, 57, tzinfo=UTC).timestamp()
    assert plays[-1].played_at == start
    times = [p.played_at for p in plays]
    assert times == sorted(times, reverse=True)

    assert plays[0].artist == "Mumford & Sons" and plays[0].song == "The Cave"


def test_parse_day_skips_malformed(caplog):
    payload = {
        "songs": [
            {"artist": "A", "song": "B", "date": "01:00PM"},
            {"artist": "", "song": "B", "date": "01:00PM"},
            {"artist": "A", "song": "B", "date": "garbage"},
            {"artist": "A", "song": "B"},
        ]
    }
    plays = edge.parse_day(payload, date(2026, 11, 30))
    assert len(plays) == 1
    assert "skipping malformed" in caplog.text


@pytest.mark.parametrize("day", [date(2026, 11, 1), date(2026, 3, 8)])
def test_parse_day_dst_transitions(day):
    payload = {
        "songs": [
            {"artist": "A", "song": "B", "date": t}
            for t in ("03:00AM", "02:30AM", "01:30AM", "00:30AM")
        ]
    }
    plays = edge.parse_day(payload, day)
    assert len(plays) == 4
    assert all(datetime.fromtimestamp(p.played_at, edge.TORONTO).date() == day for p in plays)


class FakeResponse:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, resp):
        self.resp, self.urls = resp, []

    def get(self, url, timeout):
        self.urls.append(url)
        return self.resp


def test_fetch_day_ok():
    s = FakeSession(FakeResponse(200, FIXTURE.read_text()))
    plays = edge.fetch_day(s, date(2026, 11, 30))
    assert plays is not None
    assert len(plays) == 289
    assert s.urls[0].endswith("/CFNYFM_pl_2026-11-30.js")


@pytest.mark.parametrize("status", [403, 404])
def test_fetch_day_missing(status):
    assert edge.fetch_day(FakeSession(FakeResponse(status)), date(2026, 1, 1)) is None


def test_fetch_day_server_error():
    with pytest.raises(RuntimeError):
        edge.fetch_day(FakeSession(FakeResponse(500)), date(2026, 1, 1))


def test_real_session_fits_the_protocol():
    # Checked by ty: a real requests.Session must satisfy edge.Session.
    session: edge.Session = edge.make_session()
    assert session is not None
