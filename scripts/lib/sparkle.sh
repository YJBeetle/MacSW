#!/usr/bin/env bash

macsw_prepare_sparkle() (
    local workspace_root="$1"
    source "${workspace_root}/config/sparkle.env"

    local archive_dir="${workspace_root}/macos/Bootstrap/.build/macsw-dependencies"
    local archive="${archive_dir}/Sparkle-${SPARKLE_SPM_SHA256}.zip"
    if [ -f "${archive}" ] &&
        printf '%s  %s\n' "${SPARKLE_SPM_SHA256}" "${archive}" | /usr/bin/shasum -a 256 --check --status; then
        return 0
    fi

    mkdir -p "${archive_dir}"
    local download
    download="$(mktemp "${archive}.XXXXXX")"
    trap 'rm -f -- "${download}"' EXIT

    # A fresh redirect avoids a cached, expired GitHub asset download URL.
    curl --fail --location --silent --show-error --retry 3 --retry-all-errors \
        --connect-timeout 20 --max-time 120 \
        --output "${download}" "${SPARKLE_SPM_URL}?macsw=$(date +%s)"
    if ! printf '%s  %s\n' "${SPARKLE_SPM_SHA256}" "${download}" | /usr/bin/shasum -a 256 --check --status; then
        echo "Sparkle archive SHA-256 does not match config/sparkle.env." >&2
        return 1
    fi
    # Publish the complete file atomically. Concurrent invocations use unique
    # temporary files and can only install byte-identical verified archives.
    mv -f -- "${download}" "${archive}"
)
