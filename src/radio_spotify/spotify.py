"""Spotify auth, track search, and playlist sync."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import time
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher
from typing import Any, Protocol

import spotipy
from spotipy.cache_handler import CacheFileHandler, MemoryCacheHandler
from spotipy.oauth2 import SpotifyOAuth

from . import store

log = logging.getLogger(__name__)

SCOPE = "playlist-modify-public playlist-modify-private playlist-read-private"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
MISS_RETRY_SECONDS = 30 * 86400
DEFAULT_LENGTH = 100


class SpotifyClient(Protocol):
    """The parts of spotipy.Spotify used here, so tests can pass a small fake."""

    def search(self, q: str, /, *, limit: int, type: str) -> Any: ...
    def current_user_playlists(self, *, limit: int) -> Any: ...
    def next(self, result: Any, /) -> Any: ...
    def current_user_playlist_create(
        self, name: str, /, *, public: bool, description: str
    ) -> Any: ...
    def playlist_change_details(self, playlist_id: str, /, *, description: str) -> Any: ...
    def playlist_replace_items(self, playlist_id: str, items: list[str], /) -> Any: ...
    def playlist_add_items(self, playlist_id: str, items: list[str], /) -> Any: ...


# --- auth -----------------------------------------------------------------


def make_auth(interactive: bool = False) -> SpotifyOAuth:
    """OAuth manager reading SPOTIPY_CLIENT_ID / SPOTIPY_CLIENT_SECRET from the environment.

    With SPOTIFY_REFRESH_TOKEN set (CI), the token lives only in memory and spotipy refreshes
    it on first use. Otherwise tokens are cached in a local file, and the first run opens a
    browser to log in.
    """
    refresh = os.environ.get("SPOTIFY_REFRESH_TOKEN")
    if refresh and not interactive:
        cache = MemoryCacheHandler(
            {"access_token": "", "refresh_token": refresh, "expires_at": 0, "scope": SCOPE}
        )
    else:
        cache = CacheFileHandler(
            cache_path=os.environ.get("SPOTIFY_CACHE_PATH", ".spotify-token-cache")
        )
    return SpotifyOAuth(
        scope=SCOPE,
        redirect_uri=os.environ.get("SPOTIPY_REDIRECT_URI", DEFAULT_REDIRECT_URI),
        cache_handler=cache,
        open_browser=interactive,
    )


def make_client(auth: SpotifyOAuth) -> spotipy.Spotify:
    return spotipy.Spotify(auth_manager=auth, requests_timeout=20, retries=3)


# --- search ---------------------------------------------------------------

# "ft. X", "ft.X", "feat. X", "featuring X", "w/ X"
_FEAT = re.compile(r"\s+(?:ft\b\.?|feat\b\.?|featuring\b|w/).*$", re.I)
_BRACKETS = re.compile(r"\s*[(\[][^)\]]*(?:[)\]]|$)")  # also an unclosed "(LIVE IN INDIE88 STU"
TRUNCATED_AT = 30  # Indie88 cuts artist and title off at 30 characters


def _drop_cut_off_word(s: str) -> str:
    """'WHO TAUGHT YOU TO LIVE LIKE TH' -> 'WHO TAUGHT YOU TO LIVE LIKE'."""
    if len(s) >= TRUNCATED_AT and " " in s:
        return s.rsplit(" ", 1)[0]
    return s


def clean_artist(artist: str) -> str:
    cleaned = _FEAT.sub("", artist).strip()
    return _drop_cut_off_word(cleaned) if cleaned == artist.strip() else cleaned


def clean_title(title: str) -> str:
    cleaned = _BRACKETS.sub("", _FEAT.sub("", title)).strip()
    if cleaned == title.strip():
        cleaned = _drop_cut_off_word(cleaned)
    return cleaned or title.strip()


# Letters that NFKD doesn't decompose to ASCII ("LØLØ" would otherwise become "ll")
_LETTERS = str.maketrans(
    {
        "ø": "o",
        "Ø": "O",
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "ß": "ss",
        "ł": "l",
        "Ł": "L",
        "đ": "d",
        "Đ": "D",
        "þ": "th",
    }
)


def _norm(s: str) -> str:
    """'Florence + The Machine' and 'FLORENCE AND THE MACHINE' -> 'florence and the machine'.

    Apostrophes are dropped rather than spaced out, so "DEXY'S" matches "Dexys".
    """
    s = re.sub(r"['\u2019\u2018`]", "", s)
    s = unicodedata.normalize("NFKD", s.translate(_LETTERS)).encode("ascii", "ignore").decode()
    s = re.sub(r"\s*[&+]\s*", " and ", s.lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _artist_matches(wanted: str, track: dict) -> bool:
    w = _norm(wanted)
    names = [_norm(a["name"]) for a in track.get("artists", [])]
    return any(n and (n == w or n in w or w in n) for n in names)


# Stations misspell names ("NOAH KAHN", "Ozzy Osborne"). A name this similar counts as the same
# artist, but only when the song title matches too, so a near miss can't pick another band.
ARTIST_TYPO_RATIO = 0.9


def _artist_nearly_matches(wanted: str, track: dict) -> bool:
    w = _norm(wanted)
    return any(
        SequenceMatcher(None, w, _norm(a["name"])).ratio() >= ARTIST_TYPO_RATIO
        for a in track.get("artists", [])
    )


def _title_matches(wanted: str, track: dict) -> bool:
    """Same song title, ignoring version labels ("- Remastered 2011", "(Live)")."""
    name = re.sub(r"\s-\s.*$", "", track.get("name") or "")
    return _norm(_BRACKETS.sub("", name)) == _norm(wanted)


# Versions to pass over when another is available: "Song - Live at Wembley", "Song (Demo)",
# "Song - Re-Recorded", or anything from an album like "Live at the BBC" or "MTV Unplugged".
# Remasters are fine. Only version labels count, so "Live and Let Die" and Hole's
# "Live Through This" aren't affected.
_UNWANTED_LABEL = re.compile(r"(?i)\b(?:live|demo|re-?record(?:ed|ing)?|rehearsal)\b")
_LIVE_ALBUM = re.compile(r"(?i)\blive (?:at|in|from|on)\b|[(\[]live[)\]]|\bunplugged\b")

# Bump when the search rules change, so cached results from the old rules get searched again.
SEARCH_VERSION = 3  # 2: prefer studio versions; 3: apostrophes and typos in artist names


def is_unwanted_version(track: dict) -> bool:
    name = track.get("name") or ""
    labels = re.findall(r"\s-\s(.+)$", name) + re.findall(r"[(\[]([^)\]]*)[)\]]", name)
    album = (track.get("album") or {}).get("name") or ""
    return any(_UNWANTED_LABEL.search(label) for label in labels) or bool(_LIVE_ALBUM.search(album))


def search_track(sp: SpotifyClient, artist: str, song: str) -> str | None:
    """Best-effort Spotify track id for a station's (artist, song), or None.

    Takes the first result by the right artist, passing over live, demo and re-recorded
    versions unless they're all there is.
    """
    a, t = clean_artist(artist).replace('"', ""), clean_title(song).replace('"', "")
    # (query, title-only?). The title-only search is a last resort for misspelled artists that
    # the other two can't find; from it, only results with the same title count.
    queries = [(f'track:"{t}" artist:"{a}"', False), (f"{a} {t}", False), (f'track:"{t}"', True)]
    fallback = None
    for q, title_only in queries:
        if title_only and fallback:
            break
        items = sp.search(q, limit=10, type="track")["tracks"]["items"]
        for track in items:
            if not track:
                continue
            same_title = _title_matches(t, track)
            artist_ok = _artist_matches(a, track) and (same_title or not title_only)
            if not artist_ok and not (same_title and _artist_nearly_matches(a, track)):
                continue
            if not is_unwanted_version(track):
                return track["id"]
            fallback = fallback or track["id"]
    return fallback


def resolve_tracks(
    sp: SpotifyClient,
    conn: sqlite3.Connection,
    songs: Iterable[tuple[str, str]],
    want: int = DEFAULT_LENGTH,
    cache: dict | None = None,
    stats: dict | None = None,
) -> list[str]:
    """Spotify ids for songs in order, skipping misses, until `want` unique ids are found.

    If given, `stats` gets "checked" (songs looked at) and "missed" (no match) counts.
    """
    stats = {} if stats is None else stats
    stats.update(checked=0, missed=0)
    cache = store.load_track_cache(conn) if cache is None else cache
    now = time.time()
    ids: list[str] = []
    for artist, song in songs:
        if len(ids) >= want:
            break
        stats["checked"] += 1
        hit = cache.get((artist, song))
        if hit and hit[2] >= SEARCH_VERSION and (hit[0] or now - hit[1] < MISS_RETRY_SECONDS):
            sid = hit[0]
        else:
            sid = search_track(sp, artist, song)
            store.save_track(conn, artist, song, sid, SEARCH_VERSION)
            cache[(artist, song)] = (sid, int(now), SEARCH_VERSION)
            if sid is None:
                log.info("no Spotify match for %s - %s", artist, song)
        if sid is None:
            stats["missed"] += 1
        elif sid not in ids:
            ids.append(sid)
    return ids


# --- playlists ------------------------------------------------------------


def find_playlist(sp: SpotifyClient, name: str, me: str) -> str | None:
    page = sp.current_user_playlists(limit=50)
    while page:
        for p in page["items"]:
            if p and p["name"] == name and p["owner"]["id"] == me:
                return p["id"]
        page = sp.next(page) if page.get("next") else None
    return None


def sync_playlist(
    sp: SpotifyClient,
    name: str,
    track_ids: list[str],
    description: str,
    me: str,
    length: int = DEFAULT_LENGTH,
    min_tracks: int = 20,
) -> str | None:
    """Create or overwrite a playlist with up to `length` tracks. Returns its id, or None if
    skipped because too few tracks were found (so a bad run can't empty a playlist)."""
    track_ids = list(dict.fromkeys(track_ids))[:length]
    min_tracks = min(min_tracks, length)
    if len(track_ids) < min_tracks:
        log.warning(
            "only %d tracks for %r (need %d); leaving it unchanged",
            len(track_ids),
            name,
            min_tracks,
        )
        return None
    pid = find_playlist(sp, name, me)
    if pid is None:
        pid = sp.current_user_playlist_create(name, public=True, description=description)["id"]
        log.info("created playlist %r", name)
    else:
        sp.playlist_change_details(pid, description=description)
    sp.playlist_replace_items(pid, track_ids[:100])
    for i in range(100, len(track_ids), 100):
        sp.playlist_add_items(pid, track_ids[i : i + 100])
    log.info("updated %r with %d tracks", name, len(track_ids))
    return pid
