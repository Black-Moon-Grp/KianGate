import base64
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx


@dataclass
class ParsedOutbound:
    name: str
    protocol: str
    address: str
    port: int
    raw_link: str
    xray_outbound: dict[str, Any]


def _b64_decode(data: str) -> str:
    data = data.strip().replace("-", "+").replace("_", "/")
    padding = (-len(data)) % 4
    if padding:
        data += "=" * padding
    return base64.b64decode(data).decode("utf-8", errors="replace")


def _validate_host_port(host: str, port: int) -> None:
    if not host or any(c.isspace() for c in host) or len(host) > 255:
        raise ValueError(f"Invalid server address: {host!r}")
    if not (1 <= port <= 65535):
        raise ValueError(f"Invalid server port: {port}")


def _build_stream_settings(params: dict[str, str], default_sni: str = "") -> dict[str, Any]:
    network = params.get("type", "tcp").lower()
    if network in ("", "raw"):
        network = "tcp"
    security = params.get("security", "none").lower()
    stream: dict[str, Any] = {"network": network, "security": security}

    host_header = params.get("host", "")
    path = params.get("path", "/")
    if network == "ws":
        ws_settings: dict[str, Any] = {"path": path or "/"}
        if host_header:
            ws_settings["headers"] = {"Host": host_header}
        stream["wsSettings"] = ws_settings
    elif network == "grpc":
        service_name = params.get("serviceName", "") or path.lstrip("/")
        stream["grpcSettings"] = {
            "serviceName": service_name,
            "multiMode": params.get("mode", "gun") == "multi",
        }
    elif network == "httpupgrade":
        hu: dict[str, Any] = {"path": path or "/"}
        if host_header:
            hu["host"] = host_header
        stream["httpupgradeSettings"] = hu
    elif network in ("xhttp", "splithttp"):
        xh: dict[str, Any] = {"path": path or "/"}
        if host_header:
            xh["host"] = host_header
        stream["xhttpSettings"] = xh

    sni = params.get("sni", "") or default_sni
    fp = params.get("fp", "")
    alpn_raw = params.get("alpn", "")
    alpn = [a.strip() for a in alpn_raw.split(",") if a.strip()] if alpn_raw else []
    allow_insecure = params.get("allowInsecure", "0") in ("1", "true", "True")

    if security == "tls":
        tls_settings: dict[str, Any] = {"allowInsecure": allow_insecure}
        if sni:
            tls_settings["serverName"] = sni
        if fp:
            tls_settings["fingerprint"] = fp
        if alpn:
            tls_settings["alpn"] = alpn
        stream["tlsSettings"] = tls_settings
    elif security == "reality":
        stream["realitySettings"] = {
            "show": False,
            "fingerprint": fp or "chrome",
            "serverName": sni,
            "publicKey": params.get("pbk", ""),
            "shortId": params.get("sid", ""),
            "spiderX": params.get("spx", "/"),
        }
    return stream


def parse_link(link: str) -> ParsedOutbound:
    link = link.strip()
    lower = link.lower()
    if lower.startswith("vless://"):
        parsed = urlparse(link)
        uuid = unquote(parsed.username or "")
        host = parsed.hostname or ""
        port = parsed.port or 443
        _validate_host_port(host, port)
        if not uuid:
            raise ValueError("VLESS link missing UUID")
        qs = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
        name = (unquote(parsed.fragment) if parsed.fragment else f"vless-{host}:{port}")[:120]
        user_obj: dict[str, Any] = {"id": uuid, "encryption": qs.get("encryption", "none") or "none"}
        if qs.get("flow"):
            user_obj["flow"] = qs["flow"]
        outbound = {
            "protocol": "vless",
            "settings": {"vnext": [{"address": host, "port": port, "users": [user_obj]}]},
            "streamSettings": _build_stream_settings(qs, default_sni=host),
        }
        return ParsedOutbound(name, "vless", host, port, link, outbound)

    if lower.startswith("vmess://"):
        data = json.loads(_b64_decode(link[8:]))
        host = str(data.get("add", "")).strip()
        port = int(data.get("port", 443))
        _validate_host_port(host, port)
        uuid = str(data.get("id", "")).strip()
        if not uuid:
            raise ValueError("VMess link missing UUID")
        name = str(data.get("ps") or f"vmess-{host}:{port}")[:120]
        params = {
            "type": str(data.get("net", "tcp") or "tcp").lower(),
            "security": "tls" if str(data.get("tls", "")).lower() == "tls" else "none",
            "sni": str(data.get("sni", "") or data.get("host", "") or ""),
            "host": str(data.get("host", "") or ""),
            "path": str(data.get("path", "/") or "/"),
            "fp": str(data.get("fp", "") or ""),
            "alpn": str(data.get("alpn", "") or ""),
        }
        outbound = {
            "protocol": "vmess",
            "settings": {
                "vnext": [{
                    "address": host,
                    "port": port,
                    "users": [{
                        "id": uuid,
                        "alterId": int(data.get("aid", 0) or 0),
                        "security": str(data.get("scy", "auto") or "auto"),
                    }],
                }]
            },
            "streamSettings": _build_stream_settings(params, default_sni=host),
        }
        return ParsedOutbound(name, "vmess", host, port, link, outbound)

    if lower.startswith("trojan://"):
        parsed = urlparse(link)
        password = unquote(parsed.username or "")
        host = parsed.hostname or ""
        port = parsed.port or 443
        _validate_host_port(host, port)
        if not password:
            raise ValueError("Trojan link missing password")
        qs = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
        qs.setdefault("security", "tls")
        name = (unquote(parsed.fragment) if parsed.fragment else f"trojan-{host}:{port}")[:120]
        outbound = {
            "protocol": "trojan",
            "settings": {"servers": [{"address": host, "port": port, "password": password}]},
            "streamSettings": _build_stream_settings(qs, default_sni=host),
        }
        return ParsedOutbound(name, "trojan", host, port, link, outbound)

    if lower.startswith("ss://"):
        rest = link[5:]
        name = ""
        if "#" in rest:
            rest, frag = rest.split("#", 1)
            name = unquote(frag)
        if "?" in rest:
            rest, _ = rest.split("?", 1)
        if "@" in rest:
            userinfo, hostport = rest.rsplit("@", 1)
            if ":" not in userinfo:
                userinfo = _b64_decode(userinfo)
            method, password = userinfo.split(":", 1)
        else:
            decoded = _b64_decode(rest)
            userinfo, hostport = decoded.rsplit("@", 1)
            method, password = userinfo.split(":", 1)
        m = re.match(r"^\[([^\]]+)\]:(\d+)$", hostport)
        if m:
            host, port = m.group(1), int(m.group(2))
        else:
            host, port_str = hostport.rsplit(":", 1)
            port = int(port_str)
        _validate_host_port(host, port)
        outbound = {
            "protocol": "shadowsocks",
            "settings": {"servers": [{"address": host, "port": port, "method": method, "password": password}]},
        }
        return ParsedOutbound((name or f"ss-{host}:{port}")[:120], "shadowsocks", host, port, link, outbound)

    raise ValueError("Unsupported protocol (expected vless://, vmess://, trojan://, or ss://)")


def parse_links_bulk(text: str) -> tuple[list[ParsedOutbound], list[str]]:
    parsed_list: list[ParsedOutbound] = []
    errors: list[str] = []
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.replace("\u200b", "").replace("\ufeff", "").strip()
        if not line or line.startswith("#"):
            continue
        try:
            parsed_list.append(parse_link(line))
        except Exception as exc:
            errors.append(f"Line {idx}: {exc}")
    return parsed_list, errors


async def fetch_subscription(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Subscription URL must use http or https")
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url.strip(), headers={"User-Agent": "KianGate/1.0"})
        resp.raise_for_status()
        body = resp.text.strip()
    if any(p in body.lower() for p in ("vless://", "vmess://", "trojan://", "ss://")):
        return body
    try:
        decoded = _b64_decode(body)
        if any(p in decoded.lower() for p in ("vless://", "vmess://", "trojan://", "ss://")):
            return decoded
    except Exception:
        pass
    return body
