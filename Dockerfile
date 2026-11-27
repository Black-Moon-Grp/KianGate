FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    XRAY_BIN=/usr/local/bin/xray \
    XRAY_ASSETS_DIR=/usr/local/share/xray \
    DATA_DIR=/var/lib/kiangate \
    KIANGATE_MODE=server

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl unzip ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL -o /tmp/xray.zip \
    "https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip" \
    && unzip -o /tmp/xray.zip xray -d /usr/local/bin/ \
    && chmod +x /usr/local/bin/xray \
    && rm -f /tmp/xray.zip

RUN mkdir -p /usr/local/share/xray /var/lib/kiangate \
    && curl -fsSL -o /usr/local/share/xray/geoip.dat \
       "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat" \
    && curl -fsSL -o /usr/local/share/xray/geosite.dat \
       "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat"

WORKDIR /opt/kiangate
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server ./server
COPY client ./client

EXPOSE 8080 9090 10808 10809

CMD ["sh", "-c", "if [ \"$KIANGATE_MODE\" = \"client\" ]; then exec uvicorn client.kiangate_client:app --host 0.0.0.0 --port 9090; else exec uvicorn server.main:app --host 0.0.0.0 --port 8080 --workers 1; fi"]
