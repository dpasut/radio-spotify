#!/usr/bin/env bash
# Start one of this repo's workflows through GitHub's API, for running from cron on an always-on
# machine when GitHub doesn't run the workflows' own schedules.
#
#   dispatch_workflow.sh poll                      start poll.yml now
#   dispatch_workflow.sh update --if-utc-hour 09   start update.yml, but only during 09:xx UTC
#                                                  (cron uses local time; this keeps it right
#                                                  through daylight saving changes)
#
# Reads a GitHub token from ~/.config/radio-spotify/token (or $RADIO_SPOTIFY_TOKEN_FILE): a
# fine-grained token for this repository only, with "Actions: Read and write". Retries a few
# times, prints one line per run, and exits non-zero if the workflow couldn't be started.
set -euo pipefail

repo="${RADIO_SPOTIFY_REPO:-dpasut/radio-spotify}"
workflow="${1:?usage: $0 poll|update [--if-utc-hour HH]}"
if [ "${2:-}" = "--if-utc-hour" ] && [ "$(date -u +%H)" != "${3:?hour missing}" ]; then
  exit 0
fi

token_file="${RADIO_SPOTIFY_TOKEN_FILE:-$HOME/.config/radio-spotify/token}"
token=$(tr -d '[:space:]' <"$token_file")
body=$(mktemp)
trap 'rm -f "$body"' EXIT

for attempt in 1 2 3; do
  code=$(curl -sS -o "$body" -w '%{http_code}' -X POST \
    -H "Accept: application/vnd.github+json" \
    -H "Authorization: Bearer $token" \
    -H "X-GitHub-Api-Version: 2022-11-28" \
    "https://api.github.com/repos/$repo/actions/workflows/$workflow.yml/dispatches" \
    -d '{"ref":"master"}') || code=000
  if [ "$code" = 204 ]; then
    echo "$(date -u +%FT%TZ) started $workflow.yml"
    exit 0
  fi
  echo "$(date -u +%FT%TZ) $workflow.yml attempt $attempt failed: HTTP $code $(head -c 300 "$body")" >&2
  [ "$attempt" -lt 3 ] && sleep 30
done
exit 1
