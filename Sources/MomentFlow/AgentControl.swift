import Foundation

/// A local, same-user command inbox. The app handles commands on the existing capture coordinator.
@MainActor
final class AgentControl {
    struct Request: Codable {
        let id: UUID
        let action: String
        let createdAt: Double
    }

    struct Reply: Codable {
        let ok: Bool
        let phase: String
        var file: String? = nil
        var error: String? = nil
    }

    static var root: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/MomentFlow/agent-control", isDirectory: true)
    }

    private let root: URL

    init(root: URL? = nil) {
        self.root = root ?? AgentControl.root
    }

    private var timer: Timer?
    private var busy = false
    private var handler: ((String) async -> Reply)?

    func install(handler: @escaping (String) async -> Reply) {
        do {
            try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            let attributes = try FileManager.default.attributesOfItem(atPath: root.path)
            guard attributes[.type] as? FileAttributeType == .typeDirectory,
                  (attributes[.posixPermissions] as? NSNumber)?.intValue == 0o700 else { return }
        } catch {
            return
        }
        self.handler = handler
        pulse()
        let timer = Timer(timeInterval: 0.25, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.pulse() }
        }
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
    }

    func shutdown() {
        timer?.invalidate()
        timer = nil
        handler = nil
    }

    private func pulse() {
        guard !busy, let handler else { return }
        guard let files = try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil) else { return }
        guard let file = files.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }).first(where: { $0.pathExtension == "request" && UUID(uuidString: $0.deletingPathExtension().lastPathComponent) != nil }) else { return }
        busy = true
        Task { @MainActor in
            defer { busy = false }
            let id = file.deletingPathExtension().lastPathComponent
            let replyURL = root.appendingPathComponent(id + ".reply")
            let reply: Reply
            do {
                let data = try Data(contentsOf: file)
                let request = try JSONDecoder().decode(Request.self, from: data)
                // Remove before executing. A stale request must never record unexpectedly after restart.
                try FileManager.default.removeItem(at: file)
                guard request.id.uuidString.lowercased() == id.lowercased(),
                      abs(Date().timeIntervalSince1970 - request.createdAt) <= 15 else {
                    throw NSError(domain: "MomentFlowAgent", code: 1, userInfo: [NSLocalizedDescriptionKey: "Expired or invalid command"])
                }
                reply = await handler(request.action)
            } catch {
                reply = Reply(ok: false, phase: "unknown", error: error.localizedDescription)
                try? FileManager.default.removeItem(at: file)
            }
            if let encoded = try? JSONEncoder().encode(reply) {
                try? encoded.write(to: replyURL, options: .atomic)
            }
        }
    }
}
