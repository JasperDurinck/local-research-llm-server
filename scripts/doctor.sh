#!/usr/bin/env bash
# doctor.sh            check this installation: what is fine, what is not, and what to do about it. Changes nothing.
# doctor.sh --ask-ai   the same as a text to copy to an AI assistant, without names, addresses or secrets
cd "$(dirname "$0")/.." && exec python3 scripts/doctor.py "$@"
