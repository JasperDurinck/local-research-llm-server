#!/usr/bin/env bash
# config.sh env | model NAME [FIELD] | set KEY VALUE: show or change settings (same as the web page).
exec python3 "$(dirname "$0")/../gateway/config.py" "$@"
