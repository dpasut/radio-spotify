import json
from datetime import date, datetime
from pathlib import Path

import pytest

from radio_spotify import chum, iheart
from radio_spotify.common import TORONTO, make_session

FIXTURE = Path(__file__).parent / "fixtures" / "iheart_6270_page.json"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    iheart._cache.clear()
    monkeypatch.setattr(iheart, "PAGE_DELAY", 0)


def test_parse_page_fixture():
    plays, next_key = iheart.parse_page(json.loads(FIXTURE.read_text()))
    assert len(plays) == 100
    assert plays[0].artist == "Alicia Keys" and plays[0].song == "Fallin'"
    assert next_key == "AAAAAGsRtjAAAAAAAAAAZAAACRY"


def test_parse_page_skips_incomplete_and_handles_last_page():
    payload = {"data": [{"artist": "", "title": "x", "startTime": 1}, {"artist": "A"}], "links": {}}
    assert iheart.parse_page(payload) == ([], None)


def at(*ymdhm):
    return int(datetime(*ymdhm, tzinfo=TORONTO).timestamp())


class FakeAPI:
    """Serves a station's history newest first, 100 per page, with pageKey links."""

    def __init__(self, times):
        self.items = [{"artist": "A", "title": f"song {t}", "startTime": t} for t in times]
        self.calls = []

    def get(self, url, params, timeout):
        self.calls.append(params)
        offset = int(params.get("pageKey", "0"))
        page = self.items[offset : offset + params["limit"]]
        more = offset + params["limit"] < len(self.items)
        payload = {"data": page, "links": {"next": str(offset + params["limit"])} if more else {}}
        return Response(payload)


class Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


def history(newest, oldest, every=300):
    return list(range(newest, oldest - 1, -every))  # one song every 5 minutes, newest first


def test_fetch_day_pages_only_as_far_as_needed():
    api = FakeAPI(history(at(2026, 12, 3, 13, 0), at(2026, 11, 26, 13, 0)))
    plays = iheart.fetch_day(api, date(2026, 12, 2), "6270")
    assert plays is not None and len(plays) == 288  # a song every 5 minutes, all day
    assert all(at(2026, 12, 2, 0, 0) <= p.played_at < at(2026, 12, 3, 0, 0) for p in plays)
    pages_for_yesterday = len(api.calls)
    assert pages_for_yesterday <= 5  # not the whole week

    # The day before reuses those pages and only fetches further back
    iheart.fetch_day(api, date(2026, 12, 1), "6270")
    assert len(api.calls) <= pages_for_yesterday + 3
    assert [c.get("pageKey") for c in api.calls][:2] == [None, "100"]


def test_out_of_order_entries_near_midnight_are_kept():
    times = history(at(2026, 12, 3, 13, 0), at(2026, 11, 30, 0, 0))
    # an entry from just before midnight Dec 2 listed a few minutes late, at a page boundary
    times.insert(len([t for t in times if t >= at(2026, 12, 2, 0, 0)]) + 1, at(2026, 12, 2, 0, 1))
    api = FakeAPI(times)
    plays = iheart.fetch_day(api, date(2026, 12, 2), "6270")
    assert plays is not None and at(2026, 12, 2, 0, 1) in [p.played_at for p in plays]


def test_days_older_than_the_api_keeps_are_none():
    api = FakeAPI(history(at(2026, 12, 3, 13, 0), at(2026, 11, 26, 13, 0)))
    assert iheart.fetch_day(api, date(2026, 11, 20), "6270") is None
    partial = iheart.fetch_day(api, date(2026, 11, 26), "6270")  # the oldest, partial day
    assert partial and min(p.played_at for p in partial) == at(2026, 11, 26, 13, 0)


def test_empty_day_inside_the_history_is_empty_not_none():
    times = history(at(2026, 12, 3, 13, 0), at(2026, 12, 3, 0, 0)) + history(
        at(2026, 12, 1, 23, 0), at(2026, 11, 30, 0, 0)
    )
    assert iheart.fetch_day(FakeAPI(times), date(2026, 12, 2), "6270") == []


def test_chum_uses_its_station_id():
    api = FakeAPI(history(at(2026, 12, 3, 13, 0), at(2026, 12, 1, 0, 0)))
    seen = []
    original = api.get
    api.get = lambda url, params, timeout: seen.append(url) or original(url, params, timeout)
    chum.fetch_day(api, date(2026, 12, 2))
    assert seen[0] == "https://us.api.iheart.com/api/v3/live-meta/stream/6270/trackHistory"


def test_real_session_fits_the_protocol():
    # Checked by ty: a real requests.Session must satisfy iheart.Session.
    session: iheart.Session = make_session()
    assert session is not None
