#!/usr/bin/env bash
set -euo pipefail

# KianGate Client Installer for RedHat-based Linux (RHEL, Rocky, AlmaLinux, Fedora, CentOS)
if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo bash install-redhat-client.sh"
  exit 1
fi

APP_DIR="/opt/kiangate-client"
ASSETS_DIR="/usr/local/share/xray"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PKG_MGR="dnf"
command -v dnf >/dev/null 2>&1 || PKG_MGR="yum"

echo "[1/4] Installing dependencies via $PKG_MGR..."
$PKG_MGR install -y python3 python3-pip curl unzip git

ARCH="$(uname -m)"
if [[ "$ARCH" == "aarch64" || "$ARCH" == "arm64" ]]; then
  XRAY_ASSET="Xray-linux-arm64-v8a.zip"
else
  XRAY_ASSET="Xray-linux-64.zip"
fi

echo "[2/4] Downloading Xray-core ($XRAY_ASSET)..."
if [[ ! -x /usr/local/bin/xray ]]; then
  TMP_XRAY="$(mktemp -d)"
  curl -fsSL -o "${TMP_XRAY}/xray.zip" "https://github.com/XTLS/Xray-core/releases/latest/download/${XRAY_ASSET}"
  unzip -o "${TMP_XRAY}/xray.zip" xray -d /usr/local/bin/
  chmod +x /usr/local/bin/xray
  rm -rf "${TMP_XRAY}"
fi

mkdir -p "${ASSETS_DIR}" "${APP_DIR}"
curl -fsSL -o "${ASSETS_DIR}/geoip.dat" "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat"
curl -fsSL -o "${ASSETS_DIR}/geosite.dat" "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat"

echo "[3/4] Setting up KianGate Client..."
cp -r "${SCRIPT_DIR}/client" "${APP_DIR}/"
cp "${SCRIPT_DIR}/requirements.txt" "${APP_DIR}/"

python3 -m venv "${APP_DIR}/venv"
"${APP_DIR}/venv/bin/pip" install --upgrade pip
"${APP_DIR}/venv/bin/pip" install fastapi uvicorn "httpx[socks]" pydantic

echo "[4/4] Creating systemd service..."
cat <<'EOF' >/etc/systemd/system/kiangate-client.service
[Unit]
Description=KianGate Local Client UI & Proxy
After=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/kiangate-client
ExecStart=/opt/kiangate-client/venv/bin/python -m client.kiangate_client
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable kiangate-client.service
systemctl restart kiangate-client.service

cat <<'EOF' >/usr/local/bin/kiangate-stop
#!/usr/bin/env bash
curl -s -X POST http://127.0.0.1:9090/api/stop-service >/dev/null 2>&1 || true
systemctl stop kiangate-client.service >/dev/null 2>&1 || true
echo "KianGate Client stopped."
EOF
chmod +x /usr/local/bin/kiangate-stop

echo "=========================================================="
echo " KianGate RedHat Client Installed!"
echo " Client UI: http://127.0.0.1:9090"
echo " Stop CLI:  sudo kiangate-stop"
echo " Local SOCKS5: 127.0.0.1:10818 | HTTP: 127.0.0.1:10819"
echo "=========================================================="
