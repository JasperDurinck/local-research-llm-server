#!/usr/bin/env bash
# fetch.sh <name>: download one GGUF from models.toml into models/ and verify its sha256.
# Plain curl from huggingface.co at a pinned revision; no HF cache, no telemetry.
set -euo pipefail
. "$(dirname "$0")/common.sh"
name="${1:?usage: fetch.sh <name>}"
repo=$(toml "$name" repo); file=$(toml "$name" file); sha=$(toml "$name" sha256); rev=$(toml "$name" revision)
dst="$ROOT/models/$file"; mkdir -p "$ROOT/models"
echo "disk used by local-llm before download: $(du -sh "$ROOT" | cut -f1) (models: at most $MODELS_DISK_GB GB)"
if [ ! -f "$dst" ] || ! echo "$sha  $dst" | sha256sum -c --status; then
  curl -sSL --fail --retry 3 -C - -o "$dst.part" "https://huggingface.co/$repo/resolve/$rev/$file"
  mv "$dst.part" "$dst"
fi
echo "$sha  $dst" | sha256sum -c
