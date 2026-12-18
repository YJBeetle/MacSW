import CryptoKit
import Darwin
import Foundation

enum SolidWorksGLU {
    // Wine's native DLL search checks the executable directory. Keep the
    // x64 Mesa module there so other applications still use Wine's GLU.
    static func prepare(executable: URL, prefix: URL, bundle: URL = BuildInfo.bundleURL) throws -> Bool {
        let resources = bundle.appendingPathComponent("Contents/Resources")
        let source = resources.appendingPathComponent("managed/glu32.dll")
        let fm = FileManager.default
        guard fm.fileExists(atPath: source.path) else { return false }
        let manifest = try PropertyListSerialization.propertyList(
            from: Data(contentsOf: resources.appendingPathComponent("BuildManifest.plist")),
            options: [], format: nil
        ) as? [String: Any]
        let payload = try Data(contentsOf: source)
        let hash = digest(payload)
        guard manifest?["MesaGLUDLLSHA256"] as? String == hash else {
            throw MacSWError.make("随包 Mesa GLU 校验失败，请重新安装 MacSW。", domain: "MacSW.GLU")
        }

        let folder = executable.deletingLastPathComponent().resolvingSymlinksInPath()
        let drive = prefix.resolvingSymlinksInPath().appendingPathComponent("drive_c")
        guard drive.resolvingSymlinksInPath().path == drive.path,
              folder.path.hasPrefix(drive.path + "/") else {
            throw MacSWError.make("SOLIDWORKS 程序目录指向容器外部。", domain: "MacSW.GLU")
        }

        let entries = try fm.contentsOfDirectory(atPath: folder.path).filter {
            $0.caseInsensitiveCompare("glu32.dll") == .orderedSame
        }
        guard entries.count <= 1 else { return false }
        let target = folder.appendingPathComponent(entries.first ?? "glu32.dll")
        let receipt = folder.appendingPathComponent(".macsw-mesa-glu.sha256")
        func linked(_ url: URL) -> Bool {
            (try? fm.destinationOfSymbolicLink(atPath: url.path)) != nil
        }
        guard !linked(target), !linked(receipt) else { return false }

        if !entries.isEmpty {
            let previous = digest(try Data(contentsOf: target))
            if previous == hash { return true }
            // Only overwrite the copy placed by this code. A user-supplied
            // library or one modified after installation stays in place.
            guard (try? String(contentsOf: receipt, encoding: .utf8)) == previous else { return false }
        }
        if entries.isEmpty {
            let temporary = folder.appendingPathComponent(".macsw-mesa-glu-" + UUID().uuidString)
            defer { try? fm.removeItem(at: temporary) }
            try payload.write(to: temporary, options: .withoutOverwriting)
            if link(temporary.path, target.path) != 0 {
                let code = errno
                if code == EEXIST { return !linked(target) && (try? Data(contentsOf: target)) == payload }
                throw NSError(domain: NSPOSIXErrorDomain, code: Int(code))
            }
        } else {
            try payload.write(to: target, options: .atomic)
        }
        try hash.write(to: receipt, atomically: true, encoding: .utf8)
        return true
    }

    private static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
}
