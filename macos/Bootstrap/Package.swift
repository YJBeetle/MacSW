// swift-tools-version: 5.10

import Foundation
import PackageDescription

let packageDirectory = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let versionsURL = packageDirectory
    .appendingPathComponent("../../config/versions.env")
    .standardizedFileURL
let sparkleURL = packageDirectory
    .appendingPathComponent("../../config/sparkle.env")
    .standardizedFileURL

func configurationValue(_ key: String, from file: URL) throws -> String {
    let text = try String(contentsOf: file, encoding: .utf8)
    let prefix = "\(key)="
    guard let line = text.split(separator: "\n").first(where: { $0.hasPrefix(prefix) }) else {
        fatalError("Missing \(key) in \(file.path)")
    }
    return line.dropFirst(prefix.count).trimmingCharacters(in: CharacterSet(charactersIn: "\"' "))
}

func supportedMacOSVersion(_ value: String) -> SupportedPlatform.MacOSVersion {
    switch value {
    case "13", "13.0": return .v13
    case "14", "14.0": return .v14
    default: fatalError("Unsupported MACOS_DEPLOYMENT_TARGET: \(value)")
    }
}

let minimumMacOS = supportedMacOSVersion(try configurationValue("MACOS_DEPLOYMENT_TARGET", from: versionsURL))
let sparkleChecksum = try configurationValue("SPARKLE_SPM_SHA256", from: sparkleURL)
let sparkle: Target
if ProcessInfo.processInfo.environment["MACSW_LOCAL_SPARKLE"] == "1" {
    sparkle = .binaryTarget(name: "Sparkle", path: ".build/macsw-dependencies/Sparkle-\(sparkleChecksum).zip")
} else {
    sparkle = .binaryTarget(name: "Sparkle",
                            url: try configurationValue("SPARKLE_SPM_URL", from: sparkleURL),
                            checksum: sparkleChecksum)
}

let package = Package(
    name: "MacSW",
    platforms: [.macOS(minimumMacOS)],
    products: [
        .executable(name: "MacSW", targets: ["MacSWApp"]),
        .executable(name: "MacSWCI", targets: ["MacSWCI"]),
        .executable(name: "MacSWCIRuntime", targets: ["MacSWCIRuntime"])
    ],
    targets: [
        sparkle,
        .target(
            name: "MacSWCore",
            path: "Sources/MacSWCore"
        ),
        .executableTarget(
            name: "MacSWApp",
            dependencies: ["MacSWCore", "Sparkle"],
            path: "Sources/MacSWApp",
            linkerSettings: [.unsafeFlags(["-Xlinker", "-rpath", "-Xlinker", "@executable_path/../Frameworks"])]
        ),
        .executableTarget(
            name: "MacSWCI",
            dependencies: ["MacSWCore"],
            path: "Sources/MacSWCI"
        ),
        .executableTarget(
            name: "MacSWCIRuntime",
            dependencies: ["MacSWCore"],
            path: "Sources/MacSWCIRuntime"
        ),
        .testTarget(
            name: "MacSWCoreTests",
            dependencies: ["MacSWCore"],
            path: "Tests/MacSWCoreTests"
        )
    ]
)
