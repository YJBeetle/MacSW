#!/usr/bin/env bash
set -euo pipefail

WORKSPACE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PACKAGE_DIR="${WORKSPACE_ROOT}/macos/Bootstrap"
MODULE_CACHE_DIR="${WORKSPACE_ROOT}/build/module-cache"
SWIFT_BUILD_DIR="${WORKSPACE_ROOT}/build/swift"
SWIFT_CACHE_DIR="${WORKSPACE_ROOT}/build/swiftpm/cache"
SWIFT_CONFIG_DIR="${WORKSPACE_ROOT}/build/swiftpm/config"
SWIFT_SECURITY_DIR="${WORKSPACE_ROOT}/build/swiftpm/security"

source "${WORKSPACE_ROOT}/scripts/lib/sparkle.sh"
macsw_prepare_sparkle "${WORKSPACE_ROOT}"
export MACSW_LOCAL_SPARKLE=1

mkdir -p "${MODULE_CACHE_DIR}" "${SWIFT_BUILD_DIR}" "${SWIFT_CACHE_DIR}" \
    "${SWIFT_CONFIG_DIR}" "${SWIFT_SECURITY_DIR}"
export CLANG_MODULE_CACHE_PATH="${MODULE_CACHE_DIR}"
export SWIFT_MODULECACHE_PATH="${MODULE_CACHE_DIR}"

"${WORKSPACE_ROOT}/scripts/test_swcli_launcher.sh"
bash -n "${WORKSPACE_ROOT}/scripts/ci/fetch-runtime-inputs.sh"
python3 -m unittest discover -s "${WORKSPACE_ROOT}/scripts/tests" -p 'test_*.py'

NSUnbufferedIO=YES swift test \
    --package-path "${PACKAGE_DIR}" \
    --scratch-path "${SWIFT_BUILD_DIR}" \
    --cache-path "${SWIFT_CACHE_DIR}" \
    --config-path "${SWIFT_CONFIG_DIR}" \
    --security-path "${SWIFT_SECURITY_DIR}"

# Local and release checks default to full discovery. Daily builds exercise
# the installed launcher, CLI transports, daemon lifecycle and runtime plan.
(
    cd "${WORKSPACE_ROOT}/Dependencies/SWCLI"
    case "${MACSW_SWCLI_TESTS:-full}" in
        full) PYTHONPATH="$PWD/src" python3 -m unittest discover -s tests -p 'test_*.py' ;;
        host)
            PYTHONPATH="$PWD/src:$PWD/tests" python3 -m unittest \
                test_installed_command test_cli test_protocol test_secure_transport \
                test_daemon test_daemon_manager test_background_runtime test_host_processes \
                test_runtime_state test_export_validation test_runtime_sets test_mcp
            ;;
        *) echo "Unknown MACSW_SWCLI_TESTS mode" >&2; exit 2 ;;
    esac
)
