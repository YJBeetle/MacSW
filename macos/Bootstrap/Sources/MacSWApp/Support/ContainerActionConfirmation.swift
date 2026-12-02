import AppKit

@MainActor
enum ContainerActionConfirmation {
    static func show(action: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = "要\(action)吗？"
        alert.informativeText = "SOLIDWORKS 正在运行。继续会结束 SOLIDWORKS，未保存的修改将会丢失。请先保存文件。"
        alert.alertStyle = .warning
        alert.addButton(withTitle: "取消").keyEquivalent = "\r"
        let proceed = alert.addButton(withTitle: action)
        proceed.hasDestructiveAction = true
        proceed.keyEquivalent = ""
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertSecondButtonReturn
    }
}
