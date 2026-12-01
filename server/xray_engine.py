import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from server.config import settings
from server.database import AsyncSessionLocal
from server.models import ClientAccount, ExitConfig
from server.xray_grpc import XrayGrpcClient

logger = logging.getLogger(__name__)


class KianGateXrayEngine:
    """
    Runs a single multi-exit Xray-core instance:
    - Each enabled ExitConfig gets a dedicated VLESS+TCP inbound on `exit.exit_port`
      (`in-exit-{id}`) routed strictly to `exit-{id}` outbound.
    - All Iran & private traffic (`geoip:ir`, `geosite:category-ir`, `domain:.ir`, `geoip:private`)
      bypasses proxies and goes directly via `freedom`.
    - Client accounts (UUIDs) are dynamically synced across all active exit inbounds via gRPC.
    """

    def __init__(self) -> None:
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._lock = asyncio.Lock()
        self.grpc = XrayGrpcClient(settings.XRAY_GRPC_ADDR)
        self.active_inbound_tags: list[str] = []

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def build_and_reload(self) -> None:
        async with self._lock:
            async with AsyncSessionLocal() as db:
                exits = (
                    await db.execute(
                        select(ExitConfig).where(ExitConfig.enabled == True).order_by(ExitConfig.id.asc())
                    )
                ).scalars().all()
                clients = (
                    await db.execute(select(ClientAccount).where(ClientAccount.enabled == True))
                ).scalars().all()

            grpc_host, grpc_port_str = settings.XRAY_GRPC_ADDR.rsplit(":", 1)
            vless_clients = [{"id": c.uuid, "email": c.email, "level": 0} for c in clients]

            inbounds = [
                {
                    "tag": "api",
                    "listen": grpc_host,
                    "port": int(grpc_port_str),
                    "protocol": "dokodemo-door",
                    "settings": {"address": grpc_host},
                }
            ]
            outbounds = [
                {"tag": "direct", "protocol": "freedom", "settings": {"domainStrategy": "UseIPv4"}},
                {"tag": "block", "protocol": "blackhole", "settings": {"response": {"type": "http"}}},
            ]

            geoip_exists = (settings.assets_path / "geoip.dat").is_file()
            geosite_exists = (settings.assets_path / "geosite.dat").is_file()

            routing_rules = [
                {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
            ]

            # Iran & private IP direct bypass
            bypass_ips = ["geoip:private", "geoip:ir"] if geoip_exists else [
                "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"
            ]
            bypass_domains = ["geosite:category-ir", "domain:.ir"] if geosite_exists else ["domain:.ir"]
            routing_rules.append({"type": "field", "ip": bypass_ips, "outboundTag": "direct"})
            routing_rules.append({"type": "field", "domain": bypass_domains, "outboundTag": "direct"})

            cert_path = settings.data_path / "cert.pem"
            key_path = settings.data_path / "key.pem"
            tls_enabled = cert_path.is_file() and key_path.is_file()

            inbound_tags: list[str] = []
            for ex in exits:
                in_tag = f"in-exit-{ex.id}"
                out_tag = f"exit-{ex.id}"
                inbound_tags.append(in_tag)

                stream_cfg = {"network": "tcp", "security": "none"}
                if tls_enabled:
                    stream_cfg = {
                        "network": "tcp",
                        "security": "tls",
                        "tlsSettings": {
                            "certificates": [
                                {"certificateFile": cert_path.as_posix(), "keyFile": key_path.as_posix()}
                            ]
                        },
                    }

                inbounds.append({
                    "tag": in_tag,
                    "listen": "0.0.0.0",
                    "port": ex.exit_port,
                    "protocol": "vless",
                    "settings": {"clients": vless_clients, "decryption": "none"},
                    "streamSettings": stream_cfg,
                    "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
                })

                out_obj = json.loads(ex.xray_outbound_json)
                out_obj["tag"] = out_tag
                outbounds.append(out_obj)

                routing_rules.append({
                    "type": "field",
                    "inboundTag": [in_tag],
                    "outboundTag": out_tag,
                })

            self.active_inbound_tags = inbound_tags
            config = {
                "log": {"loglevel": "warning"},
                "stats": {},
                "api": {"tag": "api", "services": ["HandlerService", "StatsService"]},
                "policy": {
                    "levels": {"0": {"statsUserUplink": True, "statsUserDownlink": True}},
                    "system": {"statsInboundUplink": True, "statsInboundDownlink": True},
                },
                "inbounds": inbounds,
                "outbounds": outbounds,
                "routing": {"domainStrategy": "IPIfNonMatch", "rules": routing_rules},
            }

            tmp_path = settings.xray_config_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
            tmp_path.replace(settings.xray_config_path)

            if not os.path.isfile(settings.XRAY_BIN):
                logger.warning("Xray binary not found at %s; skipping process start", settings.XRAY_BIN)
                return

            await self.stop()
            env = os.environ.copy()
            env["XRAY_LOCATION_ASSET"] = settings.XRAY_ASSETS_DIR
            self._proc = await asyncio.create_subprocess_exec(
                settings.XRAY_BIN, "run", "-c", str(settings.xray_config_path),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            await asyncio.sleep(0.4)
            if self._proc.returncode is not None and self._proc.stderr:
                err = (await self._proc.stderr.read()).decode("utf-8", errors="replace")
                logger.error("Xray failed to start: %s", err)
                raise RuntimeError(f"Xray failed to start: {err[:300]}")
            logger.info("KianGate Xray running with %d exit(s)", len(exits))

    async def stop(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=3.0)
            except Exception:
                self._proc.kill()
            self._proc = None

    async def sync_client_add(self, email: str, uuid: str) -> None:
        if not self.is_running:
            return
        for tag in self.active_inbound_tags:
            await self.grpc.add_vless_user(tag, email, uuid)

    async def sync_client_remove(self, email: str) -> None:
        if not self.is_running:
            return
        for tag in self.active_inbound_tags:
            await self.grpc.remove_user(tag, email)

    async def poll_stats_and_enforce_quotas(self) -> None:
        if not self.is_running:
            return
        try:
            stats = await self.grpc.query_user_stats(reset=True)
        except Exception:
            return

        now = datetime.now(timezone.utc)
        to_revoke: list[str] = []

        async with AsyncSessionLocal() as db:
            clients = (await db.execute(select(ClientAccount))).scalars().all()
            for c in clients:
                if c.email in stats:
                    up, down = stats[c.email]
                    c.upload_bytes = (c.upload_bytes or 0) + up
                    c.download_bytes = (c.download_bytes or 0) + down

                if not c.enabled:
                    continue

                reason: Optional[str] = None
                if c.quota_bytes > 0 and c.total_used_bytes >= c.quota_bytes:
                    reason = "quota_exceeded"
                elif c.expires_at is not None:
                    exp = c.expires_at if c.expires_at.tzinfo else c.expires_at.replace(tzinfo=timezone.utc)
                    if now >= exp:
                        reason = "expired"

                if reason:
                    c.enabled = False
                    c.revoked_reason = reason
                    to_revoke.append(c.email)

            await db.commit()

        for email in to_revoke:
            logger.info("Revoking client %s across %d exits", email, len(self.active_inbound_tags))
            await self.sync_client_remove(email)


xray_engine = KianGateXrayEngine()
