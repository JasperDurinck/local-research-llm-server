#!/usr/bin/env bash
# mode.sh full|low: switch the core set. A loaded model is unloaded; the next request reloads it on the new cores.
#   full = cores 4-7, 4 threads (default; cores 0-3 are left to other projects)
#   low  = cores 6-7, 2 threads (when other projects need the machine)
set -euo pipefail
. "$(dirname "$0")/common.sh"
case "${1:-}" in
  full) cores=4-7; threads=4;;
  low)  cores=6-7; threads=2;;
  *) echo "usage: mode.sh full|low"; exit 1;;
esac
sed -i -e "s/^MODE=[^ ]*/MODE=$1/" -e "s/^CORES=[^ ]*/CORES=$cores/" -e "s/^THREADS=[^ ]*/THREADS=$threads/" "$ROOT/config.env"
"$ROOT/scripts/stop.sh"
echo "mode $1: cores $cores, $threads threads (applies when the model is next loaded)"
