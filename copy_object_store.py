#!/usr/bin/env python3
"""
Copy the public media bucket between object-store providers (DO Spaces ⇄
Cloudflare R2), keys preserved, so switching OBJECT_STORE is only a config
change. Both providers' credentials must be in .env (see
config.object_store_settings); OBJECT_STORE itself is ignored here.

Copies every object under the source prefix (default: the source's
SPACES_PREFIX / R2_PREFIX, i.e. "t9/") that is missing on the destination or
differs in size. Each copy is written with the destination's own headers
(spaces.put_args): ACL on Spaces only, Cache-Control (a year for versioned
ebooks; for the rest a day in browsers + a year at the edge on R2, an hour
on Spaces), and — for epub/azw3 — a Content-Disposition
naming the book, looked up in the database. Purges are not issued: run this
before the cutover, while nothing reads the destination yet.

Ebooks matter most here: once offloaded, the bucket holds the only copy
(ebook_build.offload deletes the local file), and rebuilding every AZW3 takes
hours.

Not for the backup bucket — use Cloudflare's Super Slurper or rclone for that
(backup_spaces.fetch falls back to a size check if sha256 metadata is lost).

Usage:
    python3 copy_object_store.py --from spaces --to r2 --dry-run
    python3 copy_object_store.py --from spaces --to r2
    python3 copy_object_store.py --from r2 --to spaces --force
"""
import argparse
import os
import re
import sys
from types import SimpleNamespace

from dotenv import load_dotenv

import spaces
from config import OBJECT_STORE_PROVIDERS, object_store_settings

EBOOK_KEY_RE = re.compile(r"(?:^|/)(epub|azw3)/(\d+)/[^/]+$")


def store(provider):
    cfg = SimpleNamespace(**object_store_settings(provider))
    if not (cfg.spaces_access_key and cfg.spaces_secret_key):
        raise SystemExit(f"ERROR: no {provider} credentials in .env")
    return cfg, spaces.make_client(cfg)


def list_objects(client, bucket, prefix):
    """{key: size} under prefix."""
    out = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            out[o["Key"]] = o["Size"]
    return out


def book_titles():
    """{book_id: title}, for ebook download names. Empty if the DB is unreachable."""
    try:
        import db_backend
        backend = db_backend.create_backend()
        conn = backend.get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, title FROM books")
            return {int(r[0]): r[1] for r in cur.fetchall()}
        finally:
            conn.close()
    except Exception as e:
        print(f"warning: no book titles ({e}); ebooks copied without a download name",
              file=sys.stderr)
        return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--from", dest="src", required=True, choices=OBJECT_STORE_PROVIDERS)
    ap.add_argument("--to", dest="dst", required=True, choices=OBJECT_STORE_PROVIDERS)
    ap.add_argument("--prefix", help="key prefix to copy (default: the source prefix + '/')")
    ap.add_argument("--force", action="store_true", help="re-copy objects that already match")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.src == args.dst:
        raise SystemExit("ERROR: --from and --to are the same provider")

    load_dotenv()
    src_cfg, src = store(args.src)
    dst_cfg, dst = store(args.dst)
    prefix = args.prefix or (src_cfg.spaces_prefix.strip("/") + "/")
    # Keys keep their path; only a differing configured prefix is swapped.
    sp, dp = src_cfg.spaces_prefix.strip("/"), dst_cfg.spaces_prefix.strip("/")

    def dest_key(key):
        if sp != dp and key.startswith(sp + "/"):
            return f"{dp}/{key[len(sp) + 1:]}" if dp else key[len(sp) + 1:]
        return key

    src_objs = list_objects(src, src_cfg.spaces_bucket, prefix)
    dst_prefix = dest_key(prefix) if prefix.startswith(sp + "/") else prefix
    dst_objs = list_objects(dst, dst_cfg.spaces_bucket, dst_prefix)
    todo = [k for k, size in sorted(src_objs.items())
            if args.force or dst_objs.get(dest_key(k)) != size]
    total = sum(src_objs[k] for k in todo)
    print(f"{args.src}:{src_cfg.spaces_bucket}/{prefix} → {args.dst}:{dst_cfg.spaces_bucket}: "
          f"{len(src_objs)} objects, {len(todo)} to copy ({total / 1e6:.1f} MB)")
    if args.dry_run:
        for k in todo[:50]:
            print(f"  {k}  ({src_objs[k]} B)")
        if len(todo) > 50:
            print(f"  … and {len(todo) - 50} more")
        return 0

    titles = book_titles() if any(EBOOK_KEY_RE.search(k) for k in todo) else {}
    import ebook_build
    failed = 0
    for i, key in enumerate(todo, 1):
        try:
            obj = src.get_object(Bucket=src_cfg.spaces_bucket, Key=key)
            body = obj["Body"].read()
            ctype = obj.get("ContentType") or "application/octet-stream"
            name = None
            m = EBOOK_KEY_RE.search(key)
            if m:
                book_id = int(m.group(2))
                name = ebook_build.download_name({"title": titles.get(book_id)}, book_id,
                                                 m.group(1))
            dkey = dest_key(key)
            dst.put_object(Bucket=dst_cfg.spaces_bucket, Key=dkey, Body=body,
                           **spaces.put_args(dst_cfg, dkey, ctype, name))
            if len(body) != src_objs[key]:
                raise RuntimeError(f"read {len(body)} B, listed {src_objs[key]} B")
        except Exception as e:
            failed += 1
            print(f"FAILED {key}: {e}", file=sys.stderr)
        if i % 100 == 0:
            print(f"  {i}/{len(todo)}")
    print(f"copied {len(todo) - failed}, failed {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
