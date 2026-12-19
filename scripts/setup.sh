#!/usr/bin/env bash
# setup.sh                 a few questions with a suggestion for each, then everything is installed, configured, started and checked
# setup.sh --yes           the same without questions: takes every suggestion
# setup.sh --answers FILE  the same with answers from a file (setup.sh --example prints one)
# setup.sh --check ...     only say what would happen
# setup.sh --ask-ai        a text to copy to an AI assistant, which then guides you and writes the file with answers. Holds facts about this
#                          machine, no names, addresses or secrets
# Safe to run again: it changes what you answer differently and leaves the rest.
cd "$(dirname "$0")/.." && exec python3 scripts/setup.py "$@"
