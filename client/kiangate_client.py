import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import socket
import tempfile
import time
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
import httpx
from pydantic import BaseModel
import uvicorn

XRAY_BIN = os.environ.get("XRAY_BIN", "/usr/local/bin/xray")
XRAY_ASSETS_DIR = os.environ.get("XRAY_ASSETS_DIR", "/usr/local/share/xray")
CLIENT_STATIC = Path(__file__).resolve().parent / "static"
LOCAL_SOCKS_PORT = int(os.environ.get("CLIENT_SOCKS_PORT", "10808"))
LOCAL_HTTP_PORT = int(os.environ.get("CLIENT_HTTP_PORT", "10809"))


class ConnectPortalRequest(BaseModel):
    server_url: str
    client_uuid: str


class TestExitsRequest(BaseModel):
    exits: list[dict[str, Any]]
    client_uuid: str
    measure_speed: bool = False


class ActivateExitRequest(BaseModel):
    exit: dict[str, Any]
    client_uuid: str


class ClientRunner:
    def __init__(self) -> None:
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.active_exit_id: Optional[int] = None
        self.active_exit_name: Optional[str] = None
        self.config_path = Path(tempfile.gettempdir()) / "kiangate_client_xray.json"

    @property
    def is_connected(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def disconnect(self) -> None:
        if self.proc is not None and self.proc.returncode is None:
            try:
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), timeout=2.5)
            except Exception:
                self.proc.kill()
        self.proc = None
        self.active_exit_id = None
        self.active_exit_name = None

    async def connect(self, ex: dict[str, Any], client_uuid: str) -> None:
        await self.disconnect()
        geoip_exists = (Path(XRAY_ASSETS_DIR) / "geoip.dat").is_file()
        geosite_exists = (Path(XRAY_ASSETS_DIR) / "geosite.dat").is_file()

        bypass_ips = ["geoip:private", "geoip:ir"] if geoip_exists else [
            "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"
        ]
        bypass_domains = ["geosite:category-ir", "domain:.ir"] if geosite_exists else ["domain:.ir"]

        cfg = {
            "log": {"loglevel": "warning"},
            "inbounds": [
                {
                    "tag": "socks-in",
                    "listen": "127.0.0.1",
                    "port": LOCAL_SOCKS_PORT,
                    "protocol": "socks",
                    "settings": {"auth": "noauth", "udp": True},
                    "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
                },
                {
                    "tag": "http-in",
                    "listen": "127.0.0.1",
                    "port": LOCAL_HTTP_PORT,
                    "protocol": "http",
                    "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
                },
            ],
            "outbounds": [
                {
                    "tag": "proxy",
                    "protocol": "vless",
                    "settings": {
                        "vnext": [{
                            "address": ex["server_host"],
                            "port": int(ex["exit_port"]),
                            "users": [{"id": client_uuid, "encryption": "none"}],
                        }]
                    },
                    "streamSettings": {"network": "tcp", "security": "none"},
                },
                {"tag": "direct", "protocol": "freedom"},
            ],
            "routing": {
                "domainStrategy": "IPIfNonMatch",
                "rules": [
                    {"type": "field", "ip": bypass_ips, "outboundTag": "direct"},
                    {"type": "field", "domain": bypass_domains, "outboundTag": "direct"},
                    {"type": "field", "network": "tcp,udp", "outboundTag": "proxy"},
                ],
            },
        }
        self.config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        env = os.environ.copy()
        env["XRAY_LOCATION_ASSET"] = XRAY_ASSETS_DIR
        self.proc = await asyncio.create_subprocess_exec(
            XRAY_BIN, "run", "-c", str(self.config_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        await asyncio.sleep(0.4)
        if self.proc.returncode is not None:
            err = ""
            if self.proc.stderr:
                err = (await self.proc.stderr.read()).decode("utf-8", errors="replace")
            raise RuntimeError(f"Xray client failed: {err[:200]}")
        self.active_exit_id = int(ex["id"])
        self.active_exit_name = str(ex["name"])


runner = ClientRunner()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await runner.disconnect()


app = FastAPI(title="KianGate Client", lifespan=lifespan)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def _wait_port(port: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            _, w = await asyncio.open_connection("127.0.0.1", port)
            w.close()
            await w.wait_closed()
            return True
        except OSError:
            await asyncio.sleep(0.1)
    return False


async def _test_single_exit(ex: dict[str, Any], client_uuid: str, sem: asyncio.Semaphore, measure_speed: bool):
    async with sem:
        port = _free_port()
        tmp_cfg = Path(tempfile.gettempdir()) / f"kg_test_{ex['id']}_{port}.json"
        cfg = {
            "log": {"loglevel": "none"},
            "inbounds": [{"listen": "127.0.0.1", "port": port, "protocol": "socks", "settings": {"auth": "noauth"}}],
            "outbounds": [{
                "protocol": "vless",
                "settings": {"vnext": [{"address": ex["server_host"], "port": int(ex["exit_port"]), "users": [{"id": client_uuid, "encryption": "none"}]}]},
                "streamSettings": {"network": "tcp", "security": "none"},
            }],
        }
        proc: Optional[asyncio.subprocess.Process] = None
        try:
            tmp_cfg.write_text(json.dumps(cfg), encoding="utf-8")
            proc = await asyncio.create_subprocess_exec(
                XRAY_BIN, "run", "-c", str(tmp_cfg),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            if not await _wait_port(port):
                return {"id": ex["id"], "alive": False, "latency_ms": None, "speed_mbps": None}

            async with httpx.AsyncClient(proxy=f"socks5://127.0.0.1:{port}", timeout=7.0) as client:
                t0 = time.perf_counter()
                r = await client.get("https://www.gstatic.com/generate_204")
                lat = round((time.perf_counter() - t0) * 1000.0, 1)
                if r.status_code not in (200, 204):
                    return {"id": ex["id"], "alive": False, "latency_ms": None, "speed_mbps": None}
                speed_mbps = None
                if measure_speed:
                    try:
                        td0 = time.perf_counter()
                        dl = await client.get("https://speed.cloudflare.com/__down?bytes=1000000", timeout=12.0)
                        el = time.perf_counter() - td0
                        if dl.status_code == 200 and el > 0:
                            speed_mbps = round(len(dl.content) * 8 / el / 1_000_000, 2)
                    except Exception:
                        pass
                return {"id": ex["id"], "alive": True, "latency_ms": lat, "speed_mbps": speed_mbps}
        except Exception:
            return {"id": ex["id"], "alive": False, "latency_ms": None, "speed_mbps": None}
        finally:
            if proc and proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except Exception:
                    proc.kill()
            if tmp_cfg.exists():
                tmp_cfg.unlink(missing_ok=True)


@app.get("/")
async def index():
    return FileResponse(CLIENT_STATIC / "index.html")


@app.get("/api/status")
async def status():
    return {
        "connected": runner.is_connected,
        "active_exit_id": runner.active_exit_id,
        "active_exit_name": runner.active_exit_name,
        "socks_proxy": f"127.0.0.1:{LOCAL_SOCKS_PORT}",
        "http_proxy": f"127.0.0.1:{LOCAL_HTTP_PORT}",
    }


@app.post("/api/fetch-portal")
async def fetch_portal(payload: ConnectPortalRequest):
    url = f"{payload.server_url.strip().rstrip('/')}/api/client-portal/{payload.client_uuid.strip()}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(url)
            if r.status_code != 200:
                raise HTTPException(status_code=r.status_code, detail=r.text)
            return r.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Cannot reach KianGate server: {exc}")


@app.post("/api/test-exits")
async def test_exits(payload: TestExitsRequest):
    sem = asyncio.Semaphore(8)
    results = await asyncio.gather(
        *[_test_single_exit(ex, payload.client_uuid, sem, payload.measure_speed) for ex in payload.exits]
    )
    return {"results": results}


@app.post("/api/connect")
async def connect_exit(payload: ActivateExitRequest):
    try:
        await runner.connect(payload.exit, payload.client_uuid)
        return {"status": "connected", "exit_id": runner.active_exit_id}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/disconnect")
async def disconnect_exit():
    await runner.disconnect()
    return {"status": "disconnected"}


if __name__ == "__main__":
    port = int(os.environ.get("CLIENT_UI_PORT", "9090"))
    uvicorn.run(app, host="0.0.0.0", port=port)
