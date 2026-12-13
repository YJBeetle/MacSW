import Foundation
import XCTest
@testable import MacSWCore

@MainActor
final class LicenseServerStoreOperationTests: XCTestCase {
    func testSlowListenerOnlyFitsFEXStartupBudget() async throws {
        for engine in [WineEngine.rosetta, .fex] {
            let start = ContinuousClock.now
            var instant = start
            let ready = try await LicenseServerStore.waitForListener(
                timeoutSeconds: LicenseServerStore.startupTimeoutSeconds(for: engine),
                now: { instant }, sleep: { instant = instant.advanced(by: $0) },
                probe: { start.duration(to: instant) >= .seconds(48) })
            XCTAssertEqual(ready, engine == .fex)
            XCTAssertEqual(start.duration(to: instant), .seconds(engine == .fex ? 48 : 15))
        }
    }

    func testFEXStillRequiresListenerAndCountsProbeTime() async throws {
        let start = ContinuousClock.now
        var instant = start
        let ready = try await LicenseServerStore.waitForListener(
            timeoutSeconds: LicenseServerStore.startupTimeoutSeconds(for: .fex),
            now: { instant }, sleep: { instant = instant.advanced(by: $0) },
            probe: {
                instant = instant.advanced(by: .milliseconds(250))
                return false
            })
        XCTAssertFalse(ready)
        XCTAssertEqual(start.duration(to: instant), .seconds(90) + .milliseconds(250))
    }

    func testImmediateListenerNeverSleeps() async throws {
        let ready = try await LicenseServerStore.waitForListener(
            timeoutSeconds: 90, sleep: { _ in XCTFail("Already listening") }, probe: { true })
        XCTAssertTrue(ready)
    }

    func testOperationIsClaimedSynchronously() {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("MacSW-license-operation-\(UUID().uuidString)")
        let store = LicenseServerStore(paths: AppPaths(appSupportDirectory: root))

        XCTAssertTrue(store.startOperationIfIdle())
        XCTAssertTrue(store.isOperating)
        XCTAssertFalse(store.startOperationIfIdle(), "第二个动作不能在首个异步 Task 启动前穿过操作锁")
    }
}
