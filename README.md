# radio-spotify

[![CI](https://github.com/dpasut/radio-spotify/actions/workflows/ci.yml/badge.svg)](https://github.com/dpasut/radio-spotify/actions/workflows/ci.yml)
[![Update playlists](https://github.com/dpasut/radio-spotify/actions/workflows/update.yml/badge.svg)](https://github.com/dpasut/radio-spotify/actions/workflows/update.yml)
[![Poll stations](https://github.com/dpasut/radio-spotify/actions/workflows/poll.yml/badge.svg)](https://github.com/dpasut/radio-spotify/actions/workflows/poll.yml)

Spotify playlists of the songs Toronto-area radio stations play most, **102.1 the Edge**,
**Indie88**, **Q107**, **Rock 95** and **CHUM 104.5**, rebuilt every day from each station's own
play history.

## The playlists

Listen on Spotify:

- [Top 100 This Week on 102.1 The Edge](https://open.spotify.com/playlist/3nlYz5crZVhAlwkLprmmDW)
- [Top 100 This Week on Indie88](https://open.spotify.com/playlist/5HUdfIj7PBjKnJl7MiD4CI)
- [Top 100 This Week on Q107](https://open.spotify.com/playlist/3vsMgearCSWpvvFyNsiTPb)
- [Top 100 This Week on Rock 95](https://open.spotify.com/playlist/13E5ytTkJ5jnK1CdxJr2Yl)
- [Top 100 This Week on CHUM 104.5](https://open.spotify.com/playlist/29IVpTRc8cEVYIOq1QQTfk)

Each station gets the same three playlists, with the station's name in the title. The year and
All Time playlists will be linked here once they start:

- **Top 100 This Week on …**: the last 7 days.
- **Top 100 on … in \<year\>**: the calendar year so far, updated daily. Each January the
  previous year's playlist gets its final update too. The first is 2026 (from November), finished
  in January 2027.
- **Top 100 on … of All Time**: every play since the current feeds started (in 2026: November 2
  for Indie88, November 22 for the Edge, November 24 for Q107, November 27 for Rock 95 and
  CHUM). It appears once a station has 90 days of history, in early 2027. The
  2013–2018 history is in the year playlists and the database.

## How it works

1. **Ingest:** a daily GitHub Actions run fetches any days it hasn't seen yet and stores every
   play in SQLite.
   - edge.ca and q107.com (both Corus stations) publish each day's playlist as a JSON file, and
     keep about 9 days.
   - indie88.com's "Recently Played" page has an API with about 30 days. Ads and station IDs that
     show up in it are filtered out.
   - chum1045.com's "Recently Played" page loads from iHeartRadio's public track-history API,
     which keeps about a week.
   - Rock 95's player feed only holds its last 50 songs (as little as 3½ hours), so a second
     workflow, [`poll.yml`](.github/workflows/poll.yml), reads it every hour into a buffer file on the
     `data` release, and the daily run takes whole days from there.
2. **Rank:** count plays per song over each time window. Ties are shuffled, but stay the same for a week.
3. **Match:** search Spotify for each song, and check that the artist matches. Before searching,
   "ft." credits and "(Remastered)"-style suffixes are dropped, along with the cut-off last word
   of Indie88's names, which are truncated at 30 characters. Results, including misses, are cached.
4. **Sync:** replace each playlist's contents with the top 100 matches.

The database is kept as an asset on the [`data` release](../../releases/tag/data), so the full play
history is downloadable.

```console
$ radio-spotify rank -n 3
  1.   36 plays  Valley - Vending Machine  (102.1 The Edge 7, Indie88 29)
  2.   36 plays  Cage The Elephant - Beaches In Tennessee  (102.1 The Edge 25, Indie88 11)
  3.   35 plays  JJ Wilde - Mess To Make  (102.1 The Edge 19, Indie88 16)
```

`rank` adds up plays across all stations by default. `--station edge` or `--station indie` shows
one station's chart, and `--window` changes the time range:
`week` (the last 7 complete days, the default), `year` (add `--year 2017` for another year),
`all-time` (since each station's start date, like the All Time playlists) or `everything`
(every play in the database, including the 2013–2018 history).

## Quick start

Needs Python 3.12+. With [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/dpasut/radio-spotify
cd radio-spotify
uv sync
uv run radio-spotify ingest    # fetch recent days for every station into data.db
uv run radio-spotify rank      # this week's top 25 across all stations; no Spotify needed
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
   - `--year 2017` (repeatable) updates a specific year's playlist.
   - `--station edge` or `--station indie` limits a command to one station.
   - `--length 50` changes the playlist length (default 100). The length is part of the name
     ("Top 50 …"), so changing it creates new playlists instead of shortening the old ones.

### Running it daily on GitHub Actions

[`update.yml`](.github/workflows/update.yml) runs every morning, and
[`poll.yml`](.github/workflows/poll.yml) collects Rock 95's songs every hour. To set them up on
a fork:

1. Run `radio-spotify auth` locally and copy the refresh token it prints.
2. Add the repository secrets `SPOTIPY_CLIENT_ID`, `SPOTIPY_CLIENT_SECRET` and `SPOTIFY_REFRESH_TOKEN`.
3. Start "Update playlists" once from the Actions tab. The first run creates the `data` release.
   "Poll stations" then starts on its own schedule.

To change the playlist length, add a repository variable (not a secret) named `PLAYLIST_LENGTH`.

Missing more than about 9 days loses the Edge's and Q107's plays for those days for good, because
that's all those stations keep (Indie88 keeps about 30). For Rock 95, missing polls for more than
about 3½ hours loses the songs in between; the poll log warns when that happens.
GitHub pauses scheduled workflows in public repos after 60 days without commits; if that happens,
re-enable them from the Actions tab.

#### If GitHub doesn't run the schedules

GitHub's scheduled runs are best-effort, and for this repo they haven't run at all. An always-on
machine (here, a Raspberry Pi) can start the workflows through GitHub's API at the same times
instead, with [`scripts/dispatch_workflow.sh`](scripts/dispatch_workflow.sh):

1. Create a fine-grained token (GitHub → Settings → Developer settings → Fine-grained tokens):
   repository access **only `dpasut/radio-spotify`**, permission **Actions: Read and write**, and
   nothing else. It can start and cancel this repo's runs, but can't touch code, data or secrets.
2. On the Pi:

   ```sh
   mkdir -p ~/radio-spotify ~/.config/radio-spotify
   curl -fsSL https://raw.githubusercontent.com/dpasut/radio-spotify/master/scripts/dispatch_workflow.sh \
     -o ~/radio-spotify/dispatch_workflow.sh
   chmod +x ~/radio-spotify/dispatch_workflow.sh
   (umask 077; nano ~/.config/radio-spotify/token)   # paste the token, save
   ~/radio-spotify/dispatch_workflow.sh poll           # test: should print "started poll.yml"
   ```

3. Add these lines with `crontab -e`:

   ```
   17 * * * * $HOME/radio-spotify/dispatch_workflow.sh poll >> $HOME/radio-spotify/dispatch.log 2>&1
   23 * * * * $HOME/radio-spotify/dispatch_workflow.sh update --if-utc-hour 09 >> $HOME/radio-spotify/dispatch.log 2>&1
   ```

   The update line runs every hour but only starts the workflow during 09:xx UTC, so it stays
   right through daylight saving changes whatever the Pi's time zone. `dispatch.log` gets one
   line per run, and failures say why.

The workflows keep their own `schedule:` too. If GitHub starts running those as well, the extra
runs are harmless: polls skip songs they already have, and overlapping updates queue up.

## Data

`data.db` has three tables:
- `plays`: station, time, artist, song.
- `fetched_days`: days already fetched.
- `track_cache`: Spotify search results.

Before each daily run, the workflow saves a gzipped copy of the database on the `data` release:
`data-YYYY-MM-DD.db.gz` (only the latest is kept) and `data-YYYY-Www.db.gz` (one per week, for 8
weeks). To restore one, download it, `gunzip` it, and upload it to the release as `data.db`.

```sh
sqlite3 data.db "SELECT artist, song, count(*) FROM plays WHERE station = 'edge' GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10"
```

The history has two parts:
- **The original version (2013–2018):** about 88,600 Edge plays from December 2016 to January
  2018, and about 549,000 Indie88 plays from August 2013 to January 2018. These are marked
  `source = 'legacy'`. The Edge's times can be off by up to a day, because of a date-parsing bug
  in that version; song counts are unaffected.
- **This version:** from November 2026.

The Python 2 code is preserved at the [`legacy-python2`](../../tree/legacy-python2) tag.

## Adding a station

Any station that publishes its play history by day can be added: a small module that fetches one
day of plays, plus an entry in `stations.py` with its name and time zone. The playlists, daily
run and `--station` option follow from that. See [CONTRIBUTING.md](CONTRIBUTING.md) for the steps
and a template.

## Development

```sh
uv run pytest          # no network needed; uses saved copies of the feeds
uv run ruff check . && uv run ruff format --check .
uv run ty check        # type checking
```

## Limitations

- The feeds are unofficial and could change or disappear without notice. The Edge's own
  archive also has gaps, for example 2026-11-25 to 2026-11-27.
- Spotify matching is best-effort: a song may match a live or remastered version, or none at all.

## Use of AI

Most of the 1.0 rewrite (code, tests and documentation) was written with AI assistance, using
[Claude Code](https://claude.com/claude-code) by Anthropic. Commits since then that include
AI-written changes are marked with a `Co-Authored-By: Claude` trailer.

All code is reviewed by hand before it's merged.

## License

[MIT](LICENSE)
