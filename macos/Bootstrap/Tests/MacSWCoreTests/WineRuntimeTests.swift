import Darwin
import Foundation
import XCTest
@testable import MacSWCore

final class WineRuntimeTests: XCTestCase {
    private func fixture() throws -> (URL, URL, [String: String]) {
        let temporary = FileManager.default.temporaryDirectory.appendingPathComponent("MacSW-upgrade-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: temporary) }
        let prefix = temporary.appendingPathComponent("bottle")
        let bundle = temporary.appendingPathComponent("MacSW.app")
        try FileManager.default.createDirectory(at: prefix.appendingPathComponent("drive_c"), withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: WineRuntimeService.root(prefix: prefix), withIntermediateDirectories: true)
        let resources = bundle.appendingPathComponent("Contents/Resources")
        try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
        var identity = ["WineVersion": "11.16", "MonoVersion": "11.3.0"]
        for name in ["WineMacModuleSHA256", "WineInputModuleSHA256", "WineCOMBaseModuleSHA256",
                     "WineComctl32V6ModuleSHA256", "WineUser32ModuleSHA256", "WineNtdllModuleSHA256", "WineLoaderSHA256",
                     "MonoPatchSHA256", "MonoMscorlibSHA256", "MonoRegAsmX86SHA256", "MonoRegAsmX64SHA256"] {
            identity[name] = String(repeating: "0", count: 64)
        }
        var manifest = identity
        manifest["SWCLISourceCommit"] = "not-part-of-wine-identity"
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0)
            .write(to: resources.appendingPathComponent("BuildManifest.plist"))
        return (prefix, bundle, identity)
    }

    private func record(prefix: URL, identity: [String: String]) throws {
        try "prefix-id".write(to: prefix.appendingPathComponent(".macsw-wine-prefix-id"), atomically: true, encoding: .utf8)
        try JSONSerialization.data(withJSONObject: ["format": 1, "prefix_id": "prefix-id", "identity": identity])
            .write(to: WineRuntimeService.root(prefix: prefix).appendingPathComponent("receipt.json"))
    }

    func testFEXReceiptSelectsBothLaunchersAndNeverFallsBackWhenPayloadMissing() throws {
        let (prefix, bundle, values) = try fixture()
        let wine = WineService.shared
        try record(prefix: prefix, identity: values)
        XCTAssertEqual(WineEngine.selected(prefix: prefix), .rosetta)
        let original = wine.makeProcess(arguments: ["reg"], prefix: prefix)
        XCTAssertEqual(original.executableURL, wine.wineBinary)
        let msiArguments = ["msiexec", "/i", "fixture.msi"]
        let rosettaInstaller = wine.makeMSIProcess(arguments: msiArguments, prefix: prefix)
        XCTAssertEqual(rosettaInstaller.environment?["WINE_MONO_AOT"], "interp")
        let directory = WineRuntimeService.root(prefix: prefix)
        let file = directory.appendingPathComponent("receipt.json")
        var current = values
        for key in WineRuntimeService.fexKeys {
            current[key] = key.hasSuffix("SHA256") ? String(repeating: "a", count: 64) : "11.23"
        }
        try JSONSerialization.data(withJSONObject: ["format": 3, "runtime": "fex", "prefix_id": "prefix-id", "identity": current])
            .write(to: file)
        XCTAssertEqual(WineEngine.selected(prefix: prefix), .fex)
        let fexInstaller = wine.makeMSIProcess(arguments: msiArguments, prefix: prefix)
        XCTAssertEqual(fexInstaller.environment?["WINE_MONO_AOT"], "none")
        XCTAssertEqual(wine.environment(winePrefix: prefix)["WINE_MONO_AOT"], "interp")
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .missingFEX)
        XCTAssertFalse(WineRuntimeService.State.missingFEX.allowsLaunch)
        XCTAssertEqual(WineRuntimeService.State.missingFEX.maintenance, .switchRosetta)
        let sw = wine.makeProcess(arguments: ["SLDWORKS.exe"], prefix: prefix, solidWorks: true)
        XCTAssertTrue(sw.executableURL!.path.hasSuffix("/Resources/WineFEX/bin/wine"))
        XCTAssertTrue(sw.environment!["WINESERVER"]!.hasSuffix("/Resources/WineFEX/bin/wineserver"))
        XCTAssertNil(sw.environment!["WINELOADER"])
        XCTAssertNil(sw.environment!["WINEARCH"])
        XCTAssertEqual(sw.environment!["WINEDLLOVERRIDES"], "winemenubuilder.exe=d;concrt140=n,b")
        let command = wine.commandPromptTerminalCommand(prefix: prefix)
        XCTAssertTrue(command.contains("-u WINELOADER"))
        XCTAssertTrue(command.contains("/Resources/WineFEX/bin/wine'"))
        XCTAssertFalse(command.contains("/Frameworks/wine/"))
        let contents = bundle.appendingPathComponent("Contents")
        XCTAssertThrowsError(try WineRuntimeService.identity(contents: contents, engine: .fex))
        try PropertyListSerialization.data(fromPropertyList: current, format: .xml, options: 0)
            .write(to: contents.appendingPathComponent("Resources/BuildManifest.plist"))
        XCTAssertEqual(try WineRuntimeService.identity(contents: contents, engine: .fex), current)
        XCTAssertEqual(try WineRuntimeService.identity(contents: contents), values)
        for broken in ["", "deadbeef"] {
            var partial = current
            partial["FEXProbeX64SHA256"] = broken
            try PropertyListSerialization.data(fromPropertyList: partial, format: .xml, options: 0)
                .write(to: contents.appendingPathComponent("Resources/BuildManifest.plist"))
            XCTAssertThrowsError(try WineRuntimeService.identity(contents: contents, engine: .fex))
        }
        try PropertyListSerialization.data(fromPropertyList: current, format: .xml, options: 0)
            .write(to: contents.appendingPathComponent("Resources/BuildManifest.plist"))
        let root = WineEngine.fex.runtime(in: bundle)
        for name in ["bin/wine", "bin/wineserver", "lib/wine/aarch64-unix/MacSW.app/Contents/embedded.provisionprofile"] {
            let target = root.appendingPathComponent(name)
            try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data().write(to: target)
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: target.path)
        }
        XCTAssertTrue(WineEngine.includesFEX(bundle: bundle))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), WineEngine.supportsFEX ? .ready : .missingFEX)
        try JSONSerialization.data(withJSONObject: [
            "format": 3, "runtime": "fex", "prefix_id": "prefix-id", "identity": current,
            "active_app": "/Previous.app", "installation_pending": true
        ]).write(to: file)
        let retry = WineRuntimeService.status(prefix: prefix, bundle: bundle)
        XCTAssertEqual(retry, WineEngine.supportsFEX ? .installingFEX : .missingFEX)
        XCTAssertFalse(retry.allowsLaunch)
        try Data("{}".utf8).write(to: directory.appendingPathComponent("pending.json"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .recovery)
        XCTAssertThrowsError(try WineRuntimeService.withLaunchLock(prefix: prefix) { XCTFail("pending switch") })
    }

    func testRemovedFEXBottleRequiresExplicitCleanupAndRejectsSymlink() throws {
        let (prefix, bundle, values) = try fixture()
        let receipt = WineRuntimeService.root(prefix: prefix).appendingPathComponent("receipt.json")
        try FileManager.default.removeItem(at: prefix)
        for pending in [false, true] {
            try JSONSerialization.data(withJSONObject: [
                "format": 3, "runtime": "fex", "prefix_id": "old", "identity": values,
                "installation_pending": pending
            ]).write(to: receipt)
            let state = WineRuntimeService.status(prefix: prefix, bundle: bundle)
            XCTAssertEqual(state, .interruptedClean)
            XCTAssertFalse(state.allowsLaunch)
        }
        try FileManager.default.createSymbolicLink(at: prefix, withDestinationURL: bundle.appendingPathComponent("missing"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .invalid)
    }

    func testSwitchedPrefixDoesNotFallBackToFreshOrBaseline() throws {
        let (prefix, bundle, values) = try fixture()
        let directory = WineRuntimeService.root(prefix: prefix)
        try JSONSerialization.data(withJSONObject: ["format": 3, "runtime": "fex", "prefix_id": "other", "identity": values])
            .write(to: directory.appendingPathComponent("receipt.json"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .invalid)
        try FileManager.default.removeItem(at: prefix.appendingPathComponent("drive_c"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .invalid)
        try Data(#"{"format":3,"runtime_switch":{}}"#.utf8).write(to: directory.appendingPathComponent("pending.json"))
        let state = WineRuntimeService.status(prefix: prefix, bundle: bundle)
        XCTAssertEqual(state, .switchRecovery)
        XCTAssertEqual(state.maintenance, .recoverSwitch)
        XCTAssertFalse(state.allowsLaunch)
    }

    func testStandaloneMigrationNeedsMatchingBaseline() throws {
        let (prefix, bundle, values) = try fixture()
        try PropertyListSerialization.data(fromPropertyList: ["MacSWWineVariant": "fex"],
                                           format: .xml, options: 0)
            .write(to: bundle.appendingPathComponent("Contents/Info.plist"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .invalid)
        try record(prefix: prefix, identity: values)
        let state = WineRuntimeService.status(prefix: prefix, bundle: bundle)
        XCTAssertEqual(state, .requiresFEXMigration)
        XCTAssertEqual(state.maintenance, .switchFEX)
        XCTAssertFalse(state.allowsLaunch)
        try "foreign".write(to: prefix.appendingPathComponent(".macsw-wine-prefix-id"),
                            atomically: true, encoding: .utf8)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .invalid)
    }

    func testRepairOnlyReinstallsExistingFeatures() throws {
        let file = URL(fileURLWithPath: "/tmp/media with spaces/test.msi")
        let serials = InstallSerials(values: [:])
        let fresh = SilentInstallerPlan.coreInstallArguments(msi: file, log: file, serials: serials)
        let repair = SilentInstallerPlan.coreInstallArguments(msi: file, log: file, serials: serials, repair: true)
        XCTAssertFalse(fresh.contains { $0.hasPrefix("REINSTALL") })
        XCTAssertTrue(fresh.contains { $0.hasPrefix("ADDLOCAL=") })
        XCTAssertFalse(repair.contains { $0.hasPrefix("ADDLOCAL=") })
        XCTAssertTrue(repair.contains("REINSTALL=ALL"))
        XCTAssertTrue(repair.contains("REINSTALLMODE=amus"))
    }

    func testUnknownOrConflictingEngineCannotLaunch() throws {
        XCTAssertNil(WineEngine.recorded(in: ["format": 1, "runtime": "rosetta"]))
        XCTAssertNil(WineEngine.recorded(in: ["format": 2, "runtime": "fex"]))
        XCTAssertNil(WineEngine.recorded(in: ["format": 3]))
        XCTAssertNil(WineEngine.recorded(in: ["format": 3, "runtime": "rosetta"]))
        XCTAssertNil(WineEngine.recorded(in: ["format": 4, "runtime": "fex"]))
        XCTAssertEqual(WineEngine.recorded(in: ["format": 1]), .rosetta)
        XCTAssertEqual(WineEngine.recorded(in: ["format": 2]), .rosetta)
    }

    func testSignedBundleOverrideRequiresBothCIHelperAndIsolatedPaths() throws {
        let (prefix, original, _) = try fixture()
        let temp = prefix.deletingLastPathComponent().resolvingSymlinksInPath()
        let root = temp.appendingPathComponent("MacSW-runtime")
        let candidate = root.appendingPathComponent("MacSW.app")
        let helper = root.appendingPathComponent("ci-helpers/MacSWCIRuntime")
        let env = ["GITHUB_ACTIONS": "true", "RUNNER_TEMP": temp.path, "MACSW_CI_APP": candidate.path]
        func resolve(_ exe: URL, _ overrides: [String: String] = [:]) -> URL {
            BuildInfo.resolveBundle(original: original, executable: exe, environment: env.merging(overrides) { _, b in b })
        }
        XCTAssertEqual(resolve(helper), candidate)
        XCTAssertEqual(resolve(helper.deletingLastPathComponent().appendingPathComponent("MacSWCI")), candidate)
        XCTAssertEqual(resolve(helper, ["GITHUB_ACTIONS": "false"]), original)
        XCTAssertEqual(resolve(helper, ["MACSW_CI_APP": "/Applications/MacSW.app"]), original)
        XCTAssertEqual(resolve(original.appendingPathComponent("Contents/MacOS/MacSW")), original)
        XCTAssertEqual(resolve(temp.appendingPathComponent("MacSWCI")), original)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        try FileManager.default.createSymbolicLink(at: candidate, withDestinationURL: original)
        XCTAssertEqual(resolve(helper), original)
    }

    func testNoRecordRequiresExplicitBaseline() throws {
        let (prefix, bundle, _) = try fixture()
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .baseline)
        XCTAssertThrowsError(try WineRuntimeService.withLaunchLock(prefix: prefix) { XCTFail("must not launch") })
    }

    func testRosettaDetectsLegacyFEXMonoWithMatchingReceipt() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let bin = prefix.appendingPathComponent("drive_c/windows/mono/mono-2.0/bin")
        try FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
        try Data().write(to: bin.appendingPathComponent("libmono-2.0-x86_64.dll"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .ready)
        try Data().write(to: bin.appendingPathComponent("libmono-2.0-arm64.dll"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)
    }

    func testIdentityIgnoresBackendVersionButIncludesPatchChanges() throws {
        let (prefix, bundle, values) = try fixture()
        XCTAssertEqual(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")), values)
        try record(prefix: prefix, identity: values)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .ready)
        var old = values
        old["WineMacModuleSHA256"] = "different-patch-same-Wine-version"
        try record(prefix: prefix, identity: old)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)
    }

    func testIncompleteMigrationBlocksEvenMatchingIdentity() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        try Data("{}".utf8).write(to: WineRuntimeService.root(prefix: prefix).appendingPathComponent("pending.json"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .recovery)
    }

    func testFormatTwoReceiptNeedsNoArchiveAndMatchesTheCurrentApp() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let receipt = WineRuntimeService.root(prefix: prefix).appendingPathComponent("receipt.json")
        try JSONSerialization.data(withJSONObject: ["format": 2, "prefix_id": "prefix-id",
            "identity": values, "active_app": bundle.path]).write(to: receipt)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .ready)
        XCTAssertTrue(WineRuntimeService.State.upgrade.message.contains("升级容器"))
        XCTAssertFalse(WineRuntimeService.State.upgrade.message.contains("不备份"))
        XCTAssertTrue(WineRuntimeService.State.recovery.message.contains("重试"))
    }

    func testToolboxManifestRequiresAllNewModuleHashes() throws {
        let (_, bundle, values) = try fixture()
        let manifestURL = bundle.appendingPathComponent("Contents/Resources/BuildManifest.plist")
        var manifest = values
        manifest["MonoCCWModuleSHA256"] = String(repeating: "1", count: 64)
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: manifestURL)
        XCTAssertThrowsError(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")))
        manifest["MonoBTLSModuleSHA256"] = String(repeating: "2", count: 64)
        manifest["WineMSXML3ModuleSHA256"] = String(repeating: "3", count: 64)
        manifest["WineMSXMLSchemaPatchSHA256"] = String(repeating: "4", count: 64)
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: manifestURL)
        XCTAssertEqual(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")), manifest)
    }

    func testMSXMLManifestDoesNotRequireMonoOverlay() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let url = bundle.appendingPathComponent("Contents/Resources/BuildManifest.plist")
        var manifest = values
        manifest["WineMSXML3ModuleSHA256"] = String(repeating: "1", count: 64)
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertThrowsError(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")))
        manifest["WineMSXMLSchemaPatchSHA256"] = String(repeating: "2", count: 64)
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertEqual(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")), manifest)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)
    }

    func testWbemproxManifestRequiresPatchAndModuleTogether() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let url = bundle.appendingPathComponent("Contents/Resources/BuildManifest.plist")
        var manifest = values
        manifest["WineWbemproxModuleSHA256"] = String(repeating: "1", count: 64)
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertThrowsError(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")))
        manifest["WineWbemproxPatchSHA256"] = String(repeating: "2", count: 64)
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertEqual(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")), manifest)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)

        try record(prefix: prefix, identity: manifest)
        manifest["WineWbemproxIPPatchSHA256"] = String(repeating: "3", count: 64)
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertEqual(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")), manifest)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)
        manifest.removeValue(forKey: "WineWbemproxPatchSHA256")
        manifest.removeValue(forKey: "WineWbemproxModuleSHA256")
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertThrowsError(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")))
    }

    func testWineD3DManifestRequiresBothArchitecturesAndPatch() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let contents = bundle.appendingPathComponent("Contents")
        let url = contents.appendingPathComponent("Resources/BuildManifest.plist")
        let keys = ["WineD3DInitialDrawableClearPatchSHA256", "WineD3DX64ModuleSHA256", "WineD3DX86ModuleSHA256"]
        var manifest = values
        for key in keys {
            manifest[key] = String(repeating: "a", count: 64)
        }
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertEqual(try WineRuntimeService.identity(contents: contents), manifest)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)
        for key in keys {
            var partial = manifest
            partial.removeValue(forKey: key)
            try PropertyListSerialization.data(fromPropertyList: partial, format: .xml, options: 0).write(to: url)
            XCTAssertThrowsError(try WineRuntimeService.identity(contents: contents))
        }
    }

    func testFinderManifestRequiresTheWholeModuleGroup() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let url = bundle.appendingPathComponent("Contents/Resources/BuildManifest.plist")
        let keys = ["WineNativeFileManagerPatchSHA256", "WineShell32X64ModuleSHA256",
                    "WineShell32X86ModuleSHA256", "WineExplorerX64ModuleSHA256", "WineExplorerX86ModuleSHA256"]
        var manifest = values
        for key in keys {
            manifest[key] = String(repeating: "a", count: 64)
        }
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertEqual(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")), manifest)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)
        for key in keys {
            var partial = manifest
            partial.removeValue(forKey: key)
            try PropertyListSerialization.data(fromPropertyList: partial, format: .xml, options: 0).write(to: url)
            XCTAssertThrowsError(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")))
        }
    }

    func testNativePanelManifestRequiresBothArchitectures() throws {
        let (_, bundle, values) = try fixture()
        let url = bundle.appendingPathComponent("Contents/Resources/BuildManifest.plist")
        var manifest = values
        manifest["WineNativeFilePanelPatchSHA256"] = "patch"
        manifest["WineComdlg32X64ModuleSHA256"] = "x64"
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertThrowsError(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")))
        manifest["WineComdlg32X86ModuleSHA256"] = "x86"
        try PropertyListSerialization.data(fromPropertyList: manifest, format: .xml, options: 0).write(to: url)
        XCTAssertEqual(try WineRuntimeService.identity(contents: bundle.appendingPathComponent("Contents")), manifest)
    }

    func testMalformedReceiptFailsClosed() throws {
        let (prefix, bundle, _) = try fixture()
        try Data("invalid".utf8).write(to: WineRuntimeService.root(prefix: prefix).appendingPathComponent("receipt.json"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .invalid)
    }

    func testReplacedPrefixCannotReuseReceipt() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        try FileManager.default.removeItem(at: prefix.appendingPathComponent(".macsw-wine-prefix-id"))
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .baseline)
    }

    func testRelocatingAppRequiresRebindingDespiteUnchangedIdentity() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let receipt = WineRuntimeService.root(prefix: prefix).appendingPathComponent("receipt.json")
        var value = try JSONSerialization.jsonObject(with: Data(contentsOf: receipt)) as! [String: Any]
        value["active_app"] = "/different-volume/MacSW.app"
        try JSONSerialization.data(withJSONObject: value).write(to: receipt)
        XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: bundle), .upgrade)
    }

    func testPOSIXReceiptPathMatchesFoundationAndSymbolicAppAliases() throws {
        let (prefix, bundle, values) = try fixture()
        try record(prefix: prefix, identity: values)
        let resolved = try XCTUnwrap(realpath(bundle.path, nil))
        defer { free(resolved) }
        let canonical = String(cString: resolved)
        let receipt = WineRuntimeService.root(prefix: prefix).appendingPathComponent("receipt.json")
        try JSONSerialization.data(withJSONObject: ["format": 2, "prefix_id": "prefix-id",
            "identity": values, "active_app": canonical]).write(to: receipt)
        let alias = bundle.deletingLastPathComponent().appendingPathComponent("Alias.app")
        try FileManager.default.createSymbolicLink(at: alias, withDestinationURL: bundle)
        for path in [bundle, URL(fileURLWithPath: canonical).resolvingSymlinksInPath(), alias] {
            XCTAssertEqual(WineRuntimeService.status(prefix: prefix, bundle: path), .ready, path.path)
        }
    }

    func testMigrationLockAlsoBlocksServerCleanup() throws {
        let (prefix, _, _) = try fixture()
        let fd = open(WineRuntimeService.root(prefix: prefix).appendingPathComponent("launch.lock").path, O_CREAT | O_RDWR, 0o600)
        defer { close(fd) }
        XCTAssertEqual(flock(fd, LOCK_EX | LOCK_NB), 0)
        XCTAssertThrowsError(try WineRuntimeService.withLaunchLock(prefix: prefix, checkIdentity: false) {
            XCTFail("must not start cleanup while migrating")
        })
    }

    func testResidentWineProcessesAlsoPassThroughPreflight() throws {
        let (prefix, _, _) = try fixture()
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/true")
        process.environment = ["WINEPREFIX": prefix.path]
        XCTAssertThrowsError(try WineService.shared.start(process))
        XCTAssertFalse(process.isRunning)
    }

    @MainActor
    func testLicenseMaintenanceCannotMutateFilesDuringMigration() throws {
        let (prefix, _, _) = try fixture()
        let licensing = LicenseServerStore(paths: AppPaths(appSupportDirectory: prefix.deletingLastPathComponent()))
        licensing.runtimeMaintenanceSuspended = true
        XCTAssertFalse(licensing.startOperationIfIdle())
        XCTAssertFalse(licensing.isOperating)
        XCTAssertTrue(licensing.statusMessage.contains("迁移"))
    }

    @MainActor
    func testPreflightBlocksFontAndBackendBeforeAnyWineAction() async throws {
        let (prefix, _, _) = try fixture()
        let paths = AppPaths(appSupportDirectory: prefix.deletingLastPathComponent())
        let executable = prefix.appendingPathComponent("drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe")
        try FileManager.default.createDirectory(at: executable.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("MZ".utf8).write(to: executable)
        AppPaths.invalidateInstallationState()
        let runtime = RuntimeStore(paths: paths, licenseServer: LicenseServerStore(paths: paths),
                                   fontLinkRepair: { _ in XCTFail("must not touch fonts") },
                                   swcliPreparation: { _ in XCTFail("must not probe Wine backend") })
        runtime.prepareFontLinkAtAppLaunch()
        await runtime.startup(autoLaunch: true)
        XCTAssertEqual(runtime.wineRuntimeState, .baseline)
        runtime.maintainWineRuntime(.upgrade)
        XCTAssertFalse(runtime.isMigratingWine)
        XCTAssertTrue(runtime.statusMessage.contains("版本"))
    }

    func testMaintenanceMatchesPreflight() {
        typealias State = WineRuntimeService.State
        XCTAssertEqual(State.baseline.maintenance, .baseline)
        XCTAssertEqual(State.upgrade.maintenance, .upgrade)
        XCTAssertEqual(State.recovery.maintenance, .recover)
        for state in [State.ready, .fresh, .unmanaged, .invalid] {
            XCTAssertNil(state.maintenance)
        }
    }

    @MainActor
    func testLicenseReadRetriesAndInvalidatesAfterUpgrade() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let paths = AppPaths(appSupportDirectory: root)
        var reads = 0
        let store = LicenseServerStore(paths: paths, readServers: { prefix in
            XCTAssertEqual(prefix, paths.bottle)
            reads += 1
            if reads == 1 || reads == 3 { throw CocoaError(.fileReadUnknown) }
            return .managed(port: 25734)
        })
        store.runtimeMaintenanceSuspended = true
        await store.syncFromContainer()
        XCTAssertEqual(reads, 0)
        store.runtimeMaintenanceSuspended = false
        await store.syncFromContainer()
        XCTAssertNil(store.appliedAddress)
        XCTAssertNotNil(store.readFailure)
        await store.syncFromContainer()
        XCTAssertNil(store.readFailure)
        XCTAssertEqual(store.appliedAddress, "25734@localhost")
        await store.syncFromContainer()
        XCTAssertEqual(reads, 2)
        await store.syncFromContainer(force: true)
        XCTAssertNotNil(store.readFailure)
        XCTAssertEqual(store.appliedAddress, "25734@localhost")
        store.invalidateConfiguration()
        XCTAssertNil(store.appliedAddress)
        XCTAssertNil(store.readFailure)
        await store.syncFromContainer()
        XCTAssertEqual(reads, 4)
        XCTAssertEqual(store.appliedAddress, "25734@localhost")
    }
}
