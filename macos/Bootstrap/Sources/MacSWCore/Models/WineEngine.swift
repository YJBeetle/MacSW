import Foundation

/// The migration receipt is also read by SWCLI. A preference must never
/// switch the loader independently of the prefix on disk.
public enum WineEngine: String, CaseIterable, Sendable {
    case rosetta, fex

    public var title: String { self == .fex ? "FEX（实验性）" : "Rosetta（默认）" }

    static func recorded(in receipt: [String: Any]) -> WineEngine? {
        switch receipt["format"] as? Int {
        case 1, 2:
            guard receipt["runtime"] == nil else { return nil }
            return .rosetta
        case 3:
            return receipt["runtime"] as? String == "fex" ? .fex : nil
        default: return nil
        }
    }

    /// Only used for routing. Launch requires full identity verification under the lock.
    static func selected(prefix: URL) -> WineEngine {
        let file = WineRuntimeService.root(prefix: prefix).appendingPathComponent("receipt.json")
        guard let data = try? Data(contentsOf: file),
              let receipt = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { return .rosetta }
        return recorded(in: receipt) ?? .rosetta
    }

    func runtime(in bundle: URL) -> URL {
        bundle.appendingPathComponent(self == .fex ? "Contents/Resources/WineFEX" : "Contents/Frameworks/wine")
    }

    func executable(in bundle: URL) -> URL {
        runtime(in: bundle).appendingPathComponent(self == .fex ? "bin/wine" : "lib/wine/x86_64-unix/MacSW")
    }

    public static var supportsFEX: Bool {
        #if arch(arm64)
        return ProcessInfo.processInfo.operatingSystemVersion.majorVersion >= 27
        #else
        return false
        #endif
    }

    public static func standalone(bundle: URL = BuildInfo.bundleURL) -> WineEngine? {
        guard let value = Bundle(url: bundle)?.object(forInfoDictionaryKey: "MacSWWineVariant") as? String
        else { return nil }
        return WineEngine(rawValue: value)
    }

    public var packageName: String { self == .fex ? "FEX" : "Rosetta" }

    public func migrationHint(state: WineRuntimeService.State, supportsFEX: Bool) -> String {
        if state == .switchRecovery || state == .recovery || state == .invalid { return state.message }
        if self == .fex && !supportsFEX { return "此 Mac 不支持 FEX，请使用 Rosetta 版。" }
        if state == .requiresFEXMigration || state == .missingFEX {
            if self == .fex && state == .missingFEX { return "FEX 组件不可用，请重新下载完整的 FEX 版。" }
            return "请先备份文档，退出 SOLIDWORKS 并停止 SWCLI，再在上方“容器操作”中确认迁移。无需重装 SOLIDWORKS。"
        }
        if self == .rosetta && !supportsFEX { return "切换到 FEX 需要运行 macOS 27 或更高版本的 Apple 芯片 Mac。" }
        let other: WineEngine = self == .fex ? .rosetta : .fex
        return "如需换用 " + other.packageName + "，请退出 MacSW，用对应版本替换当前 App，再到“设置 → 维护”确认迁移。"
    }

    public static func isFEXOnly(bundle: URL = BuildInfo.bundleURL) -> Bool {
        standalone(bundle: bundle) == .fex
    }

    public static func availableForInstallation(bundle: URL = BuildInfo.bundleURL) -> [WineEngine] {
        var engines: [WineEngine] = []
        if !isFEXOnly(bundle: bundle) {
            engines.append(.rosetta)
        }
        if supportsFEX && includesFEX(bundle: bundle) {
            engines.append(.fex)
        }
        return engines
    }

    public static func includesFEX(bundle: URL = BuildInfo.bundleURL) -> Bool {
        let fm = FileManager.default
        let base = WineEngine.fex.runtime(in: bundle)
        return fm.isExecutableFile(atPath: base.appendingPathComponent("bin/wine").path)
            && fm.isExecutableFile(atPath: base.appendingPathComponent("bin/wineserver").path)
            && fm.fileExists(atPath: base.appendingPathComponent(
                "lib/wine/aarch64-unix/MacSW.app/Contents/embedded.provisionprofile").path)
    }
}
