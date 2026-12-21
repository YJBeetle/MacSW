#!/usr/bin/env bash
# Compare the entire push, including deleted files. Missing history must not skip compilation.
set -eu
before=$1
after=$2
if [[ "$before" =~ ^[0-9a-f]{40}$ && ! "$before" =~ ^0+$ ]] &&
   (git cat-file -e "$before^{commit}" 2>/dev/null ||
    git fetch --no-tags --depth=1 --no-recurse-submodules origin "$before") &&
   git diff --quiet "$before" "$after" -- patches/wine-crossover scripts/build_winemac.sh \
       scripts/wine_patches.py scripts/experiments/wine-arm64/build-runtime.sh \
       scripts/lib/config.sh Makefile &&
   git diff --quiet -G '^WINE_(VERSION|SOURCE_SHA256|DRIVER_DEPLOYMENT_TARGET)=' "$before" "$after" -- config/versions.env; then
    echo wine_changed=false
else
    echo wine_changed=true
fi
