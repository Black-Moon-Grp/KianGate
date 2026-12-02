import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import socket
import tempfile
import time
from typing import Any, Optional
import uuid as uuid_lib

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
import httpx
from pydantic import BaseModel
import uvicorn

XRAY_BIN = os.environ.get(
    "XRAY_BIN",
    str(Path(__file__).resolve().parent.parent / "bin" / ("xray.exe" if os.name == "nt" else "xray"))
    if (Path(__file__).resolve().parent.parent / "bin" / ("xray.exe" if os.name == "nt" else "xray")).is_file()
    else ("xray.exe" if os.name == "nt" else "/usr/local/bin/xray"),
)
XRAY_ASSETS_DIR = os.environ.get(
    "XRAY_ASSETS_DIR",
    str(Path(__file__).resolve().parent.parent / "bin")
    if (Path(__file__).resolve().parent.parent / "bin" / "geoip.dat").is_file()
    else "/usr/local/share/xray",
)
CLIENT_STATIC = Path(__file__).resolve().parent / "static"
LOCAL_SOCKS_PORT = int(os.environ.get("CLIENT_SOCKS_PORT", "10818"))
LOCAL_HTTP_PORT = int(os.environ.get("CLIENT_HTTP_PORT", "10819"))
STATE_FILE = Path(os.environ.get("CLIENT_STATE_FILE", str(Path.home() / ".kiangate_client_state.json")))


class ConnectPortalRequest(BaseModel):
    server_url: str
    client_uuid: str


class TestExitsRequest(BaseModel):
    measure_speed: bool = False
    exit_ids: Optional[list[int]] = None


class ActivateExitRequest(BaseModel):
    exit_id: int


class RoutingModeRequest(BaseModel):
    mode: str  # "smart" | "direct_all"


def _set_system_proxy(enable: bool) -> bool:
    if os.name == "nt":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1 if enable else 0)
                if enable:
                    winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{LOCAL_HTTP_PORT}")
                    winreg.SetValueEx(
                        key,
                        "ProxyOverride",
                        0,
                        winreg.REG_SZ,
                        "localhost;127.*;10.*;172.16.*;192.168.*;*.ir;<local>",
                    )
            return True
        except Exception:
            return False
    if os.uname().sysname == "Darwin":
        import subprocess
        try:
            services = subprocess.check_output(["networksetup", "-listallnetworkservices"], text=True).splitlines()[1:]
            for svc in services:
                svc = svc.strip().lstrip("*")
                if not svc:
                    continue
                if enable:
                    subprocess.run(["networksetup", "-setwebproxy", svc, "127.0.0.1", str(LOCAL_HTTP_PORT)], check=False)
                    subprocess.run(["networksetup", "-setsecurewebproxy", svc, "127.0.0.1", str(LOCAL_HTTP_PORT)], check=False)
                    subprocess.run(["networksetup", "-setsocksfirewallproxy", svc, "127.0.0.1", str(LOCAL_SOCKS_PORT)], check=False)
                    subprocess.run(["networksetup", "-setproxybypassdomains", svc, "localhost", "127.0.0.1", "*.ir"], check=False)
                else:
                    subprocess.run(["networksetup", "-setwebproxystate", svc, "off"], check=False)
                    subprocess.run(["networksetup", "-setsecurewebproxystate", svc, "off"], check=False)
                    subprocess.run(["networksetup", "-setsocksfirewallproxystate", svc, "off"], check=False)
            return True
        except Exception:
            return False
    return False


class ShellProxyRequest(BaseModel):
    enabled: bool


class SystemProxyRequest(BaseModel):
    enabled: bool


class LanShareRequest(BaseModel):
    enabled: bool


class ClientRunner:
    def __init__(self) -> None:
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.active_exit_id: Optional[int] = None
        self.active_exit_name: Optional[str] = None
        self.config_path = Path(tempfile.gettempdir()) / "kiangate_client_xray.json"

        # Persisted backend-only state (never leaked to browser)
        self.server_url: str = ""
        self.client_token: str = ""
        self.xray_uuid: str = ""
        self.device_id: str = str(uuid_lib.uuid4())
        self.session_id: str = ""
        self.routing_mode: str = "smart"  # "smart" (Iran direct, foreign proxy) | "direct_all" (bypass all)
        self.shell_proxy_enabled: bool = False
        self.system_proxy_enabled: bool = False
        self.lan_share: bool = False
        self.tls_enabled: bool = False
        self.tls_cert_sha256: str = ""
        self.portal_data: Optional[dict[str, Any]] = None
        self.exits_internal: list[dict[str, Any]] = []
        self._hb_task: Optional[asyncio.Task] = None
        self._test_task: Optional[asyncio.Task] = None
        self.test_running: bool = False
        self.test_done: int = 0
        self.test_total: int = 0
        self.test_results: dict[int, dict[str, Any]] = {}

    def load_state(self) -> None:
        if not STATE_FILE.is_file():
            return
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            self.server_url = data.get("server_url", "")
            self.client_token = data.get("client_token", "")
            self.xray_uuid = data.get("xray_uuid", "")
            self.device_id = data.get("device_id") or str(uuid_lib.uuid4())
            self.session_id = data.get("session_id", "")
            self.routing_mode = data.get("routing_mode", "smart")
            self.shell_proxy_enabled = bool(data.get("shell_proxy_enabled", False))
            self.lan_share = bool(data.get("lan_share", False))
            self.tls_enabled = bool(data.get("tls_enabled", False))
            self.tls_cert_sha256 = data.get("tls_cert_sha256", "")
            self.active_exit_id = data.get("active_exit_id")
            self.exits_internal = data.get("exits_internal", [])
            self.portal_data = data.get("portal_data")
        except Exception:
            pass

    def save_state(self) -> None:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(
                json.dumps({
                    "server_url": self.server_url,
                    "client_token": self.client_token,
                    "xray_uuid": self.xray_uuid,
                    "device_id": self.device_id,
                    "session_id": self.session_id,
                    "routing_mode": self.routing_mode,
                    "shell_proxy_enabled": self.shell_proxy_enabled,
                    "lan_share": self.lan_share,
                    "tls_enabled": self.tls_enabled,
                    "tls_cert_sha256": self.tls_cert_sha256,
                    "active_exit_id": self.active_exit_id,
                    "portal_data": self.portal_data,
                    "exits_internal": self.exits_internal,
                }),
                encoding="utf-8",
            )
        except Exception:
            pass

    @property
    def is_connected(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def disconnect(self, notify_server: bool = True) -> None:
        if self._hb_task and not self._hb_task.done():
            self._hb_task.cancel()
            self._hb_task = None
        if self.proc is not None and self.proc.returncode is None:
            try:
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), timeout=2.5)
            except Exception:
                self.proc.kill()
        self.proc = None
        self.active_exit_id = None
        self.active_exit_name = None
        if self.system_proxy_enabled:
            _set_system_proxy(False)
            self.system_proxy_enabled = False
        if notify_server and self.server_url and self.client_token and self.session_id:
            try:
                async with httpx.AsyncClient(timeout=4.0, verify=False) as client:
                    await client.post(
                        f"{self.server_url}/api/client-portal/logout",
                        json={"token": self.client_token, "session_id": self.session_id},
                        headers={"X-KianGate-Client": "1"},
                    )
            except Exception:
                pass
        self.save_state()

    def start_heartbeat(self) -> None:
        if self._hb_task is None or self._hb_task.done():
            self._hb_task = asyncio.create_task(self._heartbeat_loop())

    async def _heartbeat_loop(self) -> None:
        while self.is_connected and self.server_url and self.client_token and self.session_id:
            await asyncio.sleep(15)
            if not self.is_connected:
                break
            try:
                async with httpx.AsyncClient(timeout=6.0, verify=False) as client:
                    r = await client.post(
                        f"{self.server_url}/api/client-portal/heartbeat",
                        json={"token": self.client_token, "session_id": self.session_id},
                        headers={"X-KianGate-Client": "1"},
                    )
                    if r.status_code in (403, 409):
                        await self.disconnect(notify_server=False)
                        break
            except Exception:
                pass

    async def connect_by_id(self, exit_id: int) -> None:
        ex = next((e for e in self.exits_internal if int(e["id"]) == exit_id), None)
        if not ex or not self.xray_uuid:
            raise HTTPException(status_code=404, detail="Exit not found or client not configured")

        await self.disconnect(notify_server=False)
        geoip_exists = (Path(XRAY_ASSETS_DIR) / "geoip.dat").is_file()
        geosite_exists = (Path(XRAY_ASSETS_DIR) / "geosite.dat").is_file()

        bypass_ips = ["geoip:private", "geoip:ir"] if geoip_exists else [
            "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"
        ]
        bypass_domains = ["geosite:category-ir", "domain:.ir"] if geosite_exists else ["domain:.ir"]

        listen_addr = "0.0.0.0" if self.lan_share else "127.0.0.1"
        cfg = {
            "log": {"loglevel": "warning"},
            "inbounds": [
                {
                    "tag": "socks-in",
                    "listen": listen_addr,
                    "port": LOCAL_SOCKS_PORT,
                    "protocol": "socks",
                    "settings": {"auth": "noauth", "udp": True},
                    "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
                },
                {
                    "tag": "http-in",
                    "listen": listen_addr,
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
                            "users": [{"id": self.xray_uuid, "encryption": "none"}],
                        }]
                    },
                    "streamSettings": (
                        {
                            "network": "tcp",
                            "security": "tls",
                            "tlsSettings": {
                                "serverName": "KianGate",
                                "pinnedPeerCertSha256": self.tls_cert_sha256,
                                "verifyPeerCertByName": "KianGate",
                            },
                        }
                        if self.tls_enabled and self.tls_cert_sha256
                        else {"network": "tcp", "security": "none"}
                    ),
                },
                {"tag": "direct", "protocol": "freedom"},
            ],
            "routing": {
                "domainStrategy": "IPIfNonMatch",
                "rules": (
                    [{"type": "field", "network": "tcp,udp", "outboundTag": "direct"}]
                    if self.routing_mode == "direct_all"
                    else [
                        {"type": "field", "ip": bypass_ips, "outboundTag": "direct"},
                        {"type": "field", "domain": bypass_domains, "outboundTag": "direct"},
                        {"type": "field", "network": "tcp,udp", "outboundTag": "proxy"},
                    ]
                ),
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
        self.save_state()
        self.start_heartbeat()

    def sanitized_portal(self) -> Optional[dict[str, Any]]:
        """Returns ONLY safe display metadata to the browser—never server_host, exit_port, or uuid."""
        if not self.portal_data:
            return None
        return {
            "username": self.portal_data.get("username"),
            "enabled": self.portal_data.get("enabled"),
            "revoked_reason": self.portal_data.get("revoked_reason"),
            "quota_mb": self.portal_data.get("quota_mb"),
            "used_mb": self.portal_data.get("used_mb"),
            "remaining_mb": self.portal_data.get("remaining_mb"),
            "expires_at": self.portal_data.get("expires_at"),
            "exits": [
                {"id": e["id"], "name": e["name"], "protocol": e["protocol"]}
                for e in self.exits_internal
            ],
        }


runner = ClientRunner()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    runner.load_state()
    if runner.active_exit_id and runner.exits_internal and runner.xray_uuid:
        try:
            await runner.connect_by_id(runner.active_exit_id)
        except Exception:
            pass
    yield
    if runner.proc is not None and runner.proc.returncode is None:
        runner.proc.terminate()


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
                "streamSettings": (
                    {
                        "network": "tcp",
                        "security": "tls",
                        "tlsSettings": {
                            "serverName": "KianGate",
                            "pinnedPeerCertSha256": runner.tls_cert_sha256,
                            "verifyPeerCertByName": "KianGate",
                        },
                    }
                    if runner.tls_enabled and runner.tls_cert_sha256
                    else {"network": "tcp", "security": "none"}
                ),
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


@app.get("/api/state")
async def get_saved_state():
    return {
        "configured": bool(runner.server_url and runner.client_token),
        "server_url": runner.server_url,
        "portal": runner.sanitized_portal(),
        "status": {
            "connected": runner.is_connected,
            "active_exit_id": runner.active_exit_id,
            "active_exit_name": runner.active_exit_name,
            "routing_mode": runner.routing_mode,
            "shell_proxy_enabled": runner.shell_proxy_enabled,
            "system_proxy_enabled": runner.system_proxy_enabled,
            "lan_share": runner.lan_share,
            "is_windows": os.name == "nt",
            "is_macos": (os.name != "nt" and os.uname().sysname == "Darwin"),
            "socks_proxy": f"127.0.0.1:{LOCAL_SOCKS_PORT}",
            "http_proxy": f"127.0.0.1:{LOCAL_HTTP_PORT}",
        },
    }


@app.get("/api/status")
async def status():
    return {
        "connected": runner.is_connected,
        "active_exit_id": runner.active_exit_id,
        "active_exit_name": runner.active_exit_name,
        "routing_mode": runner.routing_mode,
        "shell_proxy_enabled": runner.shell_proxy_enabled,
        "system_proxy_enabled": runner.system_proxy_enabled,
        "lan_share": runner.lan_share,
        "is_windows": os.name == "nt",
        "is_macos": (os.name != "nt" and os.uname().sysname == "Darwin"),
        "socks_proxy": f"127.0.0.1:{LOCAL_SOCKS_PORT}",
        "http_proxy": f"127.0.0.1:{LOCAL_HTTP_PORT}",
    }


@app.post("/api/routing-mode")
async def set_routing_mode(payload: RoutingModeRequest):
    if payload.mode not in ("smart", "direct_all"):
        raise HTTPException(status_code=400, detail="Mode must be 'smart' or 'direct_all'")
    runner.routing_mode = payload.mode
    runner.save_state()
    if runner.is_connected and runner.active_exit_id:
        await runner.connect_by_id(runner.active_exit_id)
    return {"routing_mode": runner.routing_mode}


@app.post("/api/shell-proxy")
async def set_shell_proxy(payload: ShellProxyRequest):
    runner.shell_proxy_enabled = payload.enabled
    runner.save_state()
    env_file = Path.home() / ".kiangate_shell_env"
    if payload.enabled:
        env_file.write_text(
            f"export http_proxy=http://127.0.0.1:{LOCAL_HTTP_PORT}\n"
            f"export https_proxy=http://127.0.0.1:{LOCAL_HTTP_PORT}\n"
            f"export all_proxy=socks5h://127.0.0.1:{LOCAL_SOCKS_PORT}\n"
            f"export HTTP_PROXY=http://127.0.0.1:{LOCAL_HTTP_PORT}\n"
            f"export HTTPS_PROXY=http://127.0.0.1:{LOCAL_HTTP_PORT}\n"
            f"export ALL_PROXY=socks5h://127.0.0.1:{LOCAL_SOCKS_PORT}\n"
            f"export NO_PROXY=localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,.ir\n",
            encoding="utf-8",
        )
    else:
        env_file.write_text(
            "unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY\n",
            encoding="utf-8",
        )
    return {"shell_proxy_enabled": runner.shell_proxy_enabled, "env_file": str(env_file)}


@app.post("/api/system-proxy")
async def set_system_proxy(payload: SystemProxyRequest):
    ok = _set_system_proxy(payload.enabled)
    if not ok and (os.name == "nt" or (os.name != "nt" and os.uname().sysname == "Darwin")):
        raise HTTPException(status_code=500, detail="Failed to update system proxy settings")
    runner.system_proxy_enabled = payload.enabled
    runner.save_state()
    return {"system_proxy_enabled": runner.system_proxy_enabled}


@app.post("/api/lan-share")
async def set_lan_share(payload: LanShareRequest):
    runner.lan_share = payload.enabled
    runner.save_state()
    if runner.is_connected and runner.active_exit_id:
        await runner.connect_by_id(runner.active_exit_id)
    return {"lan_share": runner.lan_share}


@app.get("/ios.pac")
async def ios_pac_file(request: Request):
    """Proxy Auto-Config (PAC) for iOS / iPadOS Wi-Fi Automatic Proxy with Iran bypass."""
    host = request.url.hostname or "127.0.0.1"
    pac = f"""function FindProxyForURL(url, host) {{
  if (isPlainHostName(host) ||
      shExpMatch(host, "*.ir") ||
      isInNet(dnsResolve(host), "10.0.0.0", "255.0.0.0") ||
      isInNet(dnsResolve(host), "172.16.0.0", "255.240.0.0") ||
      isInNet(dnsResolve(host), "192.168.0.0", "255.255.0.0") ||
      isInNet(dnsResolve(host), "127.0.0.0", "255.0.0.0")) {{
    return "DIRECT";
  }}
  return "PROXY {host}:{LOCAL_HTTP_PORT}; SOCKS5 {host}:{LOCAL_SOCKS_PORT}; DIRECT";
}}
"""
    return PlainTextResponse(content=pac, media_type="application/x-ns-proxy-autoconfig")


@app.post("/api/stop-service")
async def stop_client_service():
    await runner.disconnect()

    async def _delayed_exit():
        await asyncio.sleep(0.5)
        os._exit(0)

    asyncio.create_task(_delayed_exit())
    return {"status": "stopping"}


@app.post("/api/fetch-portal")
async def fetch_portal(payload: ConnectPortalRequest):
    raw_srv = payload.server_url.strip().rstrip("/")
    tok = payload.client_uuid.strip()

    candidates: list[str] = []
    if raw_srv.startswith(("https://", "http://")):
        candidates.append(raw_srv)
        alt = raw_srv.replace("http://", "https://", 1) if raw_srv.startswith("http://") else raw_srv.replace("https://", "http://", 1)
        candidates.append(alt)
    else:
        candidates.extend([f"https://{raw_srv}", f"http://{raw_srv}"])

    last_exc: Optional[Exception] = None
    data = None
    srv = candidates[0]
    for cand in candidates:
        url = f"{cand}/api/client-portal/auth"
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                r = await client.post(
                    url,
                    json={"token": tok, "device_id": runner.device_id},
                    headers={"X-KianGate-Client": "1"},
                )
                if r.status_code == 200:
                    data = r.json()
                    srv = cand
                    break
                raise HTTPException(status_code=r.status_code, detail=r.text)
        except HTTPException:
            raise
        except Exception as exc:
            last_exc = exc
            continue

    if data is None:
        raise HTTPException(status_code=502, detail=f"Cannot reach KianGate server: {last_exc}")

    runner.server_url = srv
    runner.client_token = tok
    runner.xray_uuid = data.get("xray_uuid", "")
    runner.session_id = data.get("session_id", "")
    runner.tls_enabled = bool(data.get("tls_enabled", False))
    runner.tls_cert_sha256 = data.get("tls_cert_sha256", "")
    runner.exits_internal = data.get("exits", [])
    runner.portal_data = data
    runner.save_state()
    return runner.sanitized_portal()


@app.post("/api/test-exits")
async def test_exits(payload: TestExitsRequest):
    if not runner.exits_internal or not runner.xray_uuid:
        raise HTTPException(status_code=400, detail="Fetch exits first")
    if runner.test_running:
        return {"status": "already_running", "total": runner.test_total}

    targets = runner.exits_internal
    if payload.exit_ids:
        id_set = {int(i) for i in payload.exit_ids}
        targets = [ex for ex in runner.exits_internal if int(ex["id"]) in id_set]
    if not targets:
        raise HTTPException(status_code=400, detail="No matching exits selected")

    runner.test_running = True
    runner.test_done = 0
    runner.test_total = len(targets)
    runner.test_results = {}

    async def _run_batch():
        sem = asyncio.Semaphore(20)

        async def _one(ex: dict[str, Any]):
            if not runner.test_running:
                return
            res = await _test_single_exit(ex, runner.xray_uuid, sem, payload.measure_speed)
            runner.test_results[int(ex["id"])] = res
            runner.test_done += 1

        try:
            await asyncio.gather(*[_one(ex) for ex in targets])
        except asyncio.CancelledError:
            pass
        finally:
            runner.test_running = False

    runner._test_task = asyncio.create_task(_run_batch())
    return {"status": "started", "total": runner.test_total}


@app.get("/api/test-status")
async def test_status():
    return {
        "running": runner.test_running,
        "done": runner.test_done,
        "total": runner.test_total,
        "results": runner.test_results,
    }


@app.post("/api/test-stop")
async def test_stop():
    runner.test_running = False
    if runner._test_task and not runner._test_task.done():
        runner._test_task.cancel()
    return {"status": "stopped"}


@app.post("/api/connect")
async def connect_exit(payload: ActivateExitRequest):
    try:
        await runner.connect_by_id(payload.exit_id)
        return {"status": "connected", "exit_id": runner.active_exit_id}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/disconnect")
async def disconnect_exit():
    await runner.disconnect()
    return {"status": "disconnected"}


if __name__ == "__main__":
    port = int(os.environ.get("CLIENT_UI_PORT", "9090"))
    uvicorn.run(app, host="0.0.0.0", port=port)
