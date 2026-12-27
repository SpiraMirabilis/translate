"""Fetch a novel's source page through the scraper and print what it says about the book.

  python3 .claude/skills/new-novel/book_page.py URL [--timeout 600]

Prints the og:/og:novel: meta tags (title, author, status, category, latest
chapter, description) and the page title. The job is sent at priority 1000
(the scraper's normal is 100, "low" backfills 0), so it runs next, after the
job already running; on a timeout, fall back to web search snippets.
"""
import argparse, html, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import scrape_sync
from novel_links import check_mirror

ap = argparse.ArgumentParser()
ap.add_argument('url')
ap.add_argument('--timeout', type=float, default=600)
ap.add_argument('--priority', type=float, default=1000)
a = ap.parse_args()
a.url = check_mirror(a.url)
raw = scrape_sync.make_client(timeout=60).page(a.url, timeout=a.timeout, priority=a.priority).decode('utf-8', 'replace')
t = re.search(r'<title>(.*?)</title>', raw, re.S)
print('page title:', html.unescape(t.group(1).strip()) if t else '-')
for m in re.finditer(r'<meta\s+[^>]*?(?:property|name)="((?:og|og:novel)[^"]*|description|keywords|author)"[^>]*?content="([^"]*)"', raw, re.I):
    print(f'{m.group(1)}: {html.unescape(m.group(2)).strip()}')
