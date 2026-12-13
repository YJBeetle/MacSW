import AppKit
import MacSWCore
import SwiftUI

struct FEXLabSection: View {
    let lab: FEXLab
    @ObservedObject var runtime: RuntimeStore
    @EnvironmentObject private var updater: AppUpdater
    @State private var checking = false
    @State private var confirming = false
    @State private var status = ""

    private var available: Bool {
        runtime.state == .stopped && !updater.preparingTermination && !runtime.isOpeningDocument
            && !runtime.isMigratingWine && !runtime.isPerformingContainerAction
            && runtime.pendingWineTool == nil && !runtime.swcliDaemon.isOperating
    }

    var body: some View {
        Section("FEX 实验版") {
            HStack {
                Button("在克隆容器中启动…") { confirming = true }
                    .disabled(checking || !available)
                if checking {
                    ProgressView().controlSize(.small)
                    Text("正在核对实验 App 和容器…").foregroundStyle(.secondary)
                }
            }
            Text("仅本次使用 ARM64 Wine。请先退出 SOLIDWORKS。日常启动和 Finder 打开文件仍使用正式容器。")
                .font(.caption).foregroundStyle(.secondary)
            if !status.isEmpty {
                Text(status).font(.caption).textSelection(.enabled)
            }
        }
        .alert("启动独立的 FEX 实验版？", isPresented: $confirming) {
            Button("取消", role: .cancel) {}
            Button("启动实验版") { Task { await launch() } }
        } message: {
            Text("请只使用测试文件副本。实验窗口需要单独退出，不会切换正式容器的 Wine。")
        }
    }

    @MainActor private func launch() async {
        guard available, !checking else { return }
        checking = true
        status = ""
        defer { checking = false }
        do {
            let url = try await lab.verifiedApplication(production: runtime.paths.bottle,
                                                        runtime: WineService.shared.runtimeURL(for: runtime.paths.bottle))
            guard available, NSRunningApplication.runningApplications(
                withBundleIdentifier: FEXLab.bundleID).isEmpty else {
                status = "当前会话正在使用，请退出 SOLIDWORKS 和实验版后再试。"
                return
            }
            _ = try await NSWorkspace.shared.openApplication(at: url, configuration: .init())
            status = "已打开实验 App，请等待 SOLIDWORKS 主窗口出现。"
        } catch {
            status = error.localizedDescription
        }
    }
}
