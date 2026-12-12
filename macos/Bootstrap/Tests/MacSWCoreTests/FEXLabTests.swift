import Foundation
import XCTest
@testable import MacSWCore

final class FEXLabTests: XCTestCase {
    func testOptInRequiresOneExplicitLabDirectory() {
        for path in ["", "relative", "/Applications/MacSW.app", "/tmp/macsw-wine-11.23-arm64.other",
                     "/private/tmp/macsw-wine-11.23-arm64.", "/private/tmp/macsw-wine-11.23-arm64.x/../other"] {
            XCTAssertNil(FEXLab(path: path))
        }
        XCTAssertNotNil(FEXLab(path: "/private/tmp/macsw-wine-11.23-arm64.stability.Abc123"))
    }

    func testCloneIsolation() throws {
        let fm = FileManager.default
        let root = URL(fileURLWithPath: "/private/tmp/macsw-wine-11.23-arm64.\(UUID().uuidString)")
        let lab = try XCTUnwrap(FEXLab(path: root.path))
        let main = URL(fileURLWithPath: "/Applications")
        try fm.createDirectory(at: root, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: root) }
        XCTAssertThrowsError(try lab.checkClone(production: main))
        for name in ["data/.macsw-arm64-lab", "evidence/x64-probe.passed", "data/bottle/system.reg",
                     "data/bottle/drive_c/windows/system32/libarm64ecfex.dll", "FEX Candidate.app/Contents/Info.plist"] {
            let file = root.appendingPathComponent(name)
            try fm.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data().write(to: file)
        }
        for name in ["data/bottle/dosdevices", "data/shares", "data/home"] {
            try fm.createDirectory(at: root.appendingPathComponent(name), withIntermediateDirectories: true)
        }
        let drives = lab.bottle.appendingPathComponent("dosdevices")
        try fm.createSymbolicLink(atPath: drives.path + "/c:", withDestinationPath: "../drive_c")
        try fm.createSymbolicLink(atPath: drives.path + "/z:", withDestinationPath: "../../shares")
        XCTAssertNoThrow(try lab.checkClone(production: main))
        XCTAssertThrowsError(try lab.checkClone(production: lab.bottle))
        XCTAssertThrowsError(try FEXLab.checkSignature(lab.app, identifier: FEXLab.bundleID, notarized: true))
        try fm.setAttributes([.posixPermissions: 0o755], ofItemAtPath: root.path)
        XCTAssertThrowsError(try lab.checkClone(production: main))
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: root.path)
        XCTAssertNoThrow(try lab.checkClone(production: main))
        try fm.createSymbolicLink(atPath: drives.path + "/d:", withDestinationPath: "/")
        XCTAssertThrowsError(try lab.checkClone(production: main))
        try fm.removeItem(atPath: drives.path + "/d:")
        try fm.removeItem(atPath: drives.path + "/z:")
        try fm.createSymbolicLink(atPath: drives.path + "/z:", withDestinationPath: "/")
        XCTAssertThrowsError(try lab.checkClone(production: main))
    }
}
