import Foundation
import XCTest
@testable import MacSWCore

@MainActor
final class RuntimeSWCLIPreparationTests: XCTestCase {
    private actor Calls {
        var count = 0
        func record() { count += 1 }
    }

    private actor ProcessObservations {
        var running = false
        var count = 0
        func startHiddenHost() { running = true }
        func snapshot() -> [WineProcess] {
            count += 1
            return running ? [WineProcess(name: "sldworks.exe", pid: 4452, residentKB: 23232, elapsed: "00:20:36")] : []
        }
    }

    private actor DelayedSnapshot {
        private var pending: CheckedContinuation<Void, Never>?
        var waiting: Bool { pending != nil }

        func next() async -> [WineProcess] {
            if waiting {
                return [WineProcess(name: "sldworks.exe", pid: 42, residentKB: 10, elapsed: "00:01")]
            }
            await withCheckedContinuation { pending = $0 }
            return []
        }

        func finishFirst() {
            pending?.resume()
            pending = nil
        }
    }

    func testLateRefreshCannotReplaceNewerRunningHost() async throws {
        let paths = try installedPaths()
        let snapshots = DelayedSnapshot()
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
                                 processSnapshot: { _, _ in await snapshots.next() })
        let first = Task { await store.refreshNow() }
        while !(await snapshots.waiting) { await Task.yield() }
        await store.refreshNow()
        await snapshots.finishFirst()
        await first.value
        XCTAssertEqual(store.processes.map(\.pid), [42])
        XCTAssertEqual(store.state, .running)
    }

    private func installedPaths() throws -> AppPaths {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("MacSW-sync-startup-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        let paths = AppPaths(appSupportDirectory: root)
        let executable = paths.bottle.appendingPathComponent("drive_c/Program Files/SOLIDWORKS Corp/SOLIDWORKS/SLDWORKS.exe")
        try FileManager.default.createDirectory(at: executable.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("MZ".utf8).write(to: executable)
        return paths
    }

    func testStartupPreparesBackendWithoutAutoLaunchingSolidWorks() async throws {
        let paths = try installedPaths()
        let calls = Calls()
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
                                 fontLinkRepair: { _ in }, swcliPreparation: { prefix in
            XCTAssertEqual(prefix, paths.bottle)
            await calls.record()
        })
        await store.startup(autoLaunch: false)
        try await store.ensureSWCLIPrepared()
        let count = await calls.count
        XCTAssertEqual(count, 1)
        XCTAssertFalse(store.isRunning)
    }

    func testLaunchRechecksStoppedStateBeforePreparingOrStartingAnotherHost() async throws {
        let paths = try installedPaths()
        let observations = ProcessObservations()
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
            fontLinkRepair: { _ in XCTFail("已有 host 不应再准备字体") },
            swcliPreparation: { _ in XCTFail("已有 host 不应再同步 backend") },
            processSnapshot: { bottle, _ in
                XCTAssertEqual(bottle, paths.bottle.path)
                return await observations.snapshot()
            })
        await store.refreshNow()
        XCTAssertEqual(store.state, .stopped)
        await observations.startHiddenHost()
        store.launch()
        for _ in 0..<200 {
            if store.state != .starting { break }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertEqual(store.state, .running)
        XCTAssertEqual(store.statusMessage, "SOLIDWORKS 已在运行。")
        let count = await observations.count
        XCTAssertEqual(count, 2)
    }

    func testLaunchRechecksHostThatAppearedWhilePreparing() async throws {
        let paths = try installedPaths()
        let observations = ProcessObservations()
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
            fontLinkRepair: { _ in await observations.startHiddenHost() },
            swcliPreparation: { _ in },
            processSnapshot: { _, _ in await observations.snapshot() })
        await store.refreshNow()
        XCTAssertEqual(store.state, .stopped)
        store.launch()
        for _ in 0..<200 {
            if store.state != .starting { break }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertEqual(store.state, .running)
        XCTAssertEqual(store.statusMessage, "SOLIDWORKS 已在运行。")
        let count = await observations.count
        XCTAssertEqual(count, 3)
    }

    func testFailureIsVisibleAndCanBeRetriedAfterDaemonStops() async throws {
        let paths = try installedPaths()
        let calls = Calls()
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
                                 fontLinkRepair: { _ in }, swcliPreparation: { _ in
            await calls.record()
            if await calls.count == 1 {
                throw NSError(domain: "test", code: 1, userInfo: [NSLocalizedDescriptionKey: "daemon stop"])
            }
        })
        await store.startup(autoLaunch: false)
        XCTAssertTrue(store.statusMessage.contains("daemon stop"))
        try await store.ensureSWCLIPrepared()
        let count = await calls.count
        XCTAssertEqual(count, 2)
    }

    func testMissingBottleDoesNotDeployOrInitializeWine() async {
        let paths = AppPaths(appSupportDirectory: FileManager.default.temporaryDirectory
            .appendingPathComponent("MacSW-sync-missing-\(UUID().uuidString)"))
        let calls = Calls()
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
                                 fontLinkRepair: { _ in }, swcliPreparation: { _ in await calls.record() })
        await store.startup(autoLaunch: false)
        let count = await calls.count
        XCTAssertEqual(count, 0)
        XCTAssertFalse(paths.bottleExists)
    }

    func testDeletionWaitsForBackendPreparationAndBlocksNewTasks() async throws {
        let paths = try installedPaths()
        let calls = Calls()
        let store = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
                                 fontLinkRepair: { _ in }, swcliPreparation: { _ in
            await calls.record()
            try await Task.sleep(nanoseconds: 20_000_000)
            await calls.record()
        })
        let preparation = Task { try await store.ensureSWCLIPrepared() }
        while await calls.count == 0 { await Task.yield() }
        await store.suspendFontPreparationForBottleDeletion()
        try await preparation.value
        let count = await calls.count
        XCTAssertEqual(count, 2)
        do {
            try await store.ensureSWCLIPrepared()
            XCTFail("deletion must suspend new deployments")
        } catch {
            XCTAssertTrue(error.localizedDescription.contains("容器正在清理"))
        }
    }
}
