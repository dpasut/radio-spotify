"""Tests for scripts/release_asset.sh, run against a fake `gh` (tests/fake_gh/gh)."""

import gzip
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "release_asset.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("jq") is None, reason="needs bash and jq"
)


class Release:
    """Runs release_asset.sh against a fake release whose assets are files in dir/assets."""

    def __init__(self, dir: Path):
        self.dir = dir
        (dir / "assets").mkdir()

    def __call__(self, *args, fail="", no_release=False):
        env = dict(
            os.environ,
            PATH=f"{ROOT / 'tests' / 'fake_gh'}{os.pathsep}{os.environ['PATH']}",
            FAKE=str(self.dir),
            GITHUB_REPOSITORY="o/r",
            FAKE_FAIL=fail,
            RELEASE_RETRY_DELAY="0",
        )
        if no_release:
            env["FAKE_NO_RELEASE"] = "1"
        return subprocess.run(
            ["bash", str(SCRIPT), *map(str, args)], env=env, capture_output=True, text=True
        )


@pytest.fixture
def release(tmp_path):
    return Release(tmp_path)


def add(release, asset_id, name, content="x"):
    (release.dir / "assets" / f"{asset_id}__{name}").write_text(content)


def names(release):
    return sorted(p.name.split("__", 1)[1] for p in (release.dir / "assets").iterdir())


def content(release, name):
    (match,) = (release.dir / "assets").glob(f"*__{name}")
    return match.read_bytes()


def test_status(release):
    assert release("status").stdout.strip() == "present"
    assert release("status", no_release=True).stdout.strip() == "absent"
    # Any other error must not look like "absent", or a run would start an empty database
    assert release("status", fail="api").returncode == 1


def test_get(release, tmp_path):
    add(release, 101, "data.db", "old")
    out = tmp_path / "out"
    assert release("get", "data.db", out).returncode == 0
    assert (out / "data.db").read_text() == "old"
    assert release("get", "rock95.jsonl", out).returncode == 3  # missing
    assert release("get", "data.db", out, fail="api").returncode == 1  # error, not "missing"


def test_put_replaces_without_leftovers(release, tmp_path):
    add(release, 101, "data.db", "old")
    new = tmp_path / "data.db"
    new.write_text("new")
    assert release("put", new).returncode == 0
    assert names(release) == ["data.db"]
    assert content(release, "data.db") == b"new"


def test_failed_upload_keeps_the_old_copy(release, tmp_path):
    add(release, 101, "data.db", "old")
    new = tmp_path / "data.db"
    new.write_text("new")
    assert release("put", new, fail="upload").returncode != 0
    assert content(release, "data.db") == b"old"


def test_interrupted_put_is_recovered(release, tmp_path):
    add(release, 101, "data.db", "old")
    new = tmp_path / "data.db"
    new.write_text("new")
    assert release("put", new, fail="rename").returncode != 0
    assert names(release) == ["data.db.uploading"]  # old one deleted, new one not renamed yet

    out = tmp_path / "out"
    got = release("get", "data.db", out)
    assert got.returncode == 0 and "recovering" in got.stdout
    assert (out / "data.db").read_text() == "new"

    assert release("put", new).returncode == 0  # the next put cleans up
    assert names(release) == ["data.db"]


def test_backups(release, tmp_path):
    db = tmp_path / "data.db"
    db.write_text("database")
    for week in range(40, 49):
        add(release, 200 + week, f"data-2026-W{week}.db.gz")
    add(release, 301, "data-2026-11-30.db.gz")
    add(release, 302, "data-2026-12-01.db.gz")
    today = datetime.now(UTC)
    day = f"data-{today:%Y-%m-%d}.db.gz"
    week = f"data-{today:%G-W%V}.db.gz"

    assert release("backup", db, "weekly", 8).returncode == 0
    weekly = [n for n in names(release) if "-W" in n]
    assert len(weekly) == 8 and week in weekly
    assert "data-2026-W40.db.gz" not in weekly and "data-2026-W41.db.gz" not in weekly
    assert "data-2026-11-30.db.gz" in names(release)  # daily backups left alone

    assert release("backup", db, "daily", 1).returncode == 0
    daily = [n for n in names(release) if n.count("-") == 3]
    assert daily == [day]
    assert gzip.decompress(content(release, day)) == b"database"
    assert len([n for n in names(release) if "-W" in n]) == 8  # weekly left alone

    before = names(release)
    assert release("backup", db, "daily", 1).returncode == 0  # same day: nothing new
    assert names(release) == before
    assert release("backup", db, "daily", 1, fail="api-get").returncode == 1


@pytest.mark.parametrize("fail", ["upload-after", "delete-after", "rename-after"])
def test_put_succeeds_when_gh_errors_after_doing_the_work(release, tmp_path, fail):
    # GitHub sometimes carries out a request but returns an empty reply
    add(release, 101, "rock95.jsonl", "old")
    new = tmp_path / "rock95.jsonl"
    new.write_text("new buffer")
    result = release("put", new, fail=fail)
    assert result.returncode == 0, result.stderr
    assert "checking the release" in result.stderr
    assert names(release) == ["rock95.jsonl"]
    assert content(release, "rock95.jsonl") == b"new buffer"


def test_put_still_fails_when_the_upload_never_lands(release, tmp_path):
    add(release, 101, "data.db", "old")
    new = tmp_path / "data.db"
    new.write_text("new")
    result = release("put", new, fail="upload")
    assert result.returncode == 1
    assert "couldn't upload" in result.stderr
    assert content(release, "data.db") == b"old"  # the old copy is untouched
