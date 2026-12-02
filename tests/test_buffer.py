from radio_spotify import buffer
from radio_spotify.common import Play

NOW = 1_800_000_000


def test_missing_buffer_loads_as_none(tmp_path):
    assert buffer.load(tmp_path / "nope.jsonl") is None


def test_merge_dedupes_sorts_and_reports(tmp_path):
    path = tmp_path / "b" / "rock95.jsonl"  # parent directory is created
    first = [Play(NOW - 100, "A", "x"), Play(NOW - 300, "B", "y")]
    assert buffer.merge(path, first, now=NOW) == (2, 2)
    # The next poll overlaps: one repeat, one new
    assert buffer.merge(path, [Play(NOW - 100, "A", "x"), Play(NOW - 50, "C", "z")], now=NOW) == (
        1,
        3,
    )
    assert [p.played_at for p in buffer.load(path) or []] == [NOW - 300, NOW - 100, NOW - 50]


def test_merge_drops_plays_older_than_two_weeks(tmp_path):
    path = tmp_path / "rock95.jsonl"
    old = Play(NOW - buffer.KEEP_SECONDS - 1, "Old", "song")
    buffer.merge(path, [old, Play(NOW - 10, "New", "song")], now=NOW)
    assert [p.artist for p in buffer.load(path) or []] == ["New"]


def test_path_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("RADIO_BUFFER_DIR", str(tmp_path))
    assert buffer.path_for("rock95") == tmp_path / "rock95.jsonl"
