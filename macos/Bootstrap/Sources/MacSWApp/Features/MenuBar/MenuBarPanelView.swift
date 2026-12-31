import AppKit
import MacSWCore
import SwiftUI

struct MenuBarPanelView: View {
    let closePopover: () -> Void
    @ObservedObject var runtime: RuntimeStore
    @ObservedObject var licenseServer: LicenseServerStore
    @ObservedObject var updater: AppUpdater
    @ObservedObject private var swcliDaemon: SWCLIDaemonStore
    @State private var isRefreshing = false
    @State private var hasVisibleSolidWorks = false
    @State private var activationFailure: SolidWorksActivation.Result?
    @State private var showsProcesses = false
    @State private var diagnosticsCopied: Bool?
    @State private var panelWindow: NSWindow?
    @State private var copySucceeded: Bool?
    @State private var copyFailureReason: String?
    @State private var copyFailureSummary: String?
    @State private var copyFeedbackTimer: Timer?

    private static let tick = Timer.publish(every: 2, on: .main, in: .common).autoconnect()

    init(runtime: RuntimeStore, licenseServer: LicenseServerStore, updater: AppUpdater, closePopover: @escaping () -> Void) {
        self.closePopover = closePopover
        self.runtime = runtime
        self.licenseServer = licenseServer
        self.updater = updater
        self.swcliDaemon = runtime.swcliDaemon
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            header
            if let reason = blockingReason ?? activationFailure?.failureMessage ?? documentFailureReason {
                statusNotice(reason, detail: reason)
            } else if let failureNotice {
                statusNotice(failureNotice.summary, detail: failureNotice.detail)
            }
            Divider()
            actions
            Divider()
            processSection
            Divider()
            footer
        }
        .padding(14)
        .frame(width: 326, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        // AppKit resizes the popover. Animating the stack as well moves the header.
        .animation(nil, value: showsProcesses)
        .background(MenuBarWindowReader { panelWindow = $0 })
        .task { await refresh() }
        .onChange(of: runtime.isRunning) { running in
            if !running {
                activationFailure = nil
                hasVisibleSolidWorks = false
            }
        }
        .onChange(of: showsDiagnostics) { _ in diagnosticsCopied = nil }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)) { notification in
            // NSPopover can retain its view while hidden, so .task alone
            // does not guarantee a fresh observation on every reopening.
            guard let window = notification.object as? NSWindow,
                  window === panelWindow, window.isVisible else { return }
            diagnosticsCopied = nil
            Task { await refresh() }
        }
        .onReceive(Self.tick) { _ in
            // 面板收起即停止轮询：直接看承载窗口的可见性，
            // NSPopover 的窗口关闭不保证会触发 onDisappear。
            guard panelWindow?.isVisible == true, !isRefreshing else { return }
            Task { await refresh() }
        }
    }

    private func statusNotice(_ title: String, detail: String) -> some View {
        Text(title)
            .font(.callout)
            .foregroundStyle(.secondary)
            .lineLimit(3)
            .help(detail)
    }

    private var header: some View {
        HStack(spacing: 10) {
            Image(nsImage: NSApplication.shared.applicationIconImage)
                .resizable().frame(width: 38, height: 38)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text("MacSW").font(.headline)
                    Text(BuildInfo.appVersion).font(.caption).foregroundStyle(.secondary)
                }
                Text(solidWorksStatus).font(.callout).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
    }

    private var footer: some View {
        HStack {
            MenuBarSettingsButton(beforeOpening: dismissPanel) {
                Label("设置…", systemImage: "gearshape")
                    .modifier(MenuBarFooterLabel())
            }
            Spacer()
            Button {
                NSApplication.shared.terminate(nil)
            } label: {
                Text("退出 MacSW")
                    .modifier(MenuBarFooterLabel())
            }
            .disabled(operationBlock != nil)
            .help(operationBlock ?? "正常退出 MacSW。")
        }
        .buttonStyle(.plain)
        .padding(.horizontal, -6)
        .padding(.top, -1)
        .padding(.bottom, -4)
    }

    private var actions: some View {
        VStack(spacing: 1) {
            primaryAction
            MenuBarActionRow(
                title: copySucceeded == true ? "已复制" : copySucceeded == false ? "复制失败" : "复制 AI 接入信息",
                systemImage: copySucceeded == true ? "checkmark" : "doc.on.doc"
            ) {
                copyAIConnectionInfo()
            }
            .help(copyFailureReason ?? "复制本机工具、skill、指南路径及检查命令；不会启动 Wine 或 SOLIDWORKS。")
            if let reason = copyFailureReason {
                Text(copyFailureSummary ?? "无法复制 AI 接入信息。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                    .help(reason)
            }
            if !showsLaunchFailure {
                MenuBarActionRow(title: showsDocumentRecord ? "查看打开记录" : "查看日志",
                                 systemImage: "doc.text") {
                    if showsDocumentRecord {
                        LogReveal.openFile(FileOpenController.recordURL(in: runtime.paths.logs))
                    } else {
                        LogReveal.open(runtime.paths.logs)
                    }
                    dismissPanel()
                }
            }
            if showsDiagnostics {
                MenuBarActionRow(
                    title: diagnosticsCopied == true ? "已复制诊断摘要" : diagnosticsCopied == false ? "诊断复制失败，重试" : "复制诊断摘要",
                    systemImage: diagnosticsCopied == true ? "checkmark" : "stethoscope"
                ) { copyDiagnostics() }
                .help("复制版本、运行状态与进程数量。摘要省略文件名、路径和原始错误。")
            }
            MenuBarSettingsButton(beforeOpening: {
                SettingsNavigation.shared.select(.automation)
                dismissPanel()
            }) {
                MenuBarActionLabel(title: "自动化…", systemImage: "terminal")
            }
            if needsMaintenanceShortcut {
                MenuBarSettingsButton(beforeOpening: {
                    SettingsNavigation.shared.select(.maintenance)
                    dismissPanel()
                }) {
                    MenuBarActionLabel(title: "容器维护…", systemImage: "wrench.and.screwdriver")
                }
            }
            if runtime.isRunning {
                if runtime.canForceQuitSW {
                    MenuBarActionRow(title: "仅强制退出 SOLIDWORKS…", systemImage: "exclamationmark.triangle") {
                        runtime.forceQuitSW {
                            let alert = NSAlert()
                            alert.messageText = "强制退出 SOLIDWORKS？"
                            alert.informativeText = "未保存的修改将丢失。不会停止许可服务或整个容器。"
                            alert.alertStyle = .warning
                            alert.addButton(withTitle: "取消")
                            alert.addButton(withTitle: "强制退出")
                            return alert.runModal() == .alertSecondButtonReturn
                        }
                    }
                    .disabled(operationBlock != nil)
                }
                MenuBarActionRow(title: "退出 SOLIDWORKS", systemImage: "rectangle.portrait.and.arrow.right") {
                    runtime.requestQuit()
                }
                .disabled(operationBlock != nil)
                .help(operationBlock ?? "请求 SOLIDWORKS 正常退出。")
            }
        }
    }

    @ViewBuilder
    private var primaryAction: some View {
        if runtime.isOpeningDocument ? hasVisibleSolidWorks : runtime.isRunning {
            MenuBarActionRow(title: "返回 SOLIDWORKS", systemImage: "macwindow", large: true) {
                let result = SolidWorksActivation.bringToFront(in: runtime)
                activationFailure = result.failureMessage == nil ? nil : result
                switch result {
                case .requested: dismissPanel()
                case .windowUnverified: hasVisibleSolidWorks = false
                case .activationRejected: break
                }
            }
            .disabled(!hasVisibleSolidWorks)
            .help(hasVisibleSolidWorks ? "将当前容器的 SOLIDWORKS 窗口带到前台。" : noVisibleWindow)
        } else if let action = primaryMaintenance {
            MenuBarSettingsButton(beforeOpening: {
                SettingsNavigation.shared.requestMaintenance(action)
                dismissPanel()
            }) {
                MenuBarActionLabel(title: action.title + "…", systemImage: "arrow.up.circle", large: true)
            }
            .help("打开维护设置，确认后再" + action.title + "。")
        } else if showsLaunchFailure {
            MenuBarActionRow(title: "查看 SOLIDWORKS 日志", systemImage: "doc.text", large: true) {
                LogReveal.open(runtime.paths.logs)
                dismissPanel()
            }
            MenuBarActionRow(title: "启动 SOLIDWORKS", systemImage: "play.fill") { runtime.launch() }
                .disabled(startBlock != nil)
                .help(startBlock ?? "手动启动 SOLIDWORKS")
        } else {
            MenuBarActionRow(title: waitingActionTitle ?? "启动 SOLIDWORKS", systemImage: waitingActionTitle == nil ? "play.fill" : "clock", large: true) {
                runtime.launch()
            }
            .disabled(startBlock != nil)
            .help(startBlock ?? "启动 SOLIDWORKS")
        }
    }

    private var waitingActionTitle: String? {
        if let action = runtime.maintenance { return "正在" + action.title + "…" }
        if runtime.isOpeningDocument { return "等待文件打开…" }
        if runtime.state == .starting { return "正在启动 SOLIDWORKS…" }
        if runtime.state == .stopping { return "正在退出 SOLIDWORKS…" }
        return nil
    }

    private var operationBlock: String? {
        if let name = runtime.openingDocumentName { return "正在打开 \(name)。请等待 SOLIDWORKS 完成操作。" }
        if updater.preparingTermination { return "正在结束容器进程，请稍候。" }
        if runtime.isMigratingWine { return "Wine 容器维护中，请勿退出。" }
        if runtime.isPerformingContainerAction { return runtime.statusMessage }
        if let waitingActionTitle { return waitingActionTitle }
        if swcliDaemon.isOperating { return "SWCLI 正在启动，请稍候。" }
        return nil
    }

    private var startBlock: String? {
        if let operationBlock { return operationBlock }
        if !runtime.wineRuntimeState.allowsLaunch { return runtime.wineRuntimeState.message }
        if !runtime.isInstalled { return "请先完成 SOLIDWORKS 安装。" }
        return nil
    }

    private var blockingReason: String? {
        if let operationBlock { return operationBlock }
        if !runtime.wineRuntimeState.allowsLaunch { return runtime.wineRuntimeState.message }
        if runtime.isRunning && !hasVisibleSolidWorks { return noVisibleWindow }
        return nil
    }

    private var showsLaunchFailure: Bool {
        if case .failed = runtime.state { return operationBlock == nil }
        return false
    }

    private var showsDocumentRecord: Bool {
        runtime.isOpeningDocument || runtime.documentOpenFailureCode != nil
    }

    private var documentFailureReason: String? {
        runtime.documentOpenFailureCode == nil ? nil : "上一次打开文件失败。可以查看打开记录，或在 SOLIDWORKS 中核对文档状态。"
    }

    private var showsDiagnostics: Bool {
        blockingReason != nil || activationFailure != nil || failureNotice != nil || showsDocumentRecord
    }

    private var primaryMaintenance: WineRuntimeService.Maintenance? {
        guard !runtime.isRunning, operationBlock == nil,
              let action = runtime.wineRuntimeState.maintenance, action != .baseline else { return nil }
        return action
    }

    private var needsMaintenanceShortcut: Bool {
        primaryMaintenance == nil && (!runtime.wineRuntimeState.allowsLaunch
            || runtime.isMigratingWine || runtime.isPerformingContainerAction)
    }

    private var diagnosticActivity: String {
        if runtime.isOpeningDocument { return "Finder 打开文件" }
        if updater.preparingTermination { return "退出 MacSW" }
        if runtime.isMigratingWine || runtime.isPerformingContainerAction { return "容器维护" }
        if swcliDaemon.isOperating { return "启动 SWCLI daemon" }
        return waitingActionTitle ?? "无"
    }

    private func copyDiagnostics() {
        // Only use fixed labels and structured observations in shareable text.
        // Status/error descriptions and Finder filenames can contain user paths.
        var lines = [
            "MacSW \(BuildInfo.appVersion) · Wine \(BuildInfo.wineVersion)",
            solidWorksStatus,
            "当前操作：\(diagnosticActivity)",
            "容器状态：\(runtime.wineRuntimeState.rawValue)",
            "可返回 SOLIDWORKS 窗口：\(hasVisibleSolidWorks ? "有" : "未确认")",
            "容器进程：\(runtime.processes.count)"
        ]
        if let code = runtime.documentOpenFailureCode {
            lines.append("最近一次打开文件失败（错误代码 \(code)）")
        }
        let summary = lines.joined(separator: "\n")
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        diagnosticsCopied = pasteboard.setString(summary, forType: .string)
        copySucceeded = nil
    }

    private let noVisibleWindow = "当前容器尚无可返回的 SOLIDWORKS 窗口。可以切换到 SOLIDWORKS 所在桌面，或检查后台运行状态。"

    private var processSection: some View {
        DisclosureGroup(isExpanded: $showsProcesses) {
            VStack(alignment: .leading, spacing: 4) {
                Text("按容器归属匹配，归属不可读时按运行时路径或进程名推断。RSS 为常驻内存，共享页可能重复计入。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                ForEach(runtime.processes.prefix(Self.visibleProcessLimit)) { process in
                    HStack {
                        Text(process.name).lineLimit(1)
                        Spacer()
                        Text("PID \(process.pid)").foregroundStyle(.secondary)
                        Text(ProcessInventory.formatMegabytes(process.residentKB / 1024))
                            .frame(minWidth: 55, alignment: .trailing)
                    }
                    .font(.caption.monospacedDigit())
                }
                if runtime.processes.count > Self.visibleProcessLimit {
                    Text("另有 \(runtime.processes.count - Self.visibleProcessLimit) 个进程。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.top, 6)
        } label: {
            Text("容器进程 \(runtime.processes.count) · RSS \(ProcessInventory.formatMegabytes(ProcessInventory.totalResidentMB(runtime.processes)))")
                .font(.callout)
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
                .onTapGesture { showsProcesses.toggle() }
        }
    }

    private static let visibleProcessLimit = 8

    @MainActor
    private func copyAIConnectionInfo() {
        diagnosticsCopied = nil
        do {
            try AIConnectionClipboard.copy(paths: runtime.paths)
            copySucceeded = true
            copyFailureReason = nil
            copyFailureSummary = nil
        } catch {
            copySucceeded = false
            copyFailureReason = error.localizedDescription
            if let copyError = error as? AIConnectionClipboard.CopyError, case .missingResource = copyError {
                copyFailureSummary = "缺少 AI 接入资源，请使用完整的 MacSW.app。"
            } else {
                copyFailureSummary = nil
            }
        }
        // 菜单打开时不依赖 SwiftUI task 的调度／生命周期；common 模式也覆盖菜单跟踪。
        // 每次点击都取消旧计时器，避免旧回调提前清除新一轮反馈。
        copyFeedbackTimer?.invalidate()
        let timer = Timer(timeInterval: 2, repeats: false) { _ in
            // 计时器只注册到主运行循环，直接在主线程复位，不再排队异步任务。
            MainActor.assumeIsolated {
                copySucceeded = nil
                copyFeedbackTimer = nil
            }
        }
        copyFeedbackTimer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    private func dismissPanel() {
        closePopover()
    }

    /// 面板可见时每两秒刷新；只用 ps、端口及原生 health 请求，不启动 Wine。
    private func refresh() async {
        guard !isRefreshing else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        if !runtime.isMigratingWine { runtime.refreshWineRuntime() }
        async let running: Void = runtime.refreshNow()
        async let licensing: Void = licenseServer.refreshRunningState()
        async let cli: Void = swcliDaemon.refresh()
        _ = await (running, licensing, cli)
        hasVisibleSolidWorks = SolidWorksActivation.visibleHost(in: runtime) != nil
        if hasVisibleSolidWorks, case .windowUnverified = activationFailure { activationFailure = nil }
    }

    private var failureNotice: (summary: String, detail: String)? {
        if case .quitFailed(let reason) = runtime.state { return (reason, reason) }
        if case .failed(let reason) = runtime.state {
            return ("SOLIDWORKS 运行异常，请查看日志。", reason)
        }
        if let reason = swcliDaemon.failureMessage ?? swcliDaemon.state.reason {
            return ("\(swcliDaemon.state.title)，详情见自动化设置。", reason)
        }
        if case .failed(let reason) = licenseServer.state {
            return ("FlexNet 许可服务异常，详情见许可设置。", reason)
        }
        return nil
    }

    private var solidWorksStatus: String {
        switch runtime.state {
        case .unknown: return "SOLIDWORKS 未检测"
        case .unavailable: return "SOLIDWORKS 未安装"
        case .stopped: return "SOLIDWORKS 已停止"
        case .starting: return "SOLIDWORKS 启动中"
        case .running: return "SOLIDWORKS 运行中"
        case .stopping: return "SOLIDWORKS 退出中"
        case .quitFailed: return "SOLIDWORKS 退出未完成"
        case .failed: return "SOLIDWORKS 异常"
        }
    }

}

/// 取到承载面板的窗口，用于操作完成后收起它。
private struct MenuBarWindowReader: NSViewRepresentable {
    let onResolve: (NSWindow?) -> Void

    func makeNSView(context: Context) -> NSView {
        let view = NSView(frame: .zero)
        DispatchQueue.main.async { onResolve(view.window) }
        return view
    }

    func updateNSView(_ view: NSView, context: Context) {
        DispatchQueue.main.async { onResolve(view.window) }
    }
}

/// macOS 14+ 走系统的 openSettings，更早版本回退 AppKit 动作。
private struct MenuBarSettingsButton<Label: View>: View {
    let beforeOpening: () -> Void
    @ViewBuilder let label: () -> Label

    var body: some View {
        if #available(macOS 14.0, *) {
            MenuBarSettingsShortcut(beforeOpening: beforeOpening, label: label)
        } else {
            Button {
                beforeOpening()
                AppLifecycleBridge.openLegacySettings()
            } label: { label() }
                .buttonStyle(.plain)
        }
    }
}

@available(macOS 14.0, *)
private struct MenuBarSettingsShortcut<Label: View>: View {
    @Environment(\.openSettings) private var openSettings
    let beforeOpening: () -> Void
    let label: () -> Label

    var body: some View {
        Button {
            beforeOpening()
            openSettings()
            AppLifecycleBridge.bringSettingsToFront()
        } label: { label() }
        .buttonStyle(.plain)
    }
}

private struct MenuBarActionRow: View {
    let title: String
    let systemImage: String
    var large = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            MenuBarActionLabel(title: title, systemImage: systemImage, large: large)
        }
        .buttonStyle(.plain)
    }
}

private struct MenuBarActionLabel: View {
    @ScaledMetric(relativeTo: .body) private var symbolWidth = 18.0
    @ScaledMetric(relativeTo: .body) private var columnSpacing = 7.0

    let title: String
    let systemImage: String
    var large = false

    var body: some View {
        HStack(spacing: columnSpacing) {
            Image(systemName: systemImage)
                .font(.body)
                .frame(width: symbolWidth)
                .accessibilityHidden(true)
            Text(title)
                .font(large ? .body.weight(.semibold) : .body)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, large ? 9 : 5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .modifier(MenuBarHighlight())
        .accessibilityElement(children: .combine)
    }
}

private struct MenuBarFooterLabel: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 6)
            .padding(.vertical, 4)
            .modifier(MenuBarHighlight(normalTint: .secondary))
    }
}

private struct MenuBarHighlight: ViewModifier {
    @Environment(\.isEnabled) private var isEnabled
    @State private var isHovering = false
    var normalTint: Color = .primary

    func body(content: Content) -> some View {
        content
            .foregroundStyle(tint)
            .background(RoundedRectangle(cornerRadius: 6).fill(background))
            .contentShape(Rectangle())
            .onHover { isHovering = $0 }
    }

    private var highlighted: Bool { isEnabled && isHovering }
    private var tint: Color {
        if highlighted { return Color(nsColor: .selectedTextColor) }
        return isEnabled ? normalTint : Color(nsColor: .disabledControlTextColor)
    }
    private var background: Color {
        highlighted ? Color(nsColor: .selectedTextBackgroundColor) : .clear
    }
}
