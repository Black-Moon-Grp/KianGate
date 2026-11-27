<p align="center">
  <img src="server/static/logo.jpg" alt="KianGate Logo" width="120" />
</p>

# KianGate

**KianGate** is a Docker-ready multi-exit Xray relay & client gateway:
- **Server:** Mounts all imported V2Ray configs (`vless://`, `vmess://`, `trojan://`, `ss://`) simultaneously as selectable exits (`21000+`), manages clients with **MB** traffic quotas and **Days** expiration via Xray gRPC, and enforces **Iran direct bypass** (`geoip:ir`, `geosite:category-ir`, `domain:.ir`).
- **Client:** Lets users fetch all server exits, run **client-side ping & download speed tests** from their own network, choose the best exit, and connect with **Iran direct bypass** on local SOCKS5 (`10808`) and HTTP (`10809`) proxies. Standard apps (`v2rayNG`, `v2rayN`, `Streisand`) are also supported via `/sub/{uuid}`.

## One-Line Server Install (Ubuntu/Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-server.sh && rm -rf /tmp/kg'
```

## One-Line Client Install (Ubuntu/Debian)
```bash
sudo bash -c 'apt-get update && apt-get install -y git && git clone https://github.com/Black-Moon-Grp/KianGate.git /tmp/kg && bash /tmp/kg/deploy/install-client.sh && rm -rf /tmp/kg'
```

## Docker (Server or Client)
Server:
```bash
docker compose up -d --build
```
Client mode:
```bash
docker run -d --name kiangate-client -e KIANGATE_MODE=client -p 9090:9090 -p 10808:10808 -p 10809:10809 kiangate-server
```
