<p align="center">
  <img src="server/static/logo.jpg" alt="KianGate Logo" width="120" />
</p>

# KianGate

**KianGate** is a multi-exit Xray relay & client gateway:
- **Server:** Mounts all imported V2Ray configs (`vless://`, `vmess://`, `trojan://`, `ss://`) simultaneously as selectable exits (`21000+`), manages clients with **MB** traffic quotas, **Days** expiration, encrypted/hashed tokens, **max 1 concurrent session**, TLS end-to-end encryption (`pinnedPeerCertSha256`), and **Iran direct bypass** (`geoip:ir`, `geosite:category-ir`, `domain:.ir`).
- **Clients:** Windows, macOS, Ubuntu/Debian, RedHat/Rocky/Alma/Fedora, Android (Termux + Native Kotlin), and iOS (PAC Auto-Proxy + Native SwiftUI).

---

## One-Line Server Install (Ubuntu/Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-server.sh && rm -rf /tmp/kg'
```
- **Start / Restart:** `sudo systemctl restart kiangate-server`
- **Stop:** `sudo systemctl stop kiangate-server`

## One-Line Client Install (Windows PowerShell)
```powershell
irm https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-windows-client.ps1 | iex
```
- **Start:** `%USERPROFILE%\KianGateClient\start-kiangate.bat`
- **Stop:** `%USERPROFILE%\KianGateClient\stop-kiangate.bat`

## One-Line Client Install (macOS — Apple Silicon & Intel)
```bash
curl -fsSL https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-macos-client.sh | bash
```
- **Start:** `~/KianGateClient/start-kiangate.sh`
- **Stop:** `~/KianGateClient/stop-kiangate.sh`

## One-Line Client Install (RedHat / Rocky / AlmaLinux / Fedora / CentOS)
```bash
sudo bash -c 'dnf install -y git || yum install -y git; git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-redhat-client.sh && rm -rf /tmp/kg'
```
- **Start:** `sudo systemctl start kiangate-client`
- **Stop:** `sudo kiangate-stop` (or `sudo systemctl stop kiangate-client`)

## One-Line Client Install (Ubuntu / Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-client.sh && rm -rf /tmp/kg'
```
- **Start:** `sudo systemctl start kiangate-client`
- **Stop:** `sudo kiangate-stop` (or `sudo systemctl stop kiangate-client`)

## One-Line Mobile Install (Android Termux)
```bash
curl -fsSL https://raw.githubusercontent.com/Black-Moon-Grp/KianGate/main/deploy/install-mobile.sh | bash
```
- **Start:** `kiangate` (then open `http://127.0.0.1:9090`)
- **Stop:** `kiangate-stop`

## Native Mobile Apps (`mobile/android` & `mobile/ios`)
- **Android (`mobile/android/`):** Kotlin + Material 3 + `VpnService` + TLS Certificate Pinning + 15s Heartbeat. Open `mobile/android/` in Android Studio (link `libXray` AAR in `KianGateVpnService.kt` for full TUN packet forwarding) and build APK.
- **iOS (`mobile/ios/`):** SwiftUI + Keychain + `NEPacketTunnelProvider` (`project.yml` for XcodeGen). On macOS, run `xcodegen generate`, link `LibXray.xcframework` in `PacketTunnelProvider.swift`, and build with your Apple Developer Team in Xcode.
- **iOS Zero-Install Alternative (Wi-Fi PAC):** Enable **Share for iOS / LAN** in any KianGate Client UI and set iPhone Wi-Fi Proxy → Automatic → `http://<CLIENT_LAN_IP>:9090/ios.pac`.
