import Foundation
import XCTest
@testable import MacSWCore

@MainActor
final class BootstrapStoreLifecycleTests: XCTestCase {
    func testFinderRemainderDoesNotDeleteUnexpectedFiles() throws {
        let directory = sandbox.appendingPathComponent("bottle")
        try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
        let model = directory.appendingPathComponent("model.SLDPRT")
        try Data().write(to: directory.appendingPathComponent(".DS_Store"))
        try Data().write(to: model)
        XCTAssertThrowsError(try BootstrapStore.removeFinderRemainder(directory))
        XCTAssertTrue(fileManager.fileExists(atPath: model.path))
        try fileManager.removeItem(at: model)
        try BootstrapStore.removeFinderRemainder(directory)
        XCTAssertFalse(fileManager.fileExists(atPath: directory.path))
    }

    func testMigrationCacheUsesOriginalMediaAndRejectsRedirectedTarget() throws {
        let installer = sandbox.appendingPathComponent("media.exe")
        try Data("original".utf8).write(to: installer)
        let prefix = sandbox.appendingPathComponent("bottle")
        try PrerequisiteService.cacheMigrationRedist(installer, prefix: prefix)
        let cache = prefix.appendingPathComponent("drive_c/MacSW/VC_redist.x64.exe")
        XCTAssertEqual(try Data(contentsOf: cache), Data("original".utf8))
        try fileManager.removeItem(at: cache)
        try fileManager.createSymbolicLink(at: cache, withDestinationURL: installer)
        XCTAssertThrowsError(try PrerequisiteService.cacheMigrationRedist(installer, prefix: prefix))
    }

    func testFailedRepairCannotCleanPreviouslyInstalledBottle() async throws {
        let support = sandbox.appendingPathComponent("support")
        let paths = AppPaths(appSupportDirectory: support)
        let store = BootstrapStore(paths: paths)
        try fileManager.createDirectory(at: paths.bottle, withIntermediateDirectories: true)
        XCTAssertTrue(store.canCleanIncompleteInstallation)
        let document = paths.bottle.appendingPathComponent("existing.SLDPRT")
        try Data("model".utf8).write(to: document)
        try Data("{}".utf8).write(to: support.appendingPathComponent("installation-complete.json"))
        XCTAssertFalse(store.canCleanIncompleteInstallation)
        do {
            try await store.cleanIncompleteInstallation()
            XCTFail("Cleanup must not delete an existing installation")
        } catch {
            XCTAssertTrue(error.localizedDescription.contains("已有安装记录"))
        }
        XCTAssertEqual(try Data(contentsOf: document), Data("model".utf8))
    }

    func testWinebootReportsSignalSeparatelyFromExitCode() {
        XCTAssertNil(BootstrapStore.winebootFailure(reason: .exit, status: 0))
        XCTAssertEqual(BootstrapStore.winebootFailure(reason: .exit, status: 11), "Wine 初始化失败（退出码 11）。")
        XCTAssertEqual(BootstrapStore.winebootFailure(reason: .uncaughtSignal, status: 11), "Wine 初始化进程被信号 11 终止。")
    }

    private var sandbox: URL!
    private let fileManager = FileManager.default

    override func setUpWithError() throws {
        sandbox = fileManager.temporaryDirectory.appendingPathComponent("MacSW-bootstrap-lifecycle-\(UUID().uuidString)")
        try fileManager.createDirectory(at: sandbox, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        try? fileManager.removeItem(at: sandbox)
    }

    private func media(named name: String, serial: String? = nil) throws -> URL {
        let directory = sandbox.appendingPathComponent(name)
        try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
        try Data("MZ".utf8).write(to: directory.appendingPathComponent("setup.exe"))
        if let serial {
            try "SolidWorks \(serial)\n".write(
                to: directory.appendingPathComponent("serials.txt"),
                atomically: true,
                encoding: .utf8
            )
        }
        return directory
    }

    private func waitForInspection(_ store: BootstrapStore) async {
        for _ in 0..<200 {
            if !store.isInspectingMedia { return }
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTFail("介质扫描没有在预期时间内结束")
    }

    func testChangingMediaReplacesOnlyPreviouslyAutoDiscoveredSerials() async throws {
        let first = try media(named: "first", serial: "1111 1111 1111 1111 1111 1111")
        let second = try media(named: "second", serial: "2222 2222 2222 2222 2222 2222")
        let store = BootstrapStore(paths: AppPaths(appSupportDirectory: sandbox.appendingPathComponent("support")))

        store.selectMedia(first)
        await waitForInspection(store)
        XCTAssertEqual(store.serialSolidWorks, "1111 1111 1111 1111 1111 1111")

        store.selectMedia(second)
        await waitForInspection(store)
        XCTAssertEqual(store.serialSolidWorks, "2222 2222 2222 2222 2222 2222")
        XCTAssertEqual(store.serialSources[.solidWorks]?.lastPathComponent, "serials.txt")

        store.serialSolidWorks = "3333 3333 3333 3333 3333 3333"
        store.selectMedia(first)
        await waitForInspection(store)
        XCTAssertEqual(store.serialSolidWorks, "3333 3333 3333 3333 3333 3333")
        XCTAssertNil(store.serialSources[.solidWorks], "手工值不能冒充成新介质自动发现的值")
    }

    func testDiscoveryTracksOnlyAcceptedFieldsAndPreservesMalformedManualInput() async throws {
        let first = try media(named: "first")
        try """
        SolidWorks 1111 1111 1111 1111 1111 1111
        COSMOSWorks 2222 2222 2222 2222 2222 2222
        COSMOSMotion 3333 3333 3333 3333 3333 3333
        MBD 4444 4444 4444 4444 4444 4444
        """.write(to: first.appendingPathComponent("serials.txt"), atomically: true, encoding: .utf8)
        let store = BootstrapStore(paths: AppPaths(appSupportDirectory: sandbox.appendingPathComponent("support")))
        store.serialSolidWorks = "１２３４"
        store.serialSimulation = " \n\t"
        store.serialMotion = "manual"

        store.selectMedia(first)
        await waitForInspection(store)

        XCTAssertEqual(store.serialSolidWorks, "１２３４")
        XCTAssertEqual(store.serialMotion, "manual")
        XCTAssertEqual(store.serialSimulation, "2222 2222 2222 2222 2222 2222")
        XCTAssertEqual(store.serialMBD, "4444 4444 4444 4444 4444 4444")
        XCTAssertEqual(Set(store.serialSources.keys), Set([.simulation, .mbd]))

        store.selectMedia(try media(named: "second"))
        await waitForInspection(store)

        XCTAssertEqual(store.serialSolidWorks, "１２３４")
        XCTAssertEqual(store.serialMotion, "manual")
        XCTAssertTrue(store.serialSimulation.isEmpty)
        XCTAssertTrue(store.serialMBD.isEmpty)
        XCTAssertTrue(store.serialSources.isEmpty)
    }

    func testInvalidSelectionCancelsInspectionStateImmediately() throws {
        let store = BootstrapStore(paths: AppPaths(appSupportDirectory: sandbox.appendingPathComponent("support")))
        store.selectMedia(try media(named: "valid"))
        store.selectMedia(sandbox.appendingPathComponent("missing"))

        XCTAssertFalse(store.isInspectingMedia)
        XCTAssertNil(store.resolvedMedia)
        XCTAssertNil(store.selectedMedia)
    }

    func testSerialAttentionIsLimitedToUnresolvedInputsInSilentMode() async throws {
        let directory = try media(named: "silent")
        let store = BootstrapStore(paths: AppPaths(appSupportDirectory: sandbox.appendingPathComponent("support")))
        XCTAssertNil(store.serialFieldNeedingAttention)
        store.selectMedia(directory)
        await waitForInspection(store)
        XCTAssertEqual(store.serialFieldNeedingAttention, .solidWorks)
        XCTAssertEqual(store.mediaScanSummary, "序列号：识别 0 项、冲突 0 项 · FlexNet：0 个候选")

        store.silentInstall = false
        XCTAssertNil(store.serialFieldNeedingAttention)
        store.silentInstall = true
        store.serialSolidWorks = "1111 1111 1111 1111 1111 1111"
        XCTAssertNil(store.serialFieldNeedingAttention)

        try "COSMOSMotion 2222 2222 2222 2222 2222 2222".write(
            to: directory.appendingPathComponent("serials-first.txt"), atomically: true, encoding: .utf8)
        try "COSMOSMotion 3333 3333 3333 3333 3333 3333".write(
            to: directory.appendingPathComponent("serials-second.txt"), atomically: true, encoding: .utf8)
        store.selectMedia(directory)
        await waitForInspection(store)
        XCTAssertEqual(store.serialFieldNeedingAttention, .motion)
        store.serialMotion = "2222 2222 2222 2222 2222 2222"
        XCTAssertNil(store.serialFieldNeedingAttention)
    }

    func testInstallerStepTitleReflectsInstallationMode() {
        XCTAssertEqual(InstallationStep.installer.title(silent: true), "静默部署 SOLIDWORKS 主体")
        XCTAssertEqual(InstallationStep.installer.title(silent: false), "安装 SOLIDWORKS 主体")
        XCTAssertEqual(InstallationStep.toolbox.title(silent: true), InstallationStep.toolbox.title(silent: false))
    }

    func testStartClaimsInstallationBeforeSchedulingTask() async throws {
        let store = BootstrapStore(paths: AppPaths(appSupportDirectory: sandbox.appendingPathComponent("support")))
        store.silentInstall = false
        store.selectMedia(try media(named: "install"))
        await waitForInspection(store)
        XCTAssertTrue(store.canStart)

        store.start()
        let firstGeneration = try XCTUnwrap(store.installationGeneration)
        XCTAssertEqual(store.state, .preparing)
        let startedAt = try XCTUnwrap(store.installationStartedAt)
        XCTAssertEqual(store.installationElapsed(at: startedAt.advanced(by: .seconds(9))), .seconds(9))
        XCTAssertEqual(store.processedStepCount, 0)
        XCTAssertNil(store.currentStep)

        store.start()
        XCTAssertEqual(store.installationGeneration, firstGeneration)
        store.cancel()
    }
}
