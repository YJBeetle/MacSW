import XCTest
@testable import MacSWCore

final class AppUpdatePolicyTests: XCTestCase {
    func testMigrationFeedFollowsReceiptOnlyForDualBuilds() throws {
        let base = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: base) }
        let prefix = base.appendingPathComponent("bottle")
        let root = WineRuntimeService.root(prefix: prefix)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        func feed(_ variant: String? = nil, supports: Bool = true) -> String? {
            AppUpdatePolicy.migrationFeed(variant: variant, prefix: prefix, supportsFEX: supports)
        }
        XCTAssertTrue(feed()?.hasSuffix("/appcast-rosetta.xml") == true)
        let receipt = root.appendingPathComponent("receipt.json")
        let marker = prefix.appendingPathComponent(".macsw-wine-prefix-id")
        let drive = prefix.appendingPathComponent("drive_c")
        try FileManager.default.createDirectory(at: drive, withIntermediateDirectories: true)
        XCTAssertNil(feed())
        try Data("current".utf8).write(to: marker)
        try Data(#"{"format":2,"prefix_id":"current"}"#.utf8).write(to: receipt)
        XCTAssertTrue(feed("standard")?.hasSuffix("/appcast-rosetta.xml") == true)
        try Data(#"{"format":3,"runtime":"fex","prefix_id":"current"}"#.utf8).write(to: receipt)
        XCTAssertTrue(feed()?.hasSuffix("/appcast-fex.xml") == true)
        XCTAssertNil(feed("rosetta"))
        XCTAssertNil(feed("fex"))
        XCTAssertNil(feed(nil, supports: false))
        try Data("other".utf8).write(to: marker)
        XCTAssertNil(feed())
        try Data("current".utf8).write(to: marker)
        try Data(#"{"format":3,"runtime":"fex","prefix_id":"current","installation_pending":true}"#.utf8).write(to: receipt)
        XCTAssertNil(feed())
        try Data("invalid".utf8).write(to: receipt)
        XCTAssertNil(feed())
        try Data(#"{"format":2,"prefix_id":"current"}"#.utf8).write(to: receipt)
        let pending = root.appendingPathComponent("pending.json")
        try FileManager.default.createSymbolicLink(at: pending, withDestinationURL: base.appendingPathComponent("missing"))
        XCTAssertNil(feed())
        try FileManager.default.removeItem(at: pending)
        try Data().write(to: pending)
        XCTAssertNil(feed())
    }

    func testMaintenanceBlocksEvenWithoutProcesses() {
        XCTAssertNotNil(AppUpdatePolicy.blockingReason(maintenance: true, processes: []))
        XCTAssertNil(AppUpdatePolicy.blockingReason(maintenance: false, processes: []))
    }

    func testOnlyTheMainSolidWorksProcessRequiresUserExit() {
        for name in ["SLDWORKS.exe", "sldworks.exe"] {
            let process = WineProcess(name: name, pid: 1, residentKB: 1, elapsed: "00:01")
            XCTAssertNotNil(AppUpdatePolicy.blockingReason(maintenance: false, processes: [process]), name)
        }
    }

    func testAuxiliariesAndOtherClientsAreCleanedUpWithoutBlocking() {
        let processes = ["wineserver", "lmgrd.exe", "SW_D.exe", "sldworks_fs.exe", "python.exe", "notepad.exe", "unknown"].map {
            WineProcess(name: $0, pid: 1, residentKB: 1, elapsed: "00:01")
        }
        XCTAssertNil(AppUpdatePolicy.blockingReason(maintenance: false, processes: processes))
    }

    func testNormalQuitConfirmsClientsButOnlyCADConfirmationCanEndCAD() {
        func process(_ name: String) -> WineProcess {
            WineProcess(name: name, pid: 1, residentKB: 1, elapsed: "00:01")
        }
        let helpers = ["wineserver", "services.exe", "WineDevice.exe", "rpcss.exe",
                       "lmgrd.exe", "SW_D.exe", "sldworks_fs.exe", "sldProcMon.exe"].map(process)
        XCTAssertNil(AppUpdatePolicy.quitConfirmation(forUpdate: false, processes: []))
        XCTAssertNil(AppUpdatePolicy.quitConfirmation(forUpdate: false, processes: helpers))
        for name in ["notepad.exe", "CMD.EXE", "regedit.exe", "winecfg.exe", "unknown.exe"] {
            let clients = helpers + [process(name)]
            XCTAssertEqual(AppUpdatePolicy.quitConfirmation(forUpdate: false, processes: clients), .wineClients, name)
            XCTAssertNil(AppUpdatePolicy.quitConfirmation(forUpdate: true, processes: clients))
            let withCAD = clients + [process("sldworks.exe")]
            XCTAssertEqual(AppUpdatePolicy.quitConfirmation(forUpdate: false, processes: withCAD), .solidWorks)
            XCTAssertNil(AppUpdatePolicy.quitConfirmation(forUpdate: true, processes: withCAD))
            XCTAssertNotNil(AppUpdatePolicy.blockingReason(maintenance: false, processes: withCAD))
        }
    }

    func testEdDSAPublicKeyMustBe32Bytes() {
        XCTAssertTrue(AppUpdatePolicy.validPublicKey(Data(repeating: 1, count: 32).base64EncodedString()))
        for value in ["", "placeholder", Data(repeating: 1, count: 64).base64EncodedString()] {
            XCTAssertFalse(AppUpdatePolicy.validPublicKey(value))
        }
        XCTAssertEqual(AppUpdatePolicy.feedURL, "https://github.com/YJBeetle/MacSW/releases/latest/download/appcast.xml")
    }
}
