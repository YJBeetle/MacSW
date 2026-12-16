#!/usr/bin/env bash
# Run from the pinned SWCLI checkout. MacSW refs must not select SWCLI branch diffs.
set -euo pipefail
log="$(mktemp "${TMPDIR:-/tmp}/macsw-swcli-tests.XXXXXX")"
trap 'rm -f -- "$log"' EXIT
if env -u GITHUB_EVENT_NAME PYTHONPATH="$PWD/src" python3 scripts/ci/run-portable-tests.py >"$log" 2>&1; then
    # Keep both unittest summaries (one for discovery fallback). Preserve unexpected output.
    grep -E '^(Ran [0-9]+ tests? in |OK($| \())' "$log" || cat "$log"
else
    status=$?
    cat "$log" >&2
    exit "$status"
fi
