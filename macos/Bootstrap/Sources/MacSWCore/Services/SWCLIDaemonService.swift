import Foundation

public enum SWCLIDaemonState: Equatable, Sendable {
    case unknown, stopped, starting, ready
    case needsRecovery(String)
    case failed(String)

    public var isReady: Bool { self == .ready }
    public var title: String {
        switch self {
        case .unknown: return "SWCLI 未检测"
        case .stopped: return "SWCLI 已停止"
        case .starting: return "SWCLI 启动中"
        case .ready: return "SWCLI 可用"
        case .needsRecovery: return "SWCLI 需恢复"
        case .failed: return "SWCLI 异常"
        }
    }
    public var reason: String? {
        switch self {
        case .needsRecovery(let reason), .failed(let reason): return reason
        default: return nil
        }
    }
}

/// Status uses the active native client and does not start a Windows backend.
/// Only an explicit menu action invokes swcli daemon start/restart.
public struct SWCLIDaemonService: Sendable {
    public let bundleURL: URL
    public let paths: AppPaths
    public let endpoint: String

    public init(bundleURL: URL, paths: AppPaths, environment: [String: String] = ProcessInfo.processInfo.environment) {
        self.bundleURL = bundleURL
        self.paths = paths
        endpoint = AIConnectionInfo(bundleURL: bundleURL, paths: paths, environment: environment).endpoint
    }

    // The protocol client waits an additional transport grace period. Bound the
    // read-only RPC to two seconds, and omit the large operation schemas.
    static let probeScript = """
    import json, signal, sys
    from swcli.daemon.client import call_daemon
    def expired(*args):
        raise TimeoutError('SWCLI health probe timed out')
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(2)
    try:
        response = call_daemon('daemon.health', endpoint=sys.argv[1], timeout_seconds=1, connect_timeout_seconds=0.5)
        if response.get('success'):
            health = response.get('result') or {}
            response = {'success': True, 'result': {key: health.get(key) for key in
                ('protocol_versions', 'worker_alive', 'host_connected', 'recovery_required', 'recovery_error', 'host')}}
    except Exception as error:
        response = {'success': False, 'error': {'code': type(error).__name__, 'message': str(error)}}
    finally:
        signal.alarm(0)
    print(json.dumps(response))
    """

    public func probe() async -> SWCLIDaemonState {
        do {
            let data = try await checkedHealth()
            return try Self.decodeHealth(data)
        } catch {
            return .failed(error.localizedDescription)
        }
    }

    /// Windows PIDs in daemon.health are local to a wineserver. Check the
    /// native listener's prefix before trusting even a recovery response.
    private func checkedHealth() async throws -> Data {
        try validateEndpoint()
        let process = Process()
        let contents = bundleURL.appendingPathComponent("Contents")
        let resources = contents.appendingPathComponent("Resources/SWCLI")
        process.executableURL = resources.appendingPathComponent("runtime/PythonNative/bin/python3")
        process.arguments = ["-I", "-B", resources.appendingPathComponent("bin/swcli_update.py").path,
                             contents.path, paths.bottle.path, "probe", Self.probeScript, endpoint]
        var environment = ProcessInfo.processInfo.environment
        environment.removeValue(forKey: "WINEPREFIX")
        process.environment = environment
        let output = try await WineService.shared.capturePairCancellable(process)
        guard output.status == 0 else { throw MacSWError.make(output.standardError, domain: "MacSW.SWCLI") }
        let data = Data(output.standardOutput.utf8)
        switch try Self.decodeHealth(data) {
        case .ready, .needsRecovery: try await verifyListener()
        default: break
        }
        return data
    }

    private func verifyListener() async throws {
        try validateEndpoint()
        let port = endpoint.split(separator: ":")[1]
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
        process.arguments = ["-nP", "-t", "-a", "-iTCP:\(port)", "-sTCP:LISTEN"]
        let output = try await WineService.shared.capturePairCancellable(process)
        guard output.status == 0, Self.listenersBelongToBottle(output.standardOutput, bottle: paths.bottle,
            prefix: ProcessInventory.winePrefix(pid:), identity: ProcessInventory.startIdentity(pid:)) else {
            throw MacSWError.make("无法确认 SWCLI 端点 \(endpoint) 属于当前容器。请检查其他容器或更换端口。",
                                  domain: "MacSW.SWCLI")
        }
    }

    static func listenersBelongToBottle(_ output: String, bottle: URL, prefix: (Int32) -> String?,
                                        identity: (Int32) -> UInt64?) -> Bool {
        let owners = output.split(whereSeparator: { $0.isNewline })
        let expected = bottle.standardizedFileURL.resolvingSymlinksInPath().path
        return !owners.isEmpty && owners.allSatisfy { line in
            guard let pid = Int32(line), pid > 0, let generation = identity(pid),
                  let path = prefix(pid), path.hasPrefix("/"),
                  URL(fileURLWithPath: path).standardizedFileURL.resolvingSymlinksInPath().path == expected
            else { return false }
            return identity(pid) == generation
        }
    }

    /// Only coordinate a verified local service. Never issue a CAD RPC to
    /// check documents: a worker timeout can kill an owned, visible session.
    enum QuitRoute: Equatable, Sendable { case direct, owned, attached(UInt32) }

    static func quitRoute(_ data: Data) throws -> QuitRoute {
        let state = try decodeHealth(data)
        if state == .stopped { return .direct }
        guard state == .ready,
              let host = try JSONDecoder().decode(HealthResponse.self, from: data).result?.host,
              let pid = host.process_id, pid > 0, let owned = host.owned_by_daemon,
              host.shared_interactive == !owned else {
            throw MacSWError.make(state.reason ?? "无法确认 SWCLI 实例归属。", domain: "MacSW.SWCLI")
        }
        return owned ? .owned : .attached(pid)
    }

    func prepareForQuit() async throws -> QuitRoute {
        let route = try Self.quitRoute(await checkedHealth())
        if route != .direct {
            try Task.checkCancellation()
            try await runCommand(["daemon", "stop", "--json"])
        }
        return route
    }

    public func start(arguments: [String]) async throws {
        try await runCommand(arguments)
    }

    private func runCommand(_ arguments: [String]) async throws {
        try validateEndpoint()
        if arguments.starts(with: ["daemon", "restart"]) || arguments.starts(with: ["daemon", "stop"]) { try await verifyListener() }
        let process = Process()
        process.executableURL = bundleURL.appendingPathComponent("Contents/MacOS/swcli")
        process.arguments = arguments
        var environment = ProcessInfo.processInfo.environment
        environment["MACSW_WINEPREFIX"] = paths.bottle.path
        environment["SWCLI_ENDPOINT"] = endpoint
        environment.removeValue(forKey: "WINEPREFIX") // wrapper sets the exact active prefix
        process.environment = environment
        let output = try await WineService.shared.capturePairCancellable(process)
        try Self.validateStartResponse(status: output.status, standardOutput: output.standardOutput,
                                       standardError: output.standardError)
    }

    private func validateEndpoint() throws {
        let components = endpoint.split(separator: ":", omittingEmptySubsequences: false)
        guard components.count == 2, ["127.0.0.1", "localhost"].contains(String(components[0])),
              let port = UInt16(components[1]), port > 0 else {
            throw MacSWError.make("菜单仅管理本机回环 SWCLI 端点：\(endpoint)", domain: "MacSW.SWCLI")
        }
    }

    struct CommandResponse: Decodable {
        let success: Bool
        let error: Failure?
    }
    struct Failure: Decodable {
        let code: String
        let message: String
    }
    private struct HealthResponse: Decodable {
        let success: Bool
        let result: Health?
        let error: Failure?
    }
    private struct Health: Decodable {
        let protocol_versions: [String]
        let worker_alive: Bool
        let host_connected: Bool
        let recovery_required: Bool
        let recovery_error: Failure?
        let host: Host?
    }
    private struct Host: Decodable {
        let platform: String
        let owned_by_daemon: Bool?
        let shared_interactive: Bool?
        let process_id: UInt32?
    }

    /// An automation-owned host remains subject to forced shutdown on worker
    /// timeout, even after another COM client changes Visible or UserControl.
    func finderHostPID() async throws -> UInt32? {
        let data = try await checkedHealth()
        return try Self.finderHostPID(from: data)
    }

    static func finderHostPID(from data: Data) throws -> UInt32? {
        let state = try decodeHealth(data)
        if state == .stopped { return nil }
        guard state == .ready else {
            throw MacSWError.make(state.reason ?? "无法确认 SWCLI 服务状态，请稍后重新打开文件。", domain: "MacSW.SWCLI")
        }
        guard let host = try JSONDecoder().decode(HealthResponse.self, from: data).result?.host,
              host.owned_by_daemon == false, host.shared_interactive == true,
              let pid = host.process_id, pid > 0 else {
            throw MacSWError.make("当前 SOLIDWORKS 由自动化服务管理或归属不明。请先确认工作已保存，安全停止 SWCLI 服务后再打开文件。",
                                  domain: "MacSW.SWCLI")
        }
        return pid
    }

    static func validateStartResponse(status: Int32, standardOutput: String, standardError: String) throws {
        let response = try? JSONDecoder().decode(CommandResponse.self, from: Data(standardOutput.utf8))
        guard status == 0, response?.success == true else {
            let stderr = standardError.trimmingCharacters(in: .whitespacesAndNewlines)
            if response?.error?.code == "ActiveDocument" {
                throw MacSWError.make("请先保存并关闭打开的文档，再重试退出。", domain: "MacSW.SWCLI")
            }
            let reason = response?.error?.message ?? (stderr.isEmpty ? "SWCLI 未返回有效的命令响应（退出码 \(status)）。" : String(stderr.prefix(2000)))
            throw MacSWError.make(reason, domain: "MacSW.SWCLI")
        }
    }

    static func decodeHealth(_ data: Data) throws -> SWCLIDaemonState {
        let response = try JSONDecoder().decode(HealthResponse.self, from: data)
        guard response.success, let health = response.result else {
            if response.error?.code == "ConnectionRefusedError" { return .stopped }
            return .failed(response.error?.message ?? "无效的 SWCLI 状态响应。")
        }
        guard health.protocol_versions.contains("swcli/v1") else { return .failed("SWCLI 协议版本不兼容。") }
        if let host = health.host, host.platform != "macos-wine" {
            return .failed("端点不是 MacSW Wine daemon，未修改它。")
        }
        if health.recovery_required || !health.host_connected || !health.worker_alive || health.host == nil {
            return .needsRecovery(health.recovery_error?.message ?? "SOLIDWORKS COM host 未就绪，需要恢复 daemon。")
        }
        return .ready
    }

    /// No --visible: a new owned host is hidden. Strict attach never falls back
    /// to launching another host if the observed interactive instance disappears.
    static func startArguments(state: SWCLIDaemonState, solidWorksRunning: Bool) throws -> [String]? {
        let command: String
        switch state {
        case .ready: return nil
        case .stopped: command = "start"
        case .needsRecovery: command = "restart"
        default: throw MacSWError.make(state.reason ?? "无法确认 daemon 状态，未启动或重启。", domain: "MacSW.SWCLI")
        }
        var arguments = ["daemon", command, "--startup-timeout", "600", "--json"]
        if solidWorksRunning { arguments.append("--attach-existing") }
        return arguments
    }
}
