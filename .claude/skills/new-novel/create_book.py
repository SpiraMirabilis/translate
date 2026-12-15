"""Create a new book the way the admin Books form does, private, with scraping on.

Dry run by default (prints the plan and the checks); --apply creates it.

  python3 .claude/skills/new-novel/create_book.py --title "…" --author "Pen Name (笔名)" \
      --source-title "原名" --source-url https://twkan.com/book/NNN.html \
      [--source-url https://other-site/… ...] --trad yes [--apply]

What --apply does, in this order (trad→simp is set before the first chunk can land):
  1. create the book (fails on a title collision) with the genre preset's prompt and categories
  2. private (is_public=0), status ongoing, trad_to_simp (yes → 1, no → NULL = global default)
  3. source title, run through t2s for Chinese
  4. source URLs (the first is the primary, the rest confirmed alternates the gap
     checker can take chapters from), then scrape mode `queue` and a forced TOC check: the unlinked book
     auto-links before the first entry and the whole book is fetched in 50-chapter
     chunks. Mode `queue` never translates.
"""
import argparse, json, sys
from urllib.parse import urlparse

sys.path.insert(0, '/home/mdm/t9')
from config import TranslationConfig
from db import DatabaseManager
from logger import Logger
import scrape_sync
from genres import get_genre, read_genre_prompt, genre_categories

ap = argparse.ArgumentParser()
ap.add_argument('--title', required=True)
ap.add_argument('--author', required=True, help='"English Pen Name (中文笔名)"')
ap.add_argument('--source-title', required=True)
ap.add_argument('--source-url', required=True, action='append',
                help='repeat for alternates; the first is the primary (scraping follows it)')
ap.add_argument('--trad', required=True, choices=('yes', 'no'), help='does the source serve Traditional Chinese?')
ap.add_argument('--genre', default='chinese_xianxia', help='genres.json id (prompt + starting categories)')
ap.add_argument('--mode', default='queue', choices=('queue', 'off'))
ap.add_argument('--apply', action='store_true')
a = ap.parse_args()

c = TranslationConfig(); d = DatabaseManager(c, Logger(c))
root = '/home/mdm/t9'
problems = []

genre = get_genre(root, a.genre)
if not genre:
    sys.exit(f'unknown genre {a.genre!r}')
lang = genre.get('source_language') or 'zh'
source_title = a.source_title
if lang == 'zh':
    from trad_simp import convert_text
    source_title = convert_text(source_title)

from db.sources_repo import clean_source_urls
source_urls = clean_source_urls(a.source_url)
if not source_urls:
    sys.exit('no usable --source-url')
primary = source_urls[0]
host = (urlparse(primary).hostname or '').removeprefix('www.')
sites = json.load(open(f'{root}/logs/scraper_sites.json'))['sites']
supported = any(host == s or host.endswith('.' + s) for s in sites)
if not supported:
    problems.append(f'{host} is not a supported scraper site ({", ".join(sites)}): no scraping')

keys = {scrape_sync.url_key(u) for u in source_urls}
with d._conn() as conn:
    cur = conn.cursor()
    cur.execute("SELECT id, title FROM books WHERE title = ?", (a.title,))
    for r in cur.fetchall():
        problems.append(f'title already used by book {r[0]}')
    cur.execute("SELECT id, title, source_url, source_title FROM books")
    for bid, t, u, st in cur.fetchall():
        if u and scrape_sync.url_key(u) in keys:
            problems.append(f'source URL already on book {bid} ({t})')
        if st and st == source_title:
            problems.append(f'source title already on book {bid} ({t})')

print(f'title         {a.title}\nauthor        {a.author}\nsource title  {source_title}')
print(f'source url    {primary}  ({"supported" if supported else "NOT supported"})')
for u in source_urls[1:]:
    print(f'alternate     {u}')
print(f'genre         {a.genre} (source language {lang})\ntrad_to_simp  {1 if a.trad == "yes" else None}')
print(f'visibility    private\nscrape mode   {a.mode if supported else "off"}')
for p in problems:
    print('PROBLEM:', p)
if not a.apply:
    print('dry run: add --apply to create')
    sys.exit(1 if problems else 0)
if any(p.startswith('title') or p.startswith('source') for p in problems):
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
d.update_book(bid, source_urls=source_urls)
task = None
if supported and a.mode != 'off':
    d.update_book_scrape(bid, mode=a.mode, consecutive_failures=0)
    task = scrape_sync.enqueue_check(d, bid, reason='forced')
b = d.get_book(bid)
print(f'CREATED book {bid}: public={b.get("is_public")} trad_to_simp={b.get("trad_to_simp")} '
      f'source_title={b.get("source_title")} toc_task={task}')
