from datetime import UTC, date, datetime

import pytest

from radio_spotify import cli, corus, edge, indie, store
from radio_spotify.common import TORONTO, Play
from radio_spotify.stations import STATIONS, Station

from .test_corus import FIXTURE

EDGE, INDIE = STATIONS["edge"], STATIONS["indie"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    """No feed goes online: fetches return "no history" unless a test says otherwise.

    Polled stations' fetch_day only reads the local buffer, which goes to a temporary folder.
    """
    monkeypatch.setenv("RADIO_BUFFER_DIR", str(tmp_path / "buffers"))
    for station in STATIONS.values():
        if station.polled:
            monkeypatch.setattr(station.feed, "fetch_recent", lambda session: [])
        else:
            monkeypatch.setattr(station.feed, "fetch_day", lambda session, day: None)


def test_year_window_is_toronto_local():
    start, end = cli.year_window(2026, EDGE)
    assert datetime.fromtimestamp(start, TORONTO) == datetime(2026, 1, 1, tzinfo=TORONTO)
    assert end - start == 365 * 86400


@pytest.mark.parametrize(("station", "name"), [(EDGE, "102.1 The Edge"), (INDIE, "Indie88")])
def test_playlists_names(station, name):
    now = datetime(2027, 3, 1, 12, tzinfo=TORONTO)
    names = [p[0] for p in cli.playlists(now, [2027, 2017], station)]
    assert names == [
        f"Top 100 This Week on {name}",
        f"Top 100 on {name} in 2027",
        f"Top 100 on {name} in 2017",
        f"Top 100 on {name} of All Time",
    ]


def test_ingest_backfills_and_only_marks_complete_days(monkeypatch, tmp_path):
    fixture = corus.parse_day(corus.parse_jsonp(FIXTURE.read_text()), date(2026, 11, 30))
    fetched = []

    def fake_fetch(session, day):
        fetched.append(day)
        if day < date(2026, 11, 22):
            return None
        return [
            Play(p.played_at - (date(2026, 11, 30) - day).days * 86400, p.artist, p.song)
            for p in fixture
        ]

    monkeypatch.setattr(edge, "fetch_day", fake_fetch)
    conn = store.connect(tmp_path / "t.db")
    args = cli.build_parser().parse_args(["ingest", "--station", "edge"])

    # 02:00 on Dec 1: Nov 30 isn't final yet, so it's stored but not marked as fetched
    assert cli.cmd_ingest(args, conn, datetime(2026, 12, 1, 2, tzinfo=TORONTO)) == 0
    assert len(fetched) == EDGE.lookback_days
    assert store.play_count(conn) == 9 * 289
    assert "2026-11-30" not in store.fetched_days(conn, "edge")
    assert "2026-11-29" in store.fetched_days(conn, "edge")

    fetched.clear()
    cli.cmd_ingest(args, conn, datetime(2026, 12, 1, 9, tzinfo=TORONTO))
    assert date(2026, 11, 30) in fetched and date(2026, 11, 29) not in fetched
    assert store.play_count(conn) == 9 * 289
    assert "2026-11-30" in store.fetched_days(conn, "edge")


def test_ingest_covers_all_stations_and_survives_one_failing(monkeypatch, tmp_path):
    def broken(session, day):
        raise RuntimeError("Indie88 is down")

    monkeypatch.setattr(edge, "fetch_day", lambda s, day: [Play(1_796_000_000, "A", "x")])
    monkeypatch.setattr(indie, "fetch_day", broken)
    conn = store.connect(tmp_path / "t.db")
    assert cli.cmd_ingest(None, conn, datetime(2026, 12, 1, 9, tzinfo=TORONTO)) == 1
    assert store.play_count(conn) == 1  # the Edge's plays were still saved


def test_ingest_stores_each_station_separately(monkeypatch, tmp_path):
    monkeypatch.setattr(edge, "fetch_day", lambda s, day: [Play(1_796_000_000, "A", "x")])
    monkeypatch.setattr(indie, "fetch_day", lambda s, day: [Play(1_796_000_001, "B", "y")])
    conn = store.connect(tmp_path / "t.db")
    cli.cmd_ingest(None, conn, datetime(2026, 12, 1, 9, tzinfo=TORONTO))
    rows = conn.execute("SELECT station, artist FROM plays ORDER BY station").fetchall()
    assert rows == [("edge", "A"), ("indie", "B")]


def test_rank_command_prints(capsys, tmp_path):
    conn = store.connect(tmp_path / "t.db")
    store.add_plays(conn, "edge", [Play(1_800_000_000, "A", "x")])
    store.add_plays(conn, "indie", [Play(1_800_000_000, "B", "y")])
    now = datetime(2026, 12, 1, tzinfo=TORONTO)

    def run(*argv):
        cli.cmd_rank(cli.build_parser().parse_args(["rank", "--window", "all", *argv]), conn, now)
        return capsys.readouterr().out

    both = run()
    assert "A - x  (102.1 The Edge 1)" in both and "B - y  (Indie88 1)" in both
    only_indie = run("--station", "indie")
    assert "B - y" in only_indie and "A - x" not in only_indie
    assert "(" not in only_indie  # no per-station split for a single station


def test_rank_combines_stations_case_insensitively(capsys, tmp_path):
    conn = store.connect(tmp_path / "t.db")
    t = int(datetime(2026, 11, 30, 12, tzinfo=TORONTO).timestamp())
    store.add_plays(
        conn,
        "edge",
        [
            Play(t, "Jack White", "That's How I'm Feeling"),
            Play(t + 1, "Jack White", "That's How I'm Feeling"),
        ],
    )
    store.add_plays(
        conn,
        "indie",
        [
            Play(t, "JACK WHITE", "THAT'S HOW I'M FEELING"),
            Play(t, "VALLEY", "VENDING MACHINE"),
            Play(t + 1, "VALLEY", "VENDING MACHINE"),
        ],
    )
    args = cli.build_parser().parse_args(["rank"])
    cli.cmd_rank(args, conn, datetime(2026, 12, 1, tzinfo=TORONTO))
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "  1.    3 plays  Jack White - That's How I'm Feeling  (102.1 The Edge 2, Indie88 1)"
    )
    assert lines[1] == "  2.    2 plays  VALLEY - VENDING MACHINE  (Indie88 2)"


def test_ingest_rechecks_empty_days(monkeypatch, tmp_path):
    monkeypatch.setattr(edge, "fetch_day", lambda s, day: [])
    conn = store.connect(tmp_path / "t.db")
    cli.cmd_ingest(None, conn, datetime(2026, 12, 1, 9, tzinfo=TORONTO))
    assert store.fetched_days(conn, "edge") == set()


@pytest.mark.parametrize(("station", "start"), [(EDGE, (2026, 11, 22)), (INDIE, (2026, 11, 2))])
def test_all_time_excludes_legacy_history(station, start):
    now = datetime(2027, 3, 1, tzinfo=TORONTO)
    window = cli.playlists(now, [], station)[-1][2]
    assert datetime.fromtimestamp(window[0], TORONTO) == datetime(*start, tzinfo=TORONTO)
    assert window[0] > cli.year_window(2018, station)[1]


def test_spotify_commands_explain_missing_credentials(monkeypatch, tmp_path, caplog):
    monkeypatch.delenv("SPOTIPY_CLIENT_ID", raising=False)
    monkeypatch.delenv("SPOTIPY_CLIENT_SECRET", raising=False)
    for cmd in ("auth", "sync"):
        assert cli.main(["--db", str(tmp_path / "t.db"), cmd]) == 2
    assert ".env.example" in caplog.text


@pytest.mark.parametrize(
    ("station", "not_yet", "ready"),
    [(EDGE, (2027, 2, 19), (2027, 2, 21)), (INDIE, (2027, 1, 30), (2027, 2, 1))],
)
def test_all_time_waits_for_90_days_of_history(station, not_yet, ready):
    def names(*ymd):
        return [p[0] for p in cli.playlists(datetime(*ymd, tzinfo=TORONTO), [], station)]

    all_time = f"Top 100 on {station.name} of All Time"
    assert all_time not in names(2026, 12, 2)
    assert all_time not in names(*not_yet)
    assert names(*ready)[-1] == all_time


@pytest.mark.parametrize("station", [EDGE, INDIE])
def test_default_years(station):
    def years(*ymd, tz=TORONTO):
        return cli.default_years(datetime(*ymd, tzinfo=tz), station)

    assert years(2026, 12, 31, 23) == []  # 2026 is only partly covered, so it waits
    assert years(2027, 1, 1) == [2026, 2027]  # January: finish 2026, start 2027
    assert years(2027, 1, 31, 23) == [2026, 2027]
    assert years(2027, 2, 1) == [2027]
    assert years(2028, 1, 15) == [2027, 2028]
    # Toronto's date counts, not UTC's
    assert years(2027, 1, 1, 3, tz=UTC) == []


VANCOUVER = Station(
    key="van",
    name="Vancouver FM",
    feed=edge,
    lookback_days=14,
    retention="about 9 days",
    feed_start=date(2027, 5, 10),
    timezone="America/Vancouver",
)


def test_station_timezone_sets_day_and_year_boundaries():
    # Exact offsets depend on the installed tz database (B.C. may stop changing its clocks), so
    # compare against the zone itself rather than hard-coded UTC times.
    start, end = cli.year_window(2028, VANCOUVER)
    assert datetime.fromtimestamp(start, VANCOUVER.tz) == datetime(2028, 1, 1, tzinfo=VANCOUVER.tz)
    assert datetime.fromtimestamp(end, VANCOUVER.tz) == datetime(2029, 1, 1, tzinfo=VANCOUVER.tz)
    assert start > cli.year_window(2028, EDGE)[0]  # Vancouver's midnight comes after Toronto's
    assert datetime.fromtimestamp(VANCOUVER.all_time_start, VANCOUVER.tz) == datetime(
        2027, 5, 10, tzinfo=VANCOUVER.tz
    )
    # 23:00 in Vancouver is already the next day in Toronto
    late = datetime(2027, 12, 31, 23, tzinfo=VANCOUVER.tz)
    assert VANCOUVER.local_date(late) == date(2027, 12, 31)
    assert EDGE.local_date(late) == date(2028, 1, 1)


def test_year_playlist_skipped_in_feed_start_year():
    assert cli.default_years(datetime(2027, 8, 1, tzinfo=UTC), VANCOUVER) == []
    assert cli.default_years(datetime(2028, 1, 1, 12, tzinfo=UTC), VANCOUVER) == [2027, 2028]
    assert cli.default_years(datetime(2028, 2, 1, 12, tzinfo=UTC), VANCOUVER) == [2028]


def test_no_previous_year_before_the_feed_started():
    # A feed that started in May 2027 has nothing for 2026
    assert cli.default_years(datetime(2027, 1, 15, 12, tzinfo=UTC), VANCOUVER) == []


def test_ingest_uses_station_local_dates(monkeypatch, tmp_path):
    fetched = []
    monkeypatch.setattr(edge, "fetch_day", lambda s, day: fetched.append(day))
    monkeypatch.setitem(cli.STATIONS, "van", VANCOUVER)
    conn = store.connect(tmp_path / "t.db")
    # 02:00 UTC on Dec 2 is still Dec 1 in Vancouver, so its "yesterday" is Nov 30
    cli.ingest_station(conn, None, VANCOUVER, datetime(2027, 12, 2, 2, tzinfo=UTC))
    assert fetched[0] == date(2027, 11, 30)


def test_playlist_names_follow_length():
    now = datetime(2027, 3, 1, tzinfo=TORONTO)
    names = [p[0] for p in cli.playlists(now, [2027], EDGE, length=50)]
    assert names == [
        "Top 50 This Week on 102.1 The Edge",
        "Top 50 on 102.1 The Edge in 2027",
        "Top 50 on 102.1 The Edge of All Time",
    ]


@pytest.mark.parametrize("value", ["0", "1001", "-5"])
def test_length_out_of_range(value):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["sync", "--length", value])


def test_length_default_and_custom():
    assert cli.build_parser().parse_args(["sync"]).length == 100
    assert cli.build_parser().parse_args(["update", "--length", "250"]).length == 250


def test_playlists_default_years():
    def names(now):
        return [p[0] for p in cli.playlists(now, None, EDGE)]

    assert names(datetime(2026, 12, 2, tzinfo=UTC)) == ["Top 100 This Week on 102.1 The Edge"]
    assert "Top 100 on 102.1 The Edge in 2027" in names(datetime(2027, 6, 1, tzinfo=UTC))


def test_week_window_is_last_seven_complete_days():
    now = datetime(2026, 12, 3, 4, 23, tzinfo=TORONTO)  # the daily run
    start, end = cli.week_window(now, EDGE)
    assert datetime.fromtimestamp(start, TORONTO) == datetime(2026, 11, 26, tzinfo=TORONTO)
    assert datetime.fromtimestamp(end, TORONTO) == datetime(2026, 12, 3, tzinfo=TORONTO)
    # Same window at any time of day
    assert cli.week_window(datetime(2026, 12, 3, 23, 59, tzinfo=TORONTO), EDGE) == (start, end)


def test_week_window_across_dst_change():
    # Clocks went back on 2026-11-01, so that week is 7 days and 1 hour long
    start, end = cli.week_window(datetime(2026, 11, 5, 12, tzinfo=TORONTO), EDGE)
    assert end - start == 7 * 86400 + 3600
    assert datetime.fromtimestamp(start, TORONTO).hour == 0


def test_poll_fills_the_buffer_and_ingest_reads_it(monkeypatch, tmp_path, caplog):
    import logging

    from radio_spotify import buffer, rock95

    t = int(datetime(2026, 12, 1, 12, tzinfo=TORONTO).timestamp())
    polls = [
        [Play(t + 600, "A", "x"), Play(t, "B", "y")],
        [Play(t + 1200, "C", "z"), Play(t + 600, "A", "x")],  # overlaps the last poll
        [Play(t + 13 * 3600, "D", "w")],  # 1am on Dec 2, after missed polls
    ]
    monkeypatch.setattr(rock95, "fetch_recent", lambda session: polls.pop(0))
    conn = store.connect(tmp_path / "t.db")
    args = cli.build_parser().parse_args(["poll"])
    now = datetime(2026, 12, 2, 2, tzinfo=TORONTO)
    assert cli.cmd_poll(args, conn, now) == 0
    assert cli.cmd_poll(args, conn, now) == 0
    with caplog.at_level(logging.WARNING):
        assert cli.cmd_poll(args, conn, now) == 0
    assert "polls were missed" in caplog.text
    assert len(buffer.load(buffer.path_for("rock95")) or []) == 4

    ingest = cli.build_parser().parse_args(["ingest", "--station", "rock95"])
    cli.cmd_ingest(ingest, conn, datetime(2026, 12, 2, 9, tzinfo=TORONTO))
    rows = conn.execute("SELECT artist FROM plays WHERE station = 'rock95' ORDER BY played_at")
    assert [r[0] for r in rows] == ["B", "A", "C"]  # D is from Dec 2, which isn't complete


def test_poll_only_touches_polled_stations(monkeypatch, tmp_path):
    from radio_spotify import rock95

    monkeypatch.setattr(rock95, "fetch_recent", lambda session: [Play(1_800_000_000, "A", "x")])
    args = cli.build_parser().parse_args(["poll"])
    assert cli.cmd_poll(args, store.connect(":memory:"), datetime.now(UTC)) == 0
    assert [p.name for p in (tmp_path / "buffers").iterdir()] == ["rock95.jsonl"]


def test_empty_feed_fails_the_poll(tmp_path, caplog):
    # The no_network fixture makes fetch_recent return nothing
    args = cli.build_parser().parse_args(["poll"])
    assert cli.cmd_poll(args, store.connect(":memory:"), datetime.now(UTC)) == 1
    assert "returned no songs" in caplog.text


def test_poll_failure_is_reported(monkeypatch, tmp_path):
    from radio_spotify import rock95

    def broken(session):
        raise RuntimeError("feed down")

    monkeypatch.setattr(rock95, "fetch_recent", broken)
    args = cli.build_parser().parse_args(["poll"])
    assert cli.cmd_poll(args, store.connect(":memory:"), datetime.now(UTC)) == 1


def test_polled_days_stay_open_for_late_polls(monkeypatch, tmp_path):
    from radio_spotify import buffer

    path = buffer.path_for("rock95")
    t = int(datetime(2026, 12, 1, 22, tzinfo=TORONTO).timestamp())
    buffer.merge(path, [Play(t, "A", "x")], now=t)
    conn = store.connect(tmp_path / "t.db")
    ingest = cli.build_parser().parse_args(["ingest", "--station", "rock95"])

    cli.cmd_ingest(ingest, conn, datetime(2026, 12, 2, 9, 23, tzinfo=TORONTO))
    assert "2026-12-01" not in store.fetched_days(conn, "rock95")  # not final yet

    # A late poll adds the last song of Dec 1; the next day's run still picks it up
    buffer.merge(path, [Play(t + 3600, "B", "y")], now=t + 7200)
    cli.cmd_ingest(ingest, conn, datetime(2026, 12, 3, 9, 23, tzinfo=TORONTO))
    rows = conn.execute("SELECT artist FROM plays WHERE station = 'rock95' ORDER BY played_at")
    assert [r[0] for r in rows] == ["A", "B"]

    cli.cmd_ingest(ingest, conn, datetime(2026, 12, 4, 9, 23, tzinfo=TORONTO))
    assert "2026-12-01" in store.fetched_days(conn, "rock95")  # final after 2 days


def test_rock95_all_time_includes_the_imported_week():
    start, _ = cli.playlists(datetime(2027, 3, 1, tzinfo=TORONTO), [], STATIONS["rock95"])[-1][2]
    assert datetime.fromtimestamp(start, TORONTO) == datetime(2026, 11, 27, tzinfo=TORONTO)


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        ("week", ["new"]),
        ("all-time", ["new", "since start"]),
        ("all", ["new", "since start"]),  # older name for all-time
        ("everything", ["new", "since start", "legacy"]),
    ],
)
def test_rank_windows(capsys, tmp_path, window, expected):
    conn = store.connect(tmp_path / "t.db")
    store.add_plays(
        conn,
        "indie",
        [
            Play(int(datetime(2026, 12, 6, 12, tzinfo=TORONTO).timestamp()), "A", "new"),
            Play(int(datetime(2026, 11, 10, 12, tzinfo=TORONTO).timestamp()), "A", "since start"),
        ],
    )
    store.add_plays(conn, "indie", [Play(1_500_000_000, "A", "legacy")], source="legacy")
    args = cli.build_parser().parse_args(["rank", "--station", "indie", "--window", window])
    cli.cmd_rank(args, conn, datetime(2026, 12, 8, 12, tzinfo=TORONTO))
    out = capsys.readouterr().out
    assert sorted(line.split(" - ", 1)[1] for line in out.splitlines()) == sorted(expected)
