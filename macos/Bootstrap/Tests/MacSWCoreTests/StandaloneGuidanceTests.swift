import MacSWCore
import XCTest

final class StandaloneGuidanceTests: XCTestCase {
    func testBothDirectionsRequireConfirmation() {
        XCTAssertTrue(WineEngine.fex.migrationHint(state: .requiresFEXMigration, supportsFEX: true).contains("确认迁移"))
        XCTAssertTrue(WineEngine.rosetta.migrationHint(state: .missingFEX, supportsFEX: false).contains("确认迁移"))
        XCTAssertTrue(WineEngine.rosetta.migrationHint(state: .ready, supportsFEX: true).contains("换用 FEX"))
        XCTAssertTrue(WineEngine.fex.migrationHint(state: .ready, supportsFEX: true).contains("换用 Rosetta"))
    }

    func testRecoveryAndUnsupportedHosts() {
        for state in [WineRuntimeService.State.switchRecovery, .recovery, .invalid] {
            XCTAssertEqual(WineEngine.fex.migrationHint(state: state, supportsFEX: true), state.message)
        }
        XCTAssertTrue(WineEngine.rosetta.migrationHint(state: .ready, supportsFEX: false).contains("macOS 27"))
        XCTAssertTrue(WineEngine.fex.migrationHint(state: .missingFEX, supportsFEX: true).contains("组件不可用"))
    }
}
