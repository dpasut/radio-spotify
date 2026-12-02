from datetime import UTC, date, datetime

from radio_spotify import cli, edge, store

from .test_edge import FIXTURE


def test_year_window_is_toronto_local():
    start, end = cli.year_window(2026)
    assert datetime.fromtimestamp(start, edge.TORONTO) == datetime(2026, 1, 1, tzinfo=edge.TORONTO)
    assert end - start == 365 * 86400


def test_playlists_names():
    now = datetime(2027, 3, 1, 12, tzinfo=edge.TORONTO)
    names = [p[0] for p in cli.playlists(now, [2026, 2018])]
    assert names == [
        "Top 100 This Week on 102.1 The Edge",
        "Top 100 on 102.1 The Edge in 2026",
        "Top 100 on 102.1 The Edge in 2018",
        "Top 100 on 102.1 The Edge of All Time",
    ]


def test_ingest_backfills_and_only_marks_complete_days(monkeypatch, tmp_path):
    fixture = edge.parse_day(edge.parse_jsonp(FIXTURE.read_text()), date(2026, 11, 30))
    fetched = []

    def fake_fetch(session, day):
        fetched.append(day)
        if day < date(2026, 11, 22):
            return None
        return [
            edge.Play(p.played_at - (date(2026, 11, 30) - day).days * 86400, p.artist, p.song)
            for p in fixture
        ]

    monkeypatch.setattr(edge, "fetch_day", fake_fetch)
    conn = store.connect(tmp_path / "t.db")

    # 02:00 on Dec 1: Nov 30 isn't final yet, so it's stored but not marked as fetched
    cli.cmd_ingest(None, conn, datetime(2026, 12, 1, 2, tzinfo=edge.TORONTO))
    assert len(fetched) == cli.LOOKBACK_DAYS
    assert store.play_count(conn) == 9 * 289
    assert "2026-11-30" not in store.fetched_days(conn, "edge")
    assert "2026-11-29" in store.fetched_days(conn, "edge")

    fetched.clear()
    cli.cmd_ingest(None, conn, datetime(2026, 12, 1, 9, tzinfo=edge.TORONTO))
    assert date(2026, 11, 30) in fetched and date(2026, 11, 29) not in fetched
    assert store.play_count(conn) == 9 * 289
    assert "2026-11-30" in store.fetched_days(conn, "edge")


def test_rank_command_prints(capsys, tmp_path):
    conn = store.connect(tmp_path / "t.db")
    store.add_plays(conn, "edge", [edge.Play(1_800_000_000, "A", "x")])
    args = cli.build_parser().parse_args(["rank", "--window", "all", "-n", "5"])
    assert cli.cmd_rank(args, conn, datetime(2026, 12, 1, tzinfo=edge.TORONTO)) == 0
    assert "A - x" in capsys.readouterr().out


def test_ingest_rechecks_empty_days(monkeypatch, tmp_path):
    monkeypatch.setattr(edge, "fetch_day", lambda s, day: [])
    conn = store.connect(tmp_path / "t.db")
    cli.cmd_ingest(None, conn, datetime(2026, 12, 1, 9, tzinfo=edge.TORONTO))
    assert store.fetched_days(conn, "edge") == set()


def test_all_time_excludes_legacy_history():
    now = datetime(2027, 3, 1, tzinfo=edge.TORONTO)
    start, _ = cli.playlists(now, [])[-1][2]
    assert datetime.fromtimestamp(start, edge.TORONTO) == datetime(
        2026, 11, 22, tzinfo=edge.TORONTO
    )
    assert start > cli.year_window(2018)[1]


def test_spotify_commands_explain_missing_credentials(monkeypatch, tmp_path, caplog):
    monkeypatch.delenv("SPOTIPY_CLIENT_ID", raising=False)
    monkeypatch.delenv("SPOTIPY_CLIENT_SECRET", raising=False)
    for cmd in ("auth", "sync"):
        assert cli.main(["--db", str(tmp_path / "t.db"), cmd]) == 2
    assert ".env.example" in caplog.text


def test_all_time_waits_for_90_days_of_history():
    def names(now):
        return [p[0] for p in cli.playlists(now, [2026])]

    assert "Top 100 on 102.1 The Edge of All Time" not in names(
        datetime(2026, 12, 2, tzinfo=edge.TORONTO)
    )
    assert "Top 100 on 102.1 The Edge of All Time" not in names(
        datetime(2027, 2, 19, tzinfo=edge.TORONTO)
    )
    assert names(datetime(2027, 2, 21, tzinfo=edge.TORONTO))[-1] == (
        "Top 100 on 102.1 The Edge of All Time"
    )


def test_default_years_skip_2026():
    assert cli.default_years(datetime(2026, 12, 31, 23, tzinfo=edge.TORONTO)) == []
    assert cli.default_years(datetime(2027, 1, 1, tzinfo=edge.TORONTO)) == [2027]
    # Toronto's date counts, not UTC's
    assert cli.default_years(datetime(2027, 1, 1, 3, tzinfo=UTC)) == []
