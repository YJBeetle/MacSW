import XCTest
@testable import MacSWCore

final class BottleDeletionGuardTests: XCTestCase {
    private func fixture() throws -> URL {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let prefix = root.appendingPathComponent("bottle")
        try FileManager.default.createDirectory(at: prefix, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return prefix
    }

    func testRejectsSourceInsideBottleAndAliases() throws {
        let prefix = try fixture()
        let source = prefix.appendingPathComponent("licensed")
        let other = prefix.deletingLastPathComponent().appendingPathComponent("bottle-other")
        let alias = prefix.deletingLastPathComponent().appendingPathComponent("alias")
        let link = prefix.appendingPathComponent("external")
        let fm = FileManager.default
        try fm.createDirectory(at: source, withIntermediateDirectories: false)
        try fm.createDirectory(at: other, withIntermediateDirectories: false)
        try fm.createSymbolicLink(at: alias, withDestinationURL: source)
        try fm.createSymbolicLink(at: link, withDestinationURL: other)
        for invalid in [prefix, source, alias, link] {
            XCTAssertThrowsError(try BottleDeletionGuard.validate(prefix: prefix, inputs: [other, invalid]))
        }
        try BottleDeletionGuard.validate(prefix: prefix, inputs: [other])
    }

    @MainActor
    func testFailedInventoryAndRacingProcessAbortRemoval() async throws {
        let prefix = try fixture()
        for failure in [true, false] {
            do {
                try await BottleDeletionGuard.withIdleBottle(prefix: prefix, inputs: [], snapshot: {
                    if failure { throw POSIXError(.EIO) }
                    return [WineProcess(name: "client", pid: 123, residentKB: 0, elapsed: "00:01")]
                }) { XCTFail("unsafe deletion") }
                XCTFail("expected abort")
            } catch {
                if failure { XCTAssertEqual((error as? POSIXError)?.code, .EIO) }
            }
        }
        var removed = false
        try await BottleDeletionGuard.withIdleBottle(prefix: prefix, inputs: [], snapshot: {
            XCTAssertThrowsError(try WineRuntimeService.withLaunchLock(prefix: prefix, checkIdentity: false) {})
            return []
        }) {
            XCTAssertThrowsError(try WineRuntimeService.withLaunchLock(prefix: prefix, checkIdentity: false) {})
            removed = true
        }
        XCTAssertTrue(removed)
        try WineRuntimeService.withLaunchLock(prefix: prefix, checkIdentity: false) {}
    }
}
