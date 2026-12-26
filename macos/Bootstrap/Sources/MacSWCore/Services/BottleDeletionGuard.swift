import Foundation

/// Share the same kernel lock as WineRuntimeService and wine_runtime.py.
/// The Python reset takes its own exclusive lock and rechecks prefix absence.
enum BottleDeletionGuard {
    static func validate(prefix: URL, inputs: [URL]) throws {
        let fm = FileManager.default
        let root = prefix.standardizedFileURL.resolvingSymlinksInPath()
        for input in inputs {
            // A symlink inside the bottle pointing out is lost on removal too.
            for (parent, child) in [(prefix.standardizedFileURL, input.standardizedFileURL),
                                    (root, input.standardizedFileURL.resolvingSymlinksInPath())] {
                let path = child.path
                var relation: FileManager.URLRelationship = .other
                try fm.getRelationship(&relation, ofDirectoryAt: parent, toItemAt: child)
                guard relation == .other, path != parent.path, !path.hasPrefix(parent.path + "/") else {
                    throw MacSWError.make("安装输入位于待删除的容器内，请先移到容器外。", domain: "MacSW.Bootstrap")
                }
            }
        }
    }

    @MainActor
    static func withIdleBottle(prefix: URL, inputs: [URL],
                               snapshot: () async throws -> [WineProcess],
                               remove: () throws -> Void) async throws {
        let directory = WineRuntimeService.root(prefix: prefix)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        guard try directory.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true,
              try prefix.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true else {
            throw MacSWError.make("容器或升级状态目录不能是符号链接。", domain: "MacSW.Bootstrap")
        }
        let fd = open(directory.appendingPathComponent("launch.lock").path,
                      O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        defer { close(fd) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            throw MacSWError.make("容器正在启动或维护，已取消删除。", domain: "MacSW.Bootstrap")
        }
        defer { flock(fd, LOCK_UN) }
        let remaining = try await snapshot()
        try Task.checkCancellation()
        guard remaining.isEmpty else {
            throw MacSWError.make("检测到新的容器进程，已取消删除。", domain: "MacSW.Bootstrap")
        }
        try validate(prefix: prefix, inputs: inputs)
        try remove()
    }
}
