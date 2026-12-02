"""Command line interface: radio-spotify {ingest,rank,sync,update,auth,import-legacy}."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, datetime, timedelta

from . import edge, store

log = logging.getLogger("radio_spotify")

LOOKBACK_DAYS = 14  # the archive keeps ~9 days; look a bit further to be safe
FINAL_AFTER = timedelta(hours=3)  # the archive is written just after midnight
STATION_NAME = "102.1 The Edge"
REPO_URL = "github.com/dpasut/radio-spotify"
FAR_FUTURE = 2**62
# First day from the current feed. "All Time" counts from here: the 2016-2018 history has a
# 9-year gap after it and would dominate the list for years. It stays in the year playlists.
FIRST_FEED_YEAR = 2026
ALL_TIME_START = int(datetime(2026, 11, 22, tzinfo=edge.TORONTO).timestamp())
# Until then "All Time" would be almost the same list as "This Week", so it isn't created.
ALL_TIME_MIN_HISTORY = timedelta(days=90)


# --- time windows -----------------------------------------------------------


def week_window(now: datetime) -> tuple[int, int]:
    end = int(now.timestamp())
    return end - 7 * 86400, end


def year_window(year: int) -> tuple[int, int]:
    start = datetime(year, 1, 1, tzinfo=edge.TORONTO)
    end = datetime(year + 1, 1, 1, tzinfo=edge.TORONTO)
    return int(start.timestamp()), int(end.timestamp())


def default_years(now: datetime) -> list[int]:
    """This year's playlist, except in 2026: the feed only started in late November."""
    year = now.astimezone(edge.TORONTO).year
    if year == FIRST_FEED_YEAR:
        log.info("skipping the %d playlist; it starts with %d", year, year + 1)
        return []
    return [year]


def playlists(now: datetime, years: list[int]) -> list[tuple[str, str, tuple[int, int]]]:
    """(name, description phrase, window) for every playlist to sync."""
    out = [(f"Top 100 This Week on {STATION_NAME}", "in the last 7 days", week_window(now))]
    for y in years:
        out.append((f"Top 100 on {STATION_NAME} in {y}", f"in {y}", year_window(y)))
    if now.timestamp() >= ALL_TIME_START + ALL_TIME_MIN_HISTORY.total_seconds():
        out.append(
            (
                f"Top 100 on {STATION_NAME} of All Time",
                "since November 2026",
                (ALL_TIME_START, FAR_FUTURE),
            )
        )
    else:
        log.info(
            "skipping the All Time playlist until there are %d days of history",
            ALL_TIME_MIN_HISTORY.days,
        )
    return out


# --- commands -----------------------------------------------------------------


def cmd_ingest(args, conn, now: datetime) -> int:
    today = now.astimezone(edge.TORONTO).date()
    done = store.fetched_days(conn, edge.STATION)
    session = edge.make_session()
    oldest_available: date | None = None
    added = 0
    for back in range(1, LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        if day.isoformat() in done:
            continue
        plays = edge.fetch_day(session, day)
        if plays is None:
            log.debug("no archive for %s", day)
            continue
        oldest_available = day
        n = store.add_plays(conn, edge.STATION, plays)
        added += n
        midnight_after = datetime.combine(
            day + timedelta(days=1), datetime.min.time(), tzinfo=edge.TORONTO
        )
        if plays and now >= midnight_after + FINAL_AFTER:  # empty days get re-checked
            store.mark_fetched(conn, edge.STATION, day.isoformat(), len(plays))
        log.info("%s: %d plays (%d new)", day, len(plays), n)

    if done and oldest_available:
        newest_done = max(date.fromisoformat(d) for d in done)
        if newest_done < oldest_available - timedelta(days=1):
            log.warning(
                "gap in history: nothing between %s and %s (the archive only keeps about 9 days)",
                newest_done,
                oldest_available,
            )
    log.info("ingest finished: %d new plays, %d total", added, store.play_count(conn))
    return 0


def cmd_rank(args, conn, now: datetime) -> int:
    if args.window == "week":
        window = week_window(now)
    elif args.window == "year":
        window = year_window(args.year or now.astimezone(edge.TORONTO).year)
    else:
        window = (ALL_TIME_START, FAR_FUTURE)
    for i, r in enumerate(store.rank(conn, edge.STATION, *window, limit=args.n), 1):
        print(f"{i:3}. {r.plays:4} plays  {r.artist} - {r.song}")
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
    years = args.year or default_years(now)
    synced = 0
    for name, phrase, window in playlists(now, years):
        ranked = store.rank(conn, edge.STATION, *window, now=now.timestamp())
        stats: dict = {}
        ids = spotify.resolve_tracks(
            sp, conn, ((r.artist, r.song) for r in ranked), cache=cache, stats=stats
        )
        description = (
            f"The most-played songs on {STATION_NAME} {phrase}. Updated "
            f"{now.astimezone(edge.TORONTO):%Y-%m-%d}. {REPO_URL}"
        )
        log.info(
            "%s%r: %d tracks (checked the top %d songs, %d not on Spotify)",
            "[dry run] " if args.dry_run else "",
            name,
            len(ids),
            stats["checked"],
            stats["missed"],
        )
        if args.dry_run or spotify.sync_playlist(sp, name, ids, description, me):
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="radio-spotify",
        description="Turn 102.1 the Edge's play history into Spotify playlists.",
    )
    p.add_argument(
        "--db",
        default=os.environ.get("RADIO_DB_PATH", "data.db"),
        help="SQLite database path (default: data.db, or $RADIO_DB_PATH)",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("ingest", help="fetch recent days of play history")

    r = sub.add_parser("rank", help="print the most-played songs (no Spotify needed)")
    r.add_argument("--window", choices=["week", "year", "all"], default="week")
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

    sub.add_parser("auth", help="log in to Spotify and print a refresh token for CI")

    legacy = sub.add_parser("import-legacy", help="import plays from the old Python 2 data.db")
    legacy.add_argument("legacy_db")
    return p


COMMANDS = {
    "ingest": cmd_ingest,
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
    conn = store.connect(args.db)
    try:
        return COMMANDS[args.command](args, conn, datetime.now(edge.TORONTO))
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
