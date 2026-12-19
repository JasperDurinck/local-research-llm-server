#!/usr/bin/env bash
# fetch.sh <name>: download a model of models.toml into models/ (and its companion file for pictures or sound) and verify the sha256.
# Plain curl from huggingface.co at a pinned revision; no HF cache, no telemetry.
set -euo pipefail
. "$(dirname "$0")/common.sh"
name="${1:?usage: fetch.sh <name>}"
repo=$(toml "$name" repo); rev=$(toml "$name" revision); mkdir -p "$ROOT/models"
echo "disk used by local-llm before download: $(du -sh "$ROOT" | cut -f1) (models: at most $MODELS_DISK_GB GB)"
get() {   # file in the repository, sha256, name here
  local dst="$ROOT/models/$3"
  if [ ! -f "$dst" ] || ! echo "$2  $dst" | sha256sum -c --status; then
    curl -sSL --fail --retry 3 -C - -o "$dst.part" "https://huggingface.co/$repo/resolve/$rev/$1"
    mv "$dst.part" "$dst"
  fi
  echo "$2  $dst" | sha256sum -c
}
f=$(toml "$name" file); get "$f" "$(toml "$name" sha256)" "$f"
m=$(toml "$name" mmproj); [ -z "$m" ] || get "$m" "$(toml "$name" mmproj_sha256)" "mmproj-$name.gguf"   # for pictures or sound
