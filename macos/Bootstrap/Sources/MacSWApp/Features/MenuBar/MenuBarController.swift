import AppKit
import MacSWCore
import SwiftUI

@MainActor
final class MenuBarController: NSObject {
    private var item: NSStatusItem?
    private let popover = NSPopover()

    init(runtime: RuntimeStore, licenseServer: LicenseServerStore, updater: AppUpdater) {
        super.init()
        popover.behavior = .transient
        let panel = MenuBarPanelView(runtime: runtime, licenseServer: licenseServer, updater: updater) {
            [weak self] in self?.popover.performClose(nil)
        }
        let host = NSHostingController(rootView: panel)
        host.sizingOptions = [.preferredContentSize]
        popover.contentViewController = host
    }

    func install() {
        guard item == nil else { return }
        let status = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item = status
        guard let button = status.button else { return }
        button.image = NSImage(systemSymbolName: "cube.fill", accessibilityDescription: "MacSW")
        button.target = self
        button.action = #selector(togglePopover)
    }

    @objc private func togglePopover(_ button: NSStatusBarButton) {
        if popover.isShown {
            popover.performClose(button)
        } else {
            popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
            popover.contentViewController?.view.window?.makeKey()
        }
    }
}
