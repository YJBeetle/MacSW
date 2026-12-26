import CryptoKit
import Foundation

/// Trust only a previous deployment by the official updater. In particular, a
/// nonempty index and one surviving part per standard cannot prove completeness.
struct ToolboxReceipt: Codable, Equatable {
    let format: Int
    let inputs: [String: String]
    let database: String
    let index: String
    let models: [String: String]

    static func capture(root: URL, archives: URL, updater: URL,
                        standards: [ToolboxService.Standard]) throws -> ToolboxReceipt {
        guard !standards.isEmpty else { throw CocoaError(.fileReadCorruptFile) }
        var inputs = try [
            "updater": digest(updater),
            "version": digest(root.appendingPathComponent("ToolboxVersion.dat")),
            "selection": digest(root.appendingPathComponent("ToolboxStandards.xml"))
        ]
        let updates = archives.appendingPathComponent("ToolboxUpdates.zip")
        if FileManager.default.fileExists(atPath: updates.path) {
            inputs["updates"] = try digest(updates)
        }
        var models = [String: String]()
        let browser = root.appendingPathComponent("browser", isDirectory: true)
        for standard in standards {
            inputs["archive/" + standard.source] = try digest(archives.appendingPathComponent(standard.source))
            let folder = browser.appendingPathComponent(standard.name)
            var readError: Error?
            guard let files = FileManager.default.enumerator(at: folder,
                includingPropertiesForKeys: [.isRegularFileKey], options: [.skipsHiddenFiles],
                errorHandler: { _, error in readError = error; return false }) else {
                throw CocoaError(.fileReadUnknown)
            }
            let before = models.count
            for case let file as URL in files where file.pathExtension.lowercased() == "sldprt" {
                models[String(file.path.dropFirst(browser.path.count + 1))] = try digest(file)
            }
            if let readError { throw readError }
            guard models.count > before else { throw CocoaError(.fileReadCorruptFile) }
        }
        return try ToolboxReceipt(format: 1, inputs: inputs,
            database: digest(root.appendingPathComponent("lang/english/swbrowser.sldedb")),
            index: digest(browser.appendingPathComponent("ToolboxFiles.index")), models: models)
    }

    private static func digest(_ url: URL) throws -> String {
        try Task.checkCancellation()
        let info = try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey])
        guard info.isRegularFile == true, let size = info.fileSize, size > 0 else {
            throw CocoaError(.fileReadCorruptFile)
        }
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        var hash = SHA256()
        var bytes = 0
        while let chunk = try file.read(upToCount: 1024 * 1024), !chunk.isEmpty {
            try Task.checkCancellation()
            bytes += chunk.count
            hash.update(data: chunk)
        }
        guard bytes == size else { throw CocoaError(.fileReadCorruptFile) }
        return Data(hash.finalize()).base64EncodedString()
    }

    // Same deployment inputs must not turn a surviving truncated model into
    // a new trusted baseline. Never overwrite a user's edited model here.
    func preservesModels(from previous: Self) -> Bool {
        inputs != previous.inputs || previous.models.allSatisfy { models[$0.key] == $0.value }
    }

    func save(to file: URL) throws {
        try JSONEncoder().encode(self).write(to: file, options: .atomic)
    }

    static func read(from file: URL) -> Self? {
        guard let data = try? Data(contentsOf: file) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: data)
    }
}
