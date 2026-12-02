from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from pathlib import Path
import secrets
import time
from typing import Optional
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
    ClientPortalAuthRequest,
    ClientResponse,
    ClientSessionRequest,
    ClientUpdate,
    ExitConfigResponse,
    LoginRequest,
    SettingsUpdate,
    TokenResponse,
)
from server.security import (
    create_access_token,
    decode_access_token,
    decrypt_token,
    encrypt_token,
    hash_password,
    verify_password,
)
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

_RATE_BUCKETS: dict[str, list[float]] = defaultdict(list)


def _check_rate_limit(request: Request, max_calls: int = 12, window_sec: int = 60) -> None:
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    bucket = [t for t in _RATE_BUCKETS[ip] if now - t < window_sec]
    if len(bucket) >= max_calls:
        _RATE_BUCKETS[ip] = bucket
        raise HTTPException(status_code=429, detail="Too many attempts. Please try again later.")
    bucket.append(now)
    _RATE_BUCKETS[ip] = bucket


@app.middleware("http")
async def owasp_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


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
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    _check_rate_limit(request)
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


@app.delete("/api/exits/all")
async def delete_all_exits(_: AdminUser = Depends(get_admin), db: AsyncSession = Depends(get_db)):
    from sqlalchemy import delete as sql_delete
    res = await db.execute(sql_delete(ExitConfig))
    await db.commit()
    await xray_engine.build_and_reload()
    return {"deleted": res.rowcount or 0}


@app.post("/api/exits/bulk-delete")
async def bulk_delete_exits(
    payload: dict,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import delete as sql_delete
    ids = [int(i) for i in payload.get("ids", []) if str(i).isdigit()]
    if not ids:
        return {"deleted": 0}
    res = await db.execute(sql_delete(ExitConfig).where(ExitConfig.id.in_(ids)))
    await db.commit()
    await xray_engine.build_and_reload()
    return {"deleted": res.rowcount or 0}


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

    raw_token = f"kg_{secrets.token_urlsafe(32)}"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    token_enc = encrypt_token(raw_token)

    client = ClientAccount(
        username=payload.username,
        email=f"{payload.username}@kiangate.local",
        uuid=str(uuid_lib.uuid4()),
        token_hash=token_hash,
        token_enc=token_enc,
        enabled=payload.enabled,
        quota_bytes=quota_bytes,
        expires_at=expires_at,
    )
    db.add(client)
    await db.commit()
    await db.refresh(client)

    if client.enabled:
        await xray_engine.sync_client_add(client.email, client.uuid)

    resp = ClientResponse.model_validate(client)
    resp.client_token = raw_token
    return resp


@app.get("/api/clients/{client_id}/token")
async def view_client_token(
    client_id: int,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    client = await db.get(ClientAccount, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    token = decrypt_token(client.token_enc) if client.token_enc else None
    if not token:
        raise HTTPException(status_code=404, detail="Token unavailable; click New Token to generate one")
    return {"username": client.username, "client_token": token}


@app.post("/api/clients/{client_id}/regenerate-token", response_model=ClientResponse)
async def regenerate_client_token(
    client_id: int,
    _: AdminUser = Depends(get_admin),
    db: AsyncSession = Depends(get_db),
):
    client = await db.get(ClientAccount, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    raw_token = f"kg_{secrets.token_urlsafe(32)}"
    client.token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    client.token_enc = encrypt_token(raw_token)
    await db.commit()
    await db.refresh(client)
    resp = ClientResponse.model_validate(client)
    resp.client_token = raw_token
    return resp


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


@app.post("/api/client-portal/auth")
async def client_portal_auth(
    payload: ClientPortalAuthRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticates a KianGate Client using a one-way SHA-256 hashed token.
    Never exposes raw vless:// links to browsers or external V2Ray apps.
    """
    _check_rate_limit(request)
    if request.headers.get("X-KianGate-Client") != "1":
        raise HTTPException(
            status_code=403,
            detail="Direct browser or V2Ray app access is disabled. Use the KianGate Client.",
        )

    token_hash = hashlib.sha256(payload.token.strip().encode("utf-8")).hexdigest()
    client = (
        await db.execute(select(ClientAccount).where(ClientAccount.token_hash == token_hash))
    ).scalar_one_or_none()
    if not client or not client.enabled:
        raise HTTPException(status_code=403, detail="Invalid or disabled client token")

    now = datetime.now(timezone.utc)
    if client.active_device_id and client.active_device_id != payload.device_id and client.active_session_at:
        last_seen = client.active_session_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        if (now - last_seen).total_seconds() < 45:
            raise HTTPException(
                status_code=409,
                detail="Maximum 1 concurrent session allowed. Another device is currently connected.",
            )

    session_id = secrets.token_urlsafe(24)
    client.active_device_id = payload.device_id
    client.active_session_id = session_id
    client.active_session_at = now
    await db.commit()

    host = await _get_public_host(db)
    exits = (
        await db.execute(select(ExitConfig).where(ExitConfig.enabled == True).order_by(ExitConfig.id.asc()))
    ).scalars().all()

    quota_mb = round(client.quota_bytes / (1024 * 1024), 2) if client.quota_bytes > 0 else 0
    used_mb = round(client.total_used_bytes / (1024 * 1024), 2)
    remaining_mb = max(0.0, round(quota_mb - used_mb, 2)) if quota_mb > 0 else None

    cert_path = settings.data_path / "cert.pem"
    tls_cert_sha256 = ""
    if cert_path.is_file():
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes
            cert_obj = x509.load_pem_x509_certificate(cert_path.read_bytes())
            tls_cert_sha256 = cert_obj.fingerprint(hashes.SHA256()).hex()
        except Exception:
            pass

    return {
        "username": client.username,
        "xray_uuid": client.uuid,
        "session_id": session_id,
        "tls_enabled": cert_path.is_file(),
        "tls_cert_sha256": tls_cert_sha256,
        "enabled": client.enabled,
        "revoked_reason": client.revoked_reason,
        "quota_mb": quota_mb,
        "used_mb": used_mb,
        "remaining_mb": remaining_mb,
        "expires_at": client.expires_at.isoformat() if client.expires_at else None,
        "exits": [
            {
                "id": e.id,
                "name": e.name,
                "protocol": e.protocol,
                "exit_port": e.exit_port,
                "server_host": host,
            }
            for e in exits
        ],
    }


@app.post("/api/client-portal/heartbeat")
async def client_portal_heartbeat(
    payload: ClientSessionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    _check_rate_limit(request)
    if request.headers.get("X-KianGate-Client") != "1":
        raise HTTPException(status_code=403, detail="Forbidden")
    token_hash = hashlib.sha256(payload.token.strip().encode("utf-8")).hexdigest()
    client = (
        await db.execute(select(ClientAccount).where(ClientAccount.token_hash == token_hash))
    ).scalar_one_or_none()
    if not client or not client.enabled:
        raise HTTPException(status_code=403, detail="Account disabled or revoked")
    if client.active_session_id != payload.session_id:
        raise HTTPException(status_code=409, detail="Session expired or active on another device")
    client.active_session_at = datetime.now(timezone.utc)
    await db.commit()
    return {"valid": True}


@app.post("/api/client-portal/logout")
async def client_portal_logout(
    payload: ClientSessionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    _check_rate_limit(request)
    if request.headers.get("X-KianGate-Client") != "1":
        raise HTTPException(status_code=403, detail="Forbidden")
    token_hash = hashlib.sha256(payload.token.strip().encode("utf-8")).hexdigest()
    client = (
        await db.execute(select(ClientAccount).where(ClientAccount.token_hash == token_hash))
    ).scalar_one_or_none()
    if client and client.active_session_id == payload.session_id:
        client.active_device_id = None
        client.active_session_id = None
        client.active_session_at = None
        await db.commit()
    return {"status": "logged_out"}
