<p align="center">
  <img src="server/static/logo.jpg" alt="KianGate Logo" width="120" />
</p>

# KianGate

**KianGate** is a multi-exit Xray relay & client gateway:
- **Server:** Mounts all imported V2Ray configs (`vless://`, `vmess://`, `trojan://`, `ss://`) simultaneously as selectable exits (`21000+`), manages clients with **MB** traffic quotas, **Days** expiration, encrypted/hashed tokens, **max 1 concurrent session**, TLS end-to-end encryption (`pinnedPeerCertSha256`), and **Iran direct bypass** (`geoip:ir`, `geosite:category-ir`, `domain:.ir`).
- **Client (Windows, macOS, Ubuntu/Debian, RedHat/Rocky/Alma/Fedora, Android Termux, iOS PAC):** Fetches all server exits, runs **client-side ping & download speed tests**, lets users pick the best exit, supports **Bypass All (Direct)** and **Stop Service**, and routes browser/shell traffic with **Iran direct bypass**.

## One-Line Server Install (Ubuntu/Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-server.sh && rm -rf /tmp/kg'
```

## One-Line Client Install (Windows PowerShell)
```powershell
irm https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-windows-client.ps1 | iex
```

## One-Line Client Install (macOS — Apple Silicon & Intel)
```bash
curl -fsSL https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-macos-client.sh | bash
```
Start: `~/KianGateClient/start-kiangate.sh` | Stop: `~/KianGateClient/stop-kiangate.sh`

## One-Line Client Install (RedHat / Rocky / AlmaLinux / Fedora / CentOS)
```bash
sudo bash -c 'dnf install -y git || yum install -y git; git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-redhat-client.sh && rm -rf /tmp/kg'
```

## One-Line Client Install (Ubuntu / Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-client.sh && rm -rf /tmp/kg'
```

## One-Line Mobile Install (Android Termux)
```bash
curl -fsSL https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-mobile.sh | bash
```
Run `kiangate` and open `http://127.0.0.1:9090`.

## iOS / iPadOS (Wi-Fi Auto-Proxy with Iran Bypass)
1. Run the KianGate Client on any PC/Mac/Linux/Raspberry Pi on your Wi-Fi and enable **Share for iOS / LAN** in the Client UI.
2. On iPhone/iPad: **Settings &rarr; Wi-Fi &rarr; (i) &rarr; Configure Proxy &rarr; Automatic**.
3. Enter URL: `http://<CLIENT_LAN_IP>:9090/ios.pac`
   *(Iranian `.ir` sites & local networks connect `DIRECT`; all foreign traffic routes through KianGate).*
