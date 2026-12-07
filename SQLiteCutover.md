# Cutover: MySQL (db droplet) → SQLite (local file)

Both backends stay supported; this is a config switch plus a verified copy.
MySQL is left **untouched** throughout, so rollback is a config switch back
(plus copying back anything written while on SQLite, see Rollback).

Tooling (see CLAUDE.md, "Moving between MySQL and SQLite"):
`sync_databases.py` (verified streaming copy), `backup_sqlite.py`,
migration 40 (SQLite covering indexes), `SQLITE_PATH`.

## 0. Before the day
- [ ] Rehearsal: `python3 sync_databases.py -d m2s --sqlite-path /path/staging.db --init-schema --yes`
      ends with "Verified: every table matches row for row". (Done 2026-12-06,
      see below.) Note the copy time — it is the write-freeze length.
- [ ] Decide the live path. Default `database.db` in the code dir; or set
      `SQLITE_PATH=/home/mdm/t9-data/t9.db` in `.env`. The current
      `/home/mdm/t9/database.db` is a **stale 2026-09 artifact** — move it
      aside (`mv database.db database.db.stale-2026-09`) rather than copy over it.
- [ ] Disk: ~2× the database free (copy + nightly backup's snapshot). 93 GB free today.

## 1. Freeze writers
Every process that writes the database must be stopped, or rows written
after the snapshot exist only in MySQL.
- [ ] Let translations finish, or stop auto-process per book (Queue page / MCP
      `t9_pause_translation`). `python3 translation_status.py` → nothing running.
- [ ] `systemctl --user stop t9-watchdog.service` (so it doesn't restart anything)
- [ ] `systemctl --user stop t9-scraper.service t9-mcp-readonly.service t9-public.service t9.service`
- [ ] Comment out the crons that touch the DB: `prewarm_ebooks.py`, `sitemap.py`,
      `prune_api_calls.py` (and leave `backup_mysql.sh` — one last MySQL dump is good).
- [ ] No CLI scripts / `./claude-review` MCP sessions running (`pgrep -af python3`).
- [ ] Take a fresh MySQL dump: `./backup_mysql.sh` (the rollback point).

## 2. Copy and verify
```
python3 sync_databases.py -d m2s --sqlite-path <LIVE_PATH> --init-schema --yes
```
- [ ] Ends with `Verified: every table matches row for row` and exit 0.
- [ ] `python3 sync_databases.py -d m2s --sqlite-path <LIVE_PATH> --verify-only` (again, after the write — still 0).

## 3. Switch
- [ ] `.env`: `DB_BACKEND=sqlite` (+ `SQLITE_PATH=…` if not the default). Keep the
      `MYSQL_*` lines — rollback and `sync_databases.py` need them.
- [ ] Start: `systemctl --user start t9.service t9-public.service t9-mcp-readonly.service t9-scraper.service t9-watchdog.service`
      (migration 40 applies on first start; poll `/api/health` on both, ~20 s).
- [ ] Smoke: Library, a book page, a chapter, terms panel, admin login, Queue page,
      an entity edit, a comment in the public reader.
- [ ] Re-enable the crons. Replace `backup_mysql.sh` with
      `30 3 * * * /usr/bin/python3 /home/mdm/t9/backup_sqlite.py`.
- [ ] Run `python3 backup_sqlite.py` once by hand; `python3 backup_spaces.py --kind sqlite list`.

## 4. Watch (first week)
- `database is locked` in logs = writer contention past busy_timeout (30 s).
  Most likely sources: a long `--substitute` sweep, a reindex, a big replace-all
  while translations save.
- Library/book page latency vs before.

## Rollback
- Nothing written on SQLite yet: set `DB_BACKEND=mysql`, restart. Done.
- After writes on SQLite: freeze writers (step 1), then
  `python3 sync_databases.py -d s2m --sqlite-path <LIVE_PATH> --yes` — copies
  everything back to MySQL, verified, ID counters carried — then
  `DB_BACKEND=mysql` and restart.

## Rehearsal log
- 2026-12-06, into a scratch file while production ran (so not a frozen copy):
  - 5,319,976 rows in 36 tables. Copy 7.4 min, verify about 7 min; 17.9 min wall in
    all, which is the freeze length. Peak memory 189 MB.
  - Every table verified identical: counts and content digests.
  - `is_proofread` copied as `…Z` text, 3,726 rows.
  - ID counters carried; `wp_publish_state` continues at 5163, not 4074.
  - No foreign-key orphans.
  - File is 6.2 GB including api_calls.
  - The app started on the copy: migration 40 applied, init 12.8 s against MySQL's
    19.4 s.
  - Reads matched MySQL exactly across chapter lists, chapters, the terms panel and
    entity snapshots for books 8/90/166. The only difference was in the book list:
    4 books had gained chapters on MySQL since the snapshot, which is why step 1
    exists.
  - `backup_sqlite.py --no-upload` on the copy: 8.4 min, 31 MB peak, 1.04 GB gzip.
    That is about 3× the size of the mysqldump, because SQLite stores indexes such
    as chapter_entities' and SQL text compresses better. Bucket retention of about
    20 dumps comes to roughly 21 GB.
