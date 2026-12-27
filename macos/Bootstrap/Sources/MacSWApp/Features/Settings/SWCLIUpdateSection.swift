import MacSWCore
import SwiftUI

struct SWCLIUpdateSection: View {
    let bundleURL: URL
    let prefix: URL
    let mutationsBlocked: Bool

    @State private var status: Status?
    @State private var operation: Action?
    @State private var message: String?
    @State private var confirmRestore = false

    private enum Action: String { case status, check, install, restore }

    private struct Status: Decodable {
        let bundled: String
        let installed: String?
        let available: String?
        let restorable: Bool
        let error: String?
    }

    var body: some View {
        Section("SWCLI 独立更新") {
            LabeledContent("当前版本", value: currentVersion)
                .textSelection(.enabled)
            if let status, status.installed != status.bundled {
                LabeledContent("MacSW 内置版本", value: status.bundled)
            }
            HStack {
                Button("检查更新") { run(.check) }
                if let available = status?.available {
                    Button("安装 \(available)") { run(.install, version: available) }
                }
                if status?.restorable == true {
                    Button("恢复内置版本…") { confirmRestore = true }
                }
                if operation != nil { ProgressView().controlSize(.small) }
            }
            .disabled(operation != nil || mutationsBlocked)
            Text("SWCLI 可独立于 MacSW 更新。安装或恢复前，请结束 SWCLI 命令和 MCP 会话，并用 swcli daemon stop 停止服务。")
                .font(.caption).foregroundStyle(.secondary)
            if let message {
                Text(message).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
        }
        .onAppear { run(.status) }
        .confirmationDialog("恢复 MacSW 内置的 SWCLI？", isPresented: $confirmRestore) {
            Button("恢复内置版本") { run(.restore) }
        }
    }

    private var currentVersion: String {
        if let status { return status.installed ?? "需要恢复" }
        return message == nil ? "正在读取…" : "暂时无法读取"
    }

    private func run(_ action: Action, version: String? = nil) {
        guard operation == nil, action == .status || !mutationsBlocked else { return }
        operation = action
        message = nil
        Task { @MainActor in
            defer { operation = nil }
            do {
                let contents = bundleURL.appendingPathComponent("Contents")
                let resources = contents.appendingPathComponent("Resources/SWCLI")
                let process = Process()
                process.executableURL = resources.appendingPathComponent("runtime/PythonNative/bin/python3")
                var arguments = ["-I", "-B", resources.appendingPathComponent("bin/swcli_update.py").path,
                                 contents.path, prefix.path, action.rawValue]
                if let version { arguments.append(version) }
                process.arguments = arguments
                // Local metadata is readable before a Wine upgrade. The helper
                // takes both locks itself for status and never starts Wine.
                if action == .status {
                    process.environment = ProcessInfo.processInfo.environment.filter {
                        $0.key != "WINEPREFIX" && $0.key != "WINESERVER"
                    }
                } else {
                    process.environment = WineService.shared.environment(winePrefix: prefix, solidWorks: true)
                }
                let result = try await WineService.shared.capturePairCancellable(process)
                guard result.status == 0 else {
                    let error = result.standardError.trimmingCharacters(in: .whitespacesAndNewlines)
                    message = error.isEmpty ? "SWCLI 操作未完成（退出码 \(result.status)）。" : error
                    return
                }
                let updated = try JSONDecoder().decode(Status.self, from: Data(result.standardOutput.utf8))
                status = updated
                if let error = updated.error {
                    message = error
                } else {
                    switch action {
                    case .status: break
                    case .check: message = updated.available == nil ? "没有适用于此 MacSW 的新版 SWCLI。" : nil
                    case .install: message = "SWCLI 已更新。"
                    case .restore: message = "已恢复内置 SWCLI。"
                    }
                }
            } catch {
                message = error.localizedDescription
            }
        }
    }
}
