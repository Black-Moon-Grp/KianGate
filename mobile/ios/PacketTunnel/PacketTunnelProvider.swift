import NetworkExtension

class PacketTunnelProvider: NEPacketTunnelProvider {
    private var heartbeatTimer: Timer?

    override func startTunnel(options: [String: NSObject]?, completionHandler: @escaping (Error?) -> Void) {
        let settings = NEPacketTunnelNetworkSettings(tunnelRemoteAddress: "127.0.0.1")
        let ipv4 = NEIPv4Settings(addresses: ["10.88.0.2"], subnetMasks: ["255.255.255.252"])
        ipv4.includedRoutes = [NEIPv4Route.default()]
        // Exclude local/private LAN ranges so local devices & Iran LAN bypass tunnel
        ipv4.excludedRoutes = [
            NEIPv4Route(destinationAddress: "10.0.0.0", subnetMask: "255.0.0.0"),
            NEIPv4Route(destinationAddress: "172.16.0.0", subnetMask: "255.240.0.0"),
            NEIPv4Route(destinationAddress: "192.168.0.0", subnetMask: "255.255.0.0")
        ]
        settings.ipv4Settings = ipv4
        settings.dnsSettings = NEDNSSettings(servers: ["1.1.1.1"])

        setTunnelNetworkSettings(settings) { error in
            if error == nil {
                // Attach LibXray.xcframework tunnel engine here using protocolConfiguration
                // (xray_uuid, server_host, exit_port, pinnedPeerCertSha256 = cert_pin).
                self.startHeartbeat()
            }
            completionHandler(error)
        }
    }

    override func stopTunnel(with reason: NEProviderStopReason, completionHandler: @escaping () -> Void) {
        heartbeatTimer?.invalidate()
        heartbeatTimer = nil
        completionHandler()
    }

    private func startHeartbeat() {
        heartbeatTimer = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in
            guard let cfg = (self?.protocolConfiguration as? NETunnelProviderProtocol)?.providerConfiguration,
                  let srv = cfg["server_url"] as? String,
                  let tok = cfg["token"] as? String,
                  let sid = cfg["session_id"] as? String,
                  let url = URL(string: "\(srv.trimmingCharacters(in: CharacterSet(charactersIn: "/")))/api/client-portal/heartbeat") else { return }
            var req = URLRequest(url: url)
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.setValue("1", forHTTPHeaderField: "X-KianGate-Client")
            req.httpBody = try? JSONSerialization.data(withJSONObject: ["token": tok, "session_id": sid])
            URLSession.shared.dataTask(with: req) { _, resp, _ in
                if let http = resp as? HTTPURLResponse, (http.statusCode == 403 || http.statusCode == 409) {
                    self?.cancelTunnelWithError(nil)
                }
            }.resume()
        }
    }
}
