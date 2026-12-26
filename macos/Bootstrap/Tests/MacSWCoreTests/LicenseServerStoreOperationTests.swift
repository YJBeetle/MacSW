import Foundation
import XCTest
@testable import MacSWCore

@MainActor
final class LicenseServerStoreOperationTests: XCTestCase {
    func testSharedLaunchUsesDriveCAndSingleHostLogArgument() {
        let installation = ManagedFlexNetInstallation(port: 12345, licenseFile: "测试 A.lic", vendorDaemon: "demo.exe")
        let log = URL(fileURLWithPath: "/Users/demo/Library/Application Support/MacSW/logs/flexnet.log")
        XCTAssertEqual(LicenseServerStore.launchArguments(installation: installation, log: log),
                       [#"C:\opt\FlexNet\lmgrd.exe"#, "-c", #"C:\opt\FlexNet\测试 A.lic"#,
                        "-l", "/Users/demo/Library/Application Support/MacSW/logs/flexnet.log"])
    }

    func testSharedLaunchPreservesHostLogOutsideDriveC() {
        let installation = ManagedFlexNetInstallation(port: 12345, licenseFile: "demo.lic", vendorDaemon: "demo.exe")
        let log = URL(fileURLWithPath: "/private/tmp/CI 工作区 (1)/logs/100% #1.log")
        let arguments = LicenseServerStore.launchArguments(installation: installation, log: log)
        XCTAssertEqual(arguments, [#"C:\opt\FlexNet\lmgrd.exe"#, "-c", #"C:\opt\FlexNet\demo.lic"#,
                                   "-l", "/private/tmp/CI 工作区 (1)/logs/100% #1.log"])
    }

    func testTimeoutLogDiagnosticsDistinguishStaleAndFreshWithoutContents() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: file) }
        let initial = LicenseServerStore.LogStamp(file)
        XCTAssertEqual(initial.change(at: file), "不可用")
        try Data().write(to: file)
        XCTAssertEqual(initial.change(at: file), "为空")
        try Data("previous session".utf8).write(to: file)
        let previous = LicenseServerStore.LogStamp(file)
        XCTAssertEqual(previous.change(at: file), "未更新")
        try Data("new session".utf8).write(to: file)
        XCTAssertEqual(previous.change(at: file), "已更新")
    }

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

    func testManagedListenerRequiresManagerAndMatchingSocketOwner() {
        let manager = WineProcess(name: "LMGRD.exe", pid: 12, residentKB: 0, elapsed: "")
        let server = WineProcess(name: "wineserver", pid: 34, residentKB: 0, elapsed: "")
        let processes = [manager, server]
        XCTAssertTrue(LicenseServerStore.ownsListener("p12\nn127.0.0.1:12345", processes: processes))
        XCTAssertTrue(LicenseServerStore.ownsListener("p34\nn*:12345", processes: processes))
        XCTAssertFalse(LicenseServerStore.ownsListener("p34\nn*:12345", processes: [server]))
        XCTAssertFalse(LicenseServerStore.ownsListener("p56\nn*:12345", processes: processes))
        XCTAssertFalse(LicenseServerStore.ownsListener("p12\nn192.0.2.1:12345\np56\nn127.0.0.1:12345", processes: processes))
    }

    func testStopDoesNotKillUnknownListenerOrClaimSuccessOnFailure() async throws {
        for state in [LicenseServerStore.ListenerState.closed, .unverified] {
            do {
                try await LicenseServerStore.stopListener(port: 12345, probe: { state },
                    terminate: { XCTFail("Unexpected taskkill"); return 0 })
                XCTAssertEqual(state, .closed)
            } catch { XCTAssertEqual(state, .unverified) }
        }
        for status: Int32 in [0, 1] {
            var sleeps = 0
            do {
                try await LicenseServerStore.stopListener(port: 12345, probe: { .managed },
                    terminate: { status }, sleep: { sleeps += 1 })
                XCTFail("A failed command or a persistent listener must not report success")
            } catch {
                XCTAssertTrue(error.localizedDescription.contains(status == 0 ? "12345" : "taskkill"))
                XCTAssertEqual(sleeps, status == 0 ? 10 : 0)
            }
        }
    }

    func testStopConfirmsClosedPortAfterCommand() async throws {
        var attempts = 0
        var kills = 0
        try await LicenseServerStore.stopListener(port: 12345, probe: {
            attempts += 1
            return attempts == 3 ? .closed : .managed
        }, terminate: { kills += 1; return 0 }, sleep: {})
        XCTAssertEqual(kills, 1)
        XCTAssertEqual(attempts, 3)
    }

    func testOperationIsClaimedSynchronously() {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("MacSW-license-operation-\(UUID().uuidString)")
        let store = LicenseServerStore(paths: AppPaths(appSupportDirectory: root))

        XCTAssertTrue(store.startOperationIfIdle())
        XCTAssertTrue(store.isOperating)
        XCTAssertFalse(store.startOperationIfIdle(), "第二个动作不能在首个异步 Task 启动前穿过操作锁")
    }
}
