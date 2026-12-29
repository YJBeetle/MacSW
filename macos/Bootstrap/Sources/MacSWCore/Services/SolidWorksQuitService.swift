import Darwin
import Foundation

/// A command acknowledgement is not proof that SOLIDWORKS exited.
/// A failed taskkill can also mean that only the optional file service was absent.
struct SolidWorksQuitService: Sendable {
    let prepare: @Sendable () async throws -> SWCLIDaemonService.QuitRoute
    let requestClose: @Sendable (UInt32?) async throws -> Int32
    let stillRunning: @Sendable () -> Bool
    let sample: @Sendable () async -> Void
    var sampleAfter: Duration = .seconds(12)
    var timeout: Duration = .seconds(35)
    var poll: Duration = .milliseconds(250)

    func run() async throws {
        try await withThrowingTaskGroup(of: Bool.self) { group in
            defer { group.cancelAll() }
            group.addTask {
                guard stillRunning() else { return true }
                let route = try await prepare()
                try Task.checkCancellation()
                // The owned host is closed by SWCLI itself. Never send a
                // second WM_CLOSE after a refused or timed-out COM shutdown.
                guard stillRunning() else { return true }
                switch route {
                case .owned: break
                case .attached(let pid): _ = try await requestClose(pid)
                case .direct: _ = try await requestClose(nil)
                }
                while stillRunning() { try await Task.sleep(for: poll) }
                return true
            }
            group.addTask {
                try await Task.sleep(for: timeout)
                if stillRunning() {
                    throw MacSWError.make("退出超时，请检查是否有保存提示。", domain: "MacSW.Shutdown")
                }
                return true
            }
            group.addTask {
                try await Task.sleep(for: sampleAfter)
                if stillRunning() { await sample() }
                return false
            }
            while let finished = try await group.next() {
                if finished { return }
            }
        }
    }

    static func capture(_ target: WineProcess, paths: AppPaths) async {
        guard ProcessInventory.verifiesSolidWorksHost(target, bottle: paths.bottle) else { return }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/sample")
        let file = paths.logs.appendingPathComponent("sw-quit-\(target.pid)-\(target.startIdentity ?? 0).txt")
        process.arguments = [String(target.pid), "1", "10", "-file", file.path]
        _ = try? await WineService.shared.runCancellable(process)
    }

    static func force(_ target: WineProcess, bottle: URL) throws {
        guard ProcessInventory.verifiesSolidWorksHost(target, bottle: bottle) else {
            throw MacSWError.make("进程已变化或无法核实容器归属，未强制退出。", domain: "MacSW.Shutdown")
        }
        if kill(target.pid, SIGKILL) != 0 && errno != ESRCH {
            throw MacSWError.make("无法结束 SOLIDWORKS 进程。", domain: "MacSW.Shutdown")
        }
    }
}
