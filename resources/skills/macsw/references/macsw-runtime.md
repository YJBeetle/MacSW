# MacSW runtime and recovery

Append each command to the launcher prefix in `local-connection.md` if present. Keep the App path, `MACSW_WINEPREFIX`, `SWCLI_ENDPOINT` and TLS settings unchanged. A custom endpoint may serve a different machine or container. Confirm the intended target before any lifecycle action.

## Check the connection without starting CAD

On MacSW 0.4.0, run `macsw status --json` through the App launcher. This reads local state and probes the configured endpoint without starting Wine, a daemon or SOLIDWORKS. A successful diagnostic only means the report was returned. Inspect both state fields under `result`.

| Observation | Next action |
| --- | --- |
| `container.state` is `maintenance` or `upgrading` | Wait for the current maintenance operation to finish. Recheck the same connection. |
| `upgrade`, `baseline`, `requires-fex-migration`, `recovery` or another non-ready state | Report the state and direct the user to MacSW 设置 → 维护. Leave upgrades, migration and recovery to the user unless explicitly authorized. |
| Local container is `ready`, `daemon.state` is `stopped` | Check for an existing SOLIDWORKS instance in MacSW. A refused connection only describes the endpoint. With lifecycle authorization, use `daemon start --attach-existing --json` for the intended existing instance or `daemon start --json` for a new one. |
| `daemon.state` is `starting` | Wait and recheck. Avoid a second start. |
| `unknown` or `degraded` | Check the endpoint, transport errors and `daemon status --details --json`. Preserve any open work before considering recovery. |
| `ready` | Verify the host and worker with `daemon status --details --json` before CAD work. |

A launcher error `MacSWRuntimeNotReady` with `launch_attempted=false` and `outcome_unknown=false` means this request stopped at preflight. Report `runtime`, `runtime_state` and `maintenance`. Check for an existing session separately.

**MacSW 0.3.3** lacks the combined diagnostic. Check `daemon status --details --json`, existing instances and MacSW 设置 → 维护. A container awaiting upgrade can cause `InvalidHostLauncherResponse` with `outcome_unknown=true`. Keep the original error and check state before retrying. If maintenance is idle and Wine execution is permitted, `doctor --json` can expose a pending upgrade. It may invoke Wine. After maintenance, confirm the container is ready and check the endpoint again.

## Identify what is actually running

- Compare `app_version`, `app_variant` and `bundled_version` with `container.prefix`, `container.runtime` (Wine under Rosetta or FEX), `container.client_state` and `container.client_version`. A standalone SWCLI update can change the selected client. Check `version --json` for `client_version` and `protocol_version`.
- Check `daemon.endpoint`, `daemon.server_version`, `daemon.host_revision` (SOLIDWORKS) and `daemon.operation_count`. Missing values are unknown. In detailed status require success, a non-null `result.host`, `result.host_connected=true`, `result.worker_alive=true` and `result.recovery_required=false`. Treat unknown ownership and cached visibility as inconclusive.
- Use `capabilities --json` and `capabilities --operation NAME --json` on that endpoint. Check live schemas, platform and document scope. For example, `assembly.mates.list` may be advertised on `macos-wine` and still return `UnsupportedAssemblyMateScope`. Report the scope limitation. The mate count remains unknown.

## Recover without duplicating a write

After a timeout, lost connection or partial write, preserve the error, request identifier if available and last confirmed document state. Wait for outstanding work to settle. Recheck the same endpoint and host PID, list documents and inspect the intended document, configuration and affected features. Reacquire stale handles and leases. Resume only confirmed missing work. If the result remains uncertain, stop and report it before saving, closing, restarting or replaying commands.

For a confirmed coverage gap, use the [official API workflow](solidworks-api.md) only within the authorized scope. For direct COM access under Wine, attach to the running instance in the same prefix and runtime. Match SOLIDWORKS `GetProcessID()` to `result.host.process_id` using Windows PIDs, then match the SWCLI document ID to the intended path, type and configuration. If identity is ambiguous, stop. Serialize edits with other clients and verify the resulting document state. Never use COM to bypass a lease, permission error or unresolved write.

## Check an assembly after opening

Neither `ok` nor `open_mode.matches_request` proves all references loaded. Decode `api_errors` and `api_warnings` separately. Bit 2 in errors means file not found, while bit 2 in warnings means read-only. If both are set, report both. Check component references and their resolved paths in the same Wine prefix. Document-list differences, Git LFS pointers or hashes alone cannot identify a disconnected instance. After repair, reopen a read-only copy with its references and verify again.

The native Windows `--attach-pid` option does not apply to MacSW.
