#!/usr/bin/env bash
# Alternate discovery (web search), metadata (REST API) and scanning (clone + detect).
# Each stage is resumable, so a failed stage just retries on the next pass.
# Usage: GITHUB_TOKEN=... ./run-harvest.sh [extra search args, e.g. --headless]

if [ -z "${GITHUB_TOKEN:-}" ]; then
    echo "GITHUB_TOKEN is required for the repos stage" >&2
    exit 1
fi

while true; do
    python3 harvest.py search --max-queries 500 "$@"
    python3 harvest.py repos                  # license, fork, archived, size for new repos
    python3 harvest.py scan --workers 4
    python3 harvest.py stats
    sleep 10
done
