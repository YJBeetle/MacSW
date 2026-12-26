import Foundation

/// Updating replaces the whole runtime. Never kill a CAD session to install it.
public enum AppUpdatePolicy {
    public static let feedURL = "https://github.com/YJBeetle/MacSW/releases/latest/download/appcast.xml"

    /// The last dual-runtime build follows the bottle. Standalone builds always
    /// use their sealed Info.plist feed, even before an explicit migration.
    public static func migrationFeed(variant: String?, prefix: URL, supportsFEX: Bool) -> String? {
        guard variant == nil || variant == "standard" else { return nil }
        let root = WineRuntimeService.root(prefix: prefix)
        let receipt = root.appendingPathComponent("receipt.json")
        let files = FileManager.default
        let pending = root.appendingPathComponent("pending.json")
        let marker = prefix.appendingPathComponent(".macsw-wine-prefix-id")
        let drive = prefix.appendingPathComponent("drive_c")
        guard ![root, pending, receipt, marker].contains(where: {
            (try? files.destinationOfSymbolicLink(atPath: $0.path)) != nil
        }), !files.fileExists(atPath: pending.path) else { return nil }
        let engine: WineEngine
        if files.fileExists(atPath: receipt.path) {
            var directory: ObjCBool = false
            guard files.fileExists(atPath: drive.path, isDirectory: &directory), directory.boolValue,
                  let id = try? String(contentsOf: marker, encoding: .utf8)
                    .trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty,
                  let data = try? Data(contentsOf: receipt),
                  let record = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  record["prefix_id"] as? String == id,
                  let selected = WineEngine.recorded(in: record),
                  record["installation_pending"] as? Bool != true else { return nil }
            engine = selected
        } else {
            guard !files.fileExists(atPath: drive.path), !files.fileExists(atPath: marker.path) else { return nil }
            engine = .rosetta
        }
        guard engine != .fex || supportsFEX else { return nil }
        return feedURL.replacingOccurrences(of: "appcast.xml", with: "appcast-\(engine.rawValue).xml")
    }

    public enum QuitConfirmation: Equatable {
        case solidWorks
        case wineClients
    }

    // The inventory reports process names, not which windows contain unsaved
    // work. Only skip confirmation for known background services.
    private static let backgroundProcesses: Set<String> = [
        "wineserver", "services.exe", "winedevice.exe", "plugplay.exe", "svchost.exe",
        "rpcss.exe", "conhost.exe", "lmgrd.exe", "sw_d.exe", "sldworks_fs.exe", "sldprocmon.exe"
    ]

    public static func quitConfirmation(forUpdate: Bool, processes: [WineProcess]) -> QuitConfirmation? {
        // Sparkle uses blockingReason and must never offer to terminate SOLIDWORKS.
        guard !forUpdate else { return nil }
        if ProcessInventory.isSolidWorksRunning(processes) { return .solidWorks }
        return processes.contains { !backgroundProcesses.contains($0.name.lowercased()) } ? .wineClients : nil
    }

    public static func blockingReason(maintenance: Bool, processes: [WineProcess]) -> String? {
        if maintenance { return "安装、迁移或服务操作尚未结束，请完成后再安装更新。" }
        if ProcessInventory.isSolidWorksRunning(processes) {
            return "请先保存文档并退出 SOLIDWORKS，再安装更新。辅助进程会自动收尾。"
        }
        return nil
    }

    public static func validPublicKey(_ value: String) -> Bool {
        Data(base64Encoded: value)?.count == 32
    }
}
