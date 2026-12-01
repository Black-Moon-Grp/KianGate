import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

# Isolate DB & data dir for tests before importing app
_TMP_DIR = tempfile.mkdtemp(prefix="kiangate_test_")
os.environ["DATA_DIR"] = _TMP_DIR
os.environ["JWT_SECRET"] = "test-secret-key-for-ci-pipeline-32chars"
os.environ["XRAY_BIN"] = "/nonexistent/xray"

from server.link_parser import parse_link, parse_links_bulk
from server.main import app
from server.security import (
    create_access_token,
    decode_access_token,
    decrypt_token,
    encrypt_token,
    hash_password,
    verify_password,
)


def test_password_hashing():
    h = hash_password("StrongPass123!")
    assert verify_password("StrongPass123!", h) is True
    assert verify_password("WrongPass", h) is False


def test_jwt_roundtrip():
    tok = create_access_token("admin")
    assert decode_access_token(tok) == "admin"
    assert decode_access_token("invalid.jwt.token") is None


def test_token_fernet_encryption():
    raw = "kg_random_secret_token_value_123456"
    enc = encrypt_token(raw)
    assert enc != raw
    assert decrypt_token(enc) == raw
    assert decrypt_token("corrupted") is None


def test_link_parser_valid_and_invalid():
    vless = parse_link("vless://11111111-1111-1111-1111-111111111111@1.2.3.4:443?type=tcp&security=tls#TestNode")
    assert vless.protocol == "vless"
    assert vless.address == "1.2.3.4"
    assert vless.port == 443

    with pytest.raises(ValueError):
        parse_link("http://not-a-v2ray-link.com")

    parsed, errs = parse_links_bulk("\n\n   \n# comment\n\nvless://11111111-1111-1111-1111-111111111111@1.2.3.4:443#N1\n\n")
    assert len(parsed) == 1
    assert len(errs) == 0


def test_owasp_headers_and_client_security():
    with TestClient(app) as client:
        r = client.get("/")
        assert r.status_code == 200
        assert r.headers.get("x-content-type-options") == "nosniff"
        assert r.headers.get("x-frame-options") == "DENY"
        assert r.headers.get("referrer-policy") == "no-referrer"

        # Login as default admin
        login = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200
        assert login.headers.get("cache-control") == "no-store"
        jwt_tok = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {jwt_tok}"}

        # Test importing and deleting an exit config
        imp = client.post(
            "/api/exits/import",
            json={"links_text": "vless://11111111-1111-1111-1111-111111111111@1.2.3.4:443?type=tcp&security=none#CIExit"},
            headers=headers,
        )
        assert imp.status_code == 200
        assert imp.json()["imported"] == 1
        del_all = client.delete("/api/exits/all", headers=headers)
        assert del_all.status_code == 200

        # Create client & verify View Token returns exact token
        c = client.post("/api/clients", json={"username": "ci_user", "quota_mb": 500, "expires_in_days": 7}, headers=headers)
        assert c.status_code == 200
        cdata = c.json()
        raw_tok = cdata["client_token"]
        assert raw_tok.startswith("kg_")

        view = client.get(f"/api/clients/{cdata['id']}/token", headers=headers)
        assert view.status_code == 200
        assert view.json()["client_token"] == raw_tok

        # Direct browser access without X-KianGate-Client header must be blocked (403)
        blocked = client.post("/api/client-portal/auth", json={"token": raw_tok, "device_id": "d1"})
        assert blocked.status_code == 403

        # Valid client auth from device 1
        a1 = client.post(
            "/api/client-portal/auth",
            json={"token": raw_tok, "device_id": "dev1"},
            headers={"X-KianGate-Client": "1"},
        )
        assert a1.status_code == 200
        sid1 = a1.json()["session_id"]

        # Second concurrent device must be rejected (409)
        a2 = client.post(
            "/api/client-portal/auth",
            json={"token": raw_tok, "device_id": "dev2"},
            headers={"X-KianGate-Client": "1"},
        )
        assert a2.status_code == 409

        # Logout device 1, then device 2 succeeds
        lo = client.post(
            "/api/client-portal/logout",
            json={"token": raw_tok, "session_id": sid1},
            headers={"X-KianGate-Client": "1"},
        )
        assert lo.status_code == 200
        a2_ok = client.post(
            "/api/client-portal/auth",
            json={"token": raw_tok, "device_id": "dev2"},
            headers={"X-KianGate-Client": "1"},
        )
        assert a2_ok.status_code == 200
