#!/usr/bin/env python3
"""Move the chapter heading off the top of every stored source.

Raws usually open with their chapter heading (`# 第284章 化雨决`) and a blank
line. The translation usually doesn't, so the source runs two lines ahead of
it. For each chapter whose translation has no heading of its own, this moves
the heading into `chapters.source_heading` and drops the two lines. The rule
is `source_heading.split_source_heading`, the same one `save_chapter` applies
to new chapters since 2026-12-04; see source_heading.py for what counts as a
heading.

Only the source changes. translated_content, translation_date, modified_date
and publish state are untouched, and there is no ebook rebuild (ebooks carry
no source). The chapter_entities index is not rebuilt either: a term that
appeared only in the heading stays listed until the chapter is next saved or
reindexed (`backfill_chapter_entities.py`).

Every write is a compare-and-set against the content just read. With --apply,
the old content is logged to --undo-log; `--undo LOG` restores each logged
chapter whose source is still what the sweep wrote.

Usage:
    python3 strip_source_headings.py --all                 # dry run, summary + samples
    python3 strip_source_headings.py --book 90 --book 104  # dry run, some books
    python3 strip_source_headings.py --all --apply [--undo-log PATH]
    python3 strip_source_headings.py --undo PATH [--apply]
"""

import argparse
import collections
import datetime
import json
import random

from source_heading import split_source_heading

DEFAULT_LOG = "logs/source_headings/undo-{ts}.jsonl"


def _db():
    from config import TranslationConfig
    from db import DatabaseManager
    from logger import Logger
    config = TranslationConfig()
    return DatabaseManager(config, Logger(config), strict_writes=True)


def _lines(raw):
    if raw is None:
        return []
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else str(raw).split("\n")
    except (json.JSONDecodeError, TypeError):
        return str(raw).split("\n")


def sweep(db, books, apply, undo_path, samples=12):
    tally = collections.Counter()
    per_book = collections.Counter()
    picked = []
    log = None
    if apply:
        import os
        os.makedirs(os.path.dirname(undo_path) or ".", exist_ok=True)
        log = open(undo_path, "a", encoding="utf-8")
    for b in books:
        with db._conn(dict_rows=True) as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, chapter_number, title, untranslated_content, translated_content "
                        "FROM chapters WHERE book_id = ? ORDER BY chapter_number", (b,))
            rows = cur.fetchall()
        for row in rows:
            tally["chapters"] += 1
            src = _lines(row["untranslated_content"])
            new_src, heading = split_source_heading(src, _lines(row["translated_content"]),
                                                    row["title"])
            if not heading:
                continue
            tally["stripped"] += 1
            if len(src) - len(new_src) > 2:
                tally["  repeated heading also removed"] += 1
            per_book[b] += 1
            picked.append((b, row["chapter_number"], src[:len(src) - len(new_src)], new_src[0]))
            if not apply:
                continue
            new_raw = json.dumps(new_src, ensure_ascii=False)
            with db._conn() as conn:
                cur = conn.cursor()
                cur.execute("UPDATE chapters SET untranslated_content = ?, source_heading = ? "
                            "WHERE id = ? AND untranslated_content = ?",
                            (new_raw, heading, row["id"], row["untranslated_content"]))
                if cur.rowcount != 1:
                    tally["changed meanwhile, skipped"] += 1
                    continue
            log.write(json.dumps({"book_id": b, "chapter_number": row["chapter_number"],
                                  "chapter_id": row["id"], "old": row["untranslated_content"],
                                  "new": new_raw}, ensure_ascii=False) + "\n")
            tally["written"] += 1
    if log:
        log.close()
    random.seed(1)
    for b, n, removed, now_first in random.sample(picked, min(samples, len(picked))):
        print(f"book {b} ch{n}: removed {removed!r}\n    now starts: {now_first[:60]!r}")
    print(f"\n{len(per_book)} book(s); most affected: {per_book.most_common(10)}")
    verb = "Applied" if apply else "Dry run (pass --apply)"
    print(f"{verb}: {dict(tally)}")
    if apply:
        print(f"Undo log: {undo_path}")


def undo(db, path, apply):
    tally = collections.Counter()
    with open(path, encoding="utf-8") as f:
        recs = [json.loads(l) for l in f if l.strip()]
    for rec in reversed(recs):
        if not apply:
            tally["would restore"] += 1
            continue
        with db._conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE chapters SET untranslated_content = ?, source_heading = NULL "
                        "WHERE id = ? AND untranslated_content = ?",
                        (rec["old"], rec["chapter_id"], rec["new"]))
            tally["restored" if cur.rowcount == 1 else "changed since, skipped"] += 1
    print(dict(tally))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--all", action="store_true")
    g.add_argument("--book", type=int, action="append")
    g.add_argument("--undo", metavar="LOG")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--undo-log", default=None)
    args = ap.parse_args()
    db = _db()
    if args.undo:
        return undo(db, args.undo, args.apply)
    if args.all:
        with db._conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT DISTINCT book_id FROM chapters ORDER BY book_id")
            books = [r[0] for r in cur.fetchall()]
    else:
        books = args.book
    path = args.undo_log or DEFAULT_LOG.format(ts=datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    sweep(db, books, args.apply, path)


if __name__ == "__main__":
    main()
