import CryptoKit
import Foundation
import XCTest
@testable import MacSWCore

final class SolidWorksGLUTests: XCTestCase {
    func testDeploysUpdatesManagedCopyAndPreservesUserReplacement() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let prefix = root.appendingPathComponent("bottle")
        let folder = prefix.appendingPathComponent("drive_c/Program Files/SOLIDWORKS")
        let bundle = root.appendingPathComponent("MacSW.app")
        let resources = bundle.appendingPathComponent("Contents/Resources")
        let source = resources.appendingPathComponent("managed/glu32.dll")
        let target = folder.appendingPathComponent("glu32.dll")
        let executable = folder.appendingPathComponent("SLDWORKS.exe")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: source.deletingLastPathComponent(), withIntermediateDirectories: true)

        func stage(_ bytes: Data) throws {
            try bytes.write(to: source)
            let hash = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
            let manifest = try PropertyListSerialization.data(fromPropertyList: ["MesaGLUDLLSHA256": hash],
                                                              format: .xml, options: 0)
            try manifest.write(to: resources.appendingPathComponent("BuildManifest.plist"))
        }

        let first = Data([1])
        try stage(first)
        XCTAssertTrue(try SolidWorksGLU.prepare(executable: executable, prefix: prefix, bundle: bundle))
        XCTAssertEqual(try Data(contentsOf: target), first)
        let second = Data([2])
        try stage(second)
        XCTAssertTrue(try SolidWorksGLU.prepare(executable: executable, prefix: prefix, bundle: bundle))
        XCTAssertEqual(try Data(contentsOf: target), second)

        let custom = Data([3])
        try custom.write(to: target)
        XCTAssertFalse(try SolidWorksGLU.prepare(executable: executable, prefix: prefix, bundle: bundle))
        XCTAssertEqual(try Data(contentsOf: target), custom)
        try Data([4]).write(to: source)
        XCTAssertThrowsError(try SolidWorksGLU.prepare(executable: executable, prefix: prefix, bundle: bundle))
    }
}
