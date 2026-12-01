#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo bash deploy/install-server.sh"
  exit 1
fi

APP_DIR="/opt/kiangate"
DATA_DIR="/var/lib/kiangate"
ASSETS_DIR="/usr/local/share/xray"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

apt-get update -y
apt-get install -y python3 python3-venv python3-pip curl unzip ufw ca-certificates git openssl

TMP_XRAY="$(mktemp -d)"
curl -fsSL -o "${TMP_XRAY}/xray.zip" "https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip"
unzip -o "${TMP_XRAY}/xray.zip" xray -d /usr/local/bin/
chmod +x /usr/local/bin/xray
rm -rf "${TMP_XRAY}"

mkdir -p "${ASSETS_DIR}" "${DATA_DIR}" "${APP_DIR}"
curl -fsSL -o "${ASSETS_DIR}/geoip.dat" "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat"
curl -fsSL -o "${ASSETS_DIR}/geosite.dat" "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat"

cp -r "${SCRIPT_DIR}/server" "${APP_DIR}/"
cp -r "${SCRIPT_DIR}/client" "${APP_DIR}/"
cp "${SCRIPT_DIR}/requirements.txt" "${APP_DIR}/"

if [[ ! -f "${DATA_DIR}/cert.pem" || ! -f "${DATA_DIR}/key.pem" ]]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
    -keyout "${DATA_DIR}/key.pem" -out "${DATA_DIR}/cert.pem" -days 3650 \
    -subj "/CN=KianGate"
  chmod 600 "${DATA_DIR}/key.pem"
fi

if [[ ! -f "${APP_DIR}/.env" ]]; then
  cp "${SCRIPT_DIR}/.env.example" "${APP_DIR}/.env"
  SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
  sed -i "s|change-this-to-a-long-random-secret-in-production|${SECRET}|g" "${APP_DIR}/.env"
  chmod 600 "${APP_DIR}/.env"
fi

python3 -m venv "${APP_DIR}/venv"
"${APP_DIR}/venv/bin/pip" install --upgrade pip
"${APP_DIR}/venv/bin/pip" install -r "${APP_DIR}/requirements.txt"

ufw allow OpenSSH || true
ufw allow 8080/tcp comment "KianGate Admin Panel" || true
ufw allow 21000:22000/tcp comment "KianGate Client Exits" || true
ufw --force enable || true

cp "${SCRIPT_DIR}/deploy/kiangate-server.service" /etc/systemd/system/kiangate-server.service
systemctl daemon-reload
systemctl enable kiangate-server.service
systemctl restart kiangate-server.service

LAN_IP=$(hostname -I | awk '{print $1}')
echo "=========================================================="
echo " KianGate Server Installed!"
echo " Admin Panel: https://${LAN_IP}:8080"
echo " Default Login: admin / admin123"
echo "=========================================================="
