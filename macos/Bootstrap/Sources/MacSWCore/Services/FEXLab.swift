import Foundation
import Security

/// A one-shot launch of a separately provisioned lab. Never a production Wine path.
public struct FEXLab: Sendable {
    public static let bundleID = "com.yjbeetle.macsw.winearm64lab"
    let root: URL
    var bottle: URL { root.appendingPathComponent("data/bottle") }
    var app: URL { root.appendingPathComponent("FEX Candidate.app") }

    public static var configured: Self? {
        #if arch(arm64)
        if #available(macOS 27, *), let path = ProcessInfo.processInfo.environment["MACSW_FEX_LAB"] {
            return Self(path: path)
        }
        #endif
        return nil
    }

    init?(path: String) {
        guard path.range(of: #"\A/private/tmp/macsw-wine-11\.23-arm64\.[A-Za-z0-9._-]+\z"#,
                         options: .regularExpression) != nil else { return nil }
        root = URL(fileURLWithPath: path, isDirectory: true)
    }

    enum Failure: LocalizedError {
        case invalidClone, untrustedApp, running

        var errorDescription: String? {
            switch self {
            case .invalidClone: return "实验目录或克隆容器不完整。请检查实验路径和 x64 探针记录。"
            case .untrustedApp: return "实验 App 的签名、公证或 Wine 启动器身份未通过验证。"
            case .running: return "请先退出已运行的 SOLIDWORKS，再启动实验版。"
            }
        }
    }

    // Foundation rewrites /private/tmp to /tmp on this volume. Compare physical paths
    // throughout, without accepting an alias for the configured lab or any parent.
    private func physical(_ url: URL) -> String? {
        guard let path = realpath(url.path, nil) else { return nil }
        defer { free(path) }
        return String(cString: path)
    }

    func checkClone(production: URL) throws {
        let fm = FileManager.default
        guard let canonical = physical(production), physical(root) == root.path,
              canonical != root.path, !canonical.hasPrefix(root.path + "/"), !root.path.hasPrefix(canonical + "/"),
              let attrs = try? fm.attributesOfItem(atPath: root.path),
              attrs[.ownerAccountID] as? UInt32 == getuid(),
              let mode = attrs[.posixPermissions] as? Int, mode & 0o077 == 0 else {
            throw Failure.invalidClone
        }
        for name in ["data/.macsw-arm64-lab", "evidence/x64-probe.passed", "data/bottle/system.reg",
                     "data/bottle/drive_c/windows/system32/libarm64ecfex.dll", "FEX Candidate.app/Contents/Info.plist"] {
            let file = root.appendingPathComponent(name)
            guard physical(file) == file.path,
                  (try? file.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true
            else { throw Failure.invalidClone }
        }
        for name in ["data/home", "data/shares", "data/bottle/dosdevices"] {
            let dir = root.appendingPathComponent(name)
            guard physical(dir) == dir.path,
                  (try? dir.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) == true
            else { throw Failure.invalidClone }
        }
        let drives = bottle.appendingPathComponent("dosdevices")
        guard let entries = try? fm.contentsOfDirectory(atPath: drives.path),
              Set(entries) == ["c:", "z:"],
              physical(drives.appendingPathComponent("c:")) == bottle.path + "/drive_c",
              physical(drives.appendingPathComponent("z:")) == root.path + "/data/shares"
        else { throw Failure.invalidClone }
    }

    static func checkSignature(_ url: URL, identifier: String, notarized: Bool) throws {
        let rule = "anchor apple generic and identifier \"\(identifier)\" and " +
            "certificate leaf[field.1.2.840.113635.100.6.1.13] exists and " +
            "certificate leaf[subject.OU] = \"84GS944T65\"" + (notarized ? " and notarized" : "")
        let flags = SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckNestedCode)
        var code: SecStaticCode?
        var requirement: SecRequirement?
        guard SecRequirementCreateWithString(rule as CFString, [], &requirement) == errSecSuccess,
              let requirement, SecStaticCodeCreateWithPath(url as CFURL, [], &code) == errSecSuccess,
              let code, SecStaticCodeCheckValidity(code, flags, requirement) == errSecSuccess
        else { throw Failure.untrustedApp }
    }

    public func verifiedApplication(production: URL, runtime: URL) async throws -> URL {
        try await Task.detached(priority: .userInitiated) {
            try checkClone(production: production)
            try Self.checkSignature(app, identifier: Self.bundleID, notarized: true)
            let loader = app.appendingPathComponent("Contents/Resources/wine/lib/wine/aarch64-unix/wine.app")
            try Self.checkSignature(loader, identifier: Self.bundleID + ".loader", notarized: false)
        }.value
        for (prefix, wine) in [(production, runtime), (bottle, app.appendingPathComponent("Contents/Resources/wine"))] {
            let processes = try await ProcessInventory.snapshotForUpdate(bottlePath: prefix.path,
                                                                         wineRuntimePath: wine.path)
            if ProcessInventory.isSolidWorksRunning(processes) { throw Failure.running }
        }
        try checkClone(production: production)
        return app
    }
}
