#!/usr/bin/env bash
set -euo pipefail

# KianGate Client Installer for macOS (Apple Silicon & Intel)
INSTALL_DIR="$HOME/KianGateClient"
BIN_DIR="$INSTALL_DIR/bin"
REPO_DIR="$INSTALL_DIR/repo"
VENV_DIR="$INSTALL_DIR/venv"

mkdir -p "$BIN_DIR"

ARCH="$(uname -m)"
if [[ "$ARCH" == "arm64" ]]; then
  XRAY_ASSET="Xray-macos-arm64-v8a.zip"
else
  XRAY_ASSET="Xray-macos-64.zip"
fi

echo "[1/4] Downloading Xray-core ($XRAY_ASSET)..."
TMP_XRAY="$(mktemp -d)"
curl -fsSL -o "${TMP_XRAY}/xray.zip" "https://github.com/XTLS/Xray-core/releases/latest/download/${XRAY_ASSET}"
unzip -o "${TMP_XRAY}/xray.zip" xray -d "$BIN_DIR/"
chmod +x "$BIN_DIR/xray"
rm -rf "${TMP_XRAY}"

echo "[2/4] Downloading GeoIP & Geosite databases..."
curl -fsSL -o "$BIN_DIR/geoip.dat" "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat"
curl -fsSL -o "$BIN_DIR/geosite.dat" "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat"

echo "[3/4] Downloading KianGate Client..."
rm -rf "$REPO_DIR"
git clone --depth 1 https://github.com/Black-Moon-Grp/KianGate.git "$REPO_DIR"

python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install fastapi uvicorn "httpx[socks]" pydantic

echo "[4/4] Creating start/stop scripts..."
cat <<EOF > "$INSTALL_DIR/start-kiangate.sh"
#!/usr/bin/env bash
export XRAY_BIN="$BIN_DIR/xray"
export XRAY_ASSETS_DIR="$BIN_DIR"
cd "$REPO_DIR"
(sleep 2 && open "http://127.0.0.1:9090") &
exec "$VENV_DIR/bin/python" -m client.kiangate_client
EOF
chmod +x "$INSTALL_DIR/start-kiangate.sh"

cat <<'EOF' > "$INSTALL_DIR/stop-kiangate.sh"
#!/usr/bin/env bash
curl -s -X POST http://127.0.0.1:9090/api/stop-service >/dev/null 2>&1 || true
pkill -f "client.kiangate_client" >/dev/null 2>&1 || true
echo "KianGate Client stopped."
EOF
chmod +x "$INSTALL_DIR/stop-kiangate.sh"

echo "=========================================================="
echo " KianGate macOS Client Installed!"
echo " Start: $INSTALL_DIR/start-kiangate.sh"
echo " Stop:  $INSTALL_DIR/stop-kiangate.sh"
echo " UI:    http://127.0.0.1:9090"
echo "=========================================================="
