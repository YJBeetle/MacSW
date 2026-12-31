import Foundation
import XCTest
@testable import MacSWCore

final class SolidWorksQuitTests: XCTestCase {
    private func health(_ host: String) -> Data {
        Data("""
        {"success":true,"result":{"protocol_versions":["swcli/v1"],"worker_alive":true,
         "host_connected":true,"recovery_required":false,"host":\(host)}}
        """.utf8)
    }

    func testRoutesOnlyKnownLocalHosts() throws {
        let owned = #"{"platform":"macos-wine","process_id":520,"owned_by_daemon":true,"shared_interactive":false}"#
        let attached = #"{"platform":"macos-wine","process_id":520,"owned_by_daemon":false,"shared_interactive":true}"#
        XCTAssertEqual(try SWCLIDaemonService.quitRoute(health(owned)), .owned)
        XCTAssertEqual(try SWCLIDaemonService.quitRoute(health(attached)), .attached(520))
        let offline = Data(#"{"success":false,"error":{"code":"ConnectionRefusedError","message":"offline"}}"#.utf8)
        XCTAssertEqual(try SWCLIDaemonService.quitRoute(offline), .direct)
        for bad in ["null", "{}", owned.replacingOccurrences(of: "macos-wine", with: "windows"),
                    owned.replacingOccurrences(of: "520", with: "0"),
                    owned.replacingOccurrences(of: "false", with: "true")] {
            XCTAssertThrowsError(try SWCLIDaemonService.quitRoute(health(bad)))
        }
    }

    func testPollPreservesQuitFailureUntilExit() {
        let failure = SolidWorksRuntimeState.quitFailed("timeout")
        XCTAssertEqual(failure.applying(observedRunning: true, installed: true), failure)
        XCTAssertEqual(failure.applying(observedRunning: false, installed: true), .stopped)
        XCTAssertEqual(failure.applying(observedRunning: false, installed: false), .unavailable)
    }

    private final class Trace: @unchecked Sendable {
        private let lock = NSLock()
        private var events: [String] = []
        func record(_ event: String) { lock.withLock { events.append(event) } }
        var log: [String] { lock.withLock { events } }
    }

    func testCloseOrderAndMissingOptionalHelper() async throws {
        for route in [SWCLIDaemonService.QuitRoute.direct, .attached(520), .owned] {
            let trace = Trace()
            let service = SolidWorksQuitService(
                prepare: { trace.record("prepare"); return route },
                requestClose: { pid in
                    XCTAssertEqual(pid, route == .direct ? nil : 520)
                    trace.record("close")
                    return 128
                },
                stillRunning: { trace.log.count < (route == .owned ? 1 : 2) },
                sample: { trace.record("sample") }, timeout: .seconds(1))
            try await service.run()
            XCTAssertEqual(trace.log, route == .owned ? ["prepare"] : ["prepare", "close"])
        }
    }

    func testRefusalNeverFallsBackToClosingWindows() async {
        let service = SolidWorksQuitService(
            prepare: { throw NSError(domain: "ActiveDocument", code: 1) },
            requestClose: { _ in XCTFail(); return 0 }, stillRunning: { true },
            sample: { XCTFail() })
        do { try await service.run(); XCTFail() }
        catch { XCTAssertEqual((error as NSError).domain, "ActiveDocument") }
    }

    func testStalledStopSamplesOnceAndTimesOut() async {
        let trace = Trace()
        let service = SolidWorksQuitService(
            prepare: { try await Task.sleep(for: .seconds(10)); return .attached(520) },
            requestClose: { _ in XCTFail(); return 0 }, stillRunning: { true },
            sample: { trace.record("sample") }, sampleAfter: .milliseconds(5), timeout: .milliseconds(200))
        do { try await service.run(); XCTFail() }
        catch { XCTAssertTrue(error.localizedDescription.contains("超时")) }
        XCTAssertEqual(trace.log, ["sample"])
    }

    func testAcknowledgedCloseWithLingeringPIDStillTimesOut() async {
        let trace = Trace()
        let service = SolidWorksQuitService(
            prepare: { .direct },
            requestClose: { _ in trace.record("close"); return 0 },
            stillRunning: { true }, sample: { trace.record("sample") },
            sampleAfter: .milliseconds(40), timeout: .milliseconds(200))
        do { try await service.run(); XCTFail() }
        catch { XCTAssertTrue(error.localizedDescription.contains("超时")) }
        XCTAssertEqual(trace.log, ["close", "sample"])
    }

    func testForceRefusesStaleProcessIdentity() {
        let target = WineProcess(name: "SLDWORKS.exe", pid: Int32.max, residentKB: 0,
                                 elapsed: "", startIdentity: 1)
        XCTAssertThrowsError(try SolidWorksQuitService.force(target, bottle: URL(fileURLWithPath: "/tmp/test")))
    }
}
