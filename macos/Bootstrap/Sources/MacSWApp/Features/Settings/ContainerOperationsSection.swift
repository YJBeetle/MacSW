import AppKit
import MacSWCore
import SwiftUI

struct ContainerOperationsSection: View {
    @ObservedObject var runtime: RuntimeStore
    @Binding var runtimeAction: WineRuntimeService.Maintenance?
    let installing: Bool
    let mutationsBlocked: Bool

    var body: some View {
        Section("容器操作") {
            HStack(spacing: 10) {
                if let action = runtime.maintenance {
                    ProgressView().controlSize(.small)
                    Text("正在" + action.title + "，请勿退出 MacSW。")
                } else if let action = runtime.wineRuntimeState.maintenance {
                    Text(runtime.wineRuntimeState.message)
                    Spacer()
                    Button(action.title + "…") { runtimeAction = action }
                        .buttonStyle(.borderedProminent)
                        .disabled(mutationsBlocked || !runtime.permitsMaintenance(action))
                } else if runtime.wineRuntimeState == .ready {
                    Label(runtime.didUpgradeWine ? "容器升级完成" : "容器已就绪", systemImage: "checkmark.circle")
                    if runtime.didUpgradeWine && runtime.isInstalled && !runtime.isRunning {
                        Spacer()
                        Button("启动 SOLIDWORKS") { runtime.launch() }
                            .disabled(mutationsBlocked || runtime.state == .starting || runtime.state == .stopping)
                    }
                } else {
                    Text(runtime.wineRuntimeState.message)
                }
            }
            if !runtime.isMigratingWine {
                HStack(spacing: 8) {
                    Button("重启容器") {
                        runtime.restartContainer { ContainerActionConfirmation.show(action: "重启容器") }
                    }
                    .disabled(!runtime.wineRuntimeState.allowsLaunch || !runtime.paths.bottleExists)
                    Button("强制停止全部进程…", role: .destructive) {
                        runtime.forceStop { ContainerActionConfirmation.show(action: "强制停止全部进程") }
                    }
                    .disabled(runtime.processes.isEmpty)
                }
                .disabled(mutationsBlocked)
            }
            HStack {
                if installing {
                    Button("查看安装进度…") { AppShell.shared.showBootstrapWindow() }
                } else {
                    Button("安装或重新安装 SOLIDWORKS…") { AppShell.shared.showBootstrapWindow() }
                        .disabled(mutationsBlocked || runtime.isRunning || runtime.isWaitingForSWCLI
                                  || ![.ready, .installingFEX, .fresh, .baseline, .upgrade, .interruptedClean].contains(runtime.wineRuntimeState))
                }
                Spacer()
                Button("查看记录与日志") {
                    NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath:
                        WineRuntimeService.root(prefix: runtime.paths.bottle).path)
                }
            }
            if !runtime.isMigratingWine && !runtime.statusMessage.isEmpty && !runtime.statusMessage.hasPrefix(runtime.wineRuntimeState.message) {
                Text(runtime.statusMessage)
                    .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
        }
    }
}
