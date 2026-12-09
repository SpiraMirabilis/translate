#!/usr/bin/env python3
"""Purge the reader's Cloudflare edge cache by hand.

Normal edits purge themselves: the repo methods queue Cache-Tags
(db/cdn_repo.py) and the admin process sends them (web/services/cdn_purge.py).
This is for what bypasses the repo — a script that UPDATEs chapters directly —
and for deploys:

    python3 purge_cdn.py --book 90            # everything for book 90 (+ Library)
    python3 purge_cdn.py --chapter 90:5       # one chapter's pages (+ ch4, book meta)
    python3 purge_cdn.py --tag html           # every reader page (after a frontend deploy)
    python3 purge_cdn.py --host               # the whole reader host

--book/--chapter/--tag are queued (the admin process sends them within ~15 s,
inside the Free plan's 5-purges-a-minute budget); --now sends them directly.
--host is always sent directly.
"""
import argparse
import sys
from urllib.parse import urlsplit


def _db():
    from config import TranslationConfig
    from logger import Logger
    from database import DatabaseManager
    config = TranslationConfig()
    return DatabaseManager(config, Logger(config))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--book", type=int, action="append", default=[])
    ap.add_argument("--chapter", action="append", default=[], metavar="BOOK:N")
    ap.add_argument("--tag", action="append", default=[])
    ap.add_argument("--host", action="store_true",
                    help="purge everything on the reader host (SITE_BASE_URL)")
    ap.add_argument("--now", action="store_true",
                    help="send tag purges directly instead of queueing them")
    args = ap.parse_args(argv)

    from web import cdn_cache
    from web.services import cdn_purge

    if args.host:
        import os
        from dotenv import load_dotenv
        load_dotenv()
        host = urlsplit(os.getenv("SITE_BASE_URL", "")).hostname
        if not host:
            print("SITE_BASE_URL is not set", file=sys.stderr)
            return 2
        ok, status, msg = cdn_purge.send_purge({"hosts": [host]})
        print(f"purge host {host}: {'ok' if ok else f'FAILED ({status}) {msg}'}")
        if not ok:
            return 1

    tags = list(args.tag)
    for b in args.book:
        tags += [cdn_cache.book_tag(b), cdn_cache.LIBRARY_TAG]
    for spec in args.chapter:
        try:
            b, n = (int(x) for x in spec.split(":", 1))
        except ValueError:
            print(f"--chapter takes BOOK:N, not {spec!r}", file=sys.stderr)
            return 2
        tags += [cdn_cache.chapter_tag(b, n), cdn_cache.meta_tag(b)]
        if n > 1:
            tags.append(cdn_cache.chapter_tag(b, n - 1))
    tags = list(dict.fromkeys(tags))
    if not tags:
        if not args.host:
            ap.print_help()
            return 2
        return 0

    if args.now:
        import os
        from dotenv import load_dotenv
        load_dotenv()
        failed = False
        for i in range(0, len(tags), cdn_purge.MAX_TAGS):
            batch = tags[i:i + cdn_purge.MAX_TAGS]
            ok, status, msg = cdn_purge.send_purge({"tags": batch})
            print(f"purge {len(batch)} tag(s): {'ok' if ok else f'FAILED ({status}) {msg}'}")
            failed |= not ok
        return 1 if failed else 0

    n = _db().enqueue_cdn_purge(tags)
    print(f"queued {n} tag(s): {', '.join(tags)}")
    return 0 if n else 1


if __name__ == "__main__":
    sys.exit(main())
