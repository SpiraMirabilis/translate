"""
Real-client IP resolution behind Cloudflare.

Prefers CF-Connecting-IP (set by Cloudflare's edge for every proxied
request), then falls back to X-Forwarded-For, then the direct socket
peer.

SECURITY: forwarded headers are only honoured when the direct socket
peer is a trusted proxy (default: loopback, since Apache proxies to a
localhost-bound uvicorn — override with TRUSTED_PROXY_IPS, a
comma-separated list). Apache must also strip/overwrite these headers
for non-Cloudflare peers (see deploy/apache2-reader.conf); the checks
here are the app-side backstop. Every candidate value must parse as a
real IP address, so a forged header can't poison reader_log, reach
gethostbyaddr(), or frame an arbitrary string as a "client IP".
"""

import ipaddress
import os

from fastapi import Request

_DEFAULT_TRUSTED = ("127.0.0.1", "::1")


def _trusted_proxies() -> tuple:
    env = os.getenv("TRUSTED_PROXY_IPS", "").strip()
    if not env:
        return _DEFAULT_TRUSTED
    return tuple(p.strip() for p in env.split(",") if p.strip())


def _valid_ip(value: str) -> str:
    """Return the normalized IP if value parses as one, else ''."""
    value = (value or "").strip()
    if not value:
        return ""
    # Bracketed IPv6 ("[::1]") as some proxies format it.
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return ""


def is_trusted_proxy(request: Request) -> bool:
    """True when the direct socket peer is on the trusted-proxy allowlist."""
    peer = request.client.host if request.client else ""
    return peer in _trusted_proxies()


def _trust_cf_headers() -> bool:
    """Only honour CF-Connecting-IP when explicitly opted in via TRUST_CF_HEADERS=1.

    Apache's mod_remoteip already consumes CF-Connecting-IP (only from verified
    Cloudflare IP ranges), rewrites REMOTE_ADDR, strips CF-Connecting-IP, and
    sets X-Forwarded-For to REMOTE_ADDR (see deploy/apache2-reader.conf).
    Ignoring CF-Connecting-IP by default prevents a direct-to-origin client on a
    reverse proxy that doesn't strip it from forging arbitrary IPs.
    """
    return os.getenv("TRUST_CF_HEADERS", "").strip().lower() in ("1", "true", "yes")


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else ""
    if not is_trusted_proxy(request):
        # Direct connection (or untrusted proxy): never trust headers.
        return _valid_ip(peer) or peer

    if _trust_cf_headers():
        cf = _valid_ip(request.headers.get("cf-connecting-ip", ""))
        if cf:
            return cf

    # Parse X-Forwarded-For from the right: take the rightmost valid IP that is
    # not itself a trusted proxy. A client-forged leftmost entry can never win
    # when the reverse proxy appends the real remote address on the right.
    xff_raw = request.headers.get("x-forwarded-for", "")
    if xff_raw:
        trusted = set(_trusted_proxies())
        parts = [p.strip() for p in xff_raw.split(",") if p.strip()]
        for part in reversed(parts):
            ip = _valid_ip(part)
            if ip and ip not in trusted:
                return ip
        # All valid entries were trusted proxies — fall back to the rightmost valid IP.
        for part in reversed(parts):
            ip = _valid_ip(part)
            if ip:
                return ip
    return _valid_ip(peer) or peer
