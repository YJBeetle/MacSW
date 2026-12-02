import AppKit
import MacSWCore
import SwiftUI

struct CommandLineToolsSection: View {
    private let service = CommandLineToolService()
    @State private var state: CommandLineToolService.State = .notInstalled
    @State private var isOperating = false
    @State private var problem: String?

    var body: some View {
        Section("终端命令") {
            HStack {
                Text("swcli").font(.body.monospaced())
                Spacer()
                if isOperating { ProgressView().controlSize(.small) }
                Button(state == .installed ? "移除终端命令…" : state == .legacyInstalled ? "更新终端命令…" : "安装到 PATH…") {
                    perform(state == .installed ? .uninstall : .install)
                }
                .disabled(isOperating || hasConflict)
            }
            Text(detail).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
        }
        .onAppear { refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            refresh()
        }
        .alert("未完成命令行工具操作", isPresented: Binding(
            get: { problem != nil }, set: { if !$0 { problem = nil } }
        )) {
            Button("好", role: .cancel) { problem = nil }
        } message: {
            Text(problem ?? "")
        }
    }

    private var hasConflict: Bool {
        if case .conflict = state { return true }
        return false
    }

    private var detail: String {
        switch state {
        case .notInstalled:
            return "在 /usr/local/bin 创建 swcli 链接，方便从终端使用。"
        case .installed:
            return "/usr/local/bin/swcli 已链接到此 MacSW。"
        case .legacyInstalled:
            return "检测到旧版本链接，请更新终端命令。"
        case let .conflict(detail):
            return detail
        }
    }

    private func refresh() { state = service.status() }

    private func perform(_ operation: CommandLineToolService.Operation) {
        isOperating = true
        Task { @MainActor in
            defer { isOperating = false; refresh() }
            do { try await service.perform(operation) }
            catch { problem = error.localizedDescription }
        }
    }
}
