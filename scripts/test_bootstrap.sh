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

# SWCLI owns portable regression. Keep Mac integration checks on every build.
(
    cd "${WORKSPACE_ROOT}/Dependencies/SWCLI"
    case "${MACSW_SWCLI_TESTS:-host}" in
        full) bash "${WORKSPACE_ROOT}/scripts/ci/test-swcli-full.sh" ;;
        host)
            PYTHONPATH="$PWD/src:$PWD/tests" python3 -m unittest \
                test_installed_command test_secure_transport test_daemon_manager \
                test_background_runtime test_host_processes test_runtime_state \
                test_daemon.DaemonProtocolTests.test_background_start_is_idempotent \
                test_daemon.DaemonProtocolTests.test_background_start_launches_serve_and_waits_for_health \
                test_daemon.DaemonProtocolTests.test_background_start_forwards_explicit_attach \
                test_daemon.DaemonProtocolTests.test_restart_waits_for_shutdown_then_starts_explicit_host \
                test_daemon.DaemonProtocolTests.test_background_start_terminates_late_process_after_timeout \
                test_daemon.DaemonProtocolTests.test_resident_app_preserves_explicitly_attached_user_instance \
                test_daemon.DaemonProtocolTests.test_explicit_attach_requires_an_existing_instance \
                test_daemon.DaemonProtocolTests.test_worker_shutdown_detaches_shared_host_but_protects_owned_documents \
                test_daemon.DaemonProtocolTests.test_shutdown_treats_racing_host_disconnect_as_stopped \
                test_daemon.DaemonProtocolTests.test_worker_termination_does_not_kill_attached_user_instance
            ;;
        *) echo "Unknown MACSW_SWCLI_TESTS mode" >&2; exit 2 ;;
    esac
)
