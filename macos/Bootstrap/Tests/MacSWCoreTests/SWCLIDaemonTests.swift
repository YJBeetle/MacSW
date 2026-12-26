import Foundation
import XCTest
@testable import MacSWCore

final class SWCLIDaemonServiceTests: XCTestCase {
    private func health(connected: Bool = true, worker: Bool = true, recovery: Bool = false,
                        host: String = #"{"platform":"macos-wine"}"#,
                        protocols: String = #"["swcli/v1"]"#) -> Data {
        Data("""
        {"success":true,"result":{"protocol_versions":\(protocols),"host_connected":\(connected),
        "worker_alive":\(worker),"recovery_required":\(recovery),"host":\(host),
        "recovery_error":\(recovery ? #"{"code":"HostDisconnected","message":"COM host disconnected"}"# : "null")}}
        """.utf8)
    }

    func testListenerRequiresEveryNativeOwnerInCurrentBottleAndStablePID() {
        let bottle = URL(fileURLWithPath: "/tmp/test/current")
        func matches(_ owners: String) -> Bool {
            SWCLIDaemonService.listenersBelongToBottle(owners, bottle: bottle, prefix: { pid in
                switch pid {
                case 10, 11: return "/tmp/test/current"
                case 12: return "/tmp/test/other"
                default: return nil
                }
            }, identity: { _ in 123 })
        }
        XCTAssertTrue(matches("10\n11\n"))
        for owners in ["", "10\n12", "12", "13", "0", "10\ninvalid"] {
            XCTAssertFalse(matches(owners))
        }
        var generation: UInt64 = 0
        XCTAssertFalse(SWCLIDaemonService.listenersBelongToBottle("10", bottle: bottle,
            prefix: { _ in bottle.path }, identity: { _ in generation += 1; return generation }))
    }

    func testFinderAllowsOnlyStoppedOrExplicitlySharedInteractiveHost() throws {
        let stopped = Data(#"{"success":false,"error":{"code":"ConnectionRefusedError","message":"refused"}}"#.utf8)
        XCTAssertNil(try SWCLIDaemonService.finderHostPID(from: stopped))
        let shared = #"{"platform":"macos-wine","owned_by_daemon":false,"shared_interactive":true,"process_id":42}"#
        XCTAssertEqual(try SWCLIDaemonService.finderHostPID(from: health(host: shared)), 42)
        let owned = #"{"platform":"macos-wine","owned_by_daemon":true,"shared_interactive":false,"process_id":42,"visible":true}"#
        for payload in [health(host: owned), health(), health(recovery: true, host: shared),
                        health(host: shared.replacingOccurrences(of: "42", with: "0")),
                        health(host: shared.replacingOccurrences(of: "false", with: "true"))] {
            XCTAssertThrowsError(try SWCLIDaemonService.finderHostPID(from: payload))
        }
    }

    func testReadyRequiresConnectedWorkerAndHost() throws {
        XCTAssertEqual(try SWCLIDaemonService.decodeHealth(health()), .ready)
        for payload in [health(connected: false), health(worker: false), health(recovery: true), health(host: "null")] {
            guard case .needsRecovery = try SWCLIDaemonService.decodeHealth(payload) else {
                return XCTFail("An open endpoint alone must not mean ready")
            }
        }
    }

    func testDisconnectedHostPreservesReasonAndSelectsRestart() throws {
        let state = try SWCLIDaemonService.decodeHealth(health(connected: false, worker: false, recovery: true, host: "null"))
        XCTAssertEqual(state, .needsRecovery("COM host disconnected"))
        let arguments = try XCTUnwrap(SWCLIDaemonService.startArguments(state: state, solidWorksRunning: true))
        XCTAssertEqual(arguments, ["daemon", "restart", "--startup-timeout", "600", "--json", "--attach-existing"])
        XCTAssertFalse(arguments.contains("--visible"))
    }

    func testColdStartIsHiddenAndExistingHostIsStrictlyAttached() throws {
        let cold = try XCTUnwrap(SWCLIDaemonService.startArguments(state: .stopped, solidWorksRunning: false))
        XCTAssertEqual(cold, ["daemon", "start", "--startup-timeout", "600", "--json"])
        let shared = try XCTUnwrap(SWCLIDaemonService.startArguments(state: .stopped, solidWorksRunning: true))
        XCTAssertTrue(shared.contains("--attach-existing"))
        XCTAssertFalse(shared.contains("--visible"))
        XCTAssertNil(try SWCLIDaemonService.startArguments(state: .ready, solidWorksRunning: false))
    }

    func testRefusedConnectionIsStoppedButTimeoutIsNot() throws {
        let refused = Data(#"{"success":false,"error":{"code":"ConnectionRefusedError","message":"refused"}}"#.utf8)
        XCTAssertEqual(try SWCLIDaemonService.decodeHealth(refused), .stopped)
        let timeout = Data(#"{"success":false,"error":{"code":"TimeoutError","message":"timed out"}}"#.utf8)
        let state = try SWCLIDaemonService.decodeHealth(timeout)
        XCTAssertEqual(state, .failed("timed out"))
        XCTAssertThrowsError(try SWCLIDaemonService.startArguments(state: state, solidWorksRunning: false))
    }

    func testForeignProtocolAndPlatformAreNotRestarted() throws {
        for payload in [health(protocols: #"["other/v1"]"#), health(host: #"{"platform":"windows"}"#)] {
            let state = try SWCLIDaemonService.decodeHealth(payload)
            guard case .failed = state else { return XCTFail("Foreign daemon must be rejected") }
            XCTAssertThrowsError(try SWCLIDaemonService.startArguments(state: state, solidWorksRunning: true))
        }
        XCTAssertThrowsError(try SWCLIDaemonService.decodeHealth(Data(#"{"success":true,"result":{}}"#.utf8)))
    }

    func testStatusProbeOnlyUsesReadOnlyNativeHealth() {
        XCTAssertTrue(SWCLIDaemonService.probeScript.contains("call_daemon('daemon.health'"))
        XCTAssertTrue(SWCLIDaemonService.probeScript.contains("signal.alarm(2)"))
        XCTAssertFalse(SWCLIDaemonService.probeScript.contains("subprocess"))
        XCTAssertFalse(SWCLIDaemonService.probeScript.contains("daemon.start"))
        XCTAssertFalse(SWCLIDaemonService.probeScript.contains("daemon.shutdown"))
    }

    func testWrapperPreflightFailureRetainsReadableDiagnostic() throws {
        XCTAssertThrowsError(try SWCLIDaemonService.validateStartResponse(status: 1, standardOutput: "", standardError: "backend synchronization failed\n")) {
            XCTAssertEqual($0.localizedDescription, "backend synchronization failed")
        }
        XCTAssertThrowsError(try SWCLIDaemonService.validateStartResponse(status: 0, standardOutput: "not JSON", standardError: ""))
        try SWCLIDaemonService.validateStartResponse(status: 0, standardOutput: #"{"success":true}"#, standardError: "")
    }
}

@MainActor
final class SWCLIDaemonStoreTests: XCTestCase {
    private actor Backend {
        var state: SWCLIDaemonState
        var arguments: [[String]] = []
        var delay: UInt64 = 0
        init(_ state: SWCLIDaemonState) { self.state = state }
        func probe() -> SWCLIDaemonState { state }
        func set(_ state: SWCLIDaemonState) { self.state = state }
        func delayStart(_ value: UInt64) { delay = value }
        func start(_ arguments: [String]) async throws {
            self.arguments.append(arguments)
            try await Task.sleep(nanoseconds: delay)
            state = .ready
        }
    }
    private func store(_ backend: Backend) -> SWCLIDaemonStore {
        SWCLIDaemonStore(probe: { await backend.probe() }, startCommand: { try await backend.start($0) })
    }

    func testHealthyDaemonIsReusedWithoutPreparationOrLaunch() async {
        let backend = Backend(.ready)
        let daemon = store(backend)
        daemon.start { _ in XCTFail("must reuse the connected host"); return false }
        await daemon.waitForOperation()
        let calls = await backend.arguments
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(daemon.state, .ready)
    }

    func testRefreshFollowsExternalStartDisconnectAndStopWithoutLaunching() async {
        let backend = Backend(.stopped)
        let daemon = store(backend)
        for observed in [SWCLIDaemonState.stopped, .ready, .needsRecovery("external host exited"), .stopped] {
            await backend.set(observed)
            await daemon.refresh()
            XCTAssertEqual(daemon.state, observed)
        }
        let calls = await backend.arguments
        XCTAssertTrue(calls.isEmpty)
    }

    private func runtime(_ backend: Backend, running: Bool) -> RuntimeStore {
        let paths = AppPaths(appSupportDirectory: FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString))
        return RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
            swcliDaemon: store(backend), processSnapshot: { _, _ in
                running ? [WineProcess(name: "SLDWORKS.exe", pid: 42, residentKB: 10, elapsed: "00:04")] : []
            })
    }

    func testAutoAttachOnlyAfterHostIsReadyAndOncePerLaunch() async throws {
        let backend = Backend(.stopped)
        let app = runtime(backend, running: true)
        XCTAssertNil(app.scheduleSWCLIAttach(enabled: false) { _ in XCTFail("opted out") })
        let prefix = app.paths.bottle
        for _ in 0..<2 {
            let task = try XCTUnwrap(app.scheduleSWCLIAttach(enabled: true) { url in
                XCTAssertEqual(url, prefix)
            })
            XCTAssertTrue(app.isWaitingForSWCLI)
            await task.value
            await app.swcliDaemon.waitForOperation()
            XCTAssertFalse(app.isWaitingForSWCLI)
            XCTAssertEqual(app.swcliDaemon.state, .ready)
            await backend.set(.stopped)
        }
        let commands = await backend.arguments
        XCTAssertEqual(commands.count, 2)
        for args in commands {
            XCTAssertEqual(args.prefix(2), ["daemon", "start"])
            XCTAssertTrue(args.contains("--attach-existing"))
        }
    }

    func testCancellationOrTimeoutDuringCOMWaitNeverStartsDaemon() async throws {
        let backend = Backend(.stopped)
        let app = runtime(backend, running: true)
        let task = try XCTUnwrap(app.scheduleSWCLIAttach(enabled: true) { _ in })
        app.cancelPendingSWCLIAttach()
        await task.value
        XCTAssertFalse(app.isWaitingForSWCLI)
        XCTAssertNil(app.swcliDaemon.failureMessage)
        await app.scheduleSWCLIAttach(enabled: true) { _ in throw CocoaError(.fileReadUnknown) }?.value
        XCTAssertNotNil(app.swcliDaemon.failureMessage)
        XCTAssertFalse(app.isWaitingForSWCLI)
        await app.swcliDaemon.waitForOperation()
        let calls = await backend.arguments
        XCTAssertTrue(calls.isEmpty)
    }

    func testLostHostCannotFallBackToHiddenInstance() async {
        let backend = Backend(.stopped)
        let app = runtime(backend, running: false)
        await app.scheduleSWCLIAttach(enabled: true) { _ in }?.value
        await app.swcliDaemon.waitForOperation()
        let calls = await backend.arguments
        XCTAssertTrue(calls.isEmpty)
        XCTAssertNotNil(app.swcliDaemon.failureMessage)
    }

    func testAutomaticAttachDoesNotTakeOverExistingEndpoint() async {
        for state in [SWCLIDaemonState.ready, .needsRecovery("lost"), .failed("foreign")] {
            let backend = Backend(state)
            let daemon = store(backend)
            daemon.start(attachOnly: true) { _ in XCTFail("already occupied"); return true }
            await daemon.waitForOperation()
            await backend.set(.stopped)
            daemon.start(attachOnly: true) { _ in await backend.set(state); return true }
            await daemon.waitForOperation()
            let calls = await backend.arguments
            XCTAssertTrue(calls.isEmpty)
            XCTAssertEqual(daemon.state, state)
        }
    }

    func testAttachRecoveryAndColdStart() async {
        for observed in [SWCLIDaemonState.stopped, .needsRecovery("lost host")] {
            let backend = Backend(observed)
            let daemon = store(backend)
            daemon.start { state in XCTAssertEqual(state, observed); return true }
            await daemon.waitForOperation()
            let calls = await backend.arguments
            XCTAssertEqual(calls.count, 1)
            XCTAssertTrue(calls[0].contains("--attach-existing"))
            XCTAssertEqual(calls[0][1], observed == .stopped ? "start" : "restart")
            XCTAssertEqual(daemon.state, .ready)
        }
    }

    func testRecoveryByOtherClientDuringPreparationIsNotRestarted() async {
        let backend = Backend(.needsRecovery("lost"))
        let daemon = store(backend)
        daemon.start { _ in await backend.set(.ready); return true }
        await daemon.waitForOperation()
        let calls = await backend.arguments
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(daemon.state, .ready)
    }

    func testRepeatedClickAndPollDoNotOverwriteStartingIntent() async {
        let backend = Backend(.stopped)
        await backend.delayStart(40_000_000)
        let daemon = store(backend)
        daemon.start { _ in false }
        daemon.start { _ in XCTFail("duplicate click"); return false }
        await daemon.refresh()
        XCTAssertEqual(daemon.state, .starting)
        await daemon.waitForOperation()
        let calls = await backend.arguments
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(daemon.state, .ready)
    }

    func testProbeFailureDoesNotTouchHostAndStartupFailureIsVisible() async {
        let backend = Backend(.failed("endpoint busy"))
        let daemon = store(backend)
        daemon.start { _ in XCTFail("unknown endpoint must not be touched"); return false }
        await daemon.waitForOperation()
        XCTAssertEqual(daemon.state, .failed("endpoint busy"))
        XCTAssertEqual(daemon.failureMessage, "endpoint busy")
        let calls = await backend.arguments
        XCTAssertTrue(calls.isEmpty)
    }

    func testSuccessfulCommandDoesNotMeanConnectedHost() async {
        let daemon = SWCLIDaemonStore(probe: { .stopped }, startCommand: { _ in })
        daemon.start { _ in false }
        await daemon.waitForOperation()
        XCTAssertNotNil(daemon.failureMessage)
        XCTAssertFalse(daemon.state.isReady)
    }
}
