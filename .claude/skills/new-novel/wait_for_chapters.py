"""Wait for a book's scraped chapters to arrive. Run it in the background.

  python3 .claude/skills/new-novel/wait_for_chapters.py BOOK_ID [--min 50] [--hours 4] [--until-idle]

Polls once a minute and prints a line whenever something changes (queue size,
open scrape tasks, errors). Exits 0 once the queue holds --min rows (default one
chunk: 50, or the whole book if it is shorter), 1 on a hold or a failed task,
2 on timeout. --until-idle waits for the whole download instead: exits 0 once the
book has no open scrape task on two polls in a row (row count ignored, since a
book with repeated heading numbers may never reach the TOC count).
"""
import argparse, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from config import TranslationConfig
from db import DatabaseManager
from logger import Logger

ap = argparse.ArgumentParser()
ap.add_argument('book_id', type=int)
ap.add_argument('--min', type=int, default=50)
ap.add_argument('--hours', type=float, default=4)
ap.add_argument('--until-idle', action='store_true')
a = ap.parse_args()
c = TranslationConfig(); d = DatabaseManager(c, Logger(c))

deadline = time.time() + a.hours * 3600
last = None
idle = 0
while time.time() < deadline:
    with d._conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*), MAX(chapter_number) FROM queue WHERE book_id = ?", (a.book_id,))
        n, top = cur.fetchone()
    s = d.get_book_scrape(a.book_id)
    tasks = d.list_scrape_tasks(book_id=a.book_id, limit=5)
    open_ = [f"{t['kind']}#{t['id']}:{t['status']}" for t in tasks
             if t['status'] not in ('done', 'failed', 'cancelled')]
    errors = [f"{t['kind']}#{t['id']}: {t.get('last_error')}" for t in tasks if t.get('last_error')]
    toc = s.get('toc_count')
    state = (n, top, toc, tuple(open_), tuple(errors), s.get('hold_reason'), s.get('unplaced_pending'))
    if state != last:
        print(time.strftime('%H:%M:%S'), f'queue {n} (max {top}) toc {toc} open {open_ or "-"}'
              + (f' errors {errors}' if errors else '')
              + (f' HOLD {s.get("hold_reason")}' if s.get('hold_reason') else '')
              + (f' unplaced {s.get("unplaced_pending")}' if s.get('unplaced_pending') else ''), flush=True)
        last = state
    if s.get('hold_reason'):
        print('HOLD'); sys.exit(1)
    if any(t['status'] == 'failed' for t in tasks[:2]):
        print('FAILED'); sys.exit(1)
    if a.until_idle:
        idle = idle + 1 if (not open_ and n > 0) else 0
        if idle >= 2:
            print('READY'); sys.exit(0)
        time.sleep(60)
        continue
    target = min(a.min, toc) if toc else a.min
    if n >= target and n > 0:
        print('READY'); sys.exit(0)
    if toc and not open_ and n >= toc:
        print('READY'); sys.exit(0)
    time.sleep(60)
print('TIMEOUT'); sys.exit(2)
