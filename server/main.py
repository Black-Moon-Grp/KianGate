import base64
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import io
import json
import logging
from pathlib import Path
from typing import Optional
from urllib.parse import quote
import uuid as uuid_lib

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
import httpx
import qrcode
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.config import settings
from server.database import AsyncSessionLocal, get_db, init_db
from server.link_parser import fetch_subscription, parse_links_bulk
from server.models import AdminUser, ClientAccount, ExitConfig, SystemSetting
from server.schemas import (
    BulkImportRequest,
    BulkImportResponse,
    ChangePasswordRequest,
    ClientCreate,
    ClientResponse,
    ClientUpdate,
    ExitConfigResponse,
    LoginRequest,
    SettingsUpdate,
    TokenResponse,
)
from server.security import create_access_token, decode_access_token, hash_password, verify_password
from server.xray_engine import xray_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
bearer = HTTPBearer(auto_error=False)
scheduler = AsyncIOScheduler(timezone="UTC")


async def _detect_public_ip() -> str:
    for url in ("https://api.ipify.org", "https://icanhazip.com"):
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                r = await client.get(url)
                if r.status_code == 200 and r.text.strip():
                    return r.text.strip()
        except Exception:
            continue
    return ""


async def _bootstrap() -> None:
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(AdminUser).limit(1))).scalar_one_or_none()
        if not admin:
            db.add(
                AdminUser(
                    username=settings.DEFAULT_ADMIN_USER,
                    password_hash=hash_password(settings.DEFAULT_ADMIN_PASS),
                )
            )
        pub = await db.get(SystemSetting, "public_host")
        if not pub:
            val = settings.PUBLIC_HOST.strip() or await _detect_public_ip()
            db.add(SystemSetting(key="public_host", value=val))
        await db.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await _bootstrap()
    try:
        await xray_engine.build_and_reload()
    except Exception as exc:
        logger.warning("Xray startup warning: %s", exc)
    scheduler.add_job(
        xray_engine.poll_stats_and_enforce_quotas,
        "interval",
        seconds=settings.STATS_POLL_INTERVAL_SEC,
        id="stats_poll",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)
    await xray_engine.stop()


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


async def get_admin(
    creds: HTTPAuthorizationCredentials = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> AdminUser:
    if not creds or not creds.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    username = decode_access_token(creds.credentials)
    if not username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    admin = (await db.execute(select(AdminUser).where(AdminUser.username == username))).scalar_one_or_none()
    if not admin:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Admin not found")
    return admin


async def _get_public_host(db: AsyncSession) -> str:
    row = await db.get(SystemSetting, "public_host")
    return row.value if row and row.value else "127.0.0.1"


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


# --- Auth ---
@app.post("/api/auth/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    admin = (await db.execute(select(AdminUser).where(AdminUser.username == payload.username))).scalar_one_or_none()
    if not admin or not verify_password(payload.password, admin.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return TokenResponse(access_token=create_access_token(admin.username), username=admin.username)


@app.post("/api/auth/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    admin: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    if not verify_password(payload.current_password, admin.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    admin.password_hash = hash_password(payload.new_password)
    await db.commit()
    return {"status": "updated"}


# --- System ---
@app.get("/api/system/overview")
async def overview(_: AdminUser = Depends(get_admin), db: AsyncSession = Depends(get_db)):
    exits = (await db.execute(select(ExitConfig))).scalars().all()
    clients = (await db.execute(select(ClientAccount))).scalars().all()
    return {
        "xray_running": xray_engine.is_running,
        "public_host": await _get_public_host(db),
        "total_exits": len(exits),
        "enabled_exits": sum(1 for e in exits if e.enabled),
        "total_clients": len(clients),
        "active_clients": sum(1 for c in clients if c.enabled),
        "total_traffic_bytes": sum(c.total_used_bytes for c in clients),
    }


@app.patch("/api/system/settings")
async def update_settings(
    payload: SettingsUpdate,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    if payload.public_host is not None:
        row = await db.get(SystemSetting, "public_host")
        if row:
            row.value = payload.public_host.strip()
        else:
            db.add(SystemSetting(key="public_host", value=payload.public_host.strip()))
        await db.commit()
    return {"status": "updated"}


# --- Exits (V2Ray Outbounds) ---
@app.get("/api/exits", response_model=list[ExitConfigResponse])
async def list_exits(_: AdminUser = Depends(get_admin), db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(ExitConfig).order_by(ExitConfig.id.asc()))).scalars().all()


@app.post("/api/exits/import", response_model=BulkImportResponse)
async def import_exits(
    payload: BulkImportRequest,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    chunks: list[str] = []
    errors: list[str] = []
    if payload.links_text and payload.links_text.strip():
        chunks.append(payload.links_text.strip())
    if payload.subscription_url and payload.subscription_url.strip():
        try:
            chunks.append(await fetch_subscription(payload.subscription_url.strip()))
        except Exception as exc:
            errors.append(f"Subscription fetch failed: {exc}")
    if not chunks and not errors:
        raise HTTPException(status_code=400, detail="Provide links_text or subscription_url")

    parsed_items, parse_errors = parse_links_bulk("\n".join(chunks))
    errors.extend(parse_errors)

    existing_links = set((await db.execute(select(ExitConfig.raw_link))).scalars().all())
    used_ports = set((await db.execute(select(ExitConfig.exit_port))).scalars().all())
    next_port = settings.EXIT_PORT_START

    imported = 0
    skipped = 0
    for item in parsed_items:
        if item.raw_link in existing_links:
            skipped += 1
            continue
        while next_port in used_ports:
            next_port += 1
        used_ports.add(next_port)
        existing_links.add(item.raw_link)
        db.add(
            ExitConfig(
                name=item.name,
                protocol=item.protocol,
                address=item.address,
                port=item.port,
                raw_link=item.raw_link,
                xray_outbound_json=json.dumps(item.xray_outbound),
                exit_port=next_port,
            )
        )
        imported += 1

    await db.commit()
    if imported > 0:
        await xray_engine.build_and_reload()
    return BulkImportResponse(imported=imported, skipped_duplicates=skipped, errors=errors[:50])


@app.patch("/api/exits/{exit_id}/toggle", response_model=ExitConfigResponse)
async def toggle_exit(exit_id: int, _: AdminUser = Depends(get_admin), db: AsyncSession = Depends(get_db)):
    row = await db.get(ExitConfig, exit_id)
    if not row:
        raise HTTPException(status_code=404, detail="Exit not found")
    row.enabled = not row.enabled
    await db.commit()
    await db.refresh(row)
    await xray_engine.build_and_reload()
    return row


@app.delete("/api/exits/{exit_id}")
async def delete_exit(exit_id: int, _: AdminUser = Depends(get_admin), db: AsyncSession = Depends(get_db)):
    row = await db.get(ExitConfig, exit_id)
    if not row:
        raise HTTPException(status_code=404, detail="Exit not found")
    await db.delete(row)
    await db.commit()
    await xray_engine.build_and_reload()
    return {"status": "deleted"}


# --- Clients (MB Quota & Days Expiration) ---
@app.get("/api/clients", response_model=list[ClientResponse])
async def list_clients(_: AdminUser = Depends(get_admin), db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(ClientAccount).order_by(ClientAccount.id.desc()))).scalars().all()


@app.post("/api/clients", response_model=ClientResponse)
async def create_client(
    payload: ClientCreate,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    exists = (await db.execute(select(ClientAccount).where(ClientAccount.username == payload.username))).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=400, detail="Username already exists")

    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days
        else None
    )
    quota_bytes = int(payload.quota_mb * 1024 * 1024) if payload.quota_mb > 0 else 0

    client = ClientAccount(
        username=payload.username,
        email=f"{payload.username}@kiangate.local",
        uuid=str(uuid_lib.uuid4()),
        enabled=payload.enabled,
        quota_bytes=quota_bytes,
        expires_at=expires_at,
    )
    db.add(client)
    await db.commit()
    await db.refresh(client)

    if client.enabled:
        await xray_engine.sync_client_add(client.email, client.uuid)
    return client


@app.patch("/api/clients/{client_id}", response_model=ClientResponse)
async def update_client(
    client_id: int,
    payload: ClientUpdate,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    client = await db.get(ClientAccount, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    if payload.quota_mb is not None:
        client.quota_bytes = int(payload.quota_mb * 1024 * 1024) if payload.quota_mb > 0 else 0
    if payload.clear_expiration:
        client.expires_at = None
    elif payload.expires_in_days is not None:
        client.expires_at = datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)
    if payload.reset_traffic:
        client.upload_bytes = 0
        client.download_bytes = 0
        client.revoked_reason = None
    if payload.enabled is not None:
        client.enabled = payload.enabled
        if payload.enabled:
            client.revoked_reason = None

    await db.commit()
    await db.refresh(client)
    if client.enabled:
        await xray_engine.sync_client_add(client.email, client.uuid)
    else:
        await xray_engine.sync_client_remove(client.email)
    return client


@app.delete("/api/clients/{client_id}")
async def delete_client(client_id: int, _: AdminUser = Depends(get_admin), db: AsyncSession = Depends(get_db)):
    client = await db.get(ClientAccount, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    email = client.email
    await db.delete(client)
    await db.commit()
    await xray_engine.sync_client_remove(email)
    return {"status": "deleted"}


@app.get("/api/clients/{client_id}/qr")
async def client_sub_qr(
    client_id: int,
    request: Request,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    client = await db.get(ClientAccount, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    sub_url = f"{str(request.base_url).rstrip('/')}/sub/{client.uuid}"
    img = qrcode.make(sub_url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")


# --- Public Client Portal & Subscription Endpoints ---
@app.get("/api/client-portal/{client_uuid}")
async def client_portal_info(client_uuid: str, db: AsyncSession = Depends(get_db)):
    """Used by the KianGate Client App to fetch all exits, user MB quota, and expiration."""
    client = (await db.execute(select(ClientAccount).where(ClientAccount.uuid == client_uuid))).scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Invalid client token")

    host = await _get_public_host(db)
    exits = (
        await db.execute(select(ExitConfig).where(ExitConfig.enabled == True).order_by(ExitConfig.id.asc()))
    ).scalars().all()

    quota_mb = round(client.quota_bytes / (1024 * 1024), 2) if client.quota_bytes > 0 else 0
    used_mb = round(client.total_used_bytes / (1024 * 1024), 2)
    remaining_mb = max(0.0, round(quota_mb - used_mb, 2)) if quota_mb > 0 else None

    return {
        "username": client.username,
        "uuid": client.uuid,
        "enabled": client.enabled,
        "revoked_reason": client.revoked_reason,
        "quota_mb": quota_mb,
        "used_mb": used_mb,
        "remaining_mb": remaining_mb,
        "expires_at": client.expires_at.isoformat() if client.expires_at else None,
        "public_host": host,
        "exits": [
            {
                "id": e.id,
                "name": e.name,
                "protocol": e.protocol,
                "exit_port": e.exit_port,
                "server_host": host,
                "vless_link": f"vless://{client.uuid}@{host}:{e.exit_port}?type=tcp&security=none&encryption=none#{quote(e.name)}",
            }
            for e in exits
        ],
    }


@app.get("/sub/{client_uuid}")
async def client_subscription(client_uuid: str, db: AsyncSession = Depends(get_db)):
    """Standard V2Ray subscription returning all server exits for v2rayNG / v2rayN / Streisand."""
    client = (await db.execute(select(ClientAccount).where(ClientAccount.uuid == client_uuid))).scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Subscription not found")

    host = await _get_public_host(db)
    exits = (
        await db.execute(select(ExitConfig).where(ExitConfig.enabled == True).order_by(ExitConfig.id.asc()))
    ).scalars().all()

    links = [
        f"vless://{client.uuid}@{host}:{e.exit_port}?type=tcp&security=none&encryption=none#{quote(e.name)}"
        for e in exits
    ]
    b64 = base64.b64encode("\n".join(links).encode("utf-8")).decode("ascii")
    expire_ts = int(client.expires_at.timestamp()) if client.expires_at else 0
    userinfo = (
        f"upload={client.upload_bytes}; download={client.download_bytes}; "
        f"total={client.quota_bytes}; expire={expire_ts}"
    )
    return PlainTextResponse(
        content=b64,
        headers={
            "Profile-Title": f"KianGate - {client.username}",
            "Subscription-Userinfo": userinfo,
            "Profile-Update-Interval": "1",
        },
    )
