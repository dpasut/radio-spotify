import time

import pytest

from radio_spotify import spotify, store


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Mumford & Sons Ft. Hozier", "Mumford & Sons"),
        ("Weezer ft. Wednesday", "Weezer"),
        ("Artist featuring Someone", "Artist"),
        ("The Beaches", "The Beaches"),
        ("Florence + The Machine", "Florence + The Machine"),
        ("JUSTICE ft.TAME IMPALA, SZA, K", "JUSTICE"),
        ("NOAH KAHAN w/ POST MALONE", "NOAH KAHAN"),
        ("TEGAN AND SARA ft. LIGHTS & FE", "TEGAN AND SARA"),
        ("SOFT FEATHERS", "SOFT FEATHERS"),
        ("THE ACADEMY IS... AND FRIENDS X", "THE ACADEMY IS... AND FRIENDS"),
    ],
)
def test_clean_artist(raw, expected):
    assert spotify.clean_artist(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("The Cave", "The Cave"),
        ("Into The Void", "Into The Void"),
        ("Song (Remastered 2005)", "Song"),
        ("Song [Radio Edit]", "Song"),
        ("Song ft. Someone", "Song"),
        ("(Untitled)", "(Untitled)"),
        ("READY NOW (LIVE IN INDIE88 STU", "READY NOW"),
        ("WHO TAUGHT YOU TO LIVE LIKE TH", "WHO TAUGHT YOU TO LIVE LIKE"),
        ("WHERE HAVE ALL THE GOOD PEOPLE", "WHERE HAVE ALL THE GOOD"),
        ("FLOWERS DOWN A FIRE ESCAPE", "FLOWERS DOWN A FIRE ESCAPE"),
    ],
)
def test_clean_title(raw, expected):
    assert spotify.clean_title(raw) == expected


def track(tid, *artists):
    return {"id": tid, "artists": [{"name": a} for a in artists]}


class FakeSpotify:
    def __init__(self, search_results=None, playlist_pages=None):
        self.search_results = search_results or {}
        self.searches = []
        self.pages = playlist_pages or [{"items": [], "next": None}]
        self.calls = []

    # search
    def search(self, q, limit, type):
        self.searches.append(q)
        return {"tracks": {"items": self.search_results.get(q, [])}}

    # playlists
    def current_user_playlists(self, limit):
        return self.pages[0]

    def next(self, page):
        return self.pages[self.pages.index(page) + 1]

    def current_user_playlist_create(self, name, public, description):
        self.calls.append(("create", name))
        return {"id": "new"}

    def playlist_change_details(self, pid, description):
        self.calls.append(("details", pid))

    def playlist_replace_items(self, pid, items):
        self.calls.append(("replace", pid, list(items)))

    def playlist_add_items(self, pid, items):
        self.calls.append(("add", pid, list(items)))


def test_search_prefers_field_query_and_checks_artist():
    sp = FakeSpotify(
        {
            'track:"The Cave" artist:"Mumford & Sons"': [
                track("cover", "Some Cover Band"),
                track("real", "Mumford & Sons"),
            ],
        }
    )
    assert spotify.search_track(sp, "Mumford & Sons Ft. Hozier", "The Cave") == "real"
    assert len(sp.searches) == 1


def test_search_falls_back_to_plain_query():
    sp = FakeSpotify({"Beyonce Halo": [track("halo", "Beyoncé")]})
    assert spotify.search_track(sp, "Beyonce", "Halo") == "halo"
    assert sp.searches == ['track:"Halo" artist:"Beyonce"', "Beyonce Halo"]


def test_search_rejects_wrong_artist():
    sp = FakeSpotify({"A x": [track("wrong", "Somebody Else")]})
    assert spotify.search_track(sp, "A", "x") is None


def test_resolve_tracks_uses_cache_dedupes_and_caches_misses():
    conn = store.connect(":memory:")
    store.save_track(conn, "Cached", "song", "cached-id", spotify.SEARCH_VERSION)
    sp = FakeSpotify({'track:"x" artist:"A"': [track("a-id", "A")]})
    songs = [("Cached", "song"), ("A", "x"), ("A", "x (Live)"), ("Missing", "song")]
    sp.search_results['track:"x" artist:"A"'] = [track("a-id", "A")]
    stats = {}
    ids = spotify.resolve_tracks(sp, conn, songs, stats=stats)
    assert stats == {"checked": 4, "missed": 1}
    # "x (Live)" cleans to "x" and resolves to the same id, so it's deduped
    assert ids == ["cached-id", "a-id"]
    assert store.load_track_cache(conn)[("Missing", "song")][0] is None

    n = len(sp.searches)
    spotify.resolve_tracks(sp, conn, songs)
    assert len(sp.searches) == n  # hits and recent misses both come from the cache


def test_resolve_tracks_retries_old_misses(monkeypatch):
    conn = store.connect(":memory:")
    store.save_track(conn, "Missing", "song", None, spotify.SEARCH_VERSION)
    sp = FakeSpotify()
    cache = store.load_track_cache(conn)
    spotify.resolve_tracks(sp, conn, [("Missing", "song")], cache=cache)
    assert sp.searches == []
    monkeypatch.setattr(time, "time", lambda: 10**10)
    spotify.resolve_tracks(sp, conn, [("Missing", "song")], cache=cache)
    assert len(sp.searches) == 3  # field search, plain search, title-only search


def test_resolve_tracks_stops_at_want():
    conn = store.connect(":memory:")
    for i in range(10):
        store.save_track(conn, f"a{i}", "s", f"id{i}", spotify.SEARCH_VERSION)
    sp = FakeSpotify()
    assert spotify.resolve_tracks(sp, conn, [(f"a{i}", "s") for i in range(10)], want=3) == [
        "id0",
        "id1",
        "id2",
    ]


def test_find_playlist_paginates_and_checks_owner():
    p1 = {"items": [{"id": "x", "name": "Top", "owner": {"id": "someone"}}, None], "next": "page2"}
    p2 = {"items": [{"id": "mine", "name": "Top", "owner": {"id": "me"}}], "next": None}
    sp = FakeSpotify(playlist_pages=[p1, p2])
    assert spotify.find_playlist(sp, "Top", "me") == "mine"
    assert spotify.find_playlist(sp, "Other", "me") is None


def test_sync_creates_and_replaces():
    sp = FakeSpotify()
    ids = [f"t{i}" for i in range(30)] + ["t0"]
    assert spotify.sync_playlist(sp, "Top", ids, "desc", "me") == "new"
    assert sp.calls[0] == ("create", "Top")
    assert sp.calls[1] == ("replace", "new", [f"t{i}" for i in range(30)])


def test_sync_updates_existing():
    page = {"items": [{"id": "pl", "name": "Top", "owner": {"id": "me"}}], "next": None}
    sp = FakeSpotify(playlist_pages=[page])
    spotify.sync_playlist(sp, "Top", [f"t{i}" for i in range(25)], "desc", "me")
    assert [c[0] for c in sp.calls] == ["details", "replace"]


def test_sync_refuses_to_shrink_playlist_to_nothing():
    sp = FakeSpotify()
    assert spotify.sync_playlist(sp, "Top", ["t1", "t2"], "desc", "me") is None
    assert sp.calls == []


def test_ci_auth_uses_refresh_token_without_prompting(monkeypatch):
    monkeypatch.setenv("SPOTIPY_CLIENT_ID", "id")
    monkeypatch.setenv("SPOTIPY_CLIENT_SECRET", "secret")
    monkeypatch.setenv("SPOTIFY_REFRESH_TOKEN", "stored-refresh")
    auth = spotify.make_auth()
    seen = []

    def fake_refresh(refresh_token):
        seen.append(refresh_token)
        return {
            "access_token": "fresh",
            "refresh_token": refresh_token,
            "expires_at": int(time.time()) + 3600,
            "scope": spotify.SCOPE,
        }

    monkeypatch.setattr(auth, "refresh_access_token", fake_refresh)
    monkeypatch.setattr(
        auth, "get_auth_response", lambda *a, **k: pytest.fail("tried to prompt for login")
    )
    assert auth.get_access_token(as_dict=False) == "fresh"
    assert seen == ["stored-refresh"]


@pytest.mark.parametrize(
    ("station", "spotify_name"),
    [
        ("FLORENCE AND THE MACHINE", "Florence + The Machine"),
        ("MUMFORD AND SONS", "Mumford & Sons"),
        ("Mumford & Sons", "Mumford & Sons"),
        ("LOLO", "LØLØ"),
        ("SIGUR ROS", "Sigur Rós"),
        ("DEXY'S MIDNIGHT RUNNERS", "Dexys Midnight Runners"),
        ("Guns N’ Roses", "Guns N' Roses"),
        ("GUNS N ROSES", "Guns N' Roses"),
        ("BEYONCE", "Beyoncé"),
    ],
)
def test_artist_matches_spelling_variants(station, spotify_name):
    assert spotify._artist_matches(station, track("t", spotify_name))


def test_artist_match_still_rejects_other_artists():
    assert not spotify._artist_matches("FLORENCE AND THE MACHINE", track("t", "The Machine Gun"))
    assert not spotify._artist_matches("LOLO", track("t", "Lizzo"))


def test_sync_respects_length():
    sp = FakeSpotify()
    ids = [f"t{i}" for i in range(250)]
    spotify.sync_playlist(sp, "Top", ids, "desc", "me", length=150)
    assert sp.calls[1] == ("replace", "new", ids[:100])
    assert sp.calls[2] == ("add", "new", ids[100:150])


def test_short_playlists_lower_the_minimum():
    sp = FakeSpotify()
    assert spotify.sync_playlist(sp, "Top", ["t1", "t2", "t3"], "desc", "me", length=3) == "new"
    assert sp.calls[1] == ("replace", "new", ["t1", "t2", "t3"])


def test_real_client_fits_the_protocol(monkeypatch):
    # Checked by ty: a real spotipy.Spotify must satisfy SpotifyClient.
    monkeypatch.setenv("SPOTIPY_CLIENT_ID", "id")
    monkeypatch.setenv("SPOTIPY_CLIENT_SECRET", "secret")
    client: spotify.SpotifyClient = spotify.make_client(spotify.make_auth())
    assert client is not None


def version(name, album="Greatest Hits"):
    return {"id": name, "name": name, "artists": [{"name": "Queen"}], "album": {"name": album}}


@pytest.mark.parametrize(
    ("name", "album", "unwanted"),
    [
        ("Bohemian Rhapsody", "A Night at the Opera", False),
        ("Bohemian Rhapsody - Remastered 2011", "A Night at the Opera", False),
        ("Bohemian Rhapsody - Live at Wembley '86", "Live at Wembley '86", True),
        ("Bohemian Rhapsody (Live)", "Hits", True),
        ("Bohemian Rhapsody - Live Aid", "Hits", True),
        ("Love of My Life - Demo", "Hits", True),
        ("Song - Re-Recorded", "Hits", True),
        ("Song (Taylor's Version)", "Hits", False),
        ("Live and Let Die", "Wings Greatest", False),
        ("Doll Parts", "Live Through This", False),
        ("Alive", "Ten", False),
        ("About a Girl", "MTV Unplugged in New York", True),
        ("Song", "Live at the BBC", True),
        ("Song", "Hits (Live)", True),
    ],
)
def test_is_unwanted_version(name, album, unwanted):
    assert spotify.is_unwanted_version(version(name, album)) is unwanted


def test_search_passes_over_live_versions():
    sp = FakeSpotify(
        {
            'track:"Bohemian Rhapsody" artist:"Queen"': [
                version("Bohemian Rhapsody - Live Aid"),
                version("Bohemian Rhapsody - Remastered 2011"),
            ]
        }
    )
    assert spotify.search_track(sp, "Queen", "Bohemian Rhapsody") == (
        "Bohemian Rhapsody - Remastered 2011"
    )


def test_search_tries_the_second_query_before_settling_for_live():
    sp = FakeSpotify(
        {
            'track:"Song" artist:"Queen"': [version("Song - Live")],
            "Queen Song": [version("Song")],
        }
    )
    assert spotify.search_track(sp, "Queen", "Song") == "Song"


def test_search_uses_a_live_version_if_its_all_there_is():
    sp = FakeSpotify({'track:"Song" artist:"Queen"': [version("Song - Live at Wembley")]})
    assert spotify.search_track(sp, "Queen", "Song") == "Song - Live at Wembley"


def test_results_from_older_search_rules_are_redone():
    conn = store.connect(":memory:")
    store.save_track(conn, "Queen", "Song", "old-live-id", 1)  # from before this version
    sp = FakeSpotify({'track:"Song" artist:"Queen"': [version("Song")]})
    assert spotify.resolve_tracks(sp, conn, [("Queen", "Song")]) == ["Song"]
    assert store.load_track_cache(conn)[("Queen", "Song")][2] == spotify.SEARCH_VERSION


def by(artist, name):
    return {
        "id": f"{artist}/{name}",
        "name": name,
        "artists": [{"name": artist}],
        "album": {"name": "Album"},
    }


@pytest.mark.parametrize(
    ("station_artist", "spotify_artist", "song"),
    [
        ("NOAH KAHN", "Noah Kahan", "THE GREAT DIVIDE"),
        ("Ozzy Osborne", "Ozzy Osbourne", "Crazy Train"),
        ("The Lazy's", "The Lazys", "Too Tough To Die"),
    ],
)
def test_misspelled_artists_match_when_the_title_does(station_artist, spotify_artist, song):
    # Found by the plain search
    sp = FakeSpotify({f"{station_artist} {song}": [by(spotify_artist, song.title())]})
    assert spotify.search_track(sp, station_artist, song) == f"{spotify_artist}/{song.title()}"
    # Or only by the title-only search
    sp = FakeSpotify({f'track:"{song}"': [by("Someone Else", song), by(spotify_artist, song)]})
    assert spotify.search_track(sp, station_artist, song) == f"{spotify_artist}/{song}"


def test_near_artist_with_a_different_title_is_rejected():
    sp = FakeSpotify({"Ozzy Osborne Crazy Train": [by("Ozzy Osbourne", "Mr. Crowley")]})
    assert spotify.search_track(sp, "Ozzy Osborne", "Crazy Train") is None


def test_title_only_search_needs_the_title_too():
    # "X" is contained in lots of names; from a title-only search that isn't enough
    sp = FakeSpotify({'track:"Los Angeles"': [by("Xavier Rudd", "Follow the Sun")]})
    assert spotify.search_track(sp, "X", "Los Angeles") is None


def test_title_only_search_skipped_once_something_matched():
    sp = FakeSpotify({'track:"Song" artist:"Queen"': [version("Song - Live")]})
    assert spotify.search_track(sp, "Queen", "Song") == "Song - Live"
    assert len(sp.searches) == 2


def test_unrelated_artists_are_not_near_matches():
    assert not spotify._artist_nearly_matches("Bush", by("Busy", "x"))
    assert not spotify._artist_nearly_matches("Noah Kahan", by("Noah Cyrus", "x"))
