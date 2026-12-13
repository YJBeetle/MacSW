import AppKit
import MacSWCore
import SwiftUI

struct AutomationSettingsView: View {
    @ObservedObject var runtime: RuntimeStore
    @ObservedObject var daemon: SWCLIDaemonStore
    let isSelected: Bool
    let mutationsBlocked: Bool

    @AppStorage(AppPreferences.autoAttachSWCLIKey)
    private var autoAttach = AppPreferences.autoAttachSWCLIDefault

    @State private var clipboardMessage: String?

    var body: some View {
        Form {
            Section("SWCLI 服务") {
                HStack {
                    Text(runtime.isWaitingForSWCLI ? "正在等待 SOLIDWORKS 就绪…" : daemon.state.title)
                    Spacer()
                    if daemon.isOperating || runtime.isWaitingForSWCLI { ProgressView().controlSize(.small) }
                    Button(daemonActionTitle) { runtime.startSWCLIDaemon() }
                        .disabled(!canStartDaemon)
                }
                if let reason = daemon.failureMessage ?? daemon.state.reason {
                    Text(reason).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                }
                Toggle("启动 SOLIDWORKS 时自动连接 SWCLI", isOn: $autoAttach)
                    .onChange(of: autoAttach) { enabled in
                        if !enabled { runtime.cancelPendingSWCLIAttach() }
                    }
                Text("自动连接只接入 MacSW 新启动的 SOLIDWORKS。手动启动服务时，如果没有运行中的 SOLIDWORKS，会在后台启动一个实例。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("AI 接入") {
                Button("复制 AI 接入信息") { copyConnectionInfo() }
                Text("将本机 SWCLI、skill 和指南路径复制给有终端权限的 AI 工具。")
                    .font(.caption).foregroundStyle(.secondary)
                if let clipboardMessage {
                    Text(clipboardMessage).font(.caption).foregroundStyle(.secondary)
                }
            }
            CommandLineToolsSection()
                .disabled(mutationsBlocked)
            SWCLIUpdateSection(bundleURL: Bundle.main.bundleURL, prefix: runtime.paths.bottle,
                               mutationsBlocked: mutationsBlocked)
        }
        .formStyle(.grouped)
        .frame(maxHeight: 600)
        .task(id: isSelected) {
            guard isSelected else { return }
            while !Task.isCancelled {
                if NSApp.isActive { await daemon.refresh() }
                try? await Task.sleep(nanoseconds: 2_000_000_000)
            }
        }
    }

    private var canStartDaemon: Bool {
        !mutationsBlocked && runtime.isInstalled && runtime.wineRuntimeState.allowsLaunch
            && runtime.state != .starting && runtime.state != .stopping
            && !runtime.isWaitingForSWCLI && !daemon.isOperating && !daemon.state.isReady
    }

    private var daemonActionTitle: String {
        if case .needsRecovery = daemon.state { return "恢复服务" }
        return "启动服务"
    }

    private func copyConnectionInfo() {
        do {
            try AIConnectionClipboard.copy(paths: runtime.paths)
            clipboardMessage = "已复制 AI 接入信息。"
        } catch {
            clipboardMessage = error.localizedDescription
        }
    }
}
