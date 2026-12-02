import AppKit
import CoreGraphics
import MacSWCore

@MainActor
enum SolidWorksActivation {
    enum Result {
        case requested
        case windowUnverified
        case activationRejected

        var failureMessage: String? {
            switch self {
            case .requested: return nil
            case .windowUnverified: return "未能再次确认当前容器的 SOLIDWORKS 窗口。"
            case .activationRejected: return "已确认 SOLIDWORKS 窗口。macOS 未接受切换请求，请手动切换到该窗口。"
            }
        }
    }

    private static var lastPresentedHost: WineProcess?

    /// Only an on-screen window or an explicit interactive Finder result can
    /// establish that a host presents UI. An off-screen window alone may be
    /// ordered out by a hidden COM host.
    static func visibleHost(in runtime: RuntimeStore, matching original: WineProcess? = nil) -> WineProcess? {
        func matchesOriginal(_ host: WineProcess) -> Bool {
            guard let original else { return true }
            return host.pid == original.pid && host.startIdentity == original.startIdentity
        }
        let onScreen = windowOwners(for: [.optionOnScreenOnly, .excludeDesktopElements])
        if let host = runtime.processes.first(where: {
            matchesOriginal($0) && onScreen.contains($0.pid) && NSRunningApplication(processIdentifier: $0.pid)?.isHidden == false &&
                ProcessInventory.verifiesSolidWorksHost($0, bottle: runtime.paths.bottle)
        }) {
            lastPresentedHost = host
            return host
        }

        // macOS also lists off-screen windows from other Spaces and hidden
        // applications. Match one only to the same previously presented host.
        guard let host = lastPresentedHost, matchesOriginal(host),
              ProcessInventory.verifiesSolidWorksHost(host, bottle: runtime.paths.bottle),
              windowOwners(for: [.optionAll, .excludeDesktopElements]).contains(host.pid)
        else { return nil }
        return host
    }

    static func bringToFront(in runtime: RuntimeStore, matching original: WineProcess? = nil) -> Result {
        guard let host = visibleHost(in: runtime, matching: original) else { return .windowUnverified }
        return activate(host, in: runtime)
    }

    /// A successful strict COM attach and document activation already set
    /// Visible and UserControl. It can finish before WindowServer reports the
    /// new window. Require a unique verified host to associate that result.
    static func bringDocumentHostToFront(in runtime: RuntimeStore) {
        let hosts = runtime.processes.filter {
            ProcessInventory.verifiesSolidWorksHost($0, bottle: runtime.paths.bottle)
        }
        guard hosts.count == 1, let host = hosts.first else { return }
        lastPresentedHost = host
        _ = activate(host, in: runtime)
    }

    private static func activate(_ host: WineProcess, in runtime: RuntimeStore) -> Result {
        guard ProcessInventory.verifiesSolidWorksHost(host, bottle: runtime.paths.bottle) else {
            return .windowUnverified
        }
        guard let app = NSRunningApplication(processIdentifier: host.pid) else {
            return .activationRejected
        }
        if app.isActive && !app.isHidden { return .requested }
        if app.isHidden { _ = app.unhide() }
        let requested: Bool
        if #available(macOS 14.0, *) {
            let caller = NSRunningApplication.current
            if caller.isActive {
                NSApp.yieldActivation(to: app)
                requested = app.activate(from: caller, options: [])
            } else {
                requested = app.activate(options: [.activateIgnoringOtherApps])
            }
        } else {
            requested = app.activate(options: [.activateIgnoringOtherApps])
        }
        return requested ? .requested : .activationRejected
    }

    private static func windowOwners(for options: CGWindowListOption) -> Set<Int32> {
        let windows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] ?? []
        return Set(windows.compactMap { window in
            guard (window[kCGWindowLayer as String] as? Int) == 0,
                  (window[kCGWindowAlpha as String] as? Double ?? 0) > 0,
                  let bounds = window[kCGWindowBounds as String] as? [String: Any],
                  let width = bounds["Width"] as? Double, width >= 100,
                  let height = bounds["Height"] as? Double, height >= 100
            else { return nil }
            return window[kCGWindowOwnerPID as String] as? Int32
        })
    }
}
