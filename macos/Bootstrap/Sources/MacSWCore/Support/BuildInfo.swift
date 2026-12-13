import Foundation

public enum BuildInfo {
    // External CI helpers must use the exact signed bundle without inserting
    // themselves into Contents/MacOS. The shipping executable ignores CI env.
    public static let bundleURL = resolveBundle(
        original: Bundle.main.bundleURL, executable: Bundle.main.executableURL,
        environment: ProcessInfo.processInfo.environment)

    static func resolveBundle(original: URL, executable: URL?, environment: [String: String]) -> URL {
        guard environment["GITHUB_ACTIONS"] == "true",
              let temporary = environment["RUNNER_TEMP"], temporary.hasPrefix("/"),
              let candidate = environment["MACSW_CI_APP"], candidate.hasPrefix("/"),
              let executable, ["MacSWCI", "MacSWCIRuntime"].contains(executable.lastPathComponent)
        else { return original }
        let root = URL(fileURLWithPath: temporary).resolvingSymlinksInPath().appendingPathComponent("MacSW-runtime")
        let helper = root.appendingPathComponent("ci-helpers").appendingPathComponent(executable.lastPathComponent)
        let app = root.appendingPathComponent("MacSW.app")
        guard executable.resolvingSymlinksInPath().path == helper.path,
              URL(fileURLWithPath: candidate).resolvingSymlinksInPath().path == app.path
        else { return original }
        return app
    }

    private static func bundleString(_ key: String, fallback: String) -> String {
        guard let value = (Bundle(url: bundleURL) ?? Bundle.main).object(forInfoDictionaryKey: key) as? String,
              !value.isEmpty,
              !value.hasPrefix("@") else {
            return fallback
        }
        return value
    }

    public static let appVersion = bundleString("CFBundleShortVersionString", fallback: "开发版")
    public static let wineVersion = bundleString("MacSWWineVersion", fallback: "unknown")
    public static let monoVersion = bundleString("MacSWMonoVersion", fallback: "unknown")
    public static let monoPatchSHA256 = bundleString("MacSWMonoPatchSHA256", fallback: "unknown")
    public static let monoMscorlibSHA256 = bundleString("MacSWMonoMscorlibSHA256", fallback: "unknown")
    public static let monoRegAsmX86SHA256 = bundleString("MacSWMonoRegAsmX86SHA256", fallback: "unknown")
    public static let monoRegAsmX64SHA256 = bundleString("MacSWMonoRegAsmX64SHA256", fallback: "unknown")
    public static let stdoleVersion = bundleString("MacSWStdoleVersion", fallback: "unknown")
    public static let stdoleSHA256 = bundleString("MacSWStdoleSHA256", fallback: "unknown")
}
