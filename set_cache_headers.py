#!/usr/bin/env python3
"""
Rewrite the Cache-Control stored on existing public-media objects so it
matches the current policy (spaces.cache_control).

The header is stored per object at upload time, so changing the policy in
spaces.py only reaches objects uploaded afterwards. This copies each object
onto itself with MetadataDirective=REPLACE — content untouched; Content-Type,
Content-Disposition and user metadata carried over — wherever the stored
header differs. Works on whichever provider OBJECT_STORE selects.

No purge is issued: an edge copy cached under the old header expires within
its old TTL (an hour) and comes back with the new one.

Usage:
    python3 set_cache_headers.py --dry-run
    python3 set_cache_headers.py
"""
import argparse
import sys

import spaces
from config import TranslationConfig


def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="report, change nothing")
    args = ap.parse_args()

    config = TranslationConfig()
    if not spaces.is_enabled(config):
        sys.exit("Object storage is not enabled (SPACES_ENABLED).")
    client = spaces.make_client(config)
    bucket = config.spaces_bucket
    prefix = (config.spaces_prefix or "").strip("/")
    prefix = prefix + "/" if prefix else ""

    seen = changed = failed = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            key = o["Key"]
            seen += 1
            want = spaces.cache_control(config, key)
            try:
                head = client.head_object(Bucket=bucket, Key=key)
            except Exception as e:
                failed += 1
                print(f"FAILED head {key}: {e}", file=sys.stderr)
                continue
            have = head.get("CacheControl")
            if have == want:
                continue
            changed += 1
            print(f"{key}: {have!r} -> {want!r}")
            if args.dry_run:
                continue
            extra = {"CacheControl": want,
                     "ContentType": head.get("ContentType") or "application/octet-stream",
                     "Metadata": head.get("Metadata") or {}}
            if head.get("ContentDisposition"):
                extra["ContentDisposition"] = head["ContentDisposition"]
            if not spaces.is_r2(config):
                extra["ACL"] = "public-read"
            try:
                client.copy_object(Bucket=bucket, Key=key,
                                   CopySource={"Bucket": bucket, "Key": key},
                                   MetadataDirective="REPLACE", **extra)
            except Exception as e:
                failed += 1
                print(f"FAILED copy {key}: {e}", file=sys.stderr)

    verb = "would change" if args.dry_run else "changed"
    print(f"{seen} objects, {verb} {changed}, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
