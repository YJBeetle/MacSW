import Foundation
import XCTest
@testable import MacSWCore

final class ToolboxReceiptTests: XCTestCase {
    private struct Fixture {
        let directory: URL
        var root: URL { directory.appendingPathComponent("SWData") }
        var archives: URL { directory.appendingPathComponent("Toolbox") }
        var updater: URL { directory.appendingPathComponent("sldtoolboxupdater.exe") }
        var receipt: URL { directory.appendingPathComponent("toolbox-receipt.json") }

        func capture() throws -> ToolboxReceipt {
            try ToolboxReceipt.capture(
                root: root, archives: archives, updater: updater,
                standards: ToolboxService.selectedStandards(in: root)
            )
        }
    }

    private func fixture() throws -> Fixture {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("MacSW-ToolboxReceipt-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: directory) }
        let fixture = Fixture(directory: directory)
        let files = [
            "SWData/ToolboxStandards.xml": """
                <ToolboxStandards>
                    <Standard><Name>GB</Name><Source>gb.zip</Source><Install>Yes</Install></Standard>
                </ToolboxStandards>
                """,
            "SWData/ToolboxVersion.dat": "SuiteVersion = 20250-40500-1100",
            "SWData/lang/english/swbrowser.sldedb": "database",
            "SWData/browser/ToolboxFiles.index": "index",
            "SWData/browser/GB/a.SLDPRT": "part A",
            "SWData/browser/GB/Bolts/b.sldprt": "part B",
            "Toolbox/gb.zip": "standard",
            "Toolbox/ToolboxUpdates.zip": "updates",
            "sldtoolboxupdater.exe": "updater"
        ]
        for (path, value) in files {
            let file = directory.appendingPathComponent(path)
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(value.utf8).write(to: file)
        }
        return fixture
    }

    func testOnlyMatchingReadableReceiptAllowsReuse() throws {
        let f = try fixture()
        let current = try f.capture()
        XCTAssertFalse(ToolboxReceipt.read(from: f.receipt) == current)
        try current.save(to: f.receipt)
        XCTAssertTrue(ToolboxReceipt.read(from: f.receipt) == (try f.capture()))
        try Data("{".utf8).write(to: f.receipt)
        XCTAssertFalse(ToolboxReceipt.read(from: f.receipt) == current)
    }

    func testSameSizeContentChangesInvalidateReceipt() throws {
        let f = try fixture()
        let original = try f.capture()
        try original.save(to: f.receipt)
        for path in ["SWData/ToolboxVersion.dat", "SWData/lang/english/swbrowser.sldedb",
                     "SWData/browser/ToolboxFiles.index", "SWData/browser/GB/a.SLDPRT",
                     "SWData/browser/GB/Bolts/b.sldprt", "Toolbox/gb.zip", "Toolbox/ToolboxUpdates.zip",
                     "sldtoolboxupdater.exe"] {
            let file = f.directory.appendingPathComponent(path)
            let bytes = try Data(contentsOf: file)
            var changed = bytes
            changed[changed.count - 1] ^= 1
            try changed.write(to: file)
            XCTAssertFalse(ToolboxReceipt.read(from: f.receipt) == (try f.capture()), path)
            try bytes.write(to: file)
        }
        XCTAssertEqual(try f.capture(), original)
    }

    func testSelectionAndUpdateArchiveMatterButUpdateLogsDoNot() throws {
        let f = try fixture()
        try f.capture().save(to: f.receipt)
        let updates = f.root.appendingPathComponent("updates")
        try FileManager.default.createDirectory(at: updates, withIntermediateDirectories: true)
        try Data("new run".utf8).write(to: updates.appendingPathComponent("UpdateLog.txt"))
        XCTAssertTrue(ToolboxReceipt.read(from: f.receipt) == (try f.capture()))

        let selection = f.root.appendingPathComponent("ToolboxStandards.xml")
        let original = try String(contentsOf: selection, encoding: .utf8)
        let changed = original.replacingOccurrences(of: "gb.zip", with: "replacement.zip")
        try FileManager.default.copyItem(at: f.archives.appendingPathComponent("gb.zip"),
                                         to: f.archives.appendingPathComponent("replacement.zip"))
        try Data(changed.utf8).write(to: selection)
        XCTAssertFalse(ToolboxReceipt.read(from: f.receipt) == (try f.capture()))
        try Data(original.utf8).write(to: selection)
        try FileManager.default.removeItem(at: f.archives.appendingPathComponent("ToolboxUpdates.zip"))
        XCTAssertFalse(ToolboxReceipt.read(from: f.receipt) == (try f.capture()))
    }

    func testPartialLossAndRenameWithinOneStandardInvalidateReceipt() throws {
        let f = try fixture()
        try f.capture().save(to: f.receipt)
        let part = f.root.appendingPathComponent("browser/GB/Bolts/b.sldprt")
        let moved = f.directory.appendingPathComponent("removed.sldprt")
        try FileManager.default.moveItem(at: part, to: moved)
        XCTAssertFalse(ToolboxReceipt.read(from: f.receipt) == (try f.capture()))
        try FileManager.default.moveItem(at: moved, to: f.root.appendingPathComponent("browser/GB/c.sldprt"))
        XCTAssertFalse(ToolboxReceipt.read(from: f.receipt) == (try f.capture()))
    }

    func testSameVersionRepairCannotCertifyAnUnrepairedModel() throws {
        let f = try fixture()
        let previous = try f.capture()
        let file = f.root.appendingPathComponent("browser/GB/a.SLDPRT")
        let original = try Data(contentsOf: file)
        try Data("corrupt".utf8).write(to: file)
        XCTAssertFalse(try f.capture().preservesModels(from: previous))
        try FileManager.default.removeItem(at: file)
        XCTAssertFalse(try f.capture().preservesModels(from: previous))
        try original.write(to: file)
        XCTAssertTrue(try f.capture().preservesModels(from: previous))
    }

    func testCannotCaptureIncompleteDataOrEmptySelection() throws {
        let f = try fixture()
        XCTAssertThrowsError(try ToolboxReceipt.capture(root: f.root, archives: f.archives,
                                                        updater: f.updater, standards: []))
        for path in ["browser/ToolboxFiles.index", "lang/english/swbrowser.sldedb", "browser/GB/a.SLDPRT"] {
            let file = f.root.appendingPathComponent(path)
            let bytes = try Data(contentsOf: file)
            try Data().write(to: file)
            XCTAssertThrowsError(try f.capture(), path)
            try bytes.write(to: file)
        }
        try FileManager.default.removeItem(at: f.root.appendingPathComponent("browser/ToolboxFiles.index"))
        XCTAssertThrowsError(try f.capture())
    }
}
