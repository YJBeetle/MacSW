import Foundation
import XCTest
@testable import MacSWCore

@MainActor
final class LicenseServerStoreOperationTests: XCTestCase {
    func testFEXUsesWindowsPathsForExecutableConfigAndMappedLog() async throws {
        let paths = AppPaths(appSupportDirectory: URL(fileURLWithPath: "/tmp/MacSW 测试"))
        let installation = ManagedFlexNetInstallation(port: 12345, licenseFile: "测试 A.lic", vendorDaemon: "demo.exe")
        let log = paths.logs.appendingPathComponent("flexnet.log")
        let arguments = try await LicenseServerStore.launchArguments(
            engine: .fex, paths: paths, installation: installation, log: log
        ) { url in
            XCTAssertEqual(url, log)
            return #"M:\MacSW 测试\logs\flexnet.log"#
        }
        XCTAssertEqual(arguments, [#"C:\opt\FlexNet\lmgrd.exe"#, "-c", #"C:\opt\FlexNet\测试 A.lic"#,
                                   "-l", #"M:\MacSW 测试\logs\flexnet.log"#])
    }

    func testRosettaPreservesExistingLaunchWithoutWinepath() async throws {
        let paths = AppPaths(appSupportDirectory: URL(fileURLWithPath: "/tmp/MacSW Tests"))
        let installation = ManagedFlexNetInstallation(port: 12345, licenseFile: "demo.lic", vendorDaemon: "demo.exe")
        let log = paths.logs.appendingPathComponent("flexnet.log")
        let arguments = try await LicenseServerStore.launchArguments(
            engine: .rosetta, paths: paths, installation: installation, log: log
        ) { _ in XCTFail("Rosetta should not spawn winepath"); return "" }
        XCTAssertEqual(arguments, [paths.managedFlexNet.appendingPathComponent("lmgrd.exe").path,
                                   "-c", paths.managedFlexNet.appendingPathComponent("demo.lic").path,
                                   "-l", log.path])
    }

    func testFEXDoesNotLaunchWithUnmappedHostLog() async throws {
        let paths = AppPaths(appSupportDirectory: URL(fileURLWithPath: "/tmp/no drive"))
        let installation = ManagedFlexNetInstallation(port: 12345, licenseFile: "demo.lic", vendorDaemon: "demo.exe")
        do {
            _ = try await LicenseServerStore.launchArguments(
                engine: .fex, paths: paths, installation: installation,
                log: paths.logs.appendingPathComponent("flexnet.log")
            ) { _ in throw CocoaError(.fileNoSuchFile) }
            XCTFail("Expected conversion failure")
        } catch let error as CocoaError {
            XCTAssertEqual(error.code, .fileNoSuchFile)
        }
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

    func testOperationIsClaimedSynchronously() {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("MacSW-license-operation-\(UUID().uuidString)")
        let store = LicenseServerStore(paths: AppPaths(appSupportDirectory: root))

        XCTAssertTrue(store.startOperationIfIdle())
        XCTAssertTrue(store.isOperating)
        XCTAssertFalse(store.startOperationIfIdle(), "第二个动作不能在首个异步 Task 启动前穿过操作锁")
    }
}
