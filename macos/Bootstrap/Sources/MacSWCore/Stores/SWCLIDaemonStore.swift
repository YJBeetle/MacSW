import Combine
import Foundation

@MainActor
public final class SWCLIDaemonStore: ObservableObject {
    @Published public private(set) var state: SWCLIDaemonState = .unknown
    @Published public private(set) var isOperating = false
    @Published public private(set) var failureMessage: String?
    private var isRefreshing = false
    private var generation = 0
    private var operation: Task<Void, Never>?
    private let probe: @Sendable () async -> SWCLIDaemonState
    private let startCommand: @Sendable ([String]) async throws -> Void

    public init(service: SWCLIDaemonService) {
        probe = { await service.probe() }
        startCommand = { try await service.start(arguments: $0) }
    }

    init(probe: @escaping @Sendable () async -> SWCLIDaemonState,
         startCommand: @escaping @Sendable ([String]) async throws -> Void) {
        self.probe = probe
        self.startCommand = startCommand
    }

    public func refresh() async {
        guard !isOperating, !isRefreshing else { return }
        isRefreshing = true
        let revision = generation
        let observed = await probe()
        isRefreshing = false
        guard revision == generation, !isOperating else { return }
        state = observed
        if observed.isReady { failureMessage = nil }
    }

    func reportAttachFailure(_ reason: String) {
        guard !isOperating else { return }
        failureMessage = "自动连接失败，待 SOLIDWORKS 就绪后可手动重试。\(reason)"
    }

    /// prepare returns a fresh, container-scoped SW process observation.
    /// It runs only when a daemon actually needs starting or recovery.
    func start(attachOnly: Bool = false, prepare: @escaping @MainActor (SWCLIDaemonState) async throws -> Bool) {
        guard !isOperating else { return }
        generation += 1
        isOperating = true
        failureMessage = nil
        state = .starting
        operation = Task {
            defer { isOperating = false; operation = nil }
            do {
                let observed = await probe()
                if preserveEndpoint(observed, attachOnly: attachOnly) { return }
                // Reject an unresponsive/foreign endpoint before preparation.
                _ = try SWCLIDaemonService.startArguments(state: observed, solidWorksRunning: false)
                let running = try await prepare(observed)
                // Preparation can take time. Do not restart a daemon another
                // client has recovered meanwhile, or use a stale port decision.
                let current = await probe()
                if preserveEndpoint(current, attachOnly: attachOnly) { return }
                if attachOnly && !running {
                    throw MacSWError.make("SOLIDWORKS 已退出，未启动后台实例。", domain: "MacSW.SWCLI")
                }
                if let arguments = try SWCLIDaemonService.startArguments(state: current, solidWorksRunning: running) {
                    try await startCommand(arguments)
                }
                let verified = await probe()
                guard verified.isReady else {
                    throw MacSWError.make(verified.reason ?? "daemon 启动命令已结束，但尚未就绪。", domain: "MacSW.SWCLI")
                }
                state = verified
            } catch {
                failureMessage = attachOnly ? "自动连接失败，可手动重试。\(error.localizedDescription)" : error.localizedDescription
                state = .failed(error.localizedDescription)
            }
        }
    }

    /// Recovery may restart an existing daemon. Only the manual action can do that.
    private func preserveEndpoint(_ observed: SWCLIDaemonState, attachOnly: Bool) -> Bool {
        if observed.isReady { state = observed; return true }
        guard attachOnly, case .needsRecovery = observed else { return false }
        state = observed
        failureMessage = "已有服务需要恢复，请手动恢复服务。"
        return true
    }

    func waitForOperation() async {
        if let operation { await operation.value }
    }
}
