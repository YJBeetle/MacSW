import AppKit
import MacSWCore
import SwiftUI

/// AppKit owns the external open event; the shared runtime owns SW startup.
/// This is not a DocumentGroup: the actual documents belong to SOLIDWORKS.
@MainActor
final class FileOpenController: ObservableObject {
    private let queue: DocumentOpenQueue

    static func recordURL(in logs: URL) -> URL {
        logs.appendingPathComponent("document-open.log")
    }

    init(runtime: RuntimeStore, bootstrap: BootstrapStore, updater: AppUpdater) {
        let log = Self.recordURL(in: runtime.paths.logs)
        queue = DocumentOpenQueue(open: { url in
            Self.record("收到请求", for: url, in: log)
            guard !bootstrap.state.isActive, !bootstrap.isInspectingMedia, !updater.preparingTermination else {
                throw NSError(domain: "MacSW.DocumentOpen", code: 1,
                              userInfo: [NSLocalizedDescriptionKey: "安装或更新正在执行，请完成后重新打开文件。"])
            }
            if !runtime.isInstalled { AppShell.shared.showBootstrapWindow() }
            try await runtime.openDocument(url)
            Self.record("SOLIDWORKS 已确认打开", for: url, in: log)
            SolidWorksActivation.bringDocumentHostToFront(in: runtime)
        }, report: { url, error in
            let canShowRecord = Self.record("打开失败（错误代码 \((error as NSError).code)）", for: url, in: log)
            await runtime.refreshNow()
            let visibleHost = SolidWorksActivation.visibleHost(in: runtime)
            let alert = NSAlert()
            alert.messageText = "无法打开 \(url.lastPathComponent)"
            alert.informativeText = error.localizedDescription
            alert.addButton(withTitle: "好")
            alert.addButton(withTitle: canShowRecord ? "查看打开记录" : "查看日志")
            if visibleHost != nil { alert.addButton(withTitle: "前往 SOLIDWORKS") }
            NSApp.activate(ignoringOtherApps: true)
            switch alert.runModal() {
            case .alertSecondButtonReturn:
                LogReveal.openFile(log)
            case .alertThirdButtonReturn:
                guard let visibleHost else { break }
                let activation = SolidWorksActivation.bringToFront(in: runtime, matching: visibleHost)
                if let reason = activation.failureMessage {
                    let unavailable = NSAlert()
                    unavailable.messageText = reason
                    unavailable.addButton(withTitle: "好")
                    unavailable.runModal()
                }
            default:
                break
            }
        })
    }

    @discardableResult
    private static func record(_ message: String, for url: URL, in log: URL) -> Bool {
        do {
            let manager = FileManager.default
            try manager.createDirectory(at: log.deletingLastPathComponent(), withIntermediateDirectories: true)
            if !manager.fileExists(atPath: log.path) {
                guard manager.createFile(atPath: log.path, contents: nil,
                                         attributes: [.posixPermissions: 0o600]) else { return false }
            }
            let handle = try FileHandle(forWritingTo: log)
            defer { try? handle.close() }
            _ = try handle.seekToEnd()
            let name = url.lastPathComponent.debugDescription
            let timestamp = ISO8601DateFormatter().string(from: Date())
            try handle.write(contentsOf: Data("\(timestamp) \(name) \(message)\n".utf8))
            return true
        } catch {
            return false
        }
    }

    func open(_ urls: [URL]) { queue.enqueue(urls) }
    func start() { queue.start() }
}
