"""Command line interface: radio-spotify {ingest,poll,rank,sync,update,auth,import-legacy}."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import UTC, date, datetime, timedelta

from . import buffer, store
from .common import make_session
from .stations import STATIONS, Station

log = logging.getLogger("radio_spotify")

FINAL_AFTER = timedelta(hours=3)  # a day's history is complete soon after midnight
# Polled stations' days stay open longer: a late poll can still add songs from yesterday, and
# re-reading a day from the buffer is harmless (plays are only stored once).
POLLED_FINAL_AFTER = timedelta(days=2)
REPO_URL = "github.com/dpasut/radio-spotify"
FAR_FUTURE = 2**62
# "All Time" waits until a station has this much history; before that it would be almost the
# same list as "This Week".
ALL_TIME_MIN_HISTORY = timedelta(days=90)


# --- time windows -----------------------------------------------------------


def week_window(now: datetime, station: Station) -> tuple[int, int]:
    """The last 7 complete days, midnight to midnight in the station's time zone.

    Ingest only stores complete days, so ending at the last midnight (rather than now) makes
    every run cover exactly a week of plays.
    """
    today = station.local_date(now)
    start = station.midnight(today - timedelta(days=7))
    end = station.midnight(today)
    return int(start.timestamp()), int(end.timestamp())


def year_window(year: int, station: Station) -> tuple[int, int]:
    start = station.midnight(date(year, 1, 1))
    end = station.midnight(date(year + 1, 1, 1))
    return int(start.timestamp()), int(end.timestamp())


def default_years(now: datetime, station: Station) -> list[int]:
    """The year playlists to update by default.

    - This year's, unless the station's feed started partway through this year.
    - In January, last year's too, so it gets finished with the year's final days. That
      includes the partial year the feed started in (for the first stations, Nov-Dec 2026).
    """
    today = station.local_date(now)
    years = []
    if today.month == 1 and today.year - 1 >= station.feed_start.year:
        years.append(today.year - 1)
    if today.year == station.feed_start.year:
        log.info(
            "skipping %s's %d playlist until it's finished; its feed started on %s",
            station.name,
            today.year,
            station.feed_start,
        )
    else:
        years.append(today.year)
    return years


def playlists(
    now: datetime, years: list[int] | None, station: Station, length: int = 100
) -> list[tuple[str, str, tuple[int, int]]]:
    """(name, description phrase, window) for every playlist to sync for a station.

    `years` are the year playlists to include; None means this year's (see default_years).
    """
    name = station.name
    years = default_years(now, station) if years is None else years
    top = f"Top {length}"
    out = [(f"{top} This Week on {name}", "in the last 7 days", week_window(now, station))]
    for y in years:
        out.append((f"{top} on {name} in {y}", f"in {y}", year_window(y, station)))
    start = station.all_time_start
    if now.timestamp() >= start + ALL_TIME_MIN_HISTORY.total_seconds():
        since = f"since {station.feed_start:%B %Y}"
        out.append((f"{top} on {name} of All Time", since, (start, FAR_FUTURE)))
    else:
        log.info(
            "skipping %s's All Time playlist until it has %d days of history",
            name,
            ALL_TIME_MIN_HISTORY.days,
        )
    return out


def selected(args) -> list[Station]:
    keys = getattr(args, "station", None) or list(STATIONS)
    return [STATIONS[k] for k in keys]


# --- commands -----------------------------------------------------------------


def cmd_ingest(args, conn, now: datetime) -> int:
    session = make_session()
    failed = []
    for station in selected(args):
        try:
            ingest_station(conn, session, station, now)
        except Exception:
            # Keep going: the other stations' plays still need saving.
            log.exception("ingest failed for %s", station.name)
            failed.append(station.name)
    log.info("ingest finished: %d plays in the database", store.play_count(conn))
    return 1 if failed else 0


def ingest_station(conn, session, station: Station, now: datetime) -> None:
    today = station.local_date(now)
    done = store.fetched_days(conn, station.key)
    oldest_available: date | None = None
    added = 0
    for back in range(1, station.lookback_days + 1):
        day = today - timedelta(days=back)
        if day.isoformat() in done:
            continue
        plays = station.feed.fetch_day(session, day)
        if plays is None:
            log.debug("%s: no history for %s", station.key, day)
            continue
        n = store.add_plays(conn, station.key, plays)
        added += n
        if plays:
            oldest_available = day
            midnight_after = station.midnight(day + timedelta(days=1))
            settle = POLLED_FINAL_AFTER if station.polled else FINAL_AFTER
            if now >= midnight_after + settle:  # empty days get re-checked
                store.mark_fetched(conn, station.key, day.isoformat(), len(plays))
        log.info("%s %s: %d plays (%d new)", station.key, day, len(plays), n)

    if done and oldest_available:
        newest_done = max(date.fromisoformat(d) for d in done)
        if newest_done < oldest_available - timedelta(days=1):
            log.warning(
                "gap in %s history: nothing between %s and %s (it only keeps %s)",
                station.name,
                newest_done,
                oldest_available,
                station.retention,
            )
    log.info("%s: %d new plays", station.name, added)


def rank_window(args, station: Station, now: datetime) -> tuple[int, int]:
    if args.window == "week":
        return week_window(now, station)
    if args.window == "year":
        return year_window(args.year or station.local_date(now).year, station)
    if args.window == "everything":
        return (0, FAR_FUTURE)
    return (station.all_time_start, FAR_FUTURE)  # all-time (or its old name, all)


def cmd_poll(args, conn, now: datetime) -> int:
    """Add stations' recent songs to their buffers (for feeds that only show the last few hours)."""
    session = make_session()
    stations = [st for st in selected(args) if st.polled]
    failed = []
    for station in stations:
        path = buffer.path_for(station.key)
        try:
            before = buffer.load(path) or []
            recent = station.feed.fetch_recent(session)
            if not recent:
                # The feed always lists its last 50 songs, so nothing at all means its format
                # changed or it's broken; fail rather than look like a quiet hour.
                raise ValueError(f"{station.name}'s feed returned no songs")
            if before and recent:
                newest_buffered = max(p.played_at for p in before)
                oldest_seen = min(p.played_at for p in recent)
                if oldest_seen > newest_buffered:
                    log.warning(
                        "%s: polls were missed; plays between %s and %s are lost",
                        station.name,
                        datetime.fromtimestamp(newest_buffered, station.tz),
                        datetime.fromtimestamp(oldest_seen, station.tz),
                    )
            added, total = buffer.merge(path, recent, now=now.timestamp())
            log.info("%s: %d new plays (%d in the buffer)", station.name, added, total)
        except Exception:
            log.exception("poll failed for %s", station.name)
            failed.append(station.name)
    return 1 if failed else 0


def cmd_rank(args, conn, now: datetime) -> int:
    """Most-played songs across the selected stations (default: all), with a per-station split."""
    stations = selected(args)
    per_station = {
        st.key: store.rank(
            conn, st.key, *rank_window(args, st, now), limit=None, now=now.timestamp()
        )
        for st in stations
    }
    songs = store.combine(per_station, now=now.timestamp(), limit=args.n)
    for i, c in enumerate(songs, 1):
        split = ""
        if len(stations) > 1:
            parts = [f"{STATIONS[k].name} {n}" for k, n in sorted(c.by_station.items())]
            split = f"  ({', '.join(parts)})"
        print(f"{i:3}. {c.plays:4} plays  {c.artist} - {c.song}{split}")
    return 0


def _have_credentials() -> bool:
    missing = [v for v in ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET") if not os.environ.get(v)]
    if missing:
        log.error(
            "set %s: copy .env.example to .env, fill it in, then run `set -a; . ./.env; set +a`",
            " and ".join(missing),
        )
    return not missing


def cmd_sync(args, conn, now: datetime) -> int:
    from . import spotify  # deferred so ingest/rank work without spotipy configured

    if not _have_credentials():
        return 2
    auth = spotify.make_auth()
    sp = spotify.make_client(auth)
    me = sp.me()["id"]
    cache = store.load_track_cache(conn)
    years = args.year  # None: each station's default
    synced = 0
    length = args.length
    jobs = [(st, *p) for st in selected(args) for p in playlists(now, years, st, length)]
    for station, name, phrase, window in jobs:
        # Rank extra songs so a few Spotify misses don't leave the playlist short
        ranked = store.rank(conn, station.key, *window, limit=length * 3, now=now.timestamp())
        stats: dict = {}
        songs = ((r.artist, r.song) for r in ranked)
        ids = spotify.resolve_tracks(sp, conn, songs, want=length, cache=cache, stats=stats)
        description = (
            f"The most-played songs on {station.name} {phrase}. Updated "
            f"{station.local_date(now)}. {REPO_URL}"
        )
        log.info(
            "%s%r: %d tracks (checked the top %d songs, %d not on Spotify)",
            "[dry run] " if args.dry_run else "",
            name,
            len(ids),
            stats["checked"],
            stats["missed"],
        )
        if args.dry_run or spotify.sync_playlist(sp, name, ids, description, me, length):
            synced += 1

    _warn_if_refresh_token_rotated(auth)
    if synced == 0:
        log.error("no playlists were updated")
        return 1
    return 0


def _warn_if_refresh_token_rotated(auth) -> None:
    old = os.environ.get("SPOTIFY_REFRESH_TOKEN")
    token = auth.cache_handler.get_cached_token() or {}
    if old and token.get("refresh_token") and token["refresh_token"] != old:
        msg = (
            "Spotify issued a new refresh token; update the SPOTIFY_REFRESH_TOKEN secret"
            " (run `radio-spotify auth` locally)"
        )
        print(f"::warning::{msg}" if os.environ.get("GITHUB_ACTIONS") else msg, file=sys.stderr)


def cmd_update(args, conn, now: datetime) -> int:
    return cmd_ingest(args, conn, now) or cmd_sync(args, conn, now)


def cmd_auth(args, conn, now: datetime) -> int:
    from . import spotify

    if not _have_credentials():
        return 2

    auth = spotify.make_auth(interactive=True)
    me = spotify.make_client(auth).me()
    token = auth.cache_handler.get_cached_token()
    print(f"Logged in as {me['id']}. Token cached for local runs.")
    print("For GitHub Actions, save this as the SPOTIFY_REFRESH_TOKEN secret (keep it private):")
    print(token["refresh_token"])
    return 0


def cmd_import_legacy(args, conn, now: datetime) -> int:
    counts = store.import_legacy(conn, args.legacy_db)
    for station, n in sorted(counts.items()):
        log.info("imported %d %s plays from %s", n, station, args.legacy_db)
    return 0


# --- entry point --------------------------------------------------------------


def playlist_length(value: str) -> int:
    n = int(value)
    if not 1 <= n <= 1000:
        raise argparse.ArgumentTypeError("must be between 1 and 1000")
    return n


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="radio-spotify",
        description="Turn Toronto radio stations' play history into Spotify playlists.",
    )
    p.add_argument(
        "--db",
        default=os.environ.get("RADIO_DB_PATH", "data.db"),
        help="SQLite database path (default: data.db, or $RADIO_DB_PATH)",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    def add_station_filter(parser):
        parser.add_argument(
            "--station",
            choices=list(STATIONS),
            action="append",
            help="only this station; repeatable (default: all)",
        )

    add_station_filter(sub.add_parser("ingest", help="fetch recent days of play history"))
    add_station_filter(
        sub.add_parser(
            "poll", help="add recent songs to the buffer, for stations that only show a few hours"
        )
    )

    r = sub.add_parser("rank", help="print the most-played songs (no Spotify needed)")
    add_station_filter(r)
    r.add_argument(
        "--window",
        choices=["week", "year", "all-time", "everything", "all"],
        default="week",
        help="week: the last 7 complete days (default); year: a calendar year (--year); "
        "all-time: since each station's start date, like the All Time playlists; "
        "everything: every play in the database, including 2013-2018 "
        "(all is an older name for all-time)",
    )
    r.add_argument("--year", type=int, help="year for --window year (default: this year)")
    r.add_argument("-n", type=int, default=25, help="how many songs to show")

    for name, help_ in [("sync", "update the Spotify playlists"), ("update", "ingest, then sync")]:
        s = sub.add_parser(name, help=help_)
        s.add_argument(
            "--year",
            type=int,
            action="append",
            help="year playlist(s) to update; repeatable (default: this year)",
        )
        s.add_argument(
            "--dry-run", action="store_true", help="search Spotify but don't change any playlists"
        )
        s.add_argument(
            "--length",
            type=playlist_length,
            default=100,
            help="songs per playlist, 1-1000 (default: 100; also used in the playlist names)",
        )
        add_station_filter(s)

    sub.add_parser("auth", help="log in to Spotify and print a refresh token for CI")

    legacy = sub.add_parser("import-legacy", help="import plays from the old Python 2 data.db")
    legacy.add_argument("legacy_db")
    return p


COMMANDS = {
    "ingest": cmd_ingest,
    "poll": cmd_poll,
    "rank": cmd_rank,
    "sync": cmd_sync,
    "update": cmd_update,
    "auth": cmd_auth,
    "import-legacy": cmd_import_legacy,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s"
    )
    if not args.verbose:
        logging.getLogger("urllib3").setLevel(logging.WARNING)
    # poll only writes buffers, so it doesn't open (or create) the database
    conn = store.connect(":memory:" if args.command == "poll" else args.db)
    try:
        return COMMANDS[args.command](args, conn, datetime.now(UTC))
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
