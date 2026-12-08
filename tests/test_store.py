import json
import sqlite3
from datetime import date

from radio_spotify import corus, store
from radio_spotify.common import Play

from .test_corus import load_fixture


def fresh():
    return store.connect(":memory:")


def test_ingest_fixture_is_idempotent():
    conn = fresh()
    plays = corus.parse_day(load_fixture(), date(2026, 11, 30))
    assert store.add_plays(conn, "edge", plays) == 289
    assert store.add_plays(conn, "edge", plays) == 0
    assert store.play_count(conn) == 289


def test_rank_counts_and_window():
    conn = fresh()
    store.add_plays(
        conn,
        "edge",
        [
            Play(100, "A", "x"),
            Play(200, "A", "x"),
            Play(300, "A", "x"),
            Play(150, "B", "y"),
            Play(250, "B", "y"),
            Play(120, "C", "z"),
            Play(999, "D", "late"),
        ],
    )
    ranked = store.rank(conn, "edge", 0, 500, now=0)
    assert [(r.artist, r.plays) for r in ranked] == [("A", 3), ("B", 2), ("C", 1)]
    # start inclusive, end exclusive
    assert [r.artist for r in store.rank(conn, "edge", 200, 999, now=0)] == ["A", "B"]
    assert store.rank(conn, "indie", 0, 10**12) == []


def test_rank_tiebreak_stable_within_week():
    conn = fresh()
    store.add_plays(conn, "edge", [Play(i, f"artist{i}", "s") for i in range(50)])
    a = store.rank(conn, "edge", 0, 100, now=1_000_000)
    b = store.rank(conn, "edge", 0, 100, now=1_000_000 + 3600)
    c = store.rank(conn, "edge", 0, 100, now=1_000_000 + 8 * 86400)
    assert a == b
    assert a != c


def test_fetched_days_roundtrip():
    conn = fresh()
    store.mark_fetched(conn, "edge", "2026-11-30", 289)
    assert store.fetched_days(conn, "edge") == {"2026-11-30"}
    assert store.fetched_days(conn, "indie") == set()


def test_track_cache_roundtrip():
    conn = fresh()
    store.save_track(conn, "A", "x", "id1")
    store.save_track(conn, "B", "y", None)
    cache = store.load_track_cache(conn)
    assert cache[("A", "x")][0] == "id1"
    assert cache[("B", "y")][0] is None


def test_import_legacy(tmp_path):
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as c:
        c.execute(
            "CREATE TABLE raw_data (station TEXT, date TIMESTAMPTZ, data JSONB,"
            " PRIMARY KEY (station, date))"
        )
        edge_blob = {
            "data": {
                "songs": [
                    {"artist_name": "A", "song_name": "x", "last_played": 1500000000},
                    {"artist_name": "A", "song_name": "x", "last_played": 1500003600},
                    {"artist_name": "", "song_name": "x", "last_played": 1500007200},
                ]
            }
        }
        indie_blob = {
            "events": [
                {"artist": "B", "title": "y", "id": "1500000000.577328"},
                {"artist": "B", "title": "y", "id": 1500003600000},  # milliseconds
                {"artist": "B", "title": "", "id": 1500007200},
                {"artist": "Indie88", "title": "New Music First", "id": 1500010800},
            ]
        }
        c.execute(
            "INSERT INTO raw_data VALUES ('edge', '2017-07-14 00:00:00', ?)",
            (json.dumps(edge_blob),),
        )
        c.execute(
            "INSERT INTO raw_data VALUES ('indie', '2017-07-14 00:00:00', ?)",
            (json.dumps(indie_blob),),
        )
    c.close()

    conn = fresh()
    assert store.import_legacy(conn, old) == {"edge": 2, "indie": 2}
    assert store.import_legacy(conn, old) == {"edge": 0, "indie": 0}  # idempotent
    rows = conn.execute(
        "SELECT station, played_at, source FROM plays ORDER BY station, played_at"
    ).fetchall()
    assert rows == [
        ("edge", 1500000000, "legacy"),
        ("edge", 1500003600, "legacy"),
        ("indie", 1500000000, "legacy"),
        ("indie", 1500003600, "legacy"),
    ]


def test_rank_merges_case_variants():
    conn = fresh()
    store.add_plays(
        conn,
        "edge",
        [Play(1, "ARKELLS", "KNOCKING AT THE DOOR"), Play(2, "Arkells", "Knocking At The Door")],
    )
    assert store.rank(conn, "edge", 0, 10, now=0) == [
        store.Ranked("Arkells", "Knocking At The Door", 2)
    ]


def test_old_track_cache_gets_the_search_version_column(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as c:
        c.execute(
            "CREATE TABLE track_cache (artist TEXT NOT NULL, song TEXT NOT NULL,"
            " spotify_id TEXT, searched_at INTEGER NOT NULL, PRIMARY KEY (artist, song))"
        )
        c.execute("INSERT INTO track_cache VALUES ('A', 'x', 'id1', 1)")
    c.close()
    conn = store.connect(path)
    assert store.load_track_cache(conn) == {("A", "x"): ("id1", 1, 1)}
    store.connect(path)  # connecting again doesn't try to add the column twice
