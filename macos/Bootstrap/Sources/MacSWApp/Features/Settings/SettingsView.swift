import AppKit
import MacSWCore
import SwiftUI

enum SettingsPane: Hashable {
    case general, license, automation, maintenance
}

@MainActor
final class SettingsNavigation: ObservableObject {
    static let shared = SettingsNavigation()

    @Published var pane: SettingsPane = .general

    @Published var requestedMaintenance: WineRuntimeService.Maintenance?

    func select(_ pane: SettingsPane) {
        requestedMaintenance = nil
        self.pane = pane
    }

    func requestMaintenance(_ action: WineRuntimeService.Maintenance) {
        pane = .maintenance
        requestedMaintenance = action
    }
}

struct SettingsView: View {
    @EnvironmentObject private var updater: AppUpdater
    @ObservedObject var bootstrap: BootstrapStore
    @ObservedObject var runtime: RuntimeStore
    @ObservedObject var licenseServer: LicenseServerStore
    @ObservedObject var resourceMonitor: SolidWorksResourceMonitorStore
    @ObservedObject var keyboardShortcuts: WineKeyboardShortcutStore
    @AppStorage(AppPreferences.autoLaunchSolidWorksKey) private var autoLaunchSolidWorks = AppPreferences.autoLaunchSolidWorksDefault
    @AppStorage(AppPreferences.retinaKey) private var retinaEnabled = AppPreferences.retinaDefault
    @ObservedObject private var navigation = SettingsNavigation.shared
    @State private var runtimeAction: WineRuntimeService.Maintenance?

    private var mutationsBlocked: Bool {
        bootstrap.state.isActive || updater.preparingTermination || runtime.isOpeningDocument
            || runtime.isPerformingContainerAction || runtime.isMigratingWine
    }

    var body: some View {
        TabView(selection: $navigation.pane) {
            generalSettings
                .tabItem { Label("通用", systemImage: "gearshape") }
                .tag(SettingsPane.general)
            LicenseSettingsView(runtime: runtime, licenseServer: licenseServer, isSelected: navigation.pane == .license,
                                mutationsBlocked: mutationsBlocked)
                .tabItem { Label("许可", systemImage: "key") }
                .tag(SettingsPane.license)
            AutomationSettingsView(runtime: runtime, daemon: runtime.swcliDaemon,
                                   isSelected: navigation.pane == .automation, mutationsBlocked: mutationsBlocked)
                .tabItem { Label("自动化", systemImage: "terminal") }
                .tag(SettingsPane.automation)
            maintenanceSettings
                .tabItem { Label("维护", systemImage: "wrench.and.screwdriver") }
                .tag(SettingsPane.maintenance)
        }
        .frame(width: 560)
        .fixedSize(horizontal: false, vertical: true)
        .background(SettingsWindowLifecycle())
        .padding(16)
        .task(id: navigation.requestedMaintenance) {
            guard let request = navigation.requestedMaintenance else { return }
            navigation.requestedMaintenance = nil
            runtime.refreshWineRuntime()
            if navigation.pane == .maintenance, runtime.wineRuntimeState.maintenance == request {
                runtimeAction = request
            }
        }
        .alert((runtimeAction?.title ?? "维护容器") + "？", isPresented: Binding(
            get: { runtimeAction != nil }, set: { if !$0 { runtimeAction = nil } }
        ), presenting: runtimeAction) { action in
            Button("取消", role: .cancel) {}
            Button(action.title) {
                guard !mutationsBlocked else { return }
                runtime.maintainWineRuntime(action)
            }
            .disabled(mutationsBlocked || licenseServer.isOperating || runtime.pendingWineTool != nil
                      || runtime.state == .starting || runtime.state == .stopping
                      || !runtime.permitsMaintenance(action))
        } message: { action in
            if let target = action.target {
                Text(target == .fex
                     ? "FEX 仍在测试中，部分插件或文件操作可能不兼容。请先备份文档，退出 SOLIDWORKS，停止 SWCLI 和其他容器进程。MacSW 会在 APFS 临时副本上验证 FEX，成功后切换。如需切回，请使用包含 Rosetta 运行时的版本。"
                     : "请先保存文档，退出 SOLIDWORKS 并停止 SWCLI。MacSW 会将当前容器迁回 Rosetta，保留切换后写入的文件。这不会恢复更早的文件版本。")
            } else if action == .upgrade && runtime.engine == .fex {
                Text("请先备份文档，退出 SOLIDWORKS 并停止所有容器进程。MacSW 会在 APFS 临时副本上升级并验证 FEX，成功后替换当前容器。升级期间请勿退出 MacSW。")
            } else if action == .recoverSwitch {
                Text("MacSW 会检查上次切换的进度。若已完成切换，将清理临时副本，否则会恢复原容器。请勿退出 MacSW。")
            } else {
                Text(action == .baseline
                 ? "仅在当前 Wine 已经正常使用 SOLIDWORKS 时记录版本信息。不备份 App 或容器，也不会执行升级。"
                 : "请先将文档保存到容器外并退出 SOLIDWORKS。MacSW 会停止容器内所有 Windows 进程，原地更新运行环境并检查依赖。\n\n不会备份旧 App 或容器，也不会自动回退。失败后需重试或重新安装，设置和插件可能需要重新配置。升级期间请勿退出 MacSW。")
            }
        }
    }

    private var generalSettings: some View {
        Form {
            Section("MacSW 更新") {
                LabeledContent("当前版本", value: BuildInfo.appVersion)
                Button("检查更新…") { updater.check() }.disabled(!updater.canCheck || mutationsBlocked)
                Toggle("自动检查更新", isOn: Binding(get: { updater.automaticChecks },
                    set: { updater.setAutomaticChecks($0) }))
                Text("安装更新前请保存文档并退出 SOLIDWORKS。安装时会结束其余容器进程，并保留容器和文档。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            personalizationSection
        }
        .formStyle(.grouped)
        .frame(maxHeight: 600)
    }

    private var personalizationSection: some View {
        Section("个性化") {
            Toggle("启动 MacSW 时自动启动 SOLIDWORKS", isOn: $autoLaunchSolidWorks)
            Toggle("高清显示（Retina）", isOn: $retinaEnabled)
                .disabled(mutationsBlocked)
            Text("重新启动 MacSW 后生效。开启使用 192 DPI，关闭恢复 96 DPI。首次切换后可能需要调整窗口大小。")
                .font(.caption).foregroundStyle(.secondary)
            Toggle(isOn: macShortcutMapping) {
                HStack(spacing: 8) {
                    Text("在 Wine 中使用 Mac 风格快捷键")
                    Spacer(minLength: 0)
                    if keyboardShortcuts.isLoading || keyboardShortcuts.isOperating {
                        ProgressView().controlSize(.small)
                    }
                }
            }
            .disabled(!keyboardShortcuts.canChange || mutationsBlocked)
            .task(id: mutationsBlocked) {
                if !mutationsBlocked { await keyboardShortcuts.refresh() }
            }
            Text("将 ⌘ 映射为 Windows Ctrl、⌥ 映射为 Alt；更改后重新打开 Wine 程序生效。")
                .font(.caption)
                .foregroundStyle(.secondary)
            if !keyboardShortcuts.statusMessage.isEmpty {
                Text(keyboardShortcuts.statusMessage)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var resourceMonitorSection: some View {
        Section("SOLIDWORKS 资源监视器") {
            Toggle("禁用资源监视器（sldProcMon）", isOn: resourceMonitorDisabled)
                .disabled(!resourceMonitor.canChange || mutationsBlocked)
            Text("更改在下次启动 SOLIDWORKS 时生效。")
                .font(.caption)
                .foregroundStyle(.secondary)
            if !resourceMonitor.statusMessage.isEmpty {
                Text(resourceMonitor.statusMessage)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var resourceMonitorDisabled: Binding<Bool> {
        Binding(
            get: { resourceMonitor.isDisabled },
            set: { resourceMonitor.setDisabled($0) }
        )
    }

    private var macShortcutMapping: Binding<Bool> {
        Binding(
            get: { keyboardShortcuts.isEnabled },
            set: { keyboardShortcuts.setEnabled($0) }
        )
    }

    private var maintenanceSettings: some View {
        Form {
            ContainerOperationsSection(runtime: runtime, runtimeAction: $runtimeAction,
                                       installing: bootstrap.state.isActive,
                                       mutationsBlocked: mutationsBlocked)
            if WineEngine.standalone() != nil || runtime.engine == .fex || WineEngine.includesFEX() {
                WineEngineSection(runtime: runtime, runtimeAction: $runtimeAction, blocked: mutationsBlocked)
            }
            Section("Wine 工具") {
                HStack(spacing: 10) {
                    wineToolButton("注册表编辑器", name: "regedit")
                    wineToolButton("Wine 配置", name: "winecfg")
                    wineToolButton("CMD", name: "cmd")
                    Button("浏览虚拟 C 盘") {
                        NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: runtime.paths.bottle.appendingPathComponent("drive_c").path)
                    }
                }
            }
            resourceMonitorSection
            if runtime.engine == .rosetta, let lab = FEXLab.configured {
                FEXLabSection(lab: lab, runtime: runtime)
            }
            Section("容器进程") {
                ProcessTable(processes: runtime.processes)
                HStack {
                    Text("内存合计 \(ProcessInventory.formatMegabytes(ProcessInventory.totalResidentMB(runtime.processes))) · \(runtime.processes.count) 个进程")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .formStyle(.grouped)
        .frame(maxHeight: 600)
        .task(id: navigation.pane) {
            guard navigation.pane == .maintenance else { return }
            runtime.refreshWineRuntime()
            resourceMonitor.refresh()
            while !Task.isCancelled {
                // 只在设置窗口真的在前台时跑 ps，切到别的 App 就停。
                if NSApp.isActive { await runtime.refreshNow() }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
    }

    /// Wine 工具窗口不是瞬间出现：点下去之后按钮变灰并转菊花，直到进程真的起来。
    private func wineToolButton(_ title: String, name: String) -> some View {
        HStack(spacing: 6) {
            Button(title) { runtime.openWineTool(name) }
                .disabled(runtime.pendingWineTool != nil || mutationsBlocked)
            if runtime.pendingWineTool == name {
                ProgressView()
                    .controlSize(.small)
            }
        }
    }

}

/// 活动监视器同款控件：可点表头排序、隔行底色、固定高度内嵌滚动。
private struct ProcessTable: View {
    let processes: [WineProcess]

    @State private var sortOrder: [KeyPathComparator<WineProcess>] = []

    var body: some View {
        Table(sortedProcesses, sortOrder: $sortOrder) {
            TableColumn("进程名称", value: \.name)
            TableColumn("PID", value: \.pid) { process in
                Text(Self.grouping.string(from: NSNumber(value: process.pid)) ?? "\(process.pid)")
            }
            TableColumn("内存", value: \.residentMB) { process in
                Text("\(process.residentMB) MB")
            }
            TableColumn("已运行", value: \.elapsedSeconds) { process in
                Text(ProcessInventory.formatElapsed(process.elapsed))
            }
        }
        .tableStyle(.inset(alternatesRowBackgrounds: true))
        .frame(height: processes.isEmpty ? 72 : min(176, max(92, 32 + CGFloat(processes.count) * 24)))
        .overlay {
            if processes.isEmpty {
                Text("未检测到运行中的进程")
                    .font(.system(size: 11))
                    .foregroundStyle(.tertiary)
            }
        }
    }

    private var sortedProcesses: [WineProcess] {
        guard !sortOrder.isEmpty else {
            return processes.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
        }
        return processes.sorted(using: sortOrder)
    }

    private static let grouping: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        return formatter
    }()
}
