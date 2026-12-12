"""Carry a reader's saved state from the reader's previous domain to its new one.

Reading progress, reader prefs, the Library sort and the commenter identity
live in browser localStorage, which belongs to one origin. Moving the reader
to a new domain (reader.boondollars.com → www.boonnovels.org, 2026-12-06)
would silently reset them, and no server ever sees them, so only the
reader's own browser can carry them over:

1. The new site's Library offers "bring your progress over" to a reader with
   none (``SiteTransferBanner.jsx``). The click mints a nonce, keeps it in
   the new origin's localStorage, and opens ``<previous>/transfer?n=<nonce>``.
2. The old host — otherwise a wholesale 301 in Apache — proxies ``/transfer``
   to the public app, which answers with :func:`transfer_page`: a page whose
   script reads the allowlisted keys and ``location.replace``\\s to
   ``<SITE_BASE_URL>/#t9-transfer=<nonce>.<base64url JSON>``.
3. The new site (``lib/siteTransfer.js``) merges it in before first render,
   but only when the nonce is the one it minted. A crafted link therefore
   cannot plant a commenter identity or prefs in someone's browser.

The fragment never reaches a server. The destination is ``SITE_BASE_URL``,
fixed server-side, so ``/transfer`` is not an open redirect. The page is
served only when the request's Host is ``previous_site_url``'s host; on any
other host ``/transfer`` is a 404.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

# Reader-side keys only — everything else in localStorage belongs to the admin
# host. Mirrored in web/frontend/src/lib/siteTransfer.js.
TRANSFER_KEYS = ("reader-progress", "reader-bookmarks", "reader-prefs", "library.sort", "t9-commenter-identity")

_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def normalize_origin(url: str) -> str:
    """``https://host[:port]`` for a site URL, or ``""`` for blank.

    Raises ValueError for anything that isn't a bare http(s) origin (a path
    is tolerated only as a trailing slash).
    """
    url = (url or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("must be an http(s) URL such as https://reader.example.com")
    if parts.path not in ("", "/") or parts.query or parts.fragment or "@" in parts.netloc:
        raise ValueError("must be just the site's origin, with no path or query")
    return f"{parts.scheme}://{parts.netloc.lower()}"


def _safe_origin(url: str) -> str:
    try:
        return normalize_origin(url)
    except ValueError:
        return ""


def transfer_target(host: str, previous_site_url: str, site_base_url: str) -> str | None:
    """The origin to hand off to, or None when /transfer should 404 here.

    Only on the previous site's host, and only when the new base is a
    different host — on the new site itself there is nothing to transfer.
    """
    prev = _safe_origin(previous_site_url)
    target = _safe_origin(site_base_url)
    host = (host or "").strip().lower()
    if not prev or not target or not host:
        return None
    if urlsplit(prev).netloc != host or urlsplit(target).netloc == host:
        return None
    return target


def valid_nonce(nonce: str) -> bool:
    return bool(_NONCE_RE.match(nonce or ""))


def transfer_page(target: str, nonce: str, site_name: str = "Boonnovels") -> str:
    """The handoff page served on the old host. ``target`` must come from
    :func:`transfer_target`; ``nonce`` from the query string (it is
    re-validated here and dropped if malformed — the new site then refuses
    the payload, which is the right answer to a link nobody minted)."""
    from html import escape

    if not valid_nonce(nonce):
        nonce = ""
    # JSON in a <script>: escape "<" so no value can close the element.
    cfg = json.dumps({"target": target, "nonce": nonce, "keys": list(TRANSFER_KEYS)}).replace("<", "\\u003c")
    name = escape(site_name or "Boonnovels")
    href = escape(target + "/", quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Moving your reading progress — {name}</title>
<style>body{{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0}}a{{color:#818cf8}}</style>
</head>
<body>
<p>Moving your reading progress to <a href="{href}">{name}</a>…</p>
<script>
(function () {{
  var cfg = {cfg};
  var items = {{}}, n = 0;
  try {{
    for (var i = 0; i < cfg.keys.length; i++) {{
      var v = localStorage.getItem(cfg.keys[i]);
      if (v !== null) {{ items[cfg.keys[i]] = v; n++; }}
    }}
  }} catch (e) {{ /* storage blocked: hand off empty */ }}
  var data = "";
  if (n) {{
    var bytes = new TextEncoder().encode(JSON.stringify({{ v: 1, items: items }}));
    var bin = "";
    for (var j = 0; j < bytes.length; j++) bin += String.fromCharCode(bytes[j]);
    data = btoa(bin).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
  }}
  location.replace(cfg.target + "/#t9-transfer=" + cfg.nonce + "." + data);
}})();
</script>
</body>
</html>
"""
