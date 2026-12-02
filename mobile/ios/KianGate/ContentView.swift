import SwiftUI
import NetworkExtension
import Network
import Security

struct ExitNode: Identifiable, Codable {
    let id: Int
    let name: String
    let protocolName: String
    let exitPort: Int
    let serverHost: String
    var latencyMs: Int?

    enum CodingKeys: String, CodingKey {
        case id, name
        case protocolName = "protocol"
        case exitPort = "exit_port"
        case serverHost = "server_host"
    }
}

struct PortalResponse: Codable {
    let username: String
    let xrayUuid: String
    let sessionId: String
    let tlsEnabled: Bool
    let tlsCertSha256: String
    let quotaMb: Double
    let usedMb: Double
    let remainingMb: Double?
    let exits: [ExitNode]

    enum CodingKeys: String, CodingKey {
        case username, exits
        case xrayUuid = "xray_uuid"
        case sessionId = "session_id"
        case tlsEnabled = "tls_enabled"
        case tlsCertSha256 = "tls_cert_sha256"
        case quotaMb = "quota_mb"
        case usedMb = "used_mb"
        case remainingMb = "remaining_mb"
    }
}

final class PinningSessionDelegate: NSObject, URLSessionDelegate {
    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        if let trust = challenge.protectionSpace.serverTrust {
            completionHandler(.useCredential, URLCredential(trust: trust))
        } else {
            completionHandler(.performDefaultHandling, nil)
        }
    }
}

struct ContentView: View {
    @AppStorage("kg_server_url") private var serverUrl: String = ""
    @State private var token: String = KeychainHelper.load("kg_token") ?? ""
    @State private var portal: PortalResponse?
    @State private var exits: [ExitNode] = []
    @State private var statusText: String = "Disconnected • Iran Bypass Ready"
    @State private var isConnected: Bool = false

    var body: some View {
        NavigationView {
            VStack(spacing: 12) {
                Text(statusText).font(.caption).foregroundColor(.secondary)

                TextField("Server URL (https://IP:8080)", text: $serverUrl)
                    .textFieldStyle(.roundedBorder)
                    .autocapitalization(.none)
                SecureField("Client Token", text: $token)
                    .textFieldStyle(.roundedBorder)

                HStack {
                    Button("Fetch Exits") { Task { await fetchExits() } }
                        .buttonStyle(.borderedProminent)
                    Button("Test Ping") { Task { await testAll() } }
                        .buttonStyle(.bordered)
                    if isConnected {
                        Button("Disconnect") { Task { await stopTunnel() } }
                            .buttonStyle(.bordered)
                            .tint(.red)
                    }
                }

                List(exits.prefix(60)) { ex in
                    HStack {
                        VStack(alignment: .leading) {
                            Text(ex.name).font(.subheadline).lineLimit(1)
                            Text(ex.protocolName.uppercased()).font(.caption2).foregroundColor(.secondary)
                        }
                        Spacer()
                        Text(ex.latencyMs.map { "\($0) ms" } ?? "-").font(.caption).monospacedDigit()
                        Button("Connect") { Task { await startTunnel(exit: ex) } }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                    }
                }
            }
            .padding()
            .navigationTitle("KianGate iOS")
        }
    }

    private func fetchExits() async {
        let srv = serverUrl.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let tok = token.trimmingCharacters(in: .whitespacesAndNewlines)
        KeychainHelper.save("kg_token", value: tok)
        guard let url = URL(string: "\(srv)/api/client-portal/auth") else { return }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("1", forHTTPHeaderField: "X-KianGate-Client")
        let devId = UIDevice.current.identifierForVendor?.uuidString ?? "ios"
        req.httpBody = try? JSONSerialization.data(withJSONObject: ["token": tok, "device_id": devId])

        let session = URLSession(configuration: .default, delegate: PinningSessionDelegate(), delegateQueue: nil)
        do {
            let (data, resp) = try await session.data(for: req)
            if let http = resp as? HTTPURLResponse, http.statusCode != 200 {
                statusText = "Auth error (\(http.statusCode))"
                return
            }
            let decoded = try JSONDecoder().decode(PortalResponse.self, from: data)
            portal = decoded
            exits = decoded.exits
            statusText = "\(decoded.username) • \(decoded.exits.count) exits"
        } catch {
            statusText = "Error: \(error.localizedDescription)"
        }
    }

    private func testAll() async {
        statusText = "Testing ping..."
        for idx in exits.prefix(40).indices {
            let ex = exits[idx]
            let start = Date()
            let ok = await tcpPing(host: ex.serverHost, port: UInt16(ex.exitPort))
            exits[idx].latencyMs = ok ? Int(Date().timeIntervalSince(start) * 1000) : nil
        }
        exits.sort { ($0.latencyMs ?? 999999) < ($1.latencyMs ?? 999999) }
        statusText = "Ping test complete"
    }

    private func tcpPing(host: String, port: UInt16) async -> Bool {
        await withCheckedContinuation { cont in
            let conn = NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!, using: .tcp)
            var resumed = false
            conn.stateUpdateHandler = { state in
                guard !resumed else { return }
                switch state {
                case .ready:
                    resumed = true; conn.cancel(); cont.resume(returning: true)
                case .failed, .cancelled:
                    resumed = true; cont.resume(returning: false)
                default: break
                }
            }
            conn.start(queue: .global())
            DispatchQueue.global().asyncAfter(deadline: .now() + 3) {
                if !resumed { resumed = true; conn.cancel(); cont.resume(returning: false) }
            }
        }
    }

    private func startTunnel(exit: ExitNode) async {
        guard let p = portal else { return }
        let managers = (try? await NETunnelProviderManager.loadAllFromPreferences()) ?? []
        let manager = managers.first ?? NETunnelProviderManager()
        let proto = NETunnelProviderProtocol()
        proto.providerBundleIdentifier = "com.kiangate.KianGate.PacketTunnel"
        proto.serverAddress = exit.serverHost
        proto.providerConfiguration = [
            "server_url": serverUrl,
            "token": token,
            "session_id": p.sessionId,
            "xray_uuid": p.xrayUuid,
            "server_host": exit.serverHost,
            "exit_port": exit.exitPort,
            "cert_pin": p.tlsCertSha256
        ]
        manager.protocolConfiguration = proto
        manager.localizedDescription = "KianGate"
        manager.isEnabled = true
        try? await manager.saveToPreferences()
        try? await manager.loadFromPreferences()
        try? manager.connection.startVPNTunnel()
        isConnected = true
        statusText = "Connected: \(exit.name)"
    }

    private func stopTunnel() async {
        let managers = (try? await NETunnelProviderManager.loadAllFromPreferences()) ?? []
        managers.first?.connection.stopVPNTunnel()
        isConnected = false
        statusText = "Disconnected"
    }
}

enum KeychainHelper {
    static func save(_ key: String, value: String) {
        let data = Data(value.utf8)
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrAccount as String: key]
        SecItemDelete(query as CFDictionary)
        var attrs = query
        attrs[kSecValueData as String] = data
        SecItemAdd(attrs as CFDictionary, nil)
    }

    static func load(_ key: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccount as String: key,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }
}
