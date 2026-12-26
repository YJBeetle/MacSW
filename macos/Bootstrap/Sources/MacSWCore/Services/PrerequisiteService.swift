import CryptoKit
import Foundation
import Darwin

public final class PrerequisiteService: @unchecked Sendable {
    public static let shared = PrerequisiteService()
    public static let themes = ["Luna", "Aero", "Classic", "Royale", "AeroLite"]
    public static let stdoleDestination = "drive_c/Program Files/Common Files/SOLIDWORKS Shared/stdole.dll"
    public static let loginManagerDestination = "drive_c/Program Files/Common Files/SOLIDWORKS Shared/LoginManager/sldLoginManager.dll"
    public static let swcliDestination = "drive_c/MacSW/Python311"

    private let wine: WineService

    public init(wine: WineService = .shared) {
        self.wine = wine
    }

    public func configureMono(prefix: URL) async throws {
        // FEX first installation provisions its verified ARM64 Mono MSI and
        // patched managed assembly in the container before this step.
        guard WineEngine.selected(prefix: prefix) == .rosetta else { return }
        let mono = wine.runtimeURL.appendingPathComponent("share/wine/mono/wine-mono-\(BuildInfo.monoVersion)")
        let data = try Data(contentsOf: mono.appendingPathComponent("bin/libmono-2.0-x86.dll"))
        guard Self.sha256(data) == BuildInfo.monoPatchSHA256 else {
            throw failure("App 内 Mono 修复版本校验失败，请使用重新打包的 App。")
        }
        let windowsPath = "Z:" + mono.path.replacingOccurrences(of: "/", with: "\\")
        let process = wine.makeProcess(arguments: [
            "reg", "add", "HKCU\\Software\\Wine\\Mono", "/v", "RuntimePath", "/t", "REG_SZ",
            "/d", windowsPath, "/f"
        ], prefix: prefix)
        let code = try await wine.runCancellable(
            process,
            log: wine.logDirectory(prefix.path).appendingPathComponent("mono-runtime.log")
        )
        guard code == 0 else { throw failure("Mono 运行时配置失败，请查看 mono-runtime.log。") }
    }

    public func prepareManagedCOMRegistration(prefix: URL) throws {
        if WineEngine.selected(prefix: prefix) == .fex {
            let shared = BuildInfo.bundleURL.appendingPathComponent("Contents/Resources/ManagedCOM")
            if FileManager.default.fileExists(atPath: shared.path) {
                try Self.installRegAsmFiles(
                    [shared.appendingPathComponent("regasm-x86.exe"), shared.appendingPathComponent("regasm-x64.exe")],
                    prefix: prefix, expectedHashes: [BuildInfo.monoRegAsmX86SHA256, BuildInfo.monoRegAsmX64SHA256])
                return
            }
        }
        try Self.prepareManagedCOMRegistration(runtime: wine.runtimeURL, prefix: prefix)
    }

    public static func prepareManagedCOMRegistration(
        runtime: URL,
        prefix: URL,
        expectedMscorlibSHA256: String = BuildInfo.monoMscorlibSHA256,
        expectedRegAsmX86SHA256: String = BuildInfo.monoRegAsmX86SHA256,
        expectedRegAsmX64SHA256: String = BuildInfo.monoRegAsmX64SHA256
    ) throws {
        let monoRoot = runtime.appendingPathComponent("share/wine/mono/wine-mono-\(BuildInfo.monoVersion)")
        let mscorlib = monoRoot.appendingPathComponent("lib/mono/4.5/mscorlib.dll")
        guard Self.sha256(try Data(contentsOf: mscorlib)) == expectedMscorlibSHA256 else {
            throw Self.failure("App 内 Wine-Mono COM 注册运行库校验失败，请使用重新打包的 App。")
        }
        try installRegAsmFiles(
            ["i386-windows", "x86_64-windows"].map { runtime.appendingPathComponent("lib/wine/\($0)/regasm.exe") },
            prefix: prefix, expectedHashes: [expectedRegAsmX86SHA256, expectedRegAsmX64SHA256])
    }

    private static func installRegAsmFiles(_ files: [URL], prefix: URL, expectedHashes: [String]) throws {
        let fileManager = FileManager.default
        for ((source, expectedHash), framework) in zip(zip(files, expectedHashes), ["Framework", "Framework64"]) {
            try Task.checkCancellation()
            let data = try Data(contentsOf: source)
            guard Self.sha256(data) == expectedHash else {
                throw Self.failure("App 内 \(framework) RegAsm 校验失败，请使用重新打包的 App。")
            }
            let target = prefix.appendingPathComponent("drive_c/windows/Microsoft.NET/\(framework)/v4.0.30319/regasm.exe")
            try fileManager.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            if fileManager.fileExists(atPath: target.path), try Data(contentsOf: target) == data { continue }
            try data.write(to: target, options: .atomic)
        }
        let logs = prefix.deletingLastPathComponent().appendingPathComponent("logs")
        try fileManager.createDirectory(at: logs, withIntermediateDirectories: true)
        let message = "\(Date()): Wine-Mono COM registration runtime verified; managed x86/x64 RegAsm frontends installed.\n"
        try Data(message.utf8).write(
            to: logs.appendingPathComponent("managed-com-registration.log"),
            options: .atomic
        )
    }

    public func prepareManagedCOMDependencies(prefix: URL) throws {
        try Self.prepareManagedCOMDependencies(bundleURL: BuildInfo.bundleURL, prefix: prefix)
    }

    public func prepareSWCLI(prefix: URL) throws {
        try Self.prepareSWCLI(bundleURL: BuildInfo.bundleURL, prefix: prefix, installing: wine.isInstalling(prefix: prefix))
    }

    public static func prepareSWCLI(bundleURL: URL, prefix: URL, installing: Bool = false) throws {
        let runtimeState = WineRuntimeService.status(prefix: prefix, bundle: bundleURL)
        guard runtimeState.allowsLaunch || (installing && [.baseline, .installingFEX].contains(runtimeState)) else {
            throw failure(runtimeState.message + " 请打开设置 → 维护。")
        }
        let contents = bundleURL.appendingPathComponent("Contents")
        let resources = contents.appendingPathComponent("Resources/SWCLI")
        let helper = resources.appendingPathComponent("bin/swcli_runtime.py")
        let python = resources.appendingPathComponent("runtime/PythonNative/bin/python3")
        guard FileManager.default.fileExists(atPath: helper.path),
              FileManager.default.isExecutableFile(atPath: python.path) else {
            throw failure("MacSW 内置的 SWCLI 同步组件不完整，请重新下载完整的 MacSW.app。")
        }
        // A file captures output without waiting on inherited Wine pipe handles.
        let output = FileManager.default.temporaryDirectory.appendingPathComponent("MacSW-swcli-sync-\(UUID().uuidString).log")
        guard FileManager.default.createFile(atPath: output.path, contents: nil) else {
            throw failure("无法创建 SWCLI 同步日志。")
        }
        defer { try? FileManager.default.removeItem(at: output) }
        let handle = try FileHandle(forWritingTo: output)
        defer { try? handle.close() }
        let process = Process()
        process.executableURL = python
        process.arguments = ["-I", "-B", helper.path, "--contents", contents.path, "--prefix", prefix.path]
        if installing { process.arguments?.append("--installing") }
        process.environment = WineService.shared.environment(winePrefix: prefix, solidWorks: true)
        process.standardOutput = handle
        process.standardError = handle
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            let message = String(decoding: try Data(contentsOf: output), as: UTF8.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            throw failure(message.isEmpty ? "SWCLI backend 同步失败，原版本未被覆盖。" : message)
        }
    }

    public static func prepareManagedCOMDependencies(
        bundleURL: URL = BuildInfo.bundleURL,
        prefix: URL,
        expectedSHA256: String = BuildInfo.stdoleSHA256
    ) throws {
        let source = bundleURL.appendingPathComponent("Contents/Resources/managed/stdole.dll")
        guard FileManager.default.fileExists(atPath: source.path) else {
            throw Self.failure("App 内缺少 stdole \(BuildInfo.stdoleVersion)，请使用重新打包的 App。")
        }
        let data = try Data(contentsOf: source)
        guard Self.sha256(data) == expectedSHA256 else {
            throw Self.failure("App 内 stdole \(BuildInfo.stdoleVersion) 校验失败，请使用重新打包的 App。")
        }
        let target = prefix.appendingPathComponent(Self.stdoleDestination)
        try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
        if FileManager.default.fileExists(atPath: target.path), try Data(contentsOf: target) == data { return }
        try data.write(to: target, options: .atomic)
    }

    public func installVC(media: URL, prefix: URL) async throws {
        let installer = media.appendingPathComponent("PreReqs/VCRedist17/VC_redist.x64.exe")
        guard FileManager.default.fileExists(atPath: installer.path) else {
            throw failure("所选介质缺少 VC_redist.x64.exe。")
        }
        let logs = wine.logDirectory(prefix.path)
        try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
        let windowsLog = try await wine.windowsPath(
            for: logs.appendingPathComponent("vcredist-x64.log"), prefix: prefix
        )
        let process = wine.makeProcess(arguments: [
            installer.path, "/install", "/quiet", "/norestart", "/log",
            windowsLog
        ], prefix: prefix)
        let code = try await wine.runCancellable(process, log: logs.appendingPathComponent("vcredist-wine.log"))
        guard WineService.isSuccessfulPrerequisiteStatus(code) else {
            throw failure("VC++ 安装失败（\(code)），请查看 \(logs.path)。")
        }
        if WineEngine.selected(prefix: prefix) == .fex {
            try Self.cacheMigrationRedist(installer, prefix: prefix)
        }
        for library in WineService.vcLibraries {
            try Task.checkCancellation()
            guard FileManager.default.fileExists(atPath: prefix.appendingPathComponent("drive_c/windows/system32/\(library).dll").path) else {
                throw failure("VC++ 安装后仍缺少 \(library).dll。")
            }
        }
    }

    // Burn's own cache retains only the ARM64 payload on a fresh FEX bottle.
    // Keep the original media file for an offline switch to an x64-only App.
    static func cacheMigrationRedist(_ installer: URL, prefix: URL) throws {
        let root = prefix.resolvingSymlinksInPath()
        let folder = root.appendingPathComponent("drive_c/MacSW", isDirectory: true)
        let target = folder.appendingPathComponent("VC_redist.x64.exe")
        let fm = FileManager.default
        guard folder.resolvingSymlinksInPath().path == folder.path,
              (try? fm.destinationOfSymbolicLink(atPath: target.path)) == nil else {
            throw failure("VC++ 缓存路径异常，拒绝写入。")
        }
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let data = try Data(contentsOf: installer, options: .mappedIfSafe)
        try data.write(to: target, options: .atomic)
    }

    public func installLoginManager(media: URL, prefix: URL) async throws {
        let installer = media.appendingPathComponent("swloginmgr/SOLIDWORKS Login Manager.msi")
        guard FileManager.default.fileExists(atPath: installer.path) else {
            throw failure("所选介质缺少 swloginmgr/SOLIDWORKS Login Manager.msi。")
        }
        let logs = wine.logDirectory(prefix.path)
        let msiLog = logs.appendingPathComponent("login-manager-install.log")
        let process = wine.makeProcess(arguments: [
            "msiexec", "/i", installer.path, "/qn", "/norestart", "DISABLEROLLBACK=1",
            "/l*v", msiLog.path
        ], prefix: prefix)
        let code = try await wine.runCancellable(process, log: logs.appendingPathComponent("login-manager-wine.log"))
        guard WineService.isSuccessfulPrerequisiteStatus(code) else {
            throw failure("SOLIDWORKS Login Manager 安装失败（\(code)），请查看 \(msiLog.path)。")
        }
        guard FileManager.default.fileExists(atPath: prefix.appendingPathComponent(Self.loginManagerDestination).path) else {
            throw failure("Login Manager 安装器已退出，但未找到 sldLoginManager.dll。")
        }
    }

    public func installLanguage(media: URL, language: SolidWorksLanguage, prefix: URL) async throws {
        let installer = media.appendingPathComponent(LanguageCatalog.relativeMSIPath(language))
        guard FileManager.default.fileExists(atPath: installer.path) else {
            throw failure("所选介质缺少 \(language.displayName) 语言资源。")
        }
        let logs = wine.logDirectory(prefix.path)
        let msiLog = logs.appendingPathComponent("language-install.log")
        let code = try await wine.runMSIExec(
            arguments: SilentInstallerPlan.languageInstallArguments(msi: installer, log: msiLog),
            prefix: prefix,
            log: logs.appendingPathComponent("language-wine.log")
        )
        guard WineService.isSuccessfulPrerequisiteStatus(code) else {
            throw failure("\(language.displayName) 语言资源安装失败（\(code)），请查看 \(msiLog.path)。")
        }
        let resources = AppPaths.resolveSolidWorksExecutable(in: prefix)
            .deletingLastPathComponent()
            .appendingPathComponent("lang/\(language.directoryName)")
        guard FileManager.default.fileExists(atPath: resources.path) else {
            throw failure("语言安装器已退出，但未找到 \(resources.path)。")
        }
    }

    /// Wine 侧部分安装动作会按 8.3 短名解析 Program Files；真实目录存在时补符号链接。
    public static func prepareShortNameAliases(prefix: URL, fileManager: FileManager = .default) throws {
        for (directory, alias) in [("Program Files", "PROGRA~1"), ("Program Files (x86)", "PROGRA~2")] {
            let root = prefix.appendingPathComponent("drive_c")
            guard fileManager.fileExists(atPath: root.appendingPathComponent(directory).path) else { continue }
            let link = root.appendingPathComponent(alias)
            let values = try? link.resourceValues(forKeys: [.isSymbolicLinkKey])
            // 已经是指向正确目标的链接就跳过；是真实目录时绝不覆盖删除。
            if values?.isSymbolicLink == true {
                let destination = (try? fileManager.destinationOfSymbolicLink(atPath: link.path)) ?? ""
                if destination == directory { continue }
                try fileManager.removeItem(at: link)
            } else if values?.isSymbolicLink == false {
                continue
            }
            try fileManager.createSymbolicLink(atPath: link.path, withDestinationPath: directory)
        }
    }

    public func prepareShortNameAliases(prefix: URL) throws {
        try Self.prepareShortNameAliases(prefix: prefix)
    }

    /// Wine 把 drive_c/users/<用户>/Desktop 链接到真实的 macOS 桌面，官方 MSI 创建的
    /// .lnk 因此泄漏到桌面（winecfg「桌面整合」页显示的 Links to 就是这个链接）。
    /// 安装期间把 Desktop 换成容器内真实目录，结束后按原目标恢复。
    public struct DesktopRedirection: Equatable, Sendable {
        public let account: String
        /// 原有链接目标；空字符串表示原本就是真实目录或缺失，恢复时保持不动。
        public let originalDestination: String
    }

    public static func redirectDesktopFolders(
        prefix: URL,
        fileManager: FileManager = .default
    ) throws -> [DesktopRedirection] {
        var redirected: [DesktopRedirection] = []
        do {
            for account in try userAccounts(in: prefix, fileManager: fileManager) {
                let desktop = account.appendingPathComponent("Desktop")
                let destination = (try? fileManager.destinationOfSymbolicLink(atPath: desktop.path)) ?? ""
                if !destination.isEmpty { try fileManager.removeItem(at: desktop) }
                // Record the removed link before mkdir, which can itself fail.
                redirected.append(DesktopRedirection(
                    account: account.lastPathComponent,
                    originalDestination: destination
                ))
                try fileManager.createDirectory(at: desktop, withIntermediateDirectories: true)
            }
            return redirected
        } catch let setupError {
            do {
                try restoreDesktopFolders(prefix: prefix, to: redirected, fileManager: fileManager)
            } catch {
                throw failure("桌面重定向失败：\(setupError.localizedDescription) 回滚失败：\(error.localizedDescription)")
            }
            throw setupError
        }
    }

    public static func restoreDesktopFolders(
        prefix: URL,
        to redirected: [DesktopRedirection],
        fileManager: FileManager = .default
    ) throws {
        var failures: [String] = []
        for entry in redirected.reversed() where !entry.originalDestination.isEmpty {
            let account = prefix.appendingPathComponent("drive_c/users").appendingPathComponent(entry.account)
            let desktop = account.appendingPathComponent("Desktop")
            do {
                if let existing = try? fileManager.destinationOfSymbolicLink(atPath: desktop.path) {
                    guard existing == entry.originalDestination else { throw failure("桌面链接已被更改。") }
                    continue
                }
                // Never recursively delete the temporary desktop. A user may have
                // saved files there while the installer was running.
                let saved = account.appendingPathComponent("Desktop-MacSW-\(UUID().uuidString)")
                let moved = fileManager.fileExists(atPath: desktop.path)
                if moved { try fileManager.moveItem(at: desktop, to: saved) }
                do {
                    try fileManager.createSymbolicLink(atPath: desktop.path, withDestinationPath: entry.originalDestination)
                } catch {
                    if moved { try fileManager.moveItem(at: saved, to: desktop) }
                    throw error
                }
                if moved { _ = rmdir(saved.path) } // Only remove an empty directory.
            } catch {
                failures.append("\(entry.account)：\(error.localizedDescription)")
            }
        }
        if !failures.isEmpty { throw failure(failures.joined(separator: "；")) }
    }

    private static func userAccounts(in prefix: URL, fileManager: FileManager) throws -> [URL] {
        guard let accounts = try? fileManager.contentsOfDirectory(
            at: prefix.appendingPathComponent("drive_c/users"),
            includingPropertiesForKeys: [.isDirectoryKey],
            options: [.skipsHiddenFiles]
        ) else { return [] }
        return accounts.filter {
            guard let attributes = try? $0.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]) else { return false }
            return attributes.isDirectory == true && attributes.isSymbolicLink != true
        }.sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    public func redirectDesktopFolders(prefix: URL) throws -> [DesktopRedirection] {
        try Self.redirectDesktopFolders(prefix: prefix)
    }

    public func restoreDesktopFolders(prefix: URL, to redirected: [DesktopRedirection]) throws {
        try Self.restoreDesktopFolders(prefix: prefix, to: redirected)
    }

    public func installThemes(media: URL, prefix: URL, target: URL) async throws {
        let fileManager = FileManager.default
        let source = media.appendingPathComponent("PreReqs/dotNetFx/ndp48-x86-x64-allos-enu.exe")
        guard fileManager.fileExists(atPath: source.path) else { throw failure("所选介质缺少 .NET 4.8 安装包。") }
        let temporary = fileManager.temporaryDirectory.appendingPathComponent("MacSW-WPF-\(UUID().uuidString)")
        try fileManager.createDirectory(at: temporary, withIntermediateDirectories: true)
        defer { try? fileManager.removeItem(at: temporary) }
        let log = wine.logDirectory(prefix.path).appendingPathComponent("prerequisites.log")
        try await extract(source, names: ["netfx_Full.mzz"], to: temporary, log: log)
        let archive = temporary.appendingPathComponent("netfx_Full.mzz")
        let names = Self.themes.map {
            $0 == "AeroLite" ? "PresentationFramework.AeroLite.dll_amd64" : "PresentationFramework.\($0)_amd64.dll"
        }
        try await extract(archive, names: names, to: temporary, log: log)

        let framework = prefix.appendingPathComponent("drive_c/windows/Microsoft.NET/Framework64/v4.0.30319/WPF")
        try fileManager.createDirectory(at: target, withIntermediateDirectories: true)
        try fileManager.createDirectory(at: framework, withIntermediateDirectories: true)
        for name in names {
            guard fileManager.fileExists(atPath: temporary.appendingPathComponent(name).path) else {
                throw failure("安装包中缺少 \(name)。")
            }
        }
        for (theme, name) in zip(Self.themes, names) {
            try Task.checkCancellation()
            let data = try Data(contentsOf: temporary.appendingPathComponent(name))
            let filename = "PresentationFramework.\(theme).dll"
            try data.write(to: target.appendingPathComponent(filename), options: .atomic)
            try data.write(to: framework.appendingPathComponent(filename), options: .atomic)
        }
    }

    private func extract(_ archive: URL, names: [String], to directory: URL, log: URL) async throws {
        let executable = BuildInfo.bundleURL.appendingPathComponent("Contents/MacOS/7zz")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            throw failure("App 内缺少 7zz 解包工具，请重新打包。")
        }
        let process = Process()
        process.executableURL = executable
        process.arguments = ["e", archive.path] + names + ["-o\(directory.path)", "-y"]
        let code = try await wine.runCancellable(process, log: log)
        guard code == 0 else { throw failure("前置库提取失败（7zz: \(code)）。") }
    }

    private static func sha256(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    private static func failure(_ message: String) -> NSError {
        MacSWError.make(message, domain: "MacSW.Prerequisites")
    }

    private func failure(_ message: String) -> NSError { Self.failure(message) }
}
