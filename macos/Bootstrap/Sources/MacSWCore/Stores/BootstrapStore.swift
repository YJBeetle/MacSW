import Combine
import Foundation

public extension Notification.Name {
    static let macSWInstallationCompleted = Notification.Name("MacSWInstallationCompleted")
}

@MainActor
public final class BootstrapStore: ObservableObject {
    @Published public private(set) var selectedMedia: URL?
    @Published public private(set) var resolvedMedia: ResolvedMedia?
    @Published public var cleanInstall = false
    @Published public var installationEngine: WineEngine
    @Published public var silentInstall = true
    @Published public var serialSolidWorks = ""
    @Published public var serialSimulation = ""
    @Published public var serialMotion = ""
    @Published public var serialMBD = ""
    @Published public var selectedLanguage: SolidWorksLanguage?
    @Published public var licenseMode: BootstrapLicenseMode = .unconfigured
    @Published public var licenseServerAddress = ""
    /// 只能通过 `chooseFlexNetDirectory` 改：赋值必须伴随结构校验，否则许可步骤会拿到一个没检查过的路径。
    @Published public private(set) var flexNetDirectory: URL?
    @Published public private(set) var flexNetCandidates: [URL] = []
    @Published public private(set) var flexNetCheck: FlexNetPackageCheck = .empty
    @Published public private(set) var availableLanguages: [SolidWorksLanguage] = []
    @Published public private(set) var serialSources: [InstallSerialField: URL] = [:]
    @Published public private(set) var ambiguousSerialFields: [InstallSerialField] = []
    @Published public private(set) var isInspectingMedia = false
    @Published public private(set) var mediaScanSummary: String?
    @Published public private(set) var state: InstallationState = .idle
    @Published public private(set) var installationStartedAt: ContinuousClock.Instant?
    @Published public private(set) var installationEndedAt: ContinuousClock.Instant?
    @Published public private(set) var stepStatuses: [InstallationStep: InstallationStepStatus] = [:]
    @Published public private(set) var stepDetails: [InstallationStep: String] = [:]
    @Published public private(set) var statusMessage = "选择官方安装介质后即可开始。"

    public let paths: AppPaths
    private let wine: WineService
    private let prerequisites: PrerequisiteService
    private let registry: RegistryService
    private let iso: IsoService
    private let licensing: LicenseServerStore
    private let runtime: RuntimeStore?
    private var installationTask: Task<Void, Never>?
    var installationGeneration: UUID?
    private var inspectionTask: Task<Void, Never>?
    private var inspectionGeneration: UUID?
    private var flexNetCheckTask: Task<Void, Never>?
    private var autoDiscoveredSerials = InstallSerials()

    public init(
        paths: AppPaths,
        wine: WineService = .shared,
        prerequisites: PrerequisiteService = .shared,
        registry: RegistryService? = nil,
        iso: IsoService = .shared,
        licensing: LicenseServerStore? = nil,
        runtime: RuntimeStore? = nil
    ) {
        self.paths = paths
        self.installationEngine = WineEngine.availableForInstallation().first ?? .rosetta
        self.wine = wine
        self.prerequisites = prerequisites
        self.registry = registry ?? RegistryService(wine: wine)
        self.iso = iso
        self.licensing = licensing ?? LicenseServerStore(paths: paths)
        self.runtime = runtime
    }

    public var serials: InstallSerials {
        get {
            InstallSerials(values: [
                .solidWorks: serialSolidWorks,
                .simulation: serialSimulation,
                .motion: serialMotion,
                .mbd: serialMBD
            ])
        }
        set {
            serialSolidWorks = newValue[.solidWorks]
            serialSimulation = newValue[.simulation]
            serialMotion = newValue[.motion]
            serialMBD = newValue[.mbd]
        }
    }

    public var installationEngines: [WineEngine] {
        let available = WineEngine.availableForInstallation()
        guard paths.bottleExists else { return available }
        let engine = WineEngine.selected(prefix: paths.bottle)
        return available.filter { $0 == engine }
    }

    public var selectedInstallationEngine: WineEngine? {
        let engines = installationEngines
        return engines.contains(installationEngine) ? installationEngine : engines.first
    }

    public var canStart: Bool {
        selectedInstallationEngine != nil
            && resolvedMedia != nil
            && !state.isActive
            && runtime?.isPerformingContainerAction != true
            && !isInspectingMedia
            && serialsReady
            && licenseRequest != nil
    }

    public var startHint: String? {
        if selectedInstallationEngine == nil {
            if WineEngine.isFEXOnly(), paths.bottleExists {
                return WineRuntimeService.State.requiresFEXMigration.message
            }
            return "当前 App 没有可用于安装的运行时。"
        }
        let invalid = serials.invalidFields()
        if silentInstall, !invalid.isEmpty { return "\(invalid.map(\.title).joined(separator: "、")) 需要六组四字符。" }
        if silentInstall, !serials.isComplete { return "静默安装必须至少提供 SOLIDWORKS 序列号。" }
        return licenseMissingInput
    }

    public var serialFieldNeedingAttention: InstallSerialField? {
        guard resolvedMedia != nil, !isInspectingMedia, silentInstall else { return nil }
        if !serials.isComplete { return .solidWorks }
        return serials.invalidFields().first ?? ambiguousSerialFields.first { serials.normalized($0).isEmpty }
    }

    public var licenseInputNeedsAttention: Bool {
        resolvedMedia != nil && !isInspectingMedia && flexNetCheck != .checking && licenseMissingInput != nil
    }

    public var processedStepCount: Int {
        stepStatuses.values.filter { [.completed, .warning, .skipped].contains($0) }.count
    }

    public var currentStep: InstallationStep? {
        InstallationStep.allCases.first { stepStatuses[$0] == .running }
    }

    public func installationElapsed(at now: ContinuousClock.Instant = .now) -> Duration? {
        installationStartedAt?.duration(to: installationEndedAt ?? now)
    }

    /// 交互安装的序列号由官方向导询问，这里不参与校验。
    private var serialsReady: Bool {
        !silentInstall || (serials.isComplete && serials.invalidFields().isEmpty)
    }

    private var licenseMissingInput: String? {
        if let message = licenseMode.missingInputMessage(
            address: licenseServerAddress, flexNetSource: flexNetDirectory
        ) { return message }
        guard licenseMode == .managedFlexNet else { return nil }
        switch flexNetCheck {
        case .checking: return "正在校验 FlexNet 目录…"
        case .rejected(let reason): return reason
        default: return nil
        }
    }

    /// 选定 FlexNet 目录（自动识别或用户手选）后立即校验结构，不等开装才报错。
    public func chooseFlexNetDirectory(_ url: URL?) {
        flexNetDirectory = url
        validateFlexNetPackage()
    }

    private func validateFlexNetPackage() {
        flexNetCheckTask?.cancel()
        guard let url = flexNetDirectory else {
            flexNetCheck = .empty
            return
        }
        flexNetCheck = .checking
        let licensing = self.licensing
        flexNetCheckTask = Task { [weak self] in
            let check = await licensing.checkedPackage(at: url)
            guard let self, !Task.isCancelled, self.flexNetDirectory?.path == url.path else { return }
            self.flexNetCheck = check
        }
    }

    /// 单选解析出的唯一许可动作；nil 表示当前模式的输入还不可用。
    private var licenseRequest: LicenseRequest? {
        guard licenseMissingInput == nil else { return nil }
        switch licenseMode {
        case .unconfigured: return .skip
        case .remoteServer:
            return .address(licenseServerAddress.trimmingCharacters(in: .whitespacesAndNewlines))
        case .managedFlexNet:
            guard let flexNetDirectory else { return nil }
            return .managedFlexNet(flexNetDirectory)
        }
    }

    private enum LicenseRequest {
        case skip
        case address(String)
        case managedFlexNet(URL)
    }

    public var showsCleanInstall: Bool {
        paths.bottleExists || WineRuntimeService.status(prefix: paths.bottle) == .interruptedClean
    }

    /// 只做纯目录判断与附属文件扫描：不挂载 ISO，也不起任何子进程。
    public func selectMedia(_ url: URL) {
        resetMediaInspection()
        mediaScanSummary = nil
        clearPreviousAutoDiscoveredSerials()
        guard url.isFileURL else {
            statusMessage = "只能选择本机上的 ISO 文件、setup.exe 或目录。"
            return
        }
        guard let resolved = InstallationMediaResolver.resolve(url) else {
            resolvedMedia = nil
            selectedMedia = nil
            availableLanguages = []
            selectedLanguage = nil
            flexNetCandidates = []
            statusMessage = "找不到安装介质：请在其中提供 setup.exe 或 .iso（可在所选目录的一级子目录内）。"
            return
        }
        resolvedMedia = resolved
        selectedMedia = resolved.displayURL
        serialSources = [:]
        ambiguousSerialFields = []
        flexNetCandidates = []
        chooseFlexNetDirectory(nil)
        availableLanguages = LanguageCatalog.official
        if selectedLanguage == nil {
            selectedLanguage = LanguageCatalog.autoSelection(from: LanguageCatalog.official)
        }
        statusMessage = resolved.isIso
            ? "已识别 ISO 介质：\(resolved.displayURL.lastPathComponent)"
            : "已识别介质目录：\(resolved.displayURL.lastPathComponent)"
        inspectAttachments(in: resolved)
    }

    private func inspectAttachments(in media: ResolvedMedia) {
        isInspectingMedia = true
        let generation = UUID()
        inspectionGeneration = generation
        let root = media.attachmentDirectory
        inspectionTask = Task { [weak self] in
            guard let self else { return }
            let result = await Task.detached {
                (
                    SerialDiscoveryService.discover(in: [root]),
                    FlexNetLocator.discover(in: root)
                )
            }.value
            guard !Task.isCancelled,
                  self.inspectionGeneration == generation,
                  self.resolvedMedia == media else { return }
            self.isInspectingMedia = false
            self.inspectionTask = nil
            self.apply(discovery: result.0, flexNet: result.1)
        }
    }

    private func resetMediaInspection() {
        inspectionTask?.cancel()
        inspectionTask = nil
        inspectionGeneration = nil
        isInspectingMedia = false
    }

    private func clearPreviousAutoDiscoveredSerials() {
        var current = serials
        for field in InstallSerialField.allCases {
            let previous = autoDiscoveredSerials[field]
            guard !InstallSerials.normalized(previous).isEmpty,
                  InstallSerials.normalized(current[field]) == InstallSerials.normalized(previous) else { continue }
            current[field] = ""
        }
        serials = current
        autoDiscoveredSerials = InstallSerials()
    }

    private func apply(discovery: SerialDiscoveryResult, flexNet: [URL]) {
        var merged = serials
        let accepted = merged.mergeMissing(from: discovery.serials)
        serials = merged
        autoDiscoveredSerials = accepted
        serialSources = discovery.sources.filter {
            !InstallSerials.normalized(accepted[$0.key]).isEmpty
        }
        ambiguousSerialFields = discovery.ambiguousFields

        let matched = InstallSerialField.allCases.filter { !discovery.serials[$0].isEmpty }
        var summary = [
            "序列号：识别 \(matched.count) 项、冲突 \(discovery.ambiguousFields.count) 项",
            "FlexNet：\(flexNet.count) 个候选"
        ]
        if discovery.scanTruncated {
            summary.append("仅扫描前 \(SerialDiscoveryService.maximumCandidateFiles) 个文本文件")
        }
        flexNetCandidates = flexNet
        if flexNetDirectory == nil, flexNet.count == 1 { chooseFlexNetDirectory(flexNet[0]) }
        if flexNet.count == 1, licenseMode == .unconfigured { licenseMode = .managedFlexNet }
        mediaScanSummary = summary.joined(separator: " · ")
    }

    public func start() {
        guard canStart,
              installationTask == nil,
              let selectedMedia,
              let resolvedMedia,
              let engine = selectedInstallationEngine,
              let license = licenseRequest else { return }
        let request = InstallRequest(
            cleanInstall: cleanInstall,
            engine: engine,
            serials: serials,
            language: selectedLanguage,
            silent: silentInstall,
            license: license
        )
        let generation = UUID()
        installationGeneration = generation
        installationStartedAt = .now
        installationEndedAt = nil
        state = .preparing
        installationTask = Task {
            await runInstallation(
                selectedMedia: selectedMedia,
                resolved: resolvedMedia,
                request: request,
                generation: generation
            )
        }
    }

    public func cancel() {
        guard state.isActive else { return }
        state = .cancelling
        statusMessage = "正在停止本次安装…"
        installationTask?.cancel()
    }

    /// 安装窗口会复用。成功后清除上次授权输入及破坏性选项，失败重试仍保留表单。
    func clearCompletedInstallationInputs() {
        resetMediaInspection()
        serials = InstallSerials()
        autoDiscoveredSerials = InstallSerials()
        serialSources = [:]
        ambiguousSerialFields = []
        mediaScanSummary = nil
        licenseMode = .unconfigured
        licenseServerAddress = ""
        chooseFlexNetDirectory(nil)
        flexNetCandidates = []
        cleanInstall = false
    }

    public func resetAfterFailure() {
        guard !state.isActive else { return }
        state = .idle
        installationStartedAt = nil
        installationEndedAt = nil
        stepStatuses = [:]
        stepDetails = [:]
        statusMessage = "可以调整选项后重新开始。"
    }

    /// 界面入口：清理失败必须当场说出来，按钮点下去没反应比报错更糟。
    public func requestCleanupOfIncompleteInstallation() {
        Task {
            do { try await cleanIncompleteInstallation() }
            catch { statusMessage = "清理失败：\(error.localizedDescription)" }
        }
    }

    // Finder may recreate .DS_Store between recursive removal and rmdir.
    // Never repeat a recursive removal on a directory that has changed.
    static func removeFinderRemainder(_ directory: URL) throws {
        guard WineRuntimeService.onlyFinderMetadata(directory) else {
            throw MacSWError.make("容器目录仍有其他文件，已停止清理。", domain: "MacSW.Bootstrap")
        }
        let file = directory.appendingPathComponent(".DS_Store")
        if unlink(file.path) != 0 && errno != ENOENT { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        if rmdir(directory.path) != 0 && errno != ENOENT { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
    }

    private func removeIdleBottle(cleanReinstall: Bool = false, inputs: [URL] = []) async throws {
        try await BottleDeletionGuard.withIdleBottle(prefix: paths.bottle, inputs: inputs, snapshot: {
            try await ProcessInventory.snapshotForUpdate(bottlePath: paths.bottle.path,
                wineRuntimePath: wine.runtimeURL(for: paths.bottle).path)
        }) {
            let state = WineRuntimeService.status(prefix: paths.bottle)
            guard cleanReinstall || (canCleanIncompleteInstallation && state != .interruptedClean),
                  runtime?.isMigratingWine != true,
                  ![.recovery, .switchRecovery, .invalid, .requiresFEXMigration, .missingFEX].contains(state),
                  (WineEngine.selected(prefix: paths.bottle) == .rosetta || state == .installingFEX
                   || (cleanReinstall && [.ready, .upgrade, .interruptedClean].contains(state))) else {
                throw bootstrapError("请先在设置 → 维护中检查容器状态。")
            }
            if state == .interruptedClean {
                try Self.removeFinderRemainder(paths.bottle)
            } else {
                do { try FileManager.default.removeItem(at: paths.bottle) }
                catch {
                    guard WineRuntimeService.onlyFinderMetadata(paths.bottle) else { throw error }
                    try Self.removeFinderRemainder(paths.bottle)
                }
            }
        }
        let receipt = WineRuntimeService.root(prefix: paths.bottle).appendingPathComponent("receipt.json")
        if FileManager.default.fileExists(atPath: receipt.path) {
            _ = try await WineRuntimeService.perform("reset-after-removal", prefix: paths.bottle)
        }
    }

    // A failed repair leaves a pending runtime just like a fresh install.
    // Only explicit clean reinstallation may discard a previously complete bottle.
    public var canCleanIncompleteInstallation: Bool {
        !FileManager.default.fileExists(atPath: installationReceipt.path)
    }

    public func cleanIncompleteInstallation() async throws {
        guard canCleanIncompleteInstallation else {
            throw bootstrapError("容器内已有安装记录。请重试安装，或先备份文件再选择全新安装。")
        }
        guard paths.bottle.standardizedFileURL == paths.appSupportDirectory.appendingPathComponent("bottle").standardizedFileURL else {
            throw bootstrapError("容器路径异常，拒绝清理。")
        }
        guard !state.isActive else { throw bootstrapError("安装仍在运行。") }
        guard runtime?.isPerformingContainerAction != true else {
            throw bootstrapError("容器操作正在进行，请稍后重试。")
        }
        await runtime?.suspendFontPreparationForBottleDeletion()
        defer { runtime?.resumeFontPreparationAfterBottleDeletion() }
        if paths.bottleExists {
            try await stopContainerBeforeDeletion()
            try await removeIdleBottle()
        } else {
            _ = try await WineRuntimeService.perform("reset-after-removal", prefix: paths.bottle)
        }
        try? FileManager.default.removeItem(at: installationReceipt)
        AppPaths.invalidateInstallationState()
        statusMessage = "不完整安装已清理。"
    }

    /// wineserver 退出不代表所有宿主侧 Wine 客户进程都消失：脱离旧 server 的
    /// lmgrd.exe 仍可能持有待删除容器的路径。删除前以进程表做最后一道检查。
    private func stopContainerBeforeDeletion() async throws {
        guard try await wine.stopWineServerForCleanup(prefix: paths.bottle) else {
            throw bootstrapError("未能停止 Wine 容器，已取消删除。")
        }
        var remaining: [WineProcess] = []
        for attempt in 0..<5 {
            try Task.checkCancellation()
            remaining = try await ProcessInventory.snapshotForUpdate(
                bottlePath: paths.bottle.path,
                wineRuntimePath: wine.runtimeURL(for: paths.bottle).path
            )
            if remaining.isEmpty { return }
            if attempt < 4 { try await Task.sleep(nanoseconds: 500_000_000) }
        }
        let examples = remaining.prefix(5).map { "\($0.name) (PID \($0.pid))" }.joined(separator: "、")
        let suffix = remaining.count > 5 ? " 等 \(remaining.count) 个进程" : ""
        throw bootstrapError("容器仍有进程：\(examples)\(suffix)。已取消删除，请先确认并终止这些进程。")
    }

    private func runInstallation(
        selectedMedia: URL,
        resolved: ResolvedMedia,
        request: InstallRequest,
        generation: UUID
    ) async {
        defer { installationEndedAt = .now }
        let runtimeState = WineRuntimeService.status(prefix: paths.bottle)
        guard runtime?.isPerformingContainerAction != true,
              runtime?.pendingWineTool == nil, runtime?.state != .starting,
              runtime?.isMigratingWine != true,
              runtimeState != .requiresFEXMigration, runtimeState != .missingFEX,
              runtimeState != .recovery, runtimeState != .switchRecovery, runtimeState != .invalid,
              ![.upgrade, .interruptedClean].contains(runtimeState) || request.cleanInstall,
              !paths.bottleExists || WineEngine.selected(prefix: paths.bottle) == request.engine,
              !paths.bottleExists || request.engine != .fex || [.ready, .installingFEX, .upgrade, .interruptedClean].contains(runtimeState),
              runtime?.isRunning != true, runtime?.isWaitingForSWCLI != true else {
            statusMessage = runtime?.isPerformingContainerAction == true
                ? "容器操作正在进行，请稍后重试。"
                : "请先在设置 → 维护中完成 Wine 升级或恢复，再安装。"
            state = .failed(statusMessage)
            installationTask = nil
            installationGeneration = nil
            return
        }
        wine.setInstalling(true, prefix: paths.bottle)
        defer { wine.setInstalling(false, prefix: paths.bottle) }
        stepStatuses = [:]
        stepDetails = [:]
        report(.media, .running, "正在校验官方安装介质…")
        statusMessage = "正在校验安装介质…"
        var mountedByApp: MountedMedia?
        var desktopRedirections: [PrerequisiteService.DesktopRedirection] = []
        var suspendedFontPreparation = false
        defer {
            if suspendedFontPreparation { runtime?.resumeFontPreparationAfterBottleDeletion() }
            if !desktopRedirections.isEmpty {
                do { try prerequisites.restoreDesktopFolders(prefix: paths.bottle, to: desktopRedirections) }
                catch { statusMessage += " 桌面映射恢复失败：\(error.localizedDescription)" }
            }
            if let mountedByApp {
                let code = iso.unmount(mountedByApp)
                if code != 0 {
                    statusMessage += " 安装镜像未能自动弹出（\(code)），请在访达中推出“\(mountedByApp.mountPoint.lastPathComponent)”。"
                }
            }
            if installationGeneration == generation {
                installationTask = nil
                installationGeneration = nil
            }
        }

        do {
            let media: URL
            switch resolved {
            case .iso(let url):
                let mounted = try await iso.mount(url)
                mountedByApp = mounted
                media = mounted.mountPoint
            case .directory(let url, _):
                media = url
            }
            try Task.checkCancellation()

            let missing = InstallationMedia.missingComponents(in: media, language: request.language)
            guard missing.isEmpty else {
                throw bootstrapError("介质缺少必需组件：\(missing.map(\.label).joined(separator: "、"))。")
            }
            report(.media, .completed, "官方 MSI、前置库与 Toolbox 齐备")
            // 重新安装前先放开托管服务器占着的目录，否则 FlexNet 那一步会在移动时失败。
            // 未确认停止时避免继续覆盖正在使用的安装目录。
            try await licensing.stopIfRunning()
            let installerMSI = media.appendingPathComponent(SilentInstallerPlan.coreMSIRelativePath)

            let repair = request.engine == .fex && !request.cleanInstall && paths.solidWorksInstalled
            if request.cleanInstall, runtimeState == .interruptedClean, !paths.bottleExists {
                // A previous cleanup already deleted the bottle. Reset only
                // its receipt. Python rechecks absence under launch.lock.
                _ = try await WineRuntimeService.perform("reset-after-removal", prefix: paths.bottle)
                try? FileManager.default.removeItem(at: installationReceipt)
                AppPaths.invalidateInstallationState()
            } else if request.cleanInstall, paths.bottleExists {
                var inputs = [selectedMedia, media]
                if case .managedFlexNet(let source) = request.license { inputs.append(source) }
                try BottleDeletionGuard.validate(prefix: paths.bottle, inputs: inputs)
                suspendedFontPreparation = true
                await runtime?.suspendFontPreparationForBottleDeletion()
                try await stopContainerBeforeDeletion()
                try Task.checkCancellation()
                try await removeIdleBottle(cleanReinstall: true, inputs: inputs)
                try? FileManager.default.removeItem(at: installationReceipt)
                AppPaths.invalidateInstallationState()
            }
            try Task.checkCancellation()

            state = .installing(.environment)
            report(.environment, .running, "正在准备 Wine 容器与托管 COM 运行时…")
            if request.engine == .fex {
                _ = try await WineRuntimeService.perform("begin-fex-install", prefix: paths.bottle)
            }
            let wineboot = wine.makeProcess(arguments: ["wineboot", "-u"], prefix: paths.bottle)
            if request.engine == .fex {
                // Prefer the patched bundled Wineboot when initializing an empty drive_c.
                wineboot.arguments = [
                    wine.runtimeURL(for: paths.bottle).appendingPathComponent("lib/wine/aarch64-windows/wineboot.exe").path, repair ? "-u" : "--init"
                ]
                // COM prerequisites below install the pinned Mono MSI. Wine must
                // not pause this command for add-on downloads.
                wineboot.environment?["WINEDLLOVERRIDES", default: ""] += ";mscoree,mshtml="
            }
            let bootCode = try await wine.runCancellable(
                wineboot,
                log: paths.logs.appendingPathComponent("wineboot.log")
            )
            if let failure = Self.winebootFailure(reason: wineboot.terminationReason, status: bootCode) {
                throw bootstrapError(failure)
            }
            if request.engine == .fex {
                _ = try await WineRuntimeService.perform("prepare-fex-install", prefix: paths.bottle)
            }
            try prerequisites.prepareShortNameAliases(prefix: paths.bottle)
            desktopRedirections = try prerequisites.redirectDesktopFolders(prefix: paths.bottle)
            try await prerequisites.configureMono(prefix: paths.bottle)
            try prerequisites.prepareManagedCOMRegistration(prefix: paths.bottle)
            try prerequisites.prepareManagedCOMDependencies(prefix: paths.bottle)
            try prerequisites.prepareSWCLI(prefix: paths.bottle)
            let installationFontStatus = try await registry.configureInstallationEnvironment(prefix: paths.bottle)
            let environmentSummary = "Mono、RegAsm、stdole、SWCLI 与 SOLIDWORKS 兼容设置已就绪"
            switch installationFontStatus {
            case .enabled:
                report(.environment, .completed, environmentSummary)
            case .notDetected:
                report(
                    .environment,
                    .completed,
                    "\(environmentSummary)；未检测到可用的系统苹方，中文字体可能显示不完整"
                )
            case .existingLinksUnreadable:
                report(
                    .environment,
                    .completed,
                    "\(environmentSummary)；无法安全读取现有 Tahoma 字体链接，未改写字体设置"
                )
            }

            state = .installing(.vcRuntime)
            report(.vcRuntime, .running, "正在静默安装官方 VC++ x64 运行库…")
            try await prerequisites.installVC(media: media, prefix: paths.bottle)
            report(.vcRuntime, .completed, "VC++ 运行库已校验")

            state = .installing(.loginManager)
            report(.loginManager, .running, "正在静默安装 SOLIDWORKS Login Manager…")
            try await prerequisites.installLoginManager(media: media, prefix: paths.bottle)
            let missingLoginManager = await registry.missingCOMRegistrations(
                at: "HKCR\\CLSID\\\(InstallerDiagnostics.loginManagerCLSID)\\InprocServer32",
                requires: InstallerDiagnostics.loginManagerRequirements,
                prefix: paths.bottle
            )
            guard missingLoginManager.isEmpty else {
                throw bootstrapError("Login Manager 托管 COM 注册缺少 \(missingLoginManager.joined(separator: "、"))。")
            }
            report(.loginManager, .completed, "托管 COM 注册已校验")

            state = .installing(.installer)
            let msiLog = paths.logs.appendingPathComponent("install_msi.log")
            let installerArguments: [String]
            if request.silent {
                report(.installer, .running, "正在静默部署 SOLIDWORKS 主体，请勿关闭本窗口…")
                installerArguments = SilentInstallerPlan.coreInstallArguments(
                    msi: installerMSI, log: msiLog, serials: request.serials, repair: repair
                )
            } else {
                // 组件选择与序列号都由官方向导接管，这里不预写任何注册表。
                report(.installer, .running, "官方安装窗口已打开，请在其中完成选择…")
                installerArguments = SilentInstallerPlan.interactiveInstallArguments(
                    msi: installerMSI, log: msiLog
                )
            }
            let installerCode = try await wine.runMSIExec(
                arguments: installerArguments,
                prefix: paths.bottle,
                log: paths.logs.appendingPathComponent("installer-wine.log")
            )
            if WineService.isCancelledInstallerStatus(installerCode) { throw CancellationError() }
            guard WineService.isSuccessfulInstallerStatus(installerCode) else {
                // 失败日志可能有几十 MB，读取与正则在后台做，别把界面钉在主线程上。
                let detail = await Task.detached(priority: .utility) { InstallerDiagnostics.failureDetail(log: msiLog) }.value
                throw bootstrapError("SOLIDWORKS 安装失败（进程退出码 \(installerCode)）。\(detail)")
            }
            if await wine.waitWineserver(prefix: paths.bottle, seconds: 30) {
                report(.installer, .completed, request.silent
                    ? "官方 MSI 已静默完成（退出码 \(installerCode)）"
                    : "官方安装向导已完成（退出码 \(installerCode)）")
            } else {
                guard try await wine.stopWineServerForCleanup(prefix: paths.bottle) else {
                    throw bootstrapError("安装器遗留进程未能停止，容器仍处于锁定状态。")
                }
                report(.installer, .completed, "官方 MSI 已完成，已收敛遗留的 Wine 辅助进程")
            }
            try Task.checkCancellation()

            AppPaths.invalidateInstallationState()
            guard paths.solidWorksInstalled else {
                throw bootstrapError("安装器已退出，但未找到 SOLIDWORKS 主程序。")
            }

            state = .installing(.language)
            if let language = request.language {
                report(.language, .running, "正在安装 \(language.displayName) 语言资源…")
                try await prerequisites.installLanguage(media: media, language: language, prefix: paths.bottle)
                report(.language, .completed, "\(language.displayName) 语言资源已就位")
            } else {
                report(.language, .skipped, "未选择语言资源，使用介质默认英文界面")
            }

            state = .installing(.wpfThemes)
            report(.wpfThemes, .running, "正在从微软安装包提取五个主题库…")
            try await prerequisites.installThemes(
                media: media,
                prefix: paths.bottle,
                target: paths.solidWorksExecutable.deletingLastPathComponent()
            )
            report(.wpfThemes, .completed, "五个 WPF 主题库已补齐")

            state = .installing(.toolbox)
            report(.toolbox, .running, "正在核对 Toolbox 标准件和索引，必要时用官方工具部署…")
            let toolboxParts = try await ToolboxService(wine: wine).install(media: media, paths: paths, repair: repair)
            report(.toolbox, .completed, "官方索引与所选标准件已校验（\(toolboxParts) 个零件模型）")

            state = .installing(.licensing)
            switch request.license {
            case .skip:
                report(.licensing, .skipped, "按许可方式选择跳过")
            case .address(let address):
                report(.licensing, .running, "正在写入许可服务器地址…")
                try await licensing.configureDuringInstallation(address: address, flexNetSource: nil)
                report(.licensing, .completed, "许可服务器地址已写入容器")
            case .managedFlexNet(let source):
                report(.licensing, .running, "正在把 FlexNet 服务器装进容器…")
                try await licensing.configureDuringInstallation(address: "", flexNetSource: source)
                report(.licensing, .completed, "托管 FlexNet 已部署到 \(AppPaths.managedFlexNetWindowsPath) 并启动")
            }

            state = .installing(.validation)
            report(.validation, .running, "正在验证主程序、COM 注册与主题库…")
            try await validateInstalledRuntime()
            _ = try await WineRuntimeService.perform(request.engine == .fex ? "finish-fex-install" : "baseline",
                                                     prefix: paths.bottle)
            try SolidWorksResourceMonitorService().applyInstallationDefault(paths: paths)
            try writeInstallationReceipt()
            report(.validation, .completed, "主程序、SldWorks.Application COM 注册与主题库校验通过")
            clearCompletedInstallationInputs()
            state = .completed
            statusMessage = "安装成功。"
            if suspendedFontPreparation {
                runtime?.resumeFontPreparationAfterBottleDeletion()
                suspendedFontPreparation = false
            }
            NotificationCenter.default.post(name: .macSWInstallationCompleted, object: nil)
        } catch is CancellationError {
            statusMessage = "正在终止容器内的安装进程…"
            let settled = await terminateCancelledInstallation()
            if let running = stepStatuses.first(where: { $0.value == .running })?.key {
                report(running, .cancelled, "用户终止了本次安装")
            }
            state = .cancelled
            statusMessage = settled
                ? "安装已中断；未写入完成标记。可以重新开始或清理不完整安装。"
                : "安装已中断，但容器内仍有进程没有退出，请在设置的维护页强制终止后再重试。"
        } catch {
            if let running = stepStatuses.first(where: { $0.value == .running })?.key {
                report(running, .failed, error.localizedDescription)
            }
            state = .failed(error.localizedDescription)
            statusMessage = error.localizedDescription
        }
    }

    /// 取消只能 SIGTERM 到宿主侧的 wine 启动器：容器里的 msiexec 会改挂到 launchd 下继续写盘，
    /// 所以"已取消"必须等容器真的空了才算数。收尾要跑在未被取消的任务里，
    /// 否则 WineService 的取消安全包装会立刻抛错，什么也杀不掉。
    private func terminateCancelledInstallation() async -> Bool {
        let wine = self.wine
        let bottle = paths.bottle
        return await Task.detached(priority: .userInitiated) {
            if await wine.waitWineserver(prefix: bottle, seconds: 10) { return true }
            _ = try? await wine.stopWineServerForCleanup(prefix: bottle)
            return await wine.waitWineserver(prefix: bottle, seconds: 25)
        }.value
    }

    private struct InstallRequest {
        let cleanInstall: Bool
        let engine: WineEngine
        let serials: InstallSerials
        let language: SolidWorksLanguage?
        let silent: Bool
        let license: LicenseRequest
    }

    private func report(_ step: InstallationStep, _ status: InstallationStepStatus, _ detail: String) {
        stepStatuses[step] = status
        stepDetails[step] = detail
    }

    private func validateInstalledRuntime() async throws {
        guard paths.solidWorksInstalled else { throw bootstrapError("未找到 SOLIDWORKS 主程序。") }
        let target = paths.solidWorksExecutable.deletingLastPathComponent()
        for theme in PrerequisiteService.themes {
            guard FileManager.default.fileExists(atPath: target.appendingPathComponent("PresentationFramework.\(theme).dll").path) else {
                throw bootstrapError("缺少 WPF 主题库 PresentationFramework.\(theme).dll。")
            }
        }
        guard let clsid = await registry.solidWorksApplicationCLSID(prefix: paths.bottle) else {
            throw bootstrapError("官方 MSI 未注册 SldWorks.Application ProgID。")
        }
        let missing = await registry.missingCOMRegistrations(
            at: "HKCR\\CLSID\\\(clsid)",
            requires: InstallerDiagnostics.solidWorksRequirements,
            prefix: paths.bottle
        )
        guard missing.isEmpty else {
            throw bootstrapError("SOLIDWORKS COM 注册缺少 \(missing.joined(separator: "、"))。")
        }
    }

    private var installationReceipt: URL {
        paths.appSupportDirectory.appendingPathComponent("installation-complete.json")
    }

    private func writeInstallationReceipt() throws {
        let object: [String: String] = [
            "completedAt": ISO8601DateFormatter().string(from: Date()),
            "solidWorksExecutable": paths.solidWorksExecutable.path,
            "wineVersion": BuildInfo.wineVersion
        ]
        let data = try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys])
        try data.write(to: installationReceipt, options: .atomic)
    }

    static func winebootFailure(reason: Process.TerminationReason, status: Int32) -> String? {
        if reason == .uncaughtSignal {
            return "Wine 初始化进程被信号 \(status) 终止。"
        }
        return status == 0 ? nil : "Wine 初始化失败（退出码 \(status)）。"
    }

    private func bootstrapError(_ message: String) -> NSError {
        MacSWError.make(message, domain: "MacSW.Bootstrap")
    }
}
