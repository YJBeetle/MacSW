import Foundation
import XCTest
@testable import MacSWCore

@MainActor
final class InstallationInteractionTests: XCTestCase {
    private func makePaths() -> AppPaths {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("MacSW-interaction-\(UUID())")
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return AppPaths(appSupportDirectory: root)
    }

    func testRetryKeepsInputsButCompletionClearsSensitiveAndDestructiveOptions() async {
        let store = BootstrapStore(paths: makePaths())
        store.serialSolidWorks = "sample"
        store.serialMotion = "motion"
        store.serialSimulation = "simulation"
        store.serialMBD = "mbd"
        store.cleanInstall = true
        store.licenseMode = .remoteServer
        store.licenseServerAddress = "25734@example.test"
        store.resetAfterFailure()
        XCTAssertEqual(store.serialSolidWorks, "sample")
        XCTAssertTrue(store.cleanInstall)
        store.clearCompletedInstallationInputs()
        XCTAssertTrue(InstallSerialField.allCases.allSatisfy { store.serials[$0].isEmpty })
        XCTAssertFalse(store.cleanInstall)
        XCTAssertEqual(store.licenseMode, .unconfigured)
        XCTAssertTrue(store.licenseServerAddress.isEmpty)
    }

    func testInstallerBlocksInteractiveLaunchAndToolsForItsOwnBottle() async {
        let paths = makePaths()
        let wine = WineService.shared
        wine.setInstalling(true, prefix: paths.bottle)
        defer { wine.setInstalling(false, prefix: paths.bottle) }
        XCTAssertFalse(wine.isInstalling(prefix: paths.bottle.appendingPathComponent("other")))
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths), wine: wine)
        for tool in ["cmd", "regedit", "winecfg"] {
            store.openWineTool(tool)
            XCTAssertNil(store.pendingWineTool)
            XCTAssertTrue(store.statusMessage.contains("正在安装"))
        }
        store.launch()
        XCTAssertTrue(store.statusMessage.contains("正在安装"))
        XCTAssertThrowsError(try wine.launchTool("winecfg", prefix: paths.bottle)) {
            XCTAssertTrue($0.localizedDescription.contains("正在安装"))
        }
        do {
            try await wine.launchCommandPromptInTerminal(prefix: paths.bottle)
            XCTFail("安装期间不应调用 Terminal")
        } catch {
            XCTAssertTrue(error.localizedDescription.contains("正在安装"))
        }
    }

    func testRestartOnlyRelaunchesAfterVerifiedStopOfActiveSession() async {
        let paths = makePaths()
        let sw = WineProcess(name: "SLDWORKS.exe", pid: 1234, residentKB: 0, elapsed: "00:01")
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
                                 processSnapshot: { _, _ in [sw] })
        let failed = await store.stopForRestart(wasRunning: true, snapshot: { _, _ in [] }, stop: { false })
        XCTAssertFalse(failed)
        XCTAssertTrue(store.statusMessage.contains("重启失败"))
        XCTAssertTrue(store.isRunning)
        let thrown = await store.stopForRestart(wasRunning: true, snapshot: { _, _ in [] }) {
            throw CocoaError(.fileReadUnknown)
        }
        XCTAssertFalse(thrown)
        let unknown = await store.stopForRestart(wasRunning: true, snapshot: { _, _ in
            throw CocoaError(.fileReadUnknown)
        }, stop: { true })
        XCTAssertFalse(unknown)
        let residual = await store.stopForRestart(wasRunning: true, snapshot: { _, _ in [sw] }, stop: { true })
        XCTAssertFalse(residual)
        XCTAssertTrue(store.statusMessage.contains("1234"))
        for wasRunning in [true, false] {
            let relaunch = await store.stopForRestart(wasRunning: wasRunning, snapshot: { _, _ in [] }, stop: { true })
            XCTAssertEqual(relaunch, wasRunning)
            XCTAssertTrue(store.processes.isEmpty)
            XCTAssertFalse(store.isRunning)
        }
    }
}
