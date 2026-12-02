# radio-spotify

[![CI](https://github.com/dpasut/radio-spotify/actions/workflows/ci.yml/badge.svg)](https://github.com/dpasut/radio-spotify/actions/workflows/ci.yml)
[![Update playlists](https://github.com/dpasut/radio-spotify/actions/workflows/update.yml/badge.svg)](https://github.com/dpasut/radio-spotify/actions/workflows/update.yml)

Spotify playlists of the songs Toronto's **102.1 the Edge** plays most, rebuilt every day from the
station's own play history.

## The playlists

<!-- Replace with links once the first scheduled run has created the playlists. -->
- **Top 100 This Week on 102.1 The Edge**: the last 7 days
- **Top 100 on 102.1 The Edge in <year>**: the current calendar year, starting with 2027
- **Top 100 on 102.1 The Edge of All Time**: every play since November 2026. It starts in late
  February 2027, once there are 90 days of history. The 2016–2018 history is in the year
  playlists and the database.

## How it works

1. **Ingest:** edge.ca publishes each day's playlist as a JSON file. A daily GitHub Actions run
   fetches any days it hasn't seen yet (the station keeps about 9 days) and stores every play in
   SQLite.
2. **Rank:** count plays per song over each time window. Ties are shuffled, but stay the same for a week.
3. **Match:** search Spotify for each song (dropping "ft." credits and "(Remastered)"-style suffixes,
   and checking that the artist matches). Results, including misses, are cached.
4. **Sync:** replace each playlist's contents with the top 100 matches.

The database is kept as an asset on the [`data` release](../../releases/tag/data), so the full play
history is downloadable.

```console
$ radio-spotify rank -n 3
  1.   24 plays  Jack White - That's How I'm Feeling
  2.   23 plays  Cage The Elephant - Beaches In Tennessee
  3.   23 plays  Sublime - Until The Sun Explodes
```

## Quick start

Needs Python 3.12+. With [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/dpasut/radio-spotify
cd radio-spotify
uv sync
uv run radio-spotify ingest    # fetch the last ~9 days into data.db
uv run radio-spotify rank      # this week's top 25; no Spotify account needed
```

(Or `pip install .` and drop the `uv run`.)

## Spotify setup

1. Create an app at <https://developer.spotify.com/dashboard>. Under **Redirect URIs** add
   `http://127.0.0.1:8888/callback`. Spotify requires the app owner to have Premium for apps in
   development mode.
2. Copy `.env.example` to `.env`, fill in the client ID and secret, then load it
   (`set -a; . ./.env; set +a`).
3. Run `uv run radio-spotify auth`. A browser opens to log in, and the token is cached in
   `.spotify-token-cache`.
4. Run `uv run radio-spotify update` to ingest and update the playlists.
   - `sync --dry-run` does the Spotify searches without changing any playlists.
   - `--year 2018` (repeatable) updates a specific year's playlist.

### Running it daily on GitHub Actions

[`update.yml`](.github/workflows/update.yml) runs every morning. To set it up on a fork:

1. Run `radio-spotify auth` locally and copy the refresh token it prints.
2. Add the repository secrets `SPOTIPY_CLIENT_ID`, `SPOTIPY_CLIENT_SECRET` and `SPOTIFY_REFRESH_TOKEN`.
3. Start the workflow once from the Actions tab. The first run creates the `data` release.

Missing more than about 9 days loses those plays for good, because that's all the station keeps.
GitHub also pauses scheduled workflows in repos with no activity for 60 days, so re-enable it from
the Actions tab if that happens.

## Data

`data.db` has three tables:
- `plays`: station, time, artist, song.
- `fetched_days`: days already fetched.
- `track_cache`: Spotify search results.

```sh
sqlite3 data.db "SELECT artist, song, count(*) FROM plays WHERE station = 'edge' GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10"
```

The history has two parts:
- **The original version (2016–2018):** about 88,600 Edge plays from December 2016 to January
  2018, and about 549,000 Indie88 plays from August 2013 to January 2018 (`station = 'indie'`).
  These are marked `source = 'legacy'`. Their song counts are right, but their times can be off by
  up to a day, because of a date-parsing bug in that version.
- **This version:** from November 2026.

The Python 2 code is preserved at the [`legacy-python2`](../../tree/legacy-python2) tag.

## Development

```sh
uv run pytest          # no network needed; uses a saved copy of the feed
uv run ruff check . && uv run ruff format --check .
```

## Limitations

- The edge.ca feed is unofficial and could change or disappear without notice. The station's own
  archive also has gaps, for example 2026-11-25 to 2026-11-27.
- Spotify matching is best-effort: a song may match a live or remastered version, or none at all.

## License

[MIT](LICENSE)
