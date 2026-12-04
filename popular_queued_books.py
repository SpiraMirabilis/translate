#!/usr/bin/env python3
"""
List the most-read books that still have chapters waiting in the queue —
for picking which pending book to translate next.

Usage:
    python3 popular_queued_books.py              # top 5 by all-time reads
    python3 popular_queued_books.py -n 10        # top 10
    python3 popular_queued_books.py --recent     # rank by reads in the last 30 days
    python3 popular_queued_books.py --recent --days 7

"Reads" = books.view_count (every public chapter view). Only queue rows still
waiting (status NULL/'queued') count; rows mid-translation do not.

Read-only: this script never writes.
"""

import argparse
import os
import sys
import warnings

warnings.filterwarnings("ignore", category=FutureWarning)
os.environ.pop("DEBUG", None)

from config import TranslationConfig
from db import DatabaseManager
from logger import Logger


QUERY = """
    SELECT b.id, b.title, COALESCE(b.view_count, 0) AS views,
           q.queued, q.first_q, q.last_q,
           (SELECT COUNT(*) FROM chapters c WHERE c.book_id = b.id) AS translated,
           (SELECT MAX(c.chapter_number) FROM chapters c WHERE c.book_id = b.id) AS last_tl
    FROM books b
    JOIN (
        SELECT book_id, COUNT(*) AS queued,
               MIN(chapter_number) AS first_q, MAX(chapter_number) AS last_q
        FROM queue
        WHERE status IS NULL OR status = 'queued'
        GROUP BY book_id
    ) q ON q.book_id = b.id
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("-n", "--top", type=int, default=5, help="how many books (default 5)")
    ap.add_argument("--recent", action="store_true",
                    help="rank by reads in the last --days days instead of all-time")
    ap.add_argument("--days", type=int, default=30, help="window for --recent (default 30)")
    args = ap.parse_args()

    config = TranslationConfig()
    db = DatabaseManager(config, Logger(config))

    with db._conn(dict_rows=True) as conn:
        cursor = conn.cursor()
        cursor.execute(QUERY)
        rows = [dict(r) for r in cursor.fetchall()]

    if not rows:
        print("No books have chapters in the queue.")
        return 0

    recent = db.recent_book_views(args.days)
    for r in rows:
        r["recent"] = recent.get(r["id"], 0)

    key = "recent" if args.recent else "views"
    rows.sort(key=lambda r: (r[key], r["views"]), reverse=True)
    top = rows[: args.top]

    def rng(lo, hi):
        if lo is None:
            return "unnumbered"
        return f"{lo}" if lo == hi else f"{lo}-{hi}"

    title_w = min(max(len(r["title"] or "") for r in top), 48)
    header = (f"{'#':>2}  {'ID':>4}  {'Title':<{title_w}}  {'Reads':>8}  "
              f"{f'{args.days}d':>6}  {'Done':>5}  {'Last':>5}  {'Queued':>6}  Queue range")
    print(header)
    print("-" * len(header))
    for i, r in enumerate(top, 1):
        title = (r["title"] or "")[:title_w]
        print(f"{i:>2}  {r['id']:>4}  {title:<{title_w}}  {r['views']:>8,}  "
              f"{r['recent']:>6,}  {r['translated']:>5}  {r['last_tl'] or '-':>5}  "
              f"{r['queued']:>6}  {rng(r['first_q'], r['last_q'])}")

    rest = len(rows) - len(top)
    if rest > 0:
        print(f"\n({rest} more book(s) with queued chapters; use -n to see them)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
