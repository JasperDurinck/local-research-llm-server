#!/usr/bin/env bash
# service.sh install | remove: start the server at boot and back up every night at 4:17, with the user's crontab (no root).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"; tag="# local-cpu-llm"      # the earlier name, kept so that "remove" still finds its lines
rest=$(crontab -l 2>/dev/null | awk -v t="$tag" -v r=" $root/scripts/" '!(index($0, t) && index($0, r))' || true)      # only the lines of this folder
case "${1:-}" in
  install) { [ -z "$rest" ] || echo "$rest"; echo "@reboot $root/scripts/gateway.sh start >/dev/null 2>&1 $tag"; echo "17 4 * * * $root/scripts/backup.sh >/dev/null 2>&1 $tag"; } | crontab -; echo "installed:"; crontab -l | grep -F "$tag" | grep -F " $root/scripts/";;
  remove) echo "$rest" | crontab -; echo "removed";;
  *) echo "usage: service.sh install|remove"; exit 1;;
esac
