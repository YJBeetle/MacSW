import Darwin
import Foundation

/// Pure file-based preflight: querying Wine here would itself update the bottle.
public enum WineRuntimeService {
    private static func failure(_ message: String) -> NSError {
        MacSWError.make(message, domain: "MacSW.WineRuntime")
    }
    public enum Maintenance: String, Sendable {
        case baseline, upgrade, recover

        public var title: String {
            switch self {
            case .baseline: return "记录当前可用版本"
            case .upgrade: return "升级容器"
            case .recover: return "重试升级"
            }
        }
    }

    public enum State: String, Sendable {
        case unmanaged, fresh, baseline, ready, upgrade, recovery, invalid

        public var maintenance: Maintenance? {
            switch self {
            case .baseline: return .baseline
            case .upgrade: return .upgrade
            case .recovery: return .recover
            case .invalid, .ready, .fresh, .unmanaged: return nil
            }
        }

        public var allowsLaunch: Bool { self == .ready || self == .fresh || self == .unmanaged }
        public var message: String {
            switch self {
            case .unmanaged: return "自定义容器未纳入 Wine 升级管理。"
            case .fresh: return "容器尚未初始化，安装完成后记录版本。"
            case .baseline: return "尚未记录已知可用的 Wine 版本。请确认当前版本可用后记录基线。"
            case .ready: return "容器已就绪。"
            case .upgrade: return "请先升级容器，再启动 SOLIDWORKS。"
            case .recovery: return "上次升级未完成。请重试升级或重新安装。"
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

    public static func identity(contents: URL) throws -> [String: String] {
        let data = try Data(contentsOf: contents.appendingPathComponent("Resources/BuildManifest.plist"))
        let plist = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any] ?? [:]
        let values = plist.reduce(into: [String: String]()) { result, entry in
            if (entry.key.hasPrefix("Wine") || entry.key.hasPrefix("Mono")), let value = entry.value as? String {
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
        return values
    }

    public static func status(prefix: URL, bundle: URL = Bundle.main.bundleURL) -> State {
        let directory = root(prefix: prefix)
        let fm = FileManager.default
        if fm.fileExists(atPath: directory.appendingPathComponent("pending.json").path) { return .recovery }
        let main = fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/MacSW/bottle")
        guard prefix.standardizedFileURL == main || fm.fileExists(atPath: directory.path) else { return .unmanaged }
        guard fm.fileExists(atPath: prefix.appendingPathComponent("drive_c").path) else { return .fresh }
        let receipt = directory.appendingPathComponent("receipt.json")
        guard fm.fileExists(atPath: receipt.path) else { return .baseline }
        do {
            let value = try JSONSerialization.jsonObject(with: Data(contentsOf: receipt)) as? [String: Any] ?? [:]
            let marker = prefix.appendingPathComponent(".macsw-wine-prefix-id")
            guard let id = try? String(contentsOf: marker, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
                  id == value["prefix_id"] as? String else { return .baseline }
            guard let format = value["format"] as? Int, [1, 2].contains(format),
                  let recorded = value["identity"] as? [String: String] else { return .invalid }
            let sameLocation = (value["active_app"] as? String).map {
                canonicalAppPath(URL(fileURLWithPath: $0)) == canonicalAppPath(bundle)
            } ?? true
            return recorded == (try identity(contents: bundle.appendingPathComponent("Contents"))) && sameLocation ? .ready : .upgrade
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

    public static func perform(_ command: String, prefix: URL, bundle: URL = Bundle.main.bundleURL) async throws -> String {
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
