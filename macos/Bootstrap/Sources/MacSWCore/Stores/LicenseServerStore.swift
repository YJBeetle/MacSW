import Combine
import Foundation

@MainActor
public final class LicenseServerStore: ObservableObject {
    @Published public private(set) var state: FlexNetRuntimeState = .notInstalled
    @Published public private(set) var installation: ManagedFlexNetInstallation?
    @Published public private(set) var statusMessage = ""
    @Published public private(set) var isOperating = false
    /// 最后一次读到或写入的注册表地址。
    @Published public private(set) var appliedAddress: String?
    /// 安装 FlexNet 失败的原因，界面用它弹窗；非空即表示要弹。
    @Published public private(set) var installProblem: String?

    public let paths: AppPaths
    private let registry: RegistryService
    private let service: FlexNetService
    private let wine: WineService
    private var didSyncFromContainer = false
    @Published public private(set) var readFailure: String?
    private let readServers: @MainActor (URL) async throws -> LicenseServerList
    var runtimeMaintenanceSuspended = false

    public init(paths: AppPaths, wine: WineService = .shared,
                readServers: (@MainActor (URL) async throws -> LicenseServerList)? = nil) {
        self.paths = paths
        self.wine = wine
        let registry = RegistryService(wine: wine)
        self.registry = registry
        self.readServers = readServers ?? { try await registry.readLicenseServers(prefix: $0) }
        self.service = FlexNetService(paths: paths, wine: wine, registry: registry)
    }

    public var addressInput: String { appliedAddress ?? "" }
    public var isInstalled: Bool { installation != nil }
    public var isRunning: Bool {
        if case .running = state { return true }
        return false
    }

    /// 只读文件系统清单，不启动 Wine；用于打开 App 时的轻量刷新。
    public func refreshInstallation() async {
        let service = self.service
        installation = await Task.detached(priority: .utility) { service.installed }.value
        guard installation == nil else { return }
        switch state {
        case .starting, .stopping, .failed: break
        default: state = .notInstalled
        }
    }

    /// 只探测许可端口及所属容器（不读注册表、不启动 Wine），供菜单栏面板高频刷新使用。
    public func refreshRunningState() async {
        await refreshInstallation()
        await updateObservedState()
    }

    func invalidateConfiguration() {
        didSyncFromContainer = false
        readFailure = nil
        appliedAddress = nil
        statusMessage = ""
    }

    private func updateObservedState() async {
        guard let installation else { return }
        // 启动中/停止中/报错都是用户点出来的意图，端口探测一次就把状态冲掉会让按钮闪、错误消失。
        switch state {
        case .starting, .stopping, .failed: return
        default: break
        }
        let previous = state
        let listener = await listenerState(installation.port)
        guard state == previous, installation == self.installation else { return }
        switch listener {
        case .managed: state = .running(installation.port)
        case .closed: state = .stopped
        case .unverified:
            statusMessage = Self.conflictMessage(installation.port)
            state = .failed(statusMessage)
        }
    }

    /// 读一次容器里的真实配置，让单选框显示的是注册表而不是"我们上次点了什么"。
    /// 一次 `reg query` 要起一个 wine 进程（约 6 秒），所以每次运行默认只自动读一次，
    /// 之后由用户显式要求再读；期间沿用写入的锁，免得读取结果盖掉刚选的东西。
    @discardableResult
    public func syncFromContainer(force: Bool = false) async -> Bool {
        guard !runtimeMaintenanceSuspended, !isOperating, !Task.isCancelled else { return false }
        guard force || !didSyncFromContainer else { return true }
        guard WineRuntimeService.status(prefix: paths.bottle).allowsLaunch else { return false }
        isOperating = true
        defer { isOperating = false }
        didSyncFromContainer = false
        readFailure = nil
        await refreshInstallation()
        guard !Task.isCancelled else { return false }
        do {
            let servers = try await readServers(paths.bottle)
            guard !Task.isCancelled else { return false }
            appliedAddress = servers.canonical
            didSyncFromContainer = true
            await updateObservedState()
            return true
        } catch {
            guard !Task.isCancelled else { return false }
            readFailure = "读取许可服务器失败：\(error.localizedDescription)"
            return false
        }
    }

    /// 选完就检查文件是否齐备：`lmgrd.exe`、唯一 `.lic` 里的端口、`VENDOR` 引用的守护进程。
    /// 安装界面与设置页共用这一份判定，压缩包只能等解包后再验。
    public func checkedPackage(at url: URL) async -> FlexNetPackageCheck {
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory) else {
            return .rejected("所选 FlexNet 来源不存在。")
        }
        guard isDirectory.boolValue else { return .archiveNotChecked }
        let checker = service
        return await Task.detached(priority: .utility) {
            switch Result(catching: { try checker.inspect(directory: url) }) {
            case .success(let metadata): return .ready(metadata)
            case .failure(let error): return .rejected(error.localizedDescription)
            }
        }.value
    }

    /// 写入许可配置，并在切换到其他来源时停止托管服务器。
    /// 整个过程使用同一个操作锁。
    public func apply(mode: BootstrapLicenseMode, remoteServers: LicenseServerList? = nil) {
        guard startOperationIfIdle() else { return }
        Task {
            defer { isOperating = false }
            do {
                let appliedMessage: String
                var usesManagedServer = mode == .managedFlexNet
                switch mode {
                case .unconfigured:
                    try await registry.clearLicenseServers(prefix: paths.bottle, includingServiceMarker: true)
                    appliedAddress = ""
                    appliedMessage = "已清空许可服务器地址。"
                case .remoteServer:
                    guard let remoteServers, !remoteServers.endpoints.isEmpty else {
                        statusMessage = "还没有填写服务器地址。"
                        return
                    }
                    try await registry.writeLicenseServers(remoteServers, prefix: paths.bottle)
                    appliedAddress = remoteServers.canonical
                    if let installation {
                        usesManagedServer = remoteServers.endpoints.contains {
                            $0.port == installation.port && $0.isLoopback
                        }
                    }
                    appliedMessage = "已应用许可服务器地址。"
                case .managedFlexNet:
                    guard let metadata = installation else {
                        statusMessage = "尚未安装托管 FlexNet 服务器。"
                        return
                    }
                    try await registry.writeLicenseServers(
                        .managed(port: metadata.port),
                        prefix: paths.bottle,
                        serviceName: FlexNetService.serviceName
                    )
                    appliedAddress = metadata.managedAddress
                    appliedMessage = "已应用托管服务器地址 \(metadata.managedAddress)。"
                }
                if !usesManagedServer && isRunning {
                    do {
                        try await stopAndWait()
                    } catch {
                        state = .failed(error.localizedDescription)
                        statusMessage = appliedMessage + " FlexNet 停止失败：\(error.localizedDescription)"
                        return
                    }
                }
                statusMessage = appliedMessage
            } catch {
                statusMessage = error.localizedDescription
            }
        }
    }

    public func dismissInstallProblem() { installProblem = nil }

    public func install(from source: URL) {
        guard startOperationIfIdle() else { return }
        Task {
            statusMessage = "正在验证并安装 FlexNet…"
            defer { isOperating = false }
            if case .rejected(let reason) = await checkedPackage(at: source) {
                installProblem = reason
                statusMessage = reason
                return
            }
            do {
                let metadata = try await service.install(from: source)
                installation = metadata
                appliedAddress = metadata.managedAddress
                statusMessage = "FlexNet 已安装到 \(AppPaths.managedFlexNetWindowsPath)。"
                state = .stopped
                try await startAndWait()
            } catch is CancellationError {
                statusMessage = "FlexNet 安装已取消，原有版本保持不变。"
            } catch {
                state = .failed(error.localizedDescription)
                statusMessage = error.localizedDescription
                installProblem = error.localizedDescription
            }
        }
    }

    public func uninstall() {
        guard installation != nil, startOperationIfIdle() else { return }
        Task {
            statusMessage = "正在卸载托管 FlexNet…"
            defer { isOperating = false }
            do {
                try await stopAndWait()
                try await service.uninstall()
                appliedAddress = ""
                installation = nil
                state = .notInstalled
                statusMessage = "托管 FlexNet 已卸载，许可服务器列表已清空。"
            } catch {
                state = .failed(error.localizedDescription)
                statusMessage = error.localizedDescription
            }
        }
    }

    /// 安装链路内联使用：许可单选只会给出其中一个输入。
    public func configureDuringInstallation(address: String, flexNetSource: URL?) async throws {
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            let servers = try LicenseServerAddressService.parse(trimmed)
            try await registry.writeLicenseServers(servers, prefix: paths.bottle)
            appliedAddress = servers.canonical
        }
        guard let flexNetSource else { return }
        let metadata = try await service.install(from: flexNetSource)
        installation = metadata
        appliedAddress = metadata.managedAddress
        state = .stopped
        try await startAndWait()
    }

    /// 覆盖安装前用：托管服务器还在跑就会占着要被覆盖的目录，FlexNet 那一步会在移动时失败。
    /// 探端口而不是看 state：安装窗口这条路径上没人保证状态刚刷新过。
    public func stopIfRunning() async throws {
        guard installation != nil else { return }
        try await stopAndWait()
    }

    public func start() {
        guard startOperationIfIdle() else { return }
        Task {
            defer { isOperating = false }
            do { try await startAndWait() }
            catch {
                state = .failed(error.localizedDescription)
                statusMessage = error.localizedDescription
            }
        }
    }

    public func stop() {
        guard startOperationIfIdle() else { return }
        Task {
            defer { isOperating = false }
            do { try await stopAndWait() }
            catch {
                state = .failed(error.localizedDescription)
                statusMessage = error.localizedDescription
            }
        }
    }

    public func ensureRunningIfNeeded() async throws {
        guard let installation else { return }
        let servers = try await registry.readLicenseServers(prefix: paths.bottle)
        appliedAddress = servers.canonical
        guard servers.endpoints.contains(where: { $0.port == installation.port && $0.isLoopback }) else { return }
        try await startAndWait()
    }

    private func startAndWait() async throws {
        guard let installation else { throw Self.storeError("尚未安装托管 FlexNet。") }
        switch await listenerState(installation.port) {
        case .managed:
            state = .running(installation.port)
            statusMessage = "FlexNet 正在运行（端口 \(installation.port)）。"
            return
        case .unverified: throw Self.storeError(Self.conflictMessage(installation.port))
        case .closed: break
        }
        state = .starting
        statusMessage = "正在启动 FlexNet…"
        try service.prepareForLaunch()
        let engine = WineEngine.selected(prefix: paths.bottle)
        let serverLog = paths.logs.appendingPathComponent("flexnet.log")
        let launchLog = paths.logs.appendingPathComponent("flexnet-launch.log")
        try FileManager.default.createDirectory(at: paths.logs, withIntermediateDirectories: true)
        let arguments = Self.launchArguments(installation: installation, log: serverLog)
        try Task.checkCancellation()
        guard engine == WineEngine.selected(prefix: paths.bottle) else {
            throw Self.storeError("容器运行时已切换，请重试。")
        }
        let process = wine.makeProcess(arguments: arguments, prefix: paths.bottle)
        process.currentDirectoryURL = paths.managedFlexNet
        let handle = try wine.logHandle(for: launchLog)
        let launchBefore = LogStamp(launchLog)
        let serverBefore = LogStamp(serverLog)
        process.standardOutput = handle ?? FileHandle.nullDevice
        process.standardError = handle ?? FileHandle.nullDevice
        process.terminationHandler = { _ in try? handle?.close() }
        do { try wine.start(process) }
        catch {
            // 没跑起来的进程不会有 terminationHandler，句柄得自己关掉。
            try? handle?.close()
            throw error
        }

        let timeout = Self.startupTimeoutSeconds(for: engine)
        guard try await Self.waitForListener(timeoutSeconds: timeout, probe: {
            await self.listenerState(installation.port) == .managed
        }) else {
            let launcher = process.isRunning ? "启动进程仍在运行" : "启动进程已退出（状态码 \(process.terminationStatus)）"
            let logs = "flexnet-launch.log \(launchBefore.change(at: launchLog))，flexnet.log \(serverBefore.change(at: serverLog))"
            throw Self.storeError("FlexNet 在 \(timeout) 秒内未确认本容器监听端口 \(installation.port)，\(launcher)。\(logs)。")
        }
        state = .running(installation.port)
        statusMessage = "FlexNet 正在运行（端口 \(installation.port)）。"
    }

    static func launchArguments(installation: ManagedFlexNetInstallation, log: URL) -> [String] {
        // Both runtimes share the same C: layout. Pass the host log as one argv element,
        // including spaces, without a shell or a separate winepath process.
        let base = AppPaths.managedFlexNetWindowsPath
        return [base + #"\lmgrd.exe"#, "-c", base + "\\" + installation.licenseFile,
                "-l", log.path]
    }

    // A previous runtime can leave both logs in place. Never include their contents in CI errors.
    struct LogStamp: Equatable {
        let size: Int?
        let modified: Date?

        init(_ url: URL) {
            // URL resource values can remain cached across the entire listener wait.
            let values = try? FileManager.default.attributesOfItem(atPath: url.path)
            size = (values?[.size] as? NSNumber)?.intValue
            modified = values?[.modificationDate] as? Date
        }

        func change(at url: URL) -> String {
            let current = Self(url)
            guard let size = current.size else { return "不可用" }
            if size == 0 { return "为空" }
            return current == self ? "未更新" : "已更新"
        }
    }

    static func startupTimeoutSeconds(for engine: WineEngine) -> Int {
        // Allow extra time for cold translation after a switch. Never launch a second instance.
        engine == .fex ? 90 : 15
    }

    static func waitForListener(
        timeoutSeconds: Int,
        now: () -> ContinuousClock.Instant = { .now },
        sleep: (Duration) async throws -> Void = { try await Task.sleep(for: $0) },
        probe: () async -> Bool
    ) async throws -> Bool {
        let deadline = now().advanced(by: .seconds(timeoutSeconds))
        while true {
            try Task.checkCancellation()
            if await probe() { return true }
            let remaining = now().duration(to: deadline)
            guard remaining > .zero else { return false }
            try await sleep(min(.milliseconds(500), remaining))
        }
    }

    private func stopAndWait() async throws {
        guard let installation else {
            state = .notInstalled
            return
        }
        state = .stopping
        do {
            try await Self.stopListener(port: installation.port, probe: {
                await self.listenerState(installation.port)
            }, terminate: {
                // 守护进程名取自 .lic 的 VENDOR 行，不能写死为 SW_D.exe。
                let process = self.wine.makeProcess(arguments: [
                    "taskkill", "/f", "/im", "lmgrd.exe", "/im", installation.vendorDaemon
                ], prefix: self.paths.bottle)
                return try await self.wine.runCancellable(process, log: self.paths.logs.appendingPathComponent("flexnet-stop.log"))
            })
            state = .stopped
            statusMessage = "FlexNet 已停止。"
        } catch {
            state = .failed(error.localizedDescription)
            throw error
        }
    }

    enum ListenerState { case closed, managed, unverified }

    private static func conflictMessage(_ port: UInt16) -> String {
        "无法确认端口 \(port) 属于本容器的 FlexNet，请检查端口占用。"
    }

    static func stopListener(
        port: UInt16, probe: () async -> ListenerState, terminate: () async throws -> Int32,
        sleep: () async throws -> Void = { try await Task.sleep(for: .milliseconds(300)) }
    ) async throws {
        switch await probe() {
        case .closed: return
        case .unverified: throw Self.storeError(conflictMessage(port))
        case .managed: break
        }
        let status = try await terminate()
        guard status == 0 else { throw Self.storeError("停止 FlexNet 失败（taskkill 返回 \(status)）。") }
        for attempt in 0...10 {
            if attempt > 0 { try await sleep() }
            if await probe() == .closed { return }
        }
        throw Self.storeError("停止 FlexNet 后端口 \(port) 仍在监听或状态无法确认。")
    }

    // Wine may keep the listening descriptor in wineserver instead of lmgrd.
    // Require a live manager and a listener in the same verified prefix.
    nonisolated static func ownsListener(_ output: String, processes: [WineProcess]) -> Bool {
        var pid: Int32?
        var listeners = Set<Int32>()
        for line in output.split(whereSeparator: \.isNewline) {
            if line.first == "p" { pid = Int32(line.dropFirst()) }
            // nc above probes IPv4 loopback, not a specific external interface.
            if let pid, line.hasPrefix("n*:") || line.hasPrefix("n127.0.0.1:") || line.hasPrefix("n[::]:") {
                listeners.insert(pid)
            }
        }
        guard processes.contains(where: { $0.name.lowercased() == "lmgrd.exe" }) else { return false }
        return processes.contains {
            listeners.contains($0.pid) && ["lmgrd.exe", "wineserver"].contains($0.name.lowercased())
        }
    }

    private func listenerState(_ port: UInt16) async -> ListenerState {
        let wine = self.wine
        let bottle = paths.bottle
        // Caller cancellation must not make a running listener appear closed.
        return await Task.detached(priority: .utility) { () -> ListenerState in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/nc")
            process.arguments = ["-z", "-w", "1", "127.0.0.1", String(port)]
            do {
                let status = try await wine.runCancellable(process)
                guard status == 0 else { return status == 1 ? .closed : .unverified }
                let sockets = Process()
                sockets.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
                sockets.arguments = ["-nP", "-iTCP:\(port)", "-sTCP:LISTEN", "-Fpn"]
                let capture = try await wine.capturePairCancellable(sockets)
                guard capture.status == 0 else { return .unverified }
                let processes = try await ProcessInventory.snapshotForUpdate(
                    bottlePath: bottle.path, wineRuntimePath: wine.runtimeURL(for: bottle).path
                )
                let canonical = bottle.standardizedFileURL.resolvingSymlinksInPath()
                let verified = processes.filter { candidate in
                    guard ["lmgrd.exe", "wineserver"].contains(candidate.name.lowercased()),
                          let identity = candidate.startIdentity,
                          let prefix = ProcessInventory.winePrefix(pid: candidate.pid),
                          URL(fileURLWithPath: prefix).standardizedFileURL.resolvingSymlinksInPath().path == canonical.path
                    else { return false }
                    return ProcessInventory.startIdentity(pid: candidate.pid) == identity
                }
                return Self.ownsListener(capture.standardOutput, processes: verified) ? .managed : .unverified
            } catch { return .unverified }
        }.value
    }

    func startOperationIfIdle() -> Bool {
        guard !runtimeMaintenanceSuspended else {
            statusMessage = "Wine 容器迁移正在执行，请稍后再维护许可。"
            return false
        }
        let runtimeState = WineRuntimeService.status(prefix: paths.bottle)
        guard runtimeState.allowsLaunch else {
            statusMessage = runtimeState.message + " 请打开设置 → 维护。"
            return false
        }
        guard !isOperating else { return false }
        isOperating = true
        return true
    }

    private static func storeError(_ message: String) -> NSError {
        MacSWError.make(message, domain: "MacSW.LicenseServerStore")
    }
}
