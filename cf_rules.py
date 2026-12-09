#!/usr/bin/env python3
"""The reader zone's Cloudflare rules for edge caching, kept in code.

Three things on the zone that the origin depends on (web/cdn_cache.py):

1. **geoblock** — a Single Redirect sending ``geoblock_countries`` (settings)
   to ``/blocked`` on the reader host, *before* the cache: once reader pages
   are edge-cached, the origin's GeoblockMiddleware can no longer stop the
   edge handing a blocked country a page it stored for someone else.
   Removed when the setting is blank. Exempt, like the origin's list: the
   health probe, reply-email unsubscribe, /blocked itself, and images.
2. **reader-cache** — a Cache Rule making the reader's pages and
   /api/public eligible, with Edge TTL "use cache-control header if present,
   bypass cache if not": the origin decides per response via
   Cloudflare-CDN-Cache-Control. Serve-stale on, query-string order ignored.
3. **Tiered Cache** (Smart topology) — misses go through an upper-tier data
   center before reaching us.

    python3 cf_rules.py show           # what the zone has now
    python3 cf_rules.py check          # exit 1 if it differs from this file
    python3 cf_rules.py apply          # print the changes
    python3 cf_rules.py apply --yes    # make them
    python3 cf_rules.py apply --yes --only geoblock   # one part (geoblock|cache|tiered)

Other rules in the same phases (e.g. the "Assets" cache rule) are kept as
they are; ours are found by ``ref``. Credentials: CF_API_EMAIL / CF_API_KEY,
zone CF_ZONE_ID or R2_ZONE_ID, host from SITE_BASE_URL (.env).
"""
import argparse
import json
import os
import sys
from urllib.parse import urlsplit

API = "https://api.cloudflare.com/client/v4"
REDIRECT_PHASE = "http_request_dynamic_redirect"
CACHE_PHASE = "http_request_cache_settings"
GEOBLOCK_REF = "t9_geoblock"
CACHE_REF = "t9_reader_cache"
IMAGE_EXTS = ("png", "jpg", "jpeg", "gif", "webp", "avif", "svg", "ico")
GEO_EXEMPT_WILDCARDS = ("/api/health*", "/api/public/comments/unsubscribe*")
# Mirrors web/cdn_cache.ELIGIBLE_PREFIXES (+ "/").
CACHE_PATH_WILDCARDS = ("/api/public/*", "/library/*", "/feed*")


def _q(s: str) -> str:
    return json.dumps(s)


def geoblock_rule(host: str, countries) -> dict | None:
    countries = sorted({c.upper() for c in countries})
    if not countries:
        return None
    path = "http.request.uri.path"
    exempt = " and ".join(
        [f"not {path} wildcard {_q(w)}" for w in GEO_EXEMPT_WILDCARDS]
        + [f'{path} ne "/blocked"',
           f"not {path}.extension in {{{' '.join(_q(e) for e in IMAGE_EXTS)}}}"])
    expression = (f"(http.host eq {_q(host)} and ip.src.country in "
                  f"{{{' '.join(_q(c) for c in countries)}}} and {exempt})")
    return {
        "ref": GEOBLOCK_REF,
        "description": "t9: geoblock_countries → /blocked, before the cache (cf_rules.py)",
        "expression": expression,
        "action": "redirect",
        "action_parameters": {"from_value": {
            "target_url": {"value": f"https://{host}/blocked"},
            "status_code": 302,
            "preserve_query_string": False,
        }},
        "enabled": True,
    }


def cache_rule(host: str) -> dict:
    path = "http.request.uri.path"
    paths = " or ".join([f'{path} eq "/"']
                        + [f"{path} wildcard {_q(w)}" for w in CACHE_PATH_WILDCARDS])
    return {
        "ref": CACHE_REF,
        "description": "t9: reader pages + /api/public, TTL from the origin (cf_rules.py)",
        "expression": f"(http.host eq {_q(host)} and ({paths}))",
        "action": "set_cache_settings",
        "action_parameters": {
            "cache": True,
            "edge_ttl": {"mode": "bypass_by_default"},
            "browser_ttl": {"mode": "respect_origin"},
            "serve_stale": {"disable_stale_while_updating": False},
            "cache_key": {"ignore_query_strings_order": True},
        },
        "enabled": True,
    }


# ---------------------------------------------------------------- API

class Cloudflare:
    def __init__(self, zone, email, key):
        import httpx
        self.zone = zone
        self.client = httpx.Client(timeout=20, headers={"X-Auth-Email": email, "X-Auth-Key": key})

    def _call(self, method, path, body=None, ok404=False):
        r = self.client.request(method, f"{API}/zones/{self.zone}{path}", json=body)
        data = r.json() if r.content else {}
        if ok404 and r.status_code == 404:
            return None
        if not data.get("success"):
            raise RuntimeError(f"{method} {path}: {r.status_code} {data.get('errors')}")
        return data.get("result")

    def entrypoint(self, phase):
        return self._call("GET", f"/rulesets/phases/{phase}/entrypoint", ok404=True)

    def put_entrypoint(self, phase, rules):
        return self._call("PUT", f"/rulesets/phases/{phase}/entrypoint", {"rules": rules})

    def tiered(self):
        tc = self._call("GET", "/argo/tiered_caching")
        smart = self._call("GET", "/cache/tiered_cache_smart_topology_enable")
        return (tc or {}).get("value"), (smart or {}).get("value")

    def enable_tiered(self):
        self._call("PATCH", "/argo/tiered_caching", {"value": "on"})
        self._call("PATCH", "/cache/tiered_cache_smart_topology_enable", {"value": "on"})


_RULE_KEYS = ("expression", "action", "action_parameters", "enabled", "description")


def _same(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in _RULE_KEYS)


def _keep(rule: dict) -> dict:
    """A rule as returned, minus what the PUT must not send back."""
    return {k: v for k, v in rule.items() if k not in ("version", "last_updated")}


def merged_rules(current, ref, wanted, after_others=True):
    """The phase's rule list with ours (by ref) replaced, added at the end,
    or removed when `wanted` is None. Returns (rules, changed)."""
    rules = [_keep(r) for r in (current or {}).get("rules", [])]
    mine = [r for r in rules if r.get("ref") == ref]
    others = [r for r in rules if r.get("ref") != ref]
    if wanted is None:
        return others, bool(mine)
    if mine and _same(mine[0], wanted) and len(mine) == 1:
        return rules, False
    if mine:
        wanted = {**wanted, "id": mine[0]["id"]}
        out, placed = [], False
        for r in rules:
            if r.get("ref") != ref:
                out.append(r)
            elif not placed:          # ours, in its old position; duplicates dropped
                out.append(wanted)
                placed = True
        return out, True
    return (others + [wanted]) if after_others else ([wanted] + others), True


def _settings_countries():
    from web.services import geoblock
    return sorted(geoblock.blocked_countries())


def _connect():
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    zone = (os.getenv("CF_ZONE_ID") or os.getenv("R2_ZONE_ID") or "").strip()
    email = os.getenv("CF_API_EMAIL", "").strip()
    key = os.getenv("CF_API_KEY", "").strip()
    host = urlsplit(os.getenv("SITE_BASE_URL", "")).hostname
    missing = [n for n, v in (("CF_ZONE_ID/R2_ZONE_ID", zone), ("CF_API_EMAIL", email),
                              ("CF_API_KEY", key), ("SITE_BASE_URL", host)) if not v]
    if missing:
        sys.exit(f"missing: {', '.join(missing)}")
    return Cloudflare(zone, email, key), host


PARTS = ("geoblock", "cache", "tiered")


def plan(cf, host, only=PARTS):
    """[(label, phase_or_None, new_rules_or_None, description)] of changes."""
    changes = []
    if "geoblock" in only:
        cur = cf.entrypoint(REDIRECT_PHASE)
        rules, changed = merged_rules(cur, GEOBLOCK_REF, geoblock_rule(host, _settings_countries()))
        if changed:
            changes.append(("geoblock redirect", REDIRECT_PHASE, rules,
                            f"countries {_settings_countries() or 'none (remove)'}"))
    if "cache" in only:
        cur = cf.entrypoint(CACHE_PHASE)
        rules, changed = merged_rules(cur, CACHE_REF, cache_rule(host))
        if changed:
            changes.append(("reader cache rule", CACHE_PHASE, rules, ""))
    if "tiered" in only:
        tc, smart = cf.tiered()
        if tc != "on" or smart != "on":
            changes.append(("tiered cache", None, None, f"tiered_caching={tc}, smart={smart} → on"))
    return changes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("show", "check", "apply"))
    ap.add_argument("--yes", action="store_true", help="apply: make the changes")
    ap.add_argument("--only", action="append", choices=PARTS,
                    help="check/apply only this part (repeatable)")
    args = ap.parse_args(argv)
    cf, host = _connect()

    if args.command == "show":
        for phase in (REDIRECT_PHASE, CACHE_PHASE):
            cur = cf.entrypoint(phase)
            print(f"== {phase}")
            for r in (cur or {}).get("rules", []):
                print(json.dumps(_keep(r), indent=2))
        print("== tiered cache (tiered_caching, smart):", *cf.tiered())
        print("== settings geoblock_countries:", _settings_countries())
        return 0

    only = tuple(args.only or PARTS)
    changes = plan(cf, host, only)
    if not changes:
        print("zone matches cf_rules.py" + ("" if only == PARTS else f" ({', '.join(only)})"))
        return 0
    for label, phase, rules, desc in changes:
        print(f"- {label}" + (f": {desc}" if desc else ""))
        if rules is not None:
            mine = [r for r in rules if r.get("ref") in (GEOBLOCK_REF, CACHE_REF)]
            for r in mine:
                print(json.dumps({k: r[k] for k in ("expression", "action_parameters")}, indent=2))
    if args.command == "check":
        return 1
    if not args.yes:
        print("\n(dry run — pass --yes to apply)")
        return 0
    for label, phase, rules, _ in changes:
        if phase:
            cf.put_entrypoint(phase, rules)
        else:
            cf.enable_tiered()
        print(f"applied: {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
