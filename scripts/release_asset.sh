#!/usr/bin/env bash
# Files on the "data" release (data.db, rock95.jsonl), handled so a failure can't lose them.
# Used by the workflows; needs GH_TOKEN and GITHUB_REPOSITORY.
#
#   release_asset.sh status            "present" or "absent" (only on a real 404; any other
#                                      error exits non-zero instead of looking like "absent")
#   release_asset.sh get NAME DIR      download NAME into DIR; exit 3 if the release has no NAME
#   release_asset.sh put FILE          replace the asset named after FILE without ever deleting
#                                      the only copy: upload as NAME.uploading, delete the old
#                                      NAME, then rename. `get` recovers from NAME.uploading if a
#                                      run dies between those steps. Each step is checked against
#                                      the release's asset list rather than gh's exit status (the
#                                      API sometimes does the work but returns an empty reply),
#                                      and tried up to 3 times.
#   release_asset.sh backup FILE daily|weekly KEEP
#                                      add a gzipped copy of FILE for today (data-2026-12-03.db.gz)
#                                      or this week (data-2026-W49.db.gz) unless it's already
#                                      there, then delete all but the newest KEEP of that kind
set -euo pipefail
shopt -s inherit_errexit # make API errors inside $(...) stop the script too

repo="${GITHUB_REPOSITORY:?set GITHUB_REPOSITORY to owner/name}"
tag="${RELEASE_TAG:-data}"

release_json() {
  gh api "repos/$repo/releases/tags/$tag"
}

asset_id() { # NAME -> id, or nothing if there's no such asset. API errors exit the script.
  local json
  json=$(release_json)
  jq -r --arg n "$1" '.assets[] | select(.name == $n) | .id' <<<"$json"
}

uploaded_size() { # NAME -> size of the fully uploaded asset, or nothing
  local json
  json=$(release_json)
  jq -r --arg n "$1" '.assets[] | select(.name == $n and .state == "uploaded") | .size' <<<"$json"
}

retry_delay="${RELEASE_RETRY_DELAY:-5}"

download() { # ASSET_NAME DIR SAVE_AS
  local tmp
  tmp=$(mktemp -d)
  gh release download "$tag" --repo "$repo" --pattern "$1" --dir "$tmp"
  mkdir -p "$2"
  mv "$tmp/$1" "$2/$3"
  rmdir "$tmp"
}

cmd="${1:-}"
case "$cmd" in
  status)
    if out=$(gh api "repos/$repo/releases/tags/$tag" --jq .id 2>&1); then
      echo present
    elif grep -q "HTTP 404" <<<"$out"; then
      echo absent
    else
      echo "$out" >&2
      exit 1
    fi
    ;;

  get)
    name="$2" dir="$3"
    id=$(asset_id "$name")
    partial=$(asset_id "$name.uploading")
    if [ -n "$id" ]; then
      download "$name" "$dir" "$name"
    elif [ -n "$partial" ]; then
      echo "::warning::$name is missing from the release; recovering it from $name.uploading"
      download "$name.uploading" "$dir" "$name"
    else
      exit 3
    fi
    ;;

  put)
    file="$2"
    name=$(basename "$file")
    size=$(wc -c <"$file" | tr -d ' ')
    tmp=$(mktemp -d)
    cp "$file" "$tmp/$name.uploading"

    # 1. Upload under a temporary name, until it's there in full
    for try in 1 2 3; do
      gh release upload "$tag" --repo "$repo" --clobber "$tmp/$name.uploading" ||
        echo "upload of $name.uploading reported an error; checking the release" >&2
      got=$(uploaded_size "$name.uploading")
      [ "$got" = "$size" ] && break
      if [ "$try" = 3 ]; then
        echo "couldn't upload $name.uploading (release has '${got}' bytes, expected $size)" >&2
        exit 1
      fi
      sleep "$retry_delay"
    done
    rm -r "$tmp"

    # 2. Delete the old copy, until it's gone
    for try in 1 2 3; do
      old=$(asset_id "$name")
      [ -z "$old" ] && break
      if [ "$try" = 3 ]; then
        echo "couldn't delete the old $name" >&2
        exit 1
      fi
      gh api -X DELETE "repos/$repo/releases/assets/$old" --silent ||
        echo "deleting the old $name reported an error; checking the release" >&2
      sleep "$retry_delay"
    done

    # 3. Rename the new copy, until only NAME is left
    for try in 1 2 3; do
      new=$(asset_id "$name.uploading")
      final=$(asset_id "$name")
      [ -z "$new" ] && [ -n "$final" ] && break
      if [ "$try" = 3 ]; then
        echo "couldn't rename $name.uploading to $name" >&2
        exit 1
      fi
      gh api -X PATCH "repos/$repo/releases/assets/$new" -f name="$name" --silent ||
        echo "renaming $name.uploading reported an error; checking the release" >&2
      sleep "$retry_delay"
    done
    echo "replaced $name on the $tag release"
    ;;

  backup)
    file="$2" period="$3" keep="$4"
    name=$(basename "$file")
    stem="${name%.*}" ext="${name##*.}"
    case "$period" in
      daily) label=$(date -u +%F) pattern='[0-9]{4}-[0-9]{2}-[0-9]{2}' ;;
      weekly) label=$(date -u +%G-W%V) pattern='[0-9]{4}-W[0-9]{2}' ;;
      *) echo "backup period must be daily or weekly" >&2 && exit 2 ;;
    esac
    backup="$stem-$label.$ext.gz"
    existing=$(asset_id "$backup")
    if [ -z "$existing" ]; then
      tmp=$(mktemp -d)
      gzip -c "$file" >"$tmp/$backup"
      gh release upload "$tag" --repo "$repo" "$tmp/$backup"
      rm -r "$tmp"
      echo "added backup $backup"
    fi
    # Date and week labels sort by date, so the oldest come first
    json=$(release_json)
    jq -r --arg re "^$stem-$pattern\\.$ext\\.gz$" \
        '[.assets[] | select(.name | test($re))] | sort_by(.name) | .[:-'"$keep"'][] | "\(.id) \(.name)"' \
        <<<"$json" |
      while read -r id old; do
        gh api -X DELETE "repos/$repo/releases/assets/$id"
        echo "deleted old backup $old"
      done
    ;;

  *)
    echo "usage: $0 status | get NAME DIR | put FILE | backup FILE daily|weekly KEEP" >&2
    exit 2
    ;;
esac
