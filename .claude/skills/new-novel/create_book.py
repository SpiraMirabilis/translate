"""Create a new book the way the admin Books form does, private, with scraping on.

Dry run by default (prints the plan and the checks); --apply creates it.

  python3 .claude/skills/new-novel/create_book.py --title "…" --author "Pen Name (笔名)" \
      --source-title "原名" --original-url https://www.qidian.com/book/ID/ \
      --source-url https://twkan.com/book/NNN.html \
      [--source-url https://other-site/… ...] --trad yes [--apply]

What --apply does, in this order (trad→simp is set before the first chunk can land):
  1. create the book (fails on a title collision) with the genre preset's prompt and categories
  2. private (is_public=0), status ongoing, trad_to_simp (yes → 1, no → NULL = global default)
  3. source title, run through t2s for Chinese, and optional reader-only publisher link
  4. source URLs (the first is the primary, the rest confirmed alternates the gap
     checker can take chapters from), then scrape mode `queue` and a forced TOC check: the unlinked book
     auto-links before the first entry and the whole book is fetched in 50-chapter
     chunks. Mode `queue` never translates.
"""
import argparse, json, sys
from pathlib import Path

root = str(Path(__file__).resolve().parents[3])
sys.path.insert(0, root)
from config import TranslationConfig
from db import DatabaseManager
from db.sources_repo import clean_source_urls
from logger import Logger
import scrape_sync
from genres import get_genre, read_genre_prompt, genre_categories
from novel_links import check_mirror, web_url

ap = argparse.ArgumentParser()
ap.add_argument('--title', required=True)
ap.add_argument('--author', required=True, help='"English Pen Name (中文笔名)"')
ap.add_argument('--source-title', required=True)
ap.add_argument('--original-url', help='original publisher book page for readers only (never scraped)')
ap.add_argument('--source-url', action='append', default=[],
                help='mirror only; repeat for alternates. Omit for manual import with --mode off')
ap.add_argument('--trad', required=True, choices=('yes', 'no'), help='does the source serve Traditional Chinese?')
ap.add_argument('--genre', default='chinese_xianxia', help='genres.json id (prompt + starting categories)')
ap.add_argument('--mode', default='queue', choices=('queue', 'off'))
ap.add_argument('--apply', action='store_true')
a = ap.parse_args()

original = web_url(a.original_url) if a.original_url else None
source_urls = clean_source_urls([check_mirror(u, original) for u in a.source_url])
if not source_urls and a.mode != 'off':
    ap.error('provide a mirror with --source-url or use --mode off for manual import')
sites_file = Path(root, 'logs/scraper_sites.json')
sites = json.loads(sites_file.read_text())['sites'] if sites_file.exists() else []
if original and scrape_sync.site_supported(original, sites):
    ap.error('use the publisher book page for --original-url, not a scraper mirror')
primary = source_urls[0] if source_urls else ''
supported = bool(primary and scrape_sync.site_supported(primary, sites))
c = TranslationConfig(); d = DatabaseManager(c, Logger(c))
problems = []

genre = get_genre(root, a.genre)
if not genre:
    sys.exit(f'unknown genre {a.genre!r}')
lang = genre.get('source_language') or 'zh'
source_title = a.source_title
if lang == 'zh':
    from trad_simp import convert_text
    source_title = convert_text(source_title)

keys = {scrape_sync.url_key(u) for u in source_urls}
original_key = scrape_sync.url_key(original)
with d._conn() as conn:
    cur = conn.cursor()
    cur.execute("SELECT id, title FROM books WHERE title = ?", (a.title,))
    for r in cur.fetchall():
        problems.append(f'title already used by book {r[0]}')
    cur.execute("SELECT id, title, source_url, source_title, original_url FROM books")
    for bid, t, u, st, pub in cur.fetchall():
        if pub and scrape_sync.url_key(pub) in keys:
            problems.append(f'mirror is the original publication of book {bid} ({t})')
        if original_key and original_key == scrape_sync.url_key(pub):
            problems.append(f'original URL already on book {bid} ({t})')
        if u and (scrape_sync.url_key(u) in keys or scrape_sync.url_key(u) == original_key):
            problems.append(f'source URL already on book {bid} ({t})')
        if st and st == source_title:
            problems.append(f'source title already on book {bid} ({t})')
    cur.execute("SELECT book_id, url FROM book_sources WHERE status = 'confirmed' AND position > 0")
    for bid, u in cur.fetchall():
        if scrape_sync.url_key(u) in keys or scrape_sync.url_key(u) == original_key:
            problems.append(f'URL already a confirmed source on book {bid}')

print(f'title         {a.title}\nauthor        {a.author}\nsource title  {source_title}')
print(f'original url  {original or "-"} (reader link only)')
print(f'source url    {primary or "-"}')
if primary and not supported:
    print(f'WARNING: {scrape_sync.site_of(primary)} is not a supported scraper site: no scraping')
for u in source_urls[1:]:
    print(f'alternate     {u}')
print(f'genre         {a.genre} (source language {lang})\ntrad_to_simp  {1 if a.trad == "yes" else None}')
print(f'visibility    private\nscrape mode   {a.mode if supported else "off"}')
for p in problems:
    print('PROBLEM:', p)
if not a.apply:
    print('dry run: add --apply to create')
    sys.exit(1 if problems or (primary and not supported) else 0)
if problems:
    sys.exit('refusing to create: fix the problems above first')

bid = d.create_book(title=a.title, author=a.author, source_language=lang, allow_existing=False)
if not bid:
    sys.exit('create_book failed')
prompt = read_genre_prompt(root, genre)
if prompt:
    d.set_book_prompt_template(bid, prompt)
    cats = genre_categories(genre, prompt)
    if cats:
        d.set_book_categories(bid, cats)
d.update_book(bid, is_public=False, status='ongoing', trad_to_simp=(1 if a.trad == 'yes' else None))
d.set_book_source_title(bid, source_title)
links = {'original_url': original} if original else {}
if source_urls:
    links['source_urls'] = source_urls
if links and not d.update_book(bid, **links):
    sys.exit(f'book {bid} created but URL update failed; inspect it before retrying')
b = d.get_book(bid)
if b.get('original_url') != original or b.get('source_urls') != source_urls:
    sys.exit(f'book {bid} URL verification failed; scraping left off')
task = None
if supported and a.mode != 'off':
    d.update_book_scrape(bid, mode=a.mode, consecutive_failures=0)
    task = scrape_sync.enqueue_check(d, bid, reason='forced')
b = d.get_book(bid)
print(f'CREATED book {bid}: public={b.get("is_public")} trad_to_simp={b.get("trad_to_simp")} '
      f'source_title={b.get("source_title")} original_url={b.get("original_url")} toc_task={task}')
