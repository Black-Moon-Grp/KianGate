#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

# KianGate Mobile Client Installer for Android (Termux)
echo "[1/4] Installing Termux packages..."
pkg update -y
pkg install -y python curl unzip git

echo "[2/4] Downloading Xray-core for Android ARM64..."
mkdir -p "$PREFIX/share/xray" "$HOME/kiangate-client"
TMP_XRAY="$(mktemp -d)"
curl -fsSL -o "${TMP_XRAY}/xray.zip" \
  "https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-arm64-v8a.zip"
unzip -o "${TMP_XRAY}/xray.zip" xray -d "$PREFIX/bin/"
chmod +x "$PREFIX/bin/xray"
rm -rf "${TMP_XRAY}"

curl -fsSL -o "$PREFIX/share/xray/geoip.dat" \
  "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat"
curl -fsSL -o "$PREFIX/share/xray/geosite.dat" \
  "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat"

echo "[3/4] Downloading KianGate Client..."
rm -rf "$HOME/kiangate-client/repo"
git clone --depth 1 https://github.com/Black-Moon-Grp/KianGate.git "$HOME/kiangate-client/repo"
pip install --no-cache-dir fastapi uvicorn httpx[socks] pydantic

echo "[4/4] Creating 'kiangate' launcher command..."
cat <<'EOF' > "$PREFIX/bin/kiangate"
#!/data/data/com.termux/files/usr/bin/bash
export XRAY_BIN="$PREFIX/bin/xray"
export XRAY_ASSETS_DIR="$PREFIX/share/xray"
cd "$HOME/kiangate-client/repo"
exec python -m client.kiangate_client
EOF
chmod +x "$PREFIX/bin/kiangate"

echo "=========================================================="
echo " KianGate Mobile Client Installed!"
echo " 1. Run: kiangate"
echo " 2. Open browser: http://127.0.0.1:9090"
echo " 3. Set Android Proxy / SocksDroid to: 127.0.0.1:10808"
echo "=========================================================="
