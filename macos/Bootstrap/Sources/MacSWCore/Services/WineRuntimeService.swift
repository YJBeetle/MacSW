import Darwin
import Foundation

/// Pure file-based preflight: querying Wine here would itself update the bottle.
public enum WineRuntimeService {
    private static func failure(_ message: String) -> NSError {
        MacSWError.make(message, domain: "MacSW.WineRuntime")
    }
    public enum Maintenance: String, Sendable {
        case baseline, upgrade, recover, recoverSwitch
        case switchFEX = "switch-fex"
        case switchRosetta = "switch-rosetta"

        public var target: WineEngine? {
            switch self {
            case .switchFEX: return .fex
            case .switchRosetta: return .rosetta
            default: return nil
            }
        }

        public var title: String {
            switch self {
            case .baseline: return "记录当前可用版本"
            case .upgrade: return "升级容器"
            case .recover: return "重试升级"
            case .recoverSwitch: return "恢复运行时切换"
            case .switchFEX: return "切换到 FEX"
            case .switchRosetta: return "切回 Rosetta"
            }
        }
    }

    public enum State: String, Sendable {
        case unmanaged, fresh, baseline, ready, upgrade, interruptedClean, recovery, switchRecovery, invalid, missingFEX, installingFEX, requiresFEXMigration

        public var maintenance: Maintenance? {
            switch self {
            case .baseline: return .baseline
            case .upgrade: return .upgrade
            case .recovery: return .recover
            case .switchRecovery: return .recoverSwitch
            case .missingFEX: return .switchRosetta
            case .invalid, .ready, .fresh, .unmanaged, .installingFEX, .interruptedClean: return nil
            case .requiresFEXMigration: return .switchFEX
            }
        }

        public var allowsLaunch: Bool { self == .ready || self == .fresh || self == .unmanaged }
        public var message: String {
            switch self {
            case .unmanaged: return "自定义容器未纳入 Wine 升级管理。"
            case .fresh: return "容器尚未初始化，安装完成后记录版本。"
            case .baseline: return "尚未记录已知可用的 Wine 版本。请确认当前版本可用后记录基线。"
            case .ready: return "容器已就绪。"
            case .requiresFEXMigration: return "当前容器使用 Rosetta，请在维护中切换到 FEX。"
            case .installingFEX: return "FEX 安装尚未完成。请继续安装或清理不完整的容器。"
            case .interruptedClean: return "旧容器清理中断，请在安装向导中重新选择全新安装。"
            case .upgrade: return "请先升级容器，再启动 SOLIDWORKS。"
            case .recovery: return "上次升级未完成。请重试升级。"
            case .switchRecovery: return "上次运行时切换中断。请先恢复容器。"
            case .missingFEX: return "当前系统或 App 无法运行 FEX。请切回 Rosetta。"
            case .invalid: return "Wine 版本记录无效；新版 Wine 已阻止启动，请检查升级日志。"
            }
        }
    }

    public static func root(prefix: URL) -> URL {
        prefix.deletingLastPathComponent().appendingPathComponent(".\(prefix.lastPathComponent).wine-runtime")
    }

    private static func canonicalAppPath(_ url: URL) -> String {
        // Match Python Path.resolve() in the upgrade receipt. Foundation may
        // shorten /private/tmp to /tmp even after resolving symlinks.
        guard let path = realpath(url.path, nil) else { return url.standardizedFileURL.path }
        defer { free(path) }
        return String(cString: path)
    }

    static let fexKeys = [
        "FEXVersion", "FEXRuntimeSHA256", "FEXRuntimeSourceCommit", "FEXEmulatorVersion",
        "FEXToolchainSHA256", "FEXPatchSHA256", "FEXMonoVersion", "FEXMonoRuntimeSHA256",
        "FEXLoaderSHA256", "FEXWineSHA256", "FEXWineserverSHA256", "FEXNtdllSHA256",
        "FEXWinsockSHA256", "FEXDnsUnixSHA256", "FEXLocalResolverSHA256",
        "FEXWin32uSHA256", "FEXWinemacSHA256", "FEXEmulatorAMD64SHA256", "FEXEmulatorX86SHA256",
        "FEXMonoX64SHA256", "FEXMonoX86SHA256", "FEXMonoMscorlibSHA256",
        "FEXProbeX64SHA256", "FEXMonoMSISHA256", "FEXMonoDLLSHA256", "FEXWineD3DARM64SHA256",
        "FEXWineD3DX86SHA256", "FEXWinebootARM64SHA256", "FEXDnsapiARM64SHA256", "FEXDnsapiX86SHA256",
        "FEXCOMBaseARM64SHA256", "FEXCOMBaseX86SHA256",
        "FEXShell32ARM64SHA256", "FEXShell32X86SHA256",
        "FEXComdlg32ARM64SHA256", "FEXComdlg32X86SHA256",
        "FEXExplorerARM64SHA256", "FEXExplorerX86SHA256",
        "FEXMSXML3ARM64SHA256", "FEXMSXML3X86SHA256",
        "FEXUser32ARM64SHA256", "FEXUser32X86SHA256",
        "FEXComctl32V6ARM64SHA256", "FEXComctl32V6X86SHA256",
        "FEXWbemproxARM64SHA256", "FEXWbemproxX86SHA256"
    ]

    public static func identity(contents: URL, engine: WineEngine = .rosetta) throws -> [String: String] {
        let data = try Data(contentsOf: contents.appendingPathComponent("Resources/BuildManifest.plist"))
        let plist = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any] ?? [:]
        let values = plist.reduce(into: [String: String]()) { result, entry in
            if (entry.key.hasPrefix("Wine") || entry.key.hasPrefix("Mono") || (engine == .fex && entry.key.hasPrefix("FEX"))), let value = entry.value as? String {
                result[entry.key] = value
            }
        }
        guard ["WineVersion", "MonoVersion", "WineMacModuleSHA256", "WineInputModuleSHA256",
               "WineCOMBaseModuleSHA256", "WineComctl32V6ModuleSHA256", "WineUser32ModuleSHA256", "WineNtdllModuleSHA256",
               "WineLoaderSHA256", "MonoPatchSHA256", "MonoMscorlibSHA256", "MonoRegAsmX86SHA256",
               "MonoRegAsmX64SHA256"].allSatisfy({ !(values[$0] ?? "").isEmpty }) else {
            throw failure("Wine / Mono 构建身份不完整。")
        }
        let msxmlKeys = ["WineMSXMLSchemaPatchSHA256", "WineMSXML3ModuleSHA256"]
        if msxmlKeys.contains(where: { values[$0] != nil }),
           !msxmlKeys.allSatisfy({ !(values[$0] ?? "").isEmpty }) {
            throw failure("MSXML 运行时构建身份不完整。")
        }
        var wbemproxKeys = ["WineWbemproxPatchSHA256", "WineWbemproxModuleSHA256"]
        if values["WineWbemproxIPPatchSHA256"] != nil {
            wbemproxKeys.append("WineWbemproxIPPatchSHA256")
        }
        if wbemproxKeys.contains(where: { values[$0] != nil }),
           !wbemproxKeys.allSatisfy({ !(values[$0] ?? "").isEmpty }) {
            throw failure("WMI 运行时构建身份不完整。")
        }
        let wineD3DKeys = ["WineD3DInitialDrawableClearPatchSHA256", "WineD3DX64ModuleSHA256", "WineD3DX86ModuleSHA256"]
        if wineD3DKeys.contains(where: { values[$0] != nil }),
           !wineD3DKeys.allSatisfy({ !(values[$0] ?? "").isEmpty }) {
            throw failure("WineD3D 运行时构建身份不完整。")
        }
        let toolboxKeys = ["MonoCCWModuleSHA256", "MonoBTLSModuleSHA256"]
        let fileManagerKeys = ["WineNativeFileManagerPatchSHA256", "WineShell32X64ModuleSHA256",
                               "WineShell32X86ModuleSHA256", "WineExplorerX64ModuleSHA256", "WineExplorerX86ModuleSHA256"]
        if fileManagerKeys.contains(where: { values[$0] != nil }),
           !fileManagerKeys.allSatisfy({ !(values[$0] ?? "").isEmpty }) {
            throw failure("Finder 桥接运行时构建身份不完整。")
        }
        let panelKeys = ["WineNativeFilePanelPatchSHA256", "WineComdlg32X64ModuleSHA256", "WineComdlg32X86ModuleSHA256"]
        if panelKeys.contains(where: { values[$0] != nil }),
           !panelKeys.allSatisfy({ !(values[$0] ?? "").isEmpty }) {
            throw failure("原生文件面板运行时构建身份不完整。")
        }
        if toolboxKeys.contains(where: { values[$0] != nil }),
           !toolboxKeys.allSatisfy({ !(values[$0] ?? "").isEmpty }) {
            throw failure("Toolbox 运行时构建身份不完整。")
        }
        if engine == .fex {
            guard fexKeys.allSatisfy({ !(values[$0] ?? "").isEmpty }),
                  values["FEXMonoVersion"]?.wholeMatch(of: #/[0-9]+(?:\.[0-9]+)+/#) != nil,
                  values.allSatisfy({ key, value in
                      !key.hasPrefix("FEX") || !key.hasSuffix("SHA256") || value.wholeMatch(of: #/[a-f0-9]{64}/#) != nil
                  }) else {
                throw failure("FEX 运行时构建身份不完整。")
            }
        }
        return values
    }

    static func onlyFinderMetadata(_ directory: URL) -> Bool {
        let fm = FileManager.default
        guard (try? directory.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false,
              let names = try? fm.contentsOfDirectory(atPath: directory.path) else { return false }
        if names.isEmpty { return true }
        let file = directory.appendingPathComponent(".DS_Store")
        return names == [".DS_Store"] && (try? fm.attributesOfItem(atPath: file.path)[.type] as? FileAttributeType) == .typeRegular
    }

    public static func status(prefix: URL, bundle: URL = BuildInfo.bundleURL) -> State {
        let directory = root(prefix: prefix)
        let fm = FileManager.default
        func linked(_ url: URL) -> Bool { (try? fm.destinationOfSymbolicLink(atPath: url.path)) != nil }
        let pending = directory.appendingPathComponent("pending.json")
        guard !linked(directory), !linked(pending) else { return .invalid }
        if fm.fileExists(atPath: pending.path) {
            if let data = try? Data(contentsOf: pending),
               let journal = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               journal["runtime_switch"] != nil { return .switchRecovery }
            return .recovery
        }
        let main = fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/MacSW/bottle")
        guard prefix.standardizedFileURL == main || fm.fileExists(atPath: directory.path) else { return .unmanaged }
        let hasDrive = fm.fileExists(atPath: prefix.appendingPathComponent("drive_c").path)
        let receipt = directory.appendingPathComponent("receipt.json")
        guard !linked(receipt) else { return .invalid }
        let fexOnly = WineEngine.isFEXOnly(bundle: bundle)
        guard fm.fileExists(atPath: receipt.path) else {
            return hasDrive ? (fexOnly ? .invalid : .baseline) : .fresh
        }
        do {
            let value = try JSONSerialization.jsonObject(with: Data(contentsOf: receipt)) as? [String: Any] ?? [:]
            guard let engine = WineEngine.recorded(in: value) else { return .invalid }
            let installingFEX = engine == .fex && value["installation_pending"] as? Bool == true
            if engine == .fex, !fm.fileExists(atPath: prefix.path), !linked(prefix) {
                return .interruptedClean
            }
            if !hasDrive, !installingFEX,
               fm.fileExists(atPath: prefix.appendingPathComponent(".DS_Store").path),
               fm.fileExists(atPath: prefix.deletingLastPathComponent().appendingPathComponent("installation-complete.json").path),
               onlyFinderMetadata(prefix) { return .interruptedClean }
            guard hasDrive || installingFEX else { return engine == .fex ? .invalid : .fresh }
            let marker = prefix.appendingPathComponent(".macsw-wine-prefix-id")
            guard !linked(marker),
                  let id = try? String(contentsOf: marker, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
                  !id.isEmpty, id == value["prefix_id"] as? String else { return engine == .fex || fexOnly ? .invalid : .baseline }
            guard let recorded = value["identity"] as? [String: String] else { return .invalid }
            if fexOnly && engine == .rosetta {
                guard recorded["WineVersion"]?.isEmpty == false, recorded["MonoVersion"]?.isEmpty == false else { return .invalid }
                return .requiresFEXMigration
            }
            if engine == .fex && (!WineEngine.supportsFEX || !WineEngine.includesFEX(bundle: bundle)) {
                return .missingFEX
            }
            let sameLocation = (value["active_app"] as? String).map {
                canonicalAppPath(URL(fileURLWithPath: $0)) == canonicalAppPath(bundle)
            } ?? true
            let matches = recorded == (try identity(contents: bundle.appendingPathComponent("Contents"), engine: engine)) && sameLocation
            // Only the installer may bind the pending receipt to a moved or
            // updated App, after checking its signature under launch.lock.
            if installingFEX { return .installingFEX }
            // Keep this in sync with wine_runtime.status even on an unchanged App path.
            if engine == .rosetta, fm.fileExists(atPath: prefix.appendingPathComponent(
                "drive_c/windows/mono/mono-2.0/bin/libmono-2.0-arm64.dll").path) {
                return .upgrade
            }
            return matches ? .ready : .upgrade
        } catch { return .invalid }
    }

    /// Shared launch-lock protocol with wine_runtime.py. Hold only across
    /// preflight + Process.run, so explicit migration can stop existing hosts.
    static func withLaunchLock<T>(prefix: URL, checkIdentity: Bool = true, operation: () throws -> T) throws -> T {
        guard status(prefix: prefix) != .unmanaged else { return try operation() }
        let directory = root(prefix: prefix)
        let fm = FileManager.default
        try fm.createDirectory(at: directory, withIntermediateDirectories: true)
        guard (try directory.resourceValues(forKeys: [.isSymbolicLinkKey])).isSymbolicLink != true else {
            throw failure("Wine 升级状态目录不能是符号链接。")
        }
        let fd = open(directory.appendingPathComponent("launch.lock").path, O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw failure("无法打开 Wine 启动锁。") }
        defer { close(fd) }
        guard flock(fd, LOCK_SH | LOCK_NB) == 0 else { throw failure("Wine 容器升级正在执行。") }
        defer { flock(fd, LOCK_UN) }
        let state = status(prefix: prefix)
        guard !checkIdentity || state.allowsLaunch else { throw failure(state.message + " 请打开设置 → 维护。") }
        return try operation()
    }

    public static func perform(_ command: String, prefix: URL, bundle: URL = BuildInfo.bundleURL) async throws -> String {
        let contents = bundle.appendingPathComponent("Contents")
        let resources = contents.appendingPathComponent("Resources/SWCLI")
        let process = Process()
        process.executableURL = resources.appendingPathComponent("runtime/PythonNative/bin/python3")
        // -I ignores PYTHONDONTWRITEBYTECODE. -B must be explicit to keep
        // Python imports from changing the sealed App's resources.
        process.arguments = ["-I", "-B", resources.appendingPathComponent("bin/wine_runtime.py").path,
                             command, "--contents", contents.path, "--prefix", prefix.path]
        let output = try await WineService.shared.capturePairCancellable(process)
        let message = [output.standardOutput, output.standardError].filter { !$0.isEmpty }
            .joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
        guard output.status == 0 else {
            let error = output.standardError.trimmingCharacters(in: .whitespacesAndNewlines)
            throw failure(error.isEmpty ? message : error)
        }
        return message
    }
}
