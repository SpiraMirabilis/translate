#!/usr/bin/env python3
"""Fill books.original_url (where the novel was first published: Qidian,
Fanqie, Munpia, Author.Today…) for the existing library. Readers see it on the
book page under Source, above the mirrors we translate from.

Two steps per book:

1. **Research.** A model with web search looks for the novel's own page on
   its original platform, from the original title, the pen name and our
   English/NovelUpdates titles. It is told which mirrors we already scrape,
   and to answer null rather than guess. --model picks it as provider:model
   from providers/models.json, through the providers' opt-in `web_search`:
   anthropic:claude-sonnet-5-5 (default; the API's server-side search),
   claudecode:sonnet (the Claude Code CLI's WebSearch/WebFetch on its login),
   codex:gpt-6.1-sol (Codex CLI live search on the ChatGPT login).
2. **Verification.** The scraper fetches the proposed page (`POST /page`,
   priority low, so it queues behind the scrape worker's jobs) and the script
   checks that the original title and the pen name both appear on it.
   Chinese titles are compared in simplified form on both sides.

Each row gets a status:

  verified   title and author found on the fetched page → "apply": true
  check      a URL, but the page didn't confirm it (fetch failed, a JS-only
             page, the author missing…) → "apply": false; look at it
  is_source  the URL is one of the book's confirmed source URLs (we scrape
             the publisher itself, like B53 on author.today) → never applied
  none       nothing found
  error      the research call failed

Dry run by default: writes a proposals JSON and prints a review table.
Applying is a separate step, from the file, after review. Flip "apply" (or
fix "url") on any row before applying:

    python3 backfill_original_urls.py -b 15 117 205      # a few books first
    python3 backfill_original_urls.py -b 15 --model claudecode:sonnet
    python3 backfill_original_urls.py                    # every book missing one
    python3 backfill_original_urls.py --apply /tmp/t9_original_urls/proposals.json
    python3 backfill_original_urls.py --recheck 17 90 99   # …plus these, which have one

Research answers are cached per book and per --model in --cache-dir, fetched
pages per URL, so a rerun neither searches nor scrapes again (--refetch to
redo both).
--no-verify skips the scraper (every URL then comes back as "check").
Page jobs are queued --batch at a time, so a batch runs in one gap between
the scrape worker's jobs; a page that doesn't check out is fetched once more
after --render-wait ms, for sites that fill in the book's details with
JavaScript.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import sys
import time

from backfill_source_titles import PageClient

DEFAULT_MODEL = "anthropic:claude-sonnet-5-5"
DEFAULT_DIR = "/tmp/t9_original_urls"
LANG_NAMES = {"zh": "Chinese", "ko": "Korean", "ja": "Japanese", "ru": "Russian"}
PLATFORMS = {
    "zh": "Qidian (起点), Chuangshi/QQ Reading, Fanqie (番茄小说), Zongheng (纵横), 17K, "
          "JJWXC (晋江), Ciweimao (刺猬猫), SFACG (菠萝包), Faloo (飞卢), Qimao (七猫), "
          "Xiaoxiang (潇湘), Hongxiu (红袖), Heiyan (黑岩)",
    "ko": "Munpia (문피아), KakaoPage, Naver Series, Novelpia (노벨피아), Joara (조아라), Ridibooks",
    "ja": "Shōsetsuka ni Narō (syosetu.com), Kakuyomu, AlphaPolis, Hameln",
    "ru": "Author.Today, Litnet, LitRes, Rulate",
}


# ---------------------------------------------------------------------------
# Step 1: research (a provider with web search)
# ---------------------------------------------------------------------------

def research_prompt(book, author, mirror_sites):
    lang = (book.get("source_language") or "zh").lower()
    lines = [
        f"Find where this {LANG_NAMES.get(lang, '')} web novel was originally published: the novel's "
        f"own page (its book/info or table-of-contents page) on the platform where the author "
        f"serialises it.",
        "",
        f"- Original title: {book.get('source_title') or '(unknown)'}",
        f"- Author (pen name): {author or book.get('author') or '(unknown)'}",
        f"- Our English title: {book.get('title')}",
    ]
    if book.get("nu_title"):
        lines.append(f"- NovelUpdates lists it as: {book['nu_title']}")
    if book.get("total_source_chapters"):
        lines.append(f"- About {book['total_source_chapters']} chapters")
    lines += [
        "",
        f"Typical original platforms for this language: {PLATFORMS.get(lang, 'the major web-novel platforms')}.",
        "",
        "Not an answer: aggregator, mirror or piracy sites (biquge-style sites, twkan, 69shuba, "
        "ixdzs and the like), NovelUpdates, translation sites, wikis, Baidu Baike, Douban, forums, "
        "search-result pages and single chapter pages."
        + (f" We already know these mirrors: {', '.join(mirror_sites)}." if mirror_sites else ""),
        "",
        "Give the platform where the novel was first serialised. Yuewen novels also appear on "
        "QQ Reading (book.qq.com, ubook.reader.qq.com): when the novel is a Qidian or Qidian "
        "Women's (起点女生网) original, or the QQ Reading page credits Qidian, give its Qidian "
        "book page (https://www.qidian.com/book/<id>/) instead. QQ Reading is the answer only "
        "for its own originals (Chuangshi 创世中文网, QQ Reading originals).",
        "Fanqie (番茄小说) book pages look like https://fanqienovel.com/page/<long numeric id>; "
        "the author's Fanqie page lists their books with these links.",
        "",
        "Check that the title and the author on the page match: same-titled novels by other "
        "authors are common. If you cannot find the page with confidence, answer null; a wrong "
        "page is worse than none.",
        "",
        "Finish with one JSON object and nothing after it:",
        '{"url": "https://..." or null, "platform": "...", "title_on_page": "...", '
        '"author_on_page": "...", "confidence": "high"|"medium"|"low", "note": "one short sentence"}',
    ]
    return "\n".join(lines)


def _last_json(text):
    """The last {...} object in the reply."""
    for m in reversed(list(re.finditer(r"\{[^{}]*\}", text, re.S))):
        try:
            return json.loads(m.group(0))
        except ValueError:
            continue
    raise ValueError(f"no JSON object in reply: {text[-300:]!r}")


def parse_spec(spec):
    """"provider:model" → (provider, model); a bare model name is an Anthropic one."""
    if ":" in spec:
        name, model = spec.split(":", 1)
        return name.strip(), model.strip()
    return "anthropic", spec.strip()


def make_provider(spec):
    """(provider, model) for --model, refusing a provider that can't search."""
    from providers.factory import create_provider, get_factory
    name, model = parse_spec(spec)
    provider = create_provider(name)
    if not getattr(provider, "supports_web_search", False):
        raise SystemExit(f"{name} can't search the web here; use anthropic:, claudecode: or codex:")
    return provider, model or get_factory().get_default_model(name)


_local = __import__("threading").local()


def thread_provider(spec):
    """One provider per worker thread: the CLI providers keep per-call state
    (Codex's scratch directory) on the instance."""
    if getattr(_local, "spec", None) != spec:
        _local.provider, _local.model = make_provider(spec)
        _local.spec = spec
    return _local.provider, _local.model


def ask_model(provider, model, prompt, max_searches=6):
    """One research call. The answer JSON, plus the searches it ran, the model
    and its usage (tokens; web_searches where the provider counts them —
    the Claude Code CLI doesn't)."""
    resp = provider.chat_completion([{"role": "user", "content": prompt}], model=model,
                                    max_tokens=16000, thinking_effort="medium",
                                    web_search=max_searches)
    if resp["choices"][0].get("finish_reason") == "refusal":
        raise RuntimeError("the model declined")
    ans = _last_json(provider.get_response_content(resp))
    u = resp.get("usage") or {}
    cached = int(u.get("cached_tokens") or u.get("cache_read_input_tokens") or 0)
    ans["usage"] = {"input_tokens": max(0, int(u.get("prompt_tokens") or 0) - cached),
                    "cache_read_input_tokens": cached,
                    "output_tokens": int(u.get("completion_tokens") or 0),
                    "web_searches": int(u.get("web_searches") or 0)}
    ans["searches"] = resp.get("searches") or []
    ans["model"] = resp.get("model") or model
    return ans


def research_dir(args):
    return os.path.join(args.cache_dir, "research", re.sub(r"[^\w.-]+", "_", args.model))


def cached_research(provider, model, args, book, author, mirror_sites):
    """The research answer. One that found nothing is asked once more with
    --retry-searches searches (cached separately, as <id>.retry.json); the
    second answer wins when it has a URL. Usage covers both calls."""
    prompt = research_prompt(book, author, mirror_sites)

    fresh = args.refetch or book["id"] in getattr(args, "recheck", [])   # a recheck searches again

    def cached(name, searches):
        path = os.path.join(research_dir(args), name)
        if not fresh and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        ans = ask_model(provider, model, prompt, max_searches=searches)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ans, f, ensure_ascii=False, indent=1)
        return ans

    ans = cached(f"{book['id']}.json", args.max_searches)
    if ans.get("url") or args.retry_searches <= args.max_searches:
        return ans
    again = cached(f"{book['id']}.retry.json", args.retry_searches)
    usage = {k: ans.get("usage", {}).get(k, 0) + again.get("usage", {}).get(k, 0)
             for k in set(ans.get("usage", {})) | set(again.get("usage", {}))}
    best = again if again.get("url") else ans
    best = dict(best, usage=usage, retried=True)
    return best


# ---------------------------------------------------------------------------
# Step 2: verification (scraper fetch + title/author on the page)
# ---------------------------------------------------------------------------

_PUNCT = re.compile(r"[\W_]+", re.U)


def compact(book, s):
    """Lowercase, punctuation and spaces dropped; Chinese in simplified form."""
    s = s or ""
    if (book.get("source_language") or "zh").lower() == "zh":
        import trad_simp
        s = trad_simp.convert_text(s)
    return _PUNCT.sub("", s).lower()


def page_text(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    metas = " ".join(m.get("content", "") for m in soup.find_all("meta") if m.get("content"))
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    return f"{title} {metas} {soup.get_text(' ', strip=True)}"


def _page_path(args, url, wait_ms):
    key = hashlib.sha1(f"{url}|{wait_ms}".encode()).hexdigest()[:16]
    return os.path.join(args.cache_dir, "html", f"{key}.html")


def fetch_pages(scraper, args, urls, wait_ms=0, timeout=1800, poll=5):
    """{url: html or Exception}. Every page job of the batch is queued at once
    (priority low): the scrape worker starts its next job only when the
    scraper is idle, so a batch runs back to back in one gap instead of each
    page waiting out a whole chapters job."""
    from scraper_client import FINAL
    out, jobs = {}, {}
    for url in dict.fromkeys(urls):
        path = _page_path(args, url, wait_ms)
        if not args.refetch and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                out[url] = f.read()
            continue
        try:
            jobs[url] = scraper.submit_page(url, wait_ms=wait_ms)
        except Exception as e:
            out[url] = e
    start = time.monotonic()
    while jobs:
        for url, job in list(jobs.items()):
            if job["status"] not in FINAL:
                try:
                    job = jobs[url] = scraper.status(job["id"])
                except Exception as e:
                    out[url] = e
                    del jobs[url]
                    continue
            if job["status"] in FINAL:
                del jobs[url]
                if job["status"] != "done":
                    out[url] = RuntimeError(f"page job {job['status']}: {job.get('error', '')}")
                    continue
                try:
                    html, _final = scraper.page_html(job["id"])
                except Exception as e:
                    out[url] = e
                    continue
                os.makedirs(os.path.join(args.cache_dir, "html"), exist_ok=True)
                with open(_page_path(args, url, wait_ms), "w", encoding="utf-8") as f:
                    f.write(html)
                out[url] = html
        if jobs:
            if time.monotonic() - start > timeout:
                for url, job in jobs.items():
                    out[url] = TimeoutError(f"page job {job['id']} still {job['status']}")
                break
            time.sleep(poll)
    return out


def check_page(book, author, html):
    """(title_found, author_found, problem) for one fetched page. `author` is
    one name or a list of the forms to accept."""
    if isinstance(html, Exception):
        return False, False, f"fetch failed: {html}"
    text = compact(book, page_text(html))
    title = compact(book, book.get("source_title"))
    names = [compact(book, n) for n in ([author] if isinstance(author, str) or author is None else author)]
    return (bool(title) and title in text), any(n and n in text for n in names), None


# ---------------------------------------------------------------------------
# Per book
# ---------------------------------------------------------------------------

_CJK = r"[㐀-鿿가-힯぀-ヿ]"


def pen_name(book):
    """The original-script pen name: "English (原名)" → 原名, "原名 (English)" →
    原名; a Cyrillic author as is."""
    from alt_sources import author_cjk
    a = (book.get("author") or "").strip()
    m = re.match(r"^(.*?)\s*[（(]([^）)]*)[）)]\s*$", a)
    if m and re.search(_CJK, m.group(1)) and not re.search(_CJK, m.group(2)):
        return m.group(1).strip()          # "牛油果 (Avocado)"
    return author_cjk(a) or (a if re.search(r"[А-Яа-яЁё]", a) else None)


def pen_names(book):
    """Every form of the author a publisher page may show: the original
    pen name, and the English one when the field gives both ("Clef (克莱夫)"
    on a page that says Clef)."""
    names = [n for n in (pen_name(book),) if n]
    a = (book.get("author") or "").strip()
    m = re.match(r"^(.*?)\s*[（(]([^）)]*)[）)]\s*$", a)
    if m:
        for part in (m.group(1), m.group(2)):
            part = part.strip()
            if part and part not in names and len(compact(book, part)) >= 3:
                names.append(part)
    return names


def base_row(book):
    return {"book_id": book["id"], "english_title": book["title"],
            "source_title": book.get("source_title"), "author": book.get("author"),
            "source_language": book.get("source_language"),
            "url": None, "platform": None, "status": None, "apply": False,
            "confidence": None, "flags": [], "note": None, "searches": []}


def research_book(args, book):
    from scrape_sync import site_of
    row = base_row(book)
    mirrors = sorted({site_of(u) for u in book.get("source_urls") or [] if u})
    try:
        provider, model = thread_provider(args.model)
        ans = cached_research(provider, model, args, book, pen_name(book), mirrors)
    except Exception as e:
        row["status"] = "error"
        row["flags"].append(f"research failed: {e}")
        return row
    from scrape_sync import normalize_book_url
    row["url"] = normalize_book_url(ans.get("url") or "") or None
    for k in ("platform", "confidence", "note", "searches", "usage", "retried"):
        row[k] = ans.get(k) or row.get(k)
    row["on_page"] = {"title": ans.get("title_on_page"), "author": ans.get("author_on_page")}
    if not book.get("source_title"):
        row["flags"].append("book has no source_title: can't verify the title")
    return row


def precheck(args, book, row):
    """Status for a row that needs no page fetch; None when it does."""
    from scrape_sync import url_key
    if row["status"] == "error":
        return row["status"]
    url = row["url"]
    if not url:
        row["status"] = "none"
    elif any(url_key(u) == url_key(url) for u in book.get("source_urls") or []):
        row["status"] = "is_source"
        row["flags"].append("already a confirmed source URL (scraped): left blank")
    elif args.no_verify:
        row["status"] = "check"
        row["flags"].append("not verified (--no-verify)")
    return row["status"]


def finish(book, row, html):
    """Settle a fetched row: verified when title and pen name are on the page."""
    author = pen_names(book)
    t_ok, a_ok, problem = check_page(book, author, html)
    if problem:
        row["flags"].append(problem)
    else:
        if not t_ok:
            row["flags"].append("original title not found on the page")
        if not a_ok:
            row["flags"].append("author not found on the page" if author else "no pen name to check")
    row["status"] = "verified" if (t_ok and a_ok) else "check"
    row["apply"] = row["status"] == "verified"
    return row


def verify_rows(scraper, args, pairs):
    """Fetch and check (book, row) pairs in batches. A page that doesn't check
    out is fetched once more with a wait, for sites that render the book's
    details with JavaScript after the page loads (Munpia)."""
    for i in range(0, len(pairs), args.batch):
        batch = pairs[i:i + args.batch]
        print(f"verify {i + 1}–{i + len(batch)} of {len(pairs)}: queueing {len(batch)} page job(s)…",
              file=sys.stderr, flush=True)
        pages = fetch_pages(scraper, args, [r["url"] for _b, r in batch])
        retry = []
        for book, row in batch:
            t_ok, a_ok, _ = check_page(book, pen_names(book), pages[row["url"]])
            if t_ok and a_ok:
                finish(book, row, pages[row["url"]])
            else:
                retry.append((book, row))
        if retry and args.render_wait:
            print(f"  {len(retry)} unconfirmed: fetching again with a {args.render_wait} ms wait…",
                  file=sys.stderr, flush=True)
            pages2 = fetch_pages(scraper, args, [r["url"] for _b, r in retry], wait_ms=args.render_wait)
            for book, row in retry:
                html = pages2[row["url"]]
                if isinstance(html, Exception) and not isinstance(pages[row["url"]], Exception):
                    html = pages[row["url"]]
                finish(book, row, html)
        else:
            for book, row in retry:
                finish(book, row, pages[row["url"]])


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_db():
    from config import TranslationConfig
    from database import DatabaseManager
    from logger import Logger
    config = TranslationConfig()
    return DatabaseManager(config, Logger(config))


def print_table(rows):
    order = {"verified": 0, "check": 1, "is_source": 2, "none": 3, "error": 4}
    for r in sorted(rows, key=lambda r: (order.get(r["status"], 9), r["book_id"])):
        mark = "+" if r["apply"] else " "
        print(f"{mark} {r['book_id']:>4}  {r['status']:<9} {r.get('platform') or '—':<14} "
              f"{r['url'] or '—'}")
        print(f"        {r['english_title']}" + (f" · {r['source_title']}" if r.get("source_title") else ""))
        for fl in r["flags"]:
            print(f"        ↳ {fl}")
        if r.get("note") and r["status"] != "verified":
            print(f"        ↳ model: {r['note']} ({r.get('confidence') or '?'})")


# USD per million tokens (input, output, cache read) and per web search, for the
# end-of-run estimate only. Rows answered from the cache count again.
# The CLI providers run on a subscription login, so they get tokens only.
PRICES = {"claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-opus-5-5": (4.0, 20.0, 0.20),
          "claude-haiku-5-5": (0.10, 0.50, 0.01)}
SEARCH_PRICE = 10.0 / 1000


def print_usage(model, rows):
    tot = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "web_searches": 0}
    for r in rows:
        for k in tot:
            tot[k] += (r.get("usage") or {}).get(k, 0)
    line = (f"\nUsage: {tot['input_tokens']:,} input + {tot['cache_read_input_tokens']:,} cached "
            f"+ {tot['output_tokens']:,} output tokens"
            + (f", {tot['web_searches']} web searches" if tot["web_searches"] else ""))
    name, bare = parse_spec(model)
    price = PRICES.get(bare) if name in ("anthropic", "claude") else None
    if price:
        cost = (tot["input_tokens"] * price[0] + tot["output_tokens"] * price[1]
                + tot["cache_read_input_tokens"] * price[2]) / 1e6 + tot["web_searches"] * SEARCH_PRICE
        n = sum(1 for r in rows if r.get("usage"))
        line += f" ≈ ${cost:.2f}" + (f" (${cost / n:.3f}/book)" if n else "")
    print(line)


def cmd_apply(db, path, overwrite=False):
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)["proposals"]
    wrote, skipped = 0, []
    for r in rows:
        if not (r.get("apply") and r.get("url")) or r.get("status") == "is_source":
            continue
        book = db.get_book(book_id=r["book_id"])
        if not book:
            skipped.append((r["book_id"], "no such book"))
            continue
        if book.get("original_url") and not (overwrite or r.get("recheck")):
            skipped.append((r["book_id"], f"already has {book['original_url']} (--overwrite)"))
            continue
        try:
            if db.update_book(r["book_id"], original_url=r["url"]):
                wrote += 1
            else:
                skipped.append((r["book_id"], "update_book failed"))
        except ValueError as e:
            skipped.append((r["book_id"], str(e)))
    print(f"Wrote original_url on {wrote} book(s).")
    for bid, why in skipped:
        print(f"  skipped {bid}: {why}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-b", "--books", type=int, nargs="+", help="only these book ids")
    ap.add_argument("--all", action="store_true", help="include books that already have an original_url")
    ap.add_argument("--recheck", type=int, nargs="+", default=[],
                    help="research these books again although they have an original_url; "
                         "--apply replaces theirs (no --overwrite needed)")
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help="research provider:model from providers/models.json — anthropic:…, "
                         f"claudecode:…, codex:… (default {DEFAULT_MODEL})")
    ap.add_argument("--max-searches", type=int, default=6, help="web searches per book (default 6)")
    ap.add_argument("--retry-searches", type=int, default=12,
                    help="a book with no answer is asked once more with this many searches; "
                         "0 = no retry (default 12)")
    ap.add_argument("--workers", type=int, default=4, help="research calls in parallel (default 4)")
    ap.add_argument("--no-verify", action="store_true", help="don't fetch the proposed pages")
    ap.add_argument("--batch", type=int, default=20,
                    help="page jobs queued on the scraper at once (default 20)")
    ap.add_argument("--render-wait", type=int, default=6000,
                    help="ms to wait before reading a page fetched again because it didn't check out "
                         "(JS-rendered sites); 0 = no second fetch (default 6000)")
    ap.add_argument("--refetch", action="store_true", help="ignore cached research and pages")
    ap.add_argument("--cache-dir", default=DEFAULT_DIR)
    ap.add_argument("--out", help=f"proposals file (default {DEFAULT_DIR}/proposals.json)")
    ap.add_argument("--apply", metavar="FILE", help="write the URLs of a reviewed proposals file")
    ap.add_argument("--overwrite", action="store_true", help="with --apply: replace an existing original_url")
    args = ap.parse_args(argv)

    db = build_db()
    if args.apply:
        cmd_apply(db, args.apply, overwrite=args.overwrite)
        return 0

    books = [db.get_book(book_id=b["id"]) for b in db.list_books()
             if not b.get("is_original") and (not args.books or b["id"] in args.books)]
    if args.books:
        args.books = list(args.books) + list(args.recheck)
        books = [db.get_book(book_id=i) for i in dict.fromkeys(args.books)]
        books = [b for b in books if b and not b.get("is_original")]
    books = sorted((b for b in books if b and (args.all or b["id"] in args.recheck
                                               or not b.get("original_url"))),
                   key=lambda b: b["id"])
    print(f"{len(books)} book(s) to research with {args.model}", file=sys.stderr)

    make_provider(args.model)          # fail fast on a provider that can't search
    rows = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(research_book, args, b): b for b in books}
        for i, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            b = futures[fut]
            rows[b["id"]] = fut.result()
            print(f"[{i}/{len(books)}] book {b['id']}: {rows[b['id']]['url'] or rows[b['id']]['status'] or 'none'}",
                  file=sys.stderr, flush=True)

    pending = [(b, rows[b["id"]]) for b in books if precheck(args, b, rows[b["id"]]) is None]
    if pending:
        import scrape_sync
        scraper = PageClient(str(scrape_sync.setting("scraper_url")), token=scrape_sync.scraper_token())
        verify_rows(scraper, args, pending)

    for bid in args.recheck:
        if bid in rows:
            rows[bid]["recheck"] = True
            prev = next((b.get("original_url") for b in books if b["id"] == bid), None)
            if prev:
                rows[bid]["previous_url"] = prev
                if rows[bid]["url"] and rows[bid]["url"] != prev:
                    rows[bid]["flags"].append(f"replaces {prev}")
    out_rows = [rows[b["id"]] for b in books]
    out = args.out or os.path.join(args.cache_dir, "proposals.json")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "model": args.model,
                   "proposals": out_rows}, f, ensure_ascii=False, indent=1)
    print_table(out_rows)
    counts = {}
    for r in out_rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print_usage(args.model, out_rows)
    print("\n" + ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
          + f". Review {out}, then --apply it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
