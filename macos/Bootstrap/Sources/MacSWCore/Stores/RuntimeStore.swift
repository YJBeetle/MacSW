import Combine
import Foundation

@MainActor
public final class RuntimeStore: ObservableObject {
    @Published public private(set) var state: SolidWorksRuntimeState
    @Published public private(set) var statusMessage = ""
    @Published public private(set) var processes: [WineProcess] = []
    @Published public private(set) var openingDocumentName: String?
    @Published public private(set) var documentOpenFailureCode: Int?
    public var isOpeningDocument: Bool { openingDocumentName != nil }
    private var launchTask: Task<Void, Never>?
    @Published private var pendingAttachID: UUID?
    public var isWaitingForSWCLI: Bool { pendingAttachID != nil }
    private var pendingAttach: Task<Void, Never>?
    @Published public private(set) var isPerformingContainerAction = false

    /// 正在拉起但还没出现在容器进程里的 Wine 工具名；UI 用它把按钮变灰并转菊花。
    @Published public private(set) var pendingWineTool: String?
    @Published public private(set) var wineRuntimeState: WineRuntimeService.State = .unmanaged
    @Published public private(set) var engine: WineEngine = .rosetta
    @Published public private(set) var maintenance: WineRuntimeService.Maintenance?
    public var isMigratingWine: Bool { maintenance != nil }
    @Published public private(set) var didUpgradeWine = false
    private var wineMigrationTask: Task<Void, Never>?

    public func refreshWineRuntime() {
        let selected = WineEngine.selected(prefix: paths.bottle)
        if selected != engine { engine = selected }
        let current = WineRuntimeService.status(prefix: paths.bottle)
        guard current != wineRuntimeState else { return }
        wineRuntimeState = current
        if current != .ready { didUpgradeWine = false }
    }

    public func permitsMaintenance(_ action: WineRuntimeService.Maintenance) -> Bool {
        guard !isPerformingContainerAction, !isOpeningDocument, !isMigratingWine,
              !licenseServer.isOperating, !swcliDaemon.isOperating,
              state != .starting, state != .stopping, pendingWineTool == nil,
              !wine.isInstalling(prefix: paths.bottle) else { return false }
        guard let target = action.target else { return wineRuntimeState.maintenance == action }
        guard !isRunning, !isWaitingForSWCLI, engine != target else { return false }
        if target == .rosetta {
            return !WineEngine.isFEXOnly() && [.ready, .upgrade, .missingFEX].contains(wineRuntimeState)
        }
        return [.ready, .requiresFEXMigration].contains(wineRuntimeState) && isInstalled && WineEngine.supportsFEX && WineEngine.includesFEX()
    }

    /// Called only after a UI confirmation. Switching requires an idle CAD session.
    public func maintainWineRuntime(_ action: WineRuntimeService.Maintenance) {
        refreshWineRuntime()
        guard permitsMaintenance(action) else { return }
        cancelPendingSWCLIAttach()
        maintenance = action
        didUpgradeWine = false
        licenseServer.runtimeMaintenanceSuspended = true
        fontPreparationSuspended = true
        statusMessage = ""
        wineMigrationTask = Task {
            defer {
                maintenance = nil
                licenseServer.runtimeMaintenanceSuspended = false
                fontPreparationSuspended = false
                wineMigrationTask = nil
                refreshWineRuntime()
            }
            if let task = fontPreparation { _ = try? await task.value }
            if let task = swcliTask { _ = try? await task.value }
            fontPreparation = nil
            fontPreparationID = nil
            swcliTask = nil
            swcliTaskID = nil
            do {
                _ = try await WineRuntimeService.perform(action == .recoverSwitch ? "recover" : action.rawValue, prefix: paths.bottle)
                refreshWineRuntime()
                if wineRuntimeState == .ready {
                    licenseServer.invalidateConfiguration()
                    didUpgradeWine = action == .upgrade || action == .recover
                    if action == .recoverSwitch {
                        statusMessage = "容器已恢复，当前使用 " + engine.title + "。"
                    } else if let target = action.target {
                        statusMessage = engine == target ? "已切换到 " + engine.title + "。" : "切换未完成，请查看维护记录。"
                    } else {
                        statusMessage = ""
                    }
                } else {
                    statusMessage = wineRuntimeState.message
                }
            } catch { statusMessage = error.localizedDescription }
            AppPaths.invalidateInstallationState()
            await refreshState()
        }
    }

    public let paths: AppPaths
    private let wine: WineService
    private let licenseServer: LicenseServerStore
    private let fontLinkRepair: @Sendable (URL) async throws -> Void
    private let swcliPreparation: @Sendable (URL) async throws -> Void
    private let processSnapshot: @Sendable (String, String) async -> [WineProcess]
    private let documentOpener: @Sendable (URL, URL) async throws -> Void
    private var swcliTask: Task<Void, Error>?
    private var swcliTaskID: UUID?
    private var fontPreparation: Task<Void, Error>?
    private var fontPreparationID: UUID?
    private var fontPreparationSuspended = false
    private var didRunStartup = false
    public let swcliDaemon: SWCLIDaemonStore

    public init(
        paths: AppPaths,
        licenseServer: LicenseServerStore,
        wine: WineService = .shared,
        fontLinkRepair: (@Sendable (URL) async throws -> Void)? = nil,
        swcliPreparation: (@Sendable (URL) async throws -> Void)? = nil,
        swcliDaemon: SWCLIDaemonStore? = nil,
        processSnapshot: (@Sendable (String, String) async -> [WineProcess])? = nil,
        documentOpener: (@Sendable (URL, URL) async throws -> Void)? = nil
    ) {
        self.paths = paths
        self.licenseServer = licenseServer
        self.wine = wine
        self.processSnapshot = processSnapshot ?? { bottle, runtime in
            await ProcessInventory.snapshot(bottlePath: bottle, wineRuntimePath: runtime)
        }
        self.documentOpener = documentOpener ?? { file, prefix in
            try await DocumentOpeningService(wine: wine).open(file, prefix: prefix)
        }
        self.swcliDaemon = swcliDaemon ?? SWCLIDaemonStore(service: SWCLIDaemonService(bundleURL: BuildInfo.bundleURL, paths: paths))
        self.fontLinkRepair = fontLinkRepair ?? { prefix in
            let registry = RegistryService(wine: wine)
            // Apply both values before SW starts, even if PingFang is unavailable.
            try await registry.write(RegistryService.displayAssignments(retina: AppPreferences.retinaEnabled()),
                                     prefix: prefix)
            try await registry.repairAppleFontFallbackIfNeeded(prefix: prefix)
        }
        self.swcliPreparation = swcliPreparation ?? { prefix in
            try await Task.detached {
                try PrerequisiteService.prepareSWCLI(bundleURL: BuildInfo.bundleURL, prefix: prefix)
            }.value
        }
        self.state = paths.solidWorksInstalled ? .unknown : .unavailable
    }

    public var isInstalled: Bool { paths.solidWorksInstalled }
    public var isRunning: Bool {
        switch state {
        case .running, .quitFailed: return true
        default: return false
        }
    }

    private var quitTarget: WineProcess?
    public var canForceQuitSW: Bool {
        if case .quitFailed = state { return quitTarget != nil }
        return false
    }

    public func cancelPendingSWCLIAttach() {
        pendingAttach?.cancel()
        pendingAttach = nil
        pendingAttachID = nil
    }

    /// Only the interactive Wine launch callback creates an attach request.
    /// Waiting for COM must not hold the daemon lock or block Finder/quit.
    @discardableResult
    func scheduleSWCLIAttach(enabled: Bool, waitForHost: @escaping @Sendable (URL) async throws -> Void)
        -> Task<Void, Never>? {
        cancelPendingSWCLIAttach()
        guard enabled, !swcliDaemon.isOperating else { return nil }
        let id = UUID()
        pendingAttachID = id
        let task = Task { [self] in
            defer {
                if pendingAttachID == id {
                    pendingAttachID = nil
                    pendingAttach = nil
                }
            }
            do {
                try Task.checkCancellation()
                try await waitForHost(paths.bottle)
                // An explicit Finder request gets exclusive access first.
                while isOpeningDocument {
                    try await Task.sleep(nanoseconds: 200_000_000)
                }
                try Task.checkCancellation()
                refreshWineRuntime()
                guard wineRuntimeState.allowsLaunch, !isMigratingWine, !isPerformingContainerAction,
                      !fontPreparationSuspended, state != .stopping else { return }
                swcliDaemon.start(attachOnly: true) { [self] _ in
                    await refreshState()
                    return ProcessInventory.isSolidWorksRunning(processes)
                }
            } catch {
                if !Task.isCancelled { swcliDaemon.reportAttachFailure(error.localizedDescription) }
            }
        }
        pendingAttach = task
        return task
    }

    public func startSWCLIDaemon() {
        refreshWineRuntime()
        guard isInstalled, !isPerformingContainerAction, !isOpeningDocument, !isMigratingWine, !fontPreparationSuspended,
              wineRuntimeState.allowsLaunch, state != .starting, state != .stopping else { return }
        cancelPendingSWCLIAttach()
        swcliDaemon.start { [self] observed in
            // Deploying over a disconnected but still listening backend is
            // unsafe. Existing startup preparation already deployed its files;
            // the lifecycle wrapper checks/synchronizes again before starting.
            try await ensureFontLinkPrepared()
            if observed == .stopped { try await ensureSWCLIPrepared() }
            try await licenseServer.ensureRunningIfNeeded()
            await refreshState()
            return ProcessInventory.isSolidWorksRunning(processes)
        }
    }

    /// App 启动时建立唯一的字体准备任务，自动和手动启动都等待它完成。
    public func prepareFontLinkAtAppLaunch() {
        refreshWineRuntime()
        guard wineRuntimeState.allowsLaunch else {
            statusMessage = wineRuntimeState.message + " 请打开设置 → 维护。"
            return
        }
        guard !fontPreparationSuspended, fontPreparation == nil,
              paths.bottleExists, paths.solidWorksInstalled else { return }
        let repair = fontLinkRepair
        let bottle = paths.bottle
        fontPreparationID = UUID()
        fontPreparation = Task { try await repair(bottle) }
    }

    func ensureFontLinkPrepared() async throws {
        refreshWineRuntime()
        guard wineRuntimeState.allowsLaunch else { throw runtimeError(wineRuntimeState.message) }
        guard !fontPreparationSuspended else {
            throw runtimeError("容器正在清理或重新安装，稍后再启动 SOLIDWORKS。")
        }
        prepareFontLinkAtAppLaunch()
        guard let task = fontPreparation, let id = fontPreparationID else { return }
        do {
            try await task.value
        } catch {
            // 失败的任务不能留给下一次手动启动复用；其他等待者可能仍在等同一个任务。
            if fontPreparationID == id {
                fontPreparation = nil
                fontPreparationID = nil
            }
            throw error
        }
    }

    /// 删除容器前先阻止新的字体检查，并等正在读写注册表的 Wine 进程退出。
    public func suspendFontPreparationForBottleDeletion() async {
        if let task = wineMigrationTask { await task.value }
        fontPreparationSuspended = true
        cancelPendingSWCLIAttach()
        await swcliDaemon.waitForOperation()
        // The filesystem deployment must finish before the installer removes
        // the bottle; cancellation alone cannot stop a synchronous copy safely.
        if let task = swcliTask {
            _ = try? await task.value
            swcliTask = nil
            swcliTaskID = nil
        }
        guard let task = fontPreparation else { return }
        task.cancel()
        _ = try? await task.value
        fontPreparation = nil
        fontPreparationID = nil
    }

    public func resumeFontPreparationAfterBottleDeletion() {
        fontPreparationSuspended = false
    }

    /// 打开 App 不探测进程状态：需要自动启动时才探测，其余情况等用户查看菜单或启动时再说。
    public func startup(autoLaunch: Bool) async {
        guard !didRunStartup else { return }
        didRunStartup = true
        refreshWineRuntime()
        guard wineRuntimeState.allowsLaunch else {
            statusMessage = wineRuntimeState.message + " 请打开设置 → 维护。"
            return
        }
        do {
            try await ensureFontLinkPrepared()
        } catch {
            statusMessage = "准备显示和字体设置失败：\(error.localizedDescription)"
            return
        }
        do {
            try await ensureSWCLIPrepared()
        } catch {
            statusMessage = error.localizedDescription
            return
        }
        guard autoLaunch else { return }
        await refreshState()
        if isInstalled, !isRunning { launch() }
    }

    /// 供面板等待的刷新入口。
    public func refreshNow() async {
        await refreshState()
    }

    public func launch() {
        guard !isOpeningDocument else { return }
        launchForRuntime()
    }

    private func launchForRuntime() {
        guard !wine.isInstalling(prefix: paths.bottle) else {
            statusMessage = "正在安装 SOLIDWORKS，请完成后再启动。"
            return
        }
        guard !isPerformingContainerAction, launchTask == nil,
              !isMigratingWine, !swcliDaemon.isOperating else { return }
        guard isInstalled else {
            state = .unavailable
            statusMessage = "尚未完成 SOLIDWORKS 安装。"
            return
        }
        switch state {
        case .starting, .running, .stopping, .quitFailed: return
        case .unavailable, .unknown, .stopped, .failed: break
        }
        didUpgradeWine = false
        state = .starting
        statusMessage = "正在准备启动 SOLIDWORKS…"
        launchTask = Task { [self] in
            defer { launchTask = nil }
            do {
                // stopped 也可能只是旧观测：daemon 可在两次菜单刷新之间启动隐藏实例。
                await refreshState()
                if isRunning {
                    statusMessage = "SOLIDWORKS 已在运行。"
                    return
                }
                try await ensureFontLinkPrepared()
                try await ensureSWCLIPrepared()
                // 许可服务器起不来只降级为提示，不阻断 SOLIDWORKS 启动。
                let licensingWarning: String?
                do {
                    try await licenseServer.ensureRunningIfNeeded()
                    licensingWarning = nil
                } catch {
                    licensingWarning = error.localizedDescription
                }
                // 准备和许可检查需要等待，真正启动前再确认一次，不能沿用旧的 stopped。
                await refreshState()
                if isRunning {
                    statusMessage = "SOLIDWORKS 已在运行。"
                    return
                }
                guard FileManager.default.isExecutableFile(atPath: wine.wineBinary(for: paths.bottle).path) else {
                    throw runtimeError("App 内置 Wine 运行时缺失，请重新打包。")
                }
                statusMessage = "正在启动 SOLIDWORKS（Wine \(BuildInfo.wineVersion)）…"
                wine.launchSolidWorks(
                    executable: paths.solidWorksExecutable,
                    prefix: paths.bottle,
                    onStarted: { [weak self] in
                        guard let self else { return }
                        self.state = .running
                        self.scheduleSWCLIAttach(enabled: AppPreferences.autoAttachSWCLI()) { [wine = self.wine] prefix in
                            try await DocumentOpeningService(wine: wine).waitForHost(prefix: prefix)
                        }
                        self.statusMessage = [
                            "SOLIDWORKS 正在运行。",
                            licensingWarning.map { "许可服务器未就绪：\($0)" }
                        ].compactMap { $0 }.joined(separator: " ")
                    },
                    completion: { [weak self] success, message in
                        guard let self else { return }
                        self.cancelPendingSWCLIAttach()
                        self.state = success
                            ? (self.paths.solidWorksInstalled ? .stopped : .unavailable)
                            : .failed(message)
                        self.statusMessage = message
                    }
                )
            } catch {
                state = .failed(error.localizedDescription)
                statusMessage = error.localizedDescription
            }
        }
    }

    /// Explicit Finder requests may start SW, but never initialize a missing
    /// bottle or fall back to creating another COM host on an attach failure.
    public func openDocument(_ url: URL) async throws {
        let file: URL
        do {
            file = try SolidWorksDocument.validatedURL(url)
            try checkDocumentOpenAllowed()
        } catch {
            if !isOpeningDocument { documentOpenFailureCode = (error as NSError).code }
            throw error
        }
        documentOpenFailureCode = nil
        openingDocumentName = file.lastPathComponent
        statusMessage = "正在准备打开 \(file.lastPathComponent)…"
        defer { openingDocumentName = nil }
        do {
            if let launchTask { await launchTask.value }
            try await ensureFontLinkPrepared()
            try await ensureSWCLIPrepared()
            // Finder can beat App.init's asynchronous licensing refresh on a
            // cold launch. Discover the managed service before deciding no
            // licensing preparation is needed.
            await licenseServer.refreshInstallation()
            try await licenseServer.ensureRunningIfNeeded()
            try checkDocumentOpenAllowed(allowCurrentRequest: true)
            await refreshState()
            if !isRunning, state != .starting {
                launchForRuntime()
                if let launchTask { await launchTask.value }
            }
            if case .failed(let reason) = state { throw runtimeError(reason) }
            statusMessage = "正在打开 \(file.lastPathComponent)…"
            try await documentOpener(file, paths.bottle)
            await refreshState()
            statusMessage = "已在 SOLIDWORKS 中打开 \(file.lastPathComponent)。"
        } catch {
            documentOpenFailureCode = (error as NSError).code
            statusMessage = "打开文件失败：\(error.localizedDescription)"
            throw error
        }
    }

    private func checkDocumentOpenAllowed(allowCurrentRequest: Bool = false) throws {
        guard isInstalled else { throw runtimeError("请先完成 SOLIDWORKS 安装，再重新打开文件。") }
        guard !isPerformingContainerAction, (allowCurrentRequest || !isOpeningDocument), !isMigratingWine,
              !fontPreparationSuspended, !wine.isInstalling(prefix: paths.bottle),
              !swcliDaemon.isOperating, !licenseServer.isOperating, state != .stopping else {
            throw runtimeError("安装、启动或容器维护正在执行，请完成后重新打开文件。")
        }
        refreshWineRuntime()
        guard wineRuntimeState.allowsLaunch else { throw runtimeError(wineRuntimeState.message) }
    }

    func ensureSWCLIPrepared() async throws {
        guard !fontPreparationSuspended else {
            throw runtimeError("容器正在清理或重新安装，稍后再同步 SWCLI。")
        }
        guard paths.bottleExists, paths.solidWorksInstalled else { return }
        if swcliTask == nil {
            let prepare = swcliPreparation
            let bottle = paths.bottle
            swcliTaskID = UUID()
            swcliTask = Task { try await prepare(bottle) }
        }
        guard let task = swcliTask, let id = swcliTaskID else { return }
        do {
            try await task.value
        } catch {
            if swcliTaskID == id {
                swcliTask = nil
                swcliTaskID = nil
            }
            throw error
        }
    }

    public func requestQuit() {
        guard isRunning, !isPerformingContainerAction, !isOpeningDocument, !swcliDaemon.isOperating,
              !isMigratingWine else { return }
        let hosts = processes.filter { ProcessInventory.isSolidWorksRunning([$0]) }
        guard hosts.count == 1, let target = hosts.first,
              ProcessInventory.verifiesSolidWorksHost(target, bottle: paths.bottle) else {
            quitTarget = nil
            state = .quitFailed("无法唯一确认当前容器中的 SOLIDWORKS，请刷新后重试。")
            return
        }
        cancelPendingSWCLIAttach()
        quitTarget = target
        state = .stopping
        statusMessage = "正在退出 SOLIDWORKS…"
        let daemon = SWCLIDaemonService(bundleURL: BuildInfo.bundleURL, paths: paths)
        let service = SolidWorksQuitService(
            prepare: { try await daemon.prepareForQuit() },
            requestClose: { [wine, paths] pid in
                guard ProcessInventory.verifiesSolidWorksHost(target, bottle: paths.bottle) else {
                    throw MacSWError.make("无法确认原进程，已取消关闭。", domain: "MacSW.Shutdown")
                }
                return try await wine.requestSolidWorksQuit(prefix: paths.bottle, windowsPID: pid)
            },
            stillRunning: { ProcessInventory.startIdentity(pid: target.pid) == target.startIdentity },
            sample: { [paths] in await SolidWorksQuitService.capture(target, paths: paths) }
        )
        Task {
            do { try await service.run() }
            catch {
                if state == .stopping, service.stillRunning() {
                    statusMessage = "SOLIDWORKS 退出未完成。" + error.localizedDescription
                    state = .quitFailed(statusMessage)
                }
            }
            await refreshState()
            await swcliDaemon.refresh()
        }
    }

    public func forceQuitSW(confirm: () -> Bool) {
        guard canForceQuitSW, let target = quitTarget, !isPerformingContainerAction,
              !isOpeningDocument, !isMigratingWine, !swcliDaemon.isOperating, confirm() else { return }
        do {
            try SolidWorksQuitService.force(target, bottle: paths.bottle)
            state = .stopping
            Task {
                for _ in 0..<12 {
                    try? await Task.sleep(for: .milliseconds(250))
                    await refreshState()
                    if state != .stopping { return }
                }
                state = .quitFailed("仍检测到 SOLIDWORKS，请检查进程。")
            }
        } catch {
            state = .quitFailed(error.localizedDescription)
        }
    }

    public func forceStop(confirmStoppingSolidWorks: @escaping @MainActor () -> Bool) {
        performContainerAction(confirmStoppingSolidWorks: confirmStoppingSolidWorks) { [self] _ in
            refreshWineRuntime()
            if !wineRuntimeState.allowsLaunch {
                do {
                    _ = try await WineRuntimeService.perform("stop", prefix: paths.bottle)
                    statusMessage = "已停止当前容器。"
                    await refreshState()
                } catch { statusMessage = error.localizedDescription }
                return false
            }
            let code = (try? await wine.forceStopSolidWorks(prefix: paths.bottle)) ?? -1
            // wineserver 不是 Windows 进程，taskkill 打不掉它，需要单独收尾。
            if await wine.waitWineserver(prefix: paths.bottle, seconds: 10) {
                statusMessage = code == 0 ? "已强制终止全部容器进程。" : "容器进程已收尾（taskkill 返回 \(code)）。"
            } else if (try? await wine.stopWineServerForCleanup(prefix: paths.bottle)) == true {
                statusMessage = "已强制终止全部容器进程。"
            } else {
                statusMessage = "部分进程未能停止，请查看 solidworks-stop.log。"
            }
            state = paths.solidWorksInstalled ? .stopped : .unavailable
            await refreshState()
            return false
        }
    }

    /// All exit paths share bounded cleanup. Only an explicit normal-quit
    /// confirmation may allow stopping the main CAD session; updates never do.
    public func stopContainerForAppQuit(forUpdate: Bool = false, allowMainTermination: Bool = false) async throws {
        guard !isPerformingContainerAction else { throw runtimeError("容器操作正在执行，请完成后再退出。") }
        guard !isOpeningDocument else { throw runtimeError("正在打开文件，请完成后再退出。") }
        guard !swcliDaemon.isOperating else { throw runtimeError("SWCLI 正在启动，请完成后再退出。") }
        guard !isMigratingWine else { throw runtimeError("Wine 迁移正在执行，请完成后再退出。") }
        let prefix = paths.bottle
        let runtimePath = wine.runtimeURL(for: paths.bottle).path
        cancelPendingSWCLIAttach()
        let cleanup = ContainerShutdownService(
            snapshot: { try await ProcessInventory.snapshotForUpdate(bottlePath: prefix.path, wineRuntimePath: runtimePath) },
            stopServer: { _ = try await WineRuntimeService.perform("stop", prefix: prefix) },
            signal: { process, signal in
                try await ProcessInventory.signalAuxiliary(process, signal: signal,
                                                          bottlePath: prefix.path, wineRuntimePath: runtimePath)
            }
        )
        try await cleanup.stop(protectMain: forUpdate || !allowMainTermination)
    }

    /// 重启容器：终止全部 Windows 进程并结束 wineserver；原本在跑 SOLIDWORKS 的话再拉起来。
    public func restartContainer(confirmStoppingSolidWorks: @escaping @MainActor () -> Bool) {
        performContainerAction(confirmStoppingSolidWorks: confirmStoppingSolidWorks) { [self] wasRunning in
            refreshWineRuntime()
            guard wineRuntimeState.allowsLaunch else {
                statusMessage = wineRuntimeState.message + " 请打开设置 → 维护。"
                return false
            }
            return await stopForRestart(wasRunning: wasRunning) {
                // taskkill 在没有匹配进程时也会返回非零，以服务退出和严格进程快照为准。
                _ = try await wine.forceStopSolidWorks(prefix: paths.bottle)
                if await wine.waitWineserver(prefix: paths.bottle, seconds: 15) { return true }
                return try await wine.stopWineServerForCleanup(prefix: paths.bottle)
            }
        }
    }

    func stopForRestart(
        wasRunning: Bool,
        snapshot: (String, String) async throws -> [WineProcess] = ProcessInventory.snapshotForUpdate,
        stop: () async throws -> Bool
    ) async -> Bool {
        if wasRunning { state = .stopping }
        do {
            guard try await stop() else {
                throw runtimeError("未能停止 Wine 服务，请查看 clean-install-wineserver.log。")
            }
            let remaining = try await snapshot(paths.bottle.path, wine.runtimeURL(for: paths.bottle).path)
            guard remaining.isEmpty else {
                throw runtimeError("仍有容器进程在运行：" + remaining.map { "\($0.name)（\($0.pid)）" }.joined(separator: "、"))
            }
        } catch {
            statusMessage = "容器重启失败：" + error.localizedDescription
            state = .failed(statusMessage)
            await refreshState()
            return false
        }
        // 忽略停止期间尚未返回的旧快照，避免将已退出的会话重新标成 running。
        appliedSnapshot = snapshotRequest
        processes = []
        state = paths.solidWorksInstalled ? .stopped : .unavailable
        statusMessage = wasRunning ? "容器已重启，正在重新拉起 SOLIDWORKS。" : "容器已完全停止，下次启动等于冷启动。"
        return wasRunning
    }

    @discardableResult
    func performContainerAction(
        snapshot: @escaping (String, String) async throws -> [WineProcess] = ProcessInventory.snapshotForUpdate,
        confirmStoppingSolidWorks: @escaping @MainActor () -> Bool,
        operation: @escaping @MainActor (Bool) async -> Bool
    ) -> Task<Void, Never>? {
        guard !isPerformingContainerAction, !fontPreparationSuspended, canPerformContainerAction else { return nil }
        isPerformingContainerAction = true
        fontPreparationSuspended = true
        licenseServer.runtimeMaintenanceSuspended = true
        return Task {
            var shouldRelaunch = false
            defer {
                licenseServer.runtimeMaintenanceSuspended = false
                fontPreparationSuspended = false
                isPerformingContainerAction = false
                if shouldRelaunch { launch() }
            }
            if let task = fontPreparation { _ = try? await task.value }
            if let task = swcliTask { _ = try? await task.value }
            let observed: [WineProcess]
            do {
                observed = try await snapshot(paths.bottle.path, wine.runtimeURL(for: paths.bottle).path)
            } catch {
                statusMessage = "无法确认当前容器的进程状态，请重试。"
                return
            }
            guard canPerformContainerAction else { return }
            let wasRunning = ProcessInventory.isSolidWorksRunning(observed)
            guard !wasRunning || confirmStoppingSolidWorks() else { return }
            guard canPerformContainerAction else { return }
            cancelPendingSWCLIAttach()
            shouldRelaunch = await operation(wasRunning)
        }
    }

    private var canPerformContainerAction: Bool {
        state != .stopping && !isOpeningDocument && !isMigratingWine && !swcliDaemon.isOperating && !licenseServer.isOperating &&
            launchTask == nil && pendingWineTool == nil && !wine.isInstalling(prefix: paths.bottle)
    }

    /// Wine 的窗口不是瞬间弹出的：点下去立刻变灰转菊花，撑过这段空窗就收回，
    /// 不去猜进程有没有起来（猜错会一直转）。真实证据是下面 1 秒刷新的容器进程表。
    public func openWineTool(_ name: String) {
        guard !wine.isInstalling(prefix: paths.bottle) else {
            statusMessage = "正在安装 SOLIDWORKS，请完成后再打开 Wine 工具。"
            return
        }
        guard !isPerformingContainerAction, !isOpeningDocument, !isMigratingWine, pendingWineTool == nil else { return }
        pendingWineTool = name
        if name == "cmd" {
            statusMessage = "正在打开 macOS 终端并启动 CMD…"
            Task {
                do {
                    try await wine.launchCommandPromptInTerminal(prefix: paths.bottle)
                    statusMessage = "已在 macOS 终端打开 CMD。"
                } catch {
                    statusMessage = error.localizedDescription
                }
                pendingWineTool = nil
            }
            return
        }
        statusMessage = "正在启动 \(name)…Wine 冷启动需要几秒。"
        do {
            try wine.launchTool(name, prefix: paths.bottle)
        } catch {
            pendingWineTool = nil
            statusMessage = error.localizedDescription
            return
        }
        let tool = name
        Task {
            try? await Task.sleep(nanoseconds: 3_500_000_000)
            guard pendingWineTool == tool else { return }
            pendingWineTool = nil
            statusMessage = "\(tool) 已交给 Wine 启动；窗口还没出现的话，稍等一两秒看下面的容器进程表。"
        }
    }

    private var snapshotRequest = 0
    private var appliedSnapshot = 0

    private func refreshState() async {
        // A menu poll can finish after a newer launch or shutdown observation.
        // Keep a completed result usable while a newer request is still in flight.
        snapshotRequest += 1
        let request = snapshotRequest
        let snapshot = await processSnapshot(paths.bottle.path, wine.runtimeURL(for: paths.bottle).path)
        guard request > appliedSnapshot else { return }
        appliedSnapshot = request
        if snapshot != processes { processes = snapshot }
        apply(observingRunning: ProcessInventory.isSolidWorksRunning(snapshot))
    }

    /// 进程表是唯一证据，但 `starting/stopping/failed` 是用户刚点出来的意图，
    /// 合并规则在 `SolidWorksRuntimeState.applying` 里。
    private func apply(observingRunning running: Bool) {
        if let target = quitTarget, !processes.contains(where: {
            $0.pid == target.pid && $0.startIdentity == target.startIdentity
        }) {
            quitTarget = nil
            if state == .stopping || isRunning {
                statusMessage = "原 SOLIDWORKS 会话已退出。"
                if running { state = .running }
            }
        }
        let next = state.applying(observedRunning: running, installed: paths.solidWorksInstalled)
        if next != state { state = next }
    }

    private func runtimeError(_ message: String) -> NSError {
        MacSWError.make(message, domain: "MacSW.RuntimeStore")
    }
}
