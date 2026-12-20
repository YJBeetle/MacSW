import MacSWCore
import SwiftUI

/// The picker shows the committed engine until the confirmed migration finishes.
struct WineEngineSection: View {
    @ObservedObject var runtime: RuntimeStore
    @Binding var runtimeAction: WineRuntimeService.Maintenance?
    let blocked: Bool

    private var nextAction: WineRuntimeService.Maintenance {
        runtime.engine == .rosetta ? .switchFEX : .switchRosetta
    }

    private var detail: String {
        if let target = runtime.maintenance?.target {
            return "正在准备 " + target.title + "，请勿退出 MacSW。"
        }
        if runtime.wineRuntimeState == .switchRecovery { return runtime.wineRuntimeState.message }
        if runtime.isRunning || runtime.isWaitingForSWCLI { return "请先退出 SOLIDWORKS 并停止 SWCLI，再切换运行时。" }
        if runtime.engine == .fex {
            return "当前使用 FEX，重新安装 SOLIDWORKS 时将继续使用 FEX。"
        }
        if !WineEngine.supportsFEX { return "FEX 需要运行 macOS 27 或更高版本的 Apple 芯片 Mac。" }
        if !runtime.isInstalled || runtime.wineRuntimeState != .ready { return "安装 SOLIDWORKS 并完成容器维护后可切换。" }
        return "FEX 使用 ARM64 Wine 运行 SOLIDWORKS。切换需要 APFS，请先备份重要文件并停止容器内的进程。"
    }

    var body: some View {
        Section("SOLIDWORKS 运行时") {
            if let package = WineEngine.standalone() {
                LabeledContent("当前安装包", value: package.packageName + " 独立版")
                if runtime.maintenance == nil {
                    if [.ready, .upgrade, .requiresFEXMigration, .missingFEX].contains(runtime.wineRuntimeState) {
                        LabeledContent("容器运行时", value: runtime.engine.packageName)
                    }
                    Text(package.migrationHint(state: runtime.wineRuntimeState, supportsFEX: WineEngine.supportsFEX))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    if let url = URL(string: "https://github.com/YJBeetle/MacSW/releases/latest"),
                       package == .fex || WineEngine.supportsFEX {
                        Link("查看发行包与迁移说明", destination: url)
                    }
                }
            } else if !WineEngine.includesFEX() {
                LabeledContent("此版本提供", value: WineEngine.rosetta.title)
            } else {
                runtimePicker
                Text(detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var runtimePicker: some View {
        Picker("运行时", selection: Binding(
            get: { runtime.engine },
            set: { selection in
                guard selection != runtime.engine, !blocked, runtime.permitsMaintenance(nextAction) else { return }
                runtimeAction = nextAction
            })) {
            ForEach(WineEngine.allCases, id: \.self) { engine in
                Text(engine.title).tag(engine)
            }
        }
        .labelsHidden()
        .pickerStyle(.segmented)
        .disabled(blocked || !runtime.permitsMaintenance(nextAction))
    }
}
