<p align="center">
  <img src="server/static/logo.jpg" alt="KianGate Logo" width="120" />
</p>

# KianGate

**KianGate** is a multi-exit Xray relay & client gateway:
- **Server:** Mounts all imported V2Ray configs (`vless://`, `vmess://`, `trojan://`, `ss://`) simultaneously as selectable exits (`21000+`), manages clients with **MB** traffic quotas, **Days** expiration, one-way SHA-256 hashed tokens, **max 1 concurrent session**, and **Iran direct bypass** (`geoip:ir`, `geosite:category-ir`, `domain:.ir`).
- **Client (Windows, Linux, Android Termux):** Fetches all server exits, runs **client-side ping & download speed tests**, lets users pick the best exit, supports **Bypass All (Direct)** and **Stop Service**, and routes browser/shell traffic with **Iran direct bypass**.

## One-Line Server Install (Ubuntu/Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-server.sh && rm -rf /tmp/kg'
```

## One-Line Client Install (Windows PowerShell)
```powershell
irm https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-windows-client.ps1 | iex
```
Start: `%USERPROFILE%\KianGateClient\start-kiangate.bat` | Stop: `%USERPROFILE%\KianGateClient\stop-kiangate.bat` (or **Stop Service** in UI).

## One-Line Client Install (Ubuntu/Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-client.sh && rm -rf /tmp/kg'
```
Stop on Linux: `sudo systemctl stop kiangate-client` (or **Stop Service** in UI).

## One-Line Mobile Install (Android Termux)
```bash
curl -fsSL https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-mobile.sh | bash
```
Run `kiangate` and open `http://127.0.0.1:9090`.
