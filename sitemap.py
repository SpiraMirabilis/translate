"""
Google-compliant XML sitemap generation for the public reader.

The public surface has four crawlable shapes (see web/app_factory.py):

    /                               the Library catalog
    /library/about                  the About page
    /library/book/{book_id}         a book's detail page
    /library/read/{book_id}/{n}     a chapter

`/read/{id}/{n}` 301-redirects to `/library/read/{id}/{n}` on the public host
and is never emitted here: a sitemap should name only canonical URLs.

Output follows the sitemaps.org 0.9 schema. `sitemap.xml` is ALWAYS a
`<sitemapindex>` referencing semantically separated child sitemaps:

    sitemap-core.xml                /, /library/about, and all book pages
    sitemap-chapters-1.xml, …       published chapters ordered by book_id ASC

Always emitting a `<sitemapindex>` prevents Google Search Console from seeing
`sitemap.xml` mutate in-place from a `<urlset>` into a `<sitemapindex>` when
the catalog crosses MAX_URLS_PER_FILE (which causes GSC to stall on the old
type). Separating core hub pages into `sitemap-core.xml` isolates high-value
pages from 75k+ chapter URLs, and ordering chapter parts by `book_id ASC`
keeps earlier chapter sitemaps stable as new books and chapters are added.
Each child `<sitemap>` carries the real newest `<lastmod>` among its own URLs
rather than the build clock.

The files are served publicly as plain static files from SITEMAP_DIR (see
web/app_factory.py) — Google will only accept a sitemap it can fetch from
the site itself. Nothing is generated on the request path: a cron job
rebuilds the directory periodically, and the public route only reads bytes
off disk.

CLI:
    python3 sitemap.py                       # rebuild the served directory
    python3 sitemap.py -o /some/other/dir    # write elsewhere
    python3 sitemap.py --stdout              # print sitemap.xml, write nothing
    python3 sitemap.py --base https://reader.example.com
"""
from __future__ import annotations

import os
from datetime import datetime
from xml.sax.saxutils import escape

# Google's ceiling is 50,000 URLs / 50MB per file. Leave headroom so a book
# added between two generations can't tip a file over the limit.
MAX_URLS_PER_FILE = 45000

_URLSET_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"

# changefreq/priority are hints most engines ignore, but they cost ~40 bytes
# on the handful of hub pages and nothing on the 75k+ chapter URLs, which
# carry loc+lastmod only.
_LIBRARY_HINTS = {"changefreq": "daily", "priority": "1.0"}
_ABOUT_HINTS = {"changefreq": "monthly", "priority": "0.5"}
_BOOK_HINTS = {"changefreq": "daily", "priority": "0.8"}


# ----------------------------------------------------------------------
# Timestamps
# ----------------------------------------------------------------------

def _parsed_dt(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def w3c_datetime(value) -> str | None:
    """Format a stored timestamp as a W3C datetime for <lastmod>.

    Chapter/book dates are naive server-local ISO strings (the same
    convention as chapters.published_at — see PublishMenu.localIso). A naive
    datetime's .astimezone() interprets it as local time and attaches the
    offset that was in force on THAT date, so historical rows keep the right
    UTC instant across a DST boundary. Unparseable input yields None and the
    entry is emitted without a lastmod, which is valid.
    """
    dt = _parsed_dt(value)
    return dt.isoformat(timespec="seconds") if dt is not None else None


def _newest(*values) -> str | None:
    """The latest of several timestamps, compared by true UTC instant."""
    best_dt: datetime | None = None
    best_str: str | None = None
    for v in values:
        dt = _parsed_dt(v)
        if dt is not None and (best_dt is None or dt > best_dt):
            best_dt = dt
            best_str = dt.isoformat(timespec="seconds")
    return best_str


def _part_lastmod(entries: list[dict]) -> str | None:
    """Newest real <lastmod> across a urlset's entries, or None if none have one."""
    return _newest(*(e["lastmod"] for e in entries if e.get("lastmod")))


# ----------------------------------------------------------------------
# URL collection
# ----------------------------------------------------------------------

def collect_grouped_urls(db, base_url: str, include_chapters: bool = True) -> dict:
    """Collect core hub URLs and per-book chapter URLs separately.

    Mirrors the public API's visibility rules exactly: `is_public` books
    only (web/api/public.py::_get_public_book) and `published_only=True`
    chapters, so a draft or a not-yet-due scheduled chapter is never
    advertised to a crawler before the reader can open it.

    Books are sorted by ``id ASC`` so chapter sitemaps stay partitioned
    stably across rebuilds — adding a new book or new chapters to recent
    books does not reshuffle earlier chapter files.
    """
    base = base_url.rstrip("/")
    books = sorted(
        (b for b in db.list_books()
         if b.get("is_public", True) and b.get("published_chapter_count", 1) > 0),
        key=lambda b: b["id"],
    )

    book_entries: list[dict] = []
    chapter_groups: list[list[dict]] = []
    library_lastmod = None

    for b in books:
        book_id = b["id"]
        ch_entries = []
        if include_chapters:
            ch_entries = [
                {
                    "loc": f"{base}/library/read/{book_id}/{ch['chapter']}",
                    "lastmod": _newest(ch.get("translation_date"), ch.get("published_at")),
                }
                for ch in db.list_chapters(book_id, published_only=True)
            ]
            if not ch_entries:
                # Book has no published chapters (e.g. draft-only stub): omit
                # from the sitemap so crawlers aren't sent to an empty page.
                continue
            chapter_groups.append(ch_entries)

        ch_lastmod = _part_lastmod(ch_entries) if ch_entries else None
        # Use last_published_date + chapter lastmod + created_date (not draft-driven modified_date).
        book_lastmod = _newest(b.get("last_published_date"), ch_lastmod, b.get("created_date"))
        book_entries.append({
            "loc": f"{base}/library/book/{book_id}",
            "lastmod": book_lastmod,
            **_BOOK_HINTS,
        })
        # last_published_date and ch_lastmod exclude drafts and pending schedules.
        library_lastmod = _newest(library_lastmod, b.get("last_published_date"), ch_lastmod)

    core = [
        {"loc": f"{base}/", "lastmod": library_lastmod, **_LIBRARY_HINTS},
        {"loc": f"{base}/library/about", **_ABOUT_HINTS},
    ] + book_entries
    return {"core": core, "chapter_groups": chapter_groups}


def collect_urls(db, base_url: str, include_chapters: bool = True) -> list[dict]:
    """Build the flat full URL list for the public reader."""
    grouped = collect_grouped_urls(db, base_url, include_chapters=include_chapters)
    out = list(grouped["core"])
    for group in grouped["chapter_groups"]:
        out.extend(group)
    return out


# ----------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------

def render_urlset(entries) -> bytes:
    """Render a <urlset>. Built as a string rather than through ElementTree:
    a 75k-element tree costs tens of MB in the admin process, and every value
    here is either a URL or a timestamp."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n',
           f'<urlset xmlns="{_URLSET_NS}">\n']
    for e in entries:
        out.append("  <url>\n")
        out.append(f"    <loc>{escape(e['loc'])}</loc>\n")
        if e.get("lastmod"):
            out.append(f"    <lastmod>{e['lastmod']}</lastmod>\n")
        if e.get("changefreq"):
            out.append(f"    <changefreq>{e['changefreq']}</changefreq>\n")
        if e.get("priority"):
            out.append(f"    <priority>{e['priority']}</priority>\n")
        out.append("  </url>\n")
    out.append("</urlset>\n")
    return "".join(out).encode("utf-8")


def render_index(parts, base_url: str, lastmod: str | None = None) -> bytes:
    """Render a <sitemapindex> naming each part file at the site root.

    ``parts`` may be an iterable of ``(filename, part_lastmod)`` tuples (each
    child sitemap carries its own real newest lastmod, omitted when None) or
    plain filenames (which fall back to ``lastmod`` if supplied).

    The parts must be served from the same directory as the index (or above
    it) — a sitemap may only list URLs at or below its own path.
    """
    base = base_url.rstrip("/")
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n',
           f'<sitemapindex xmlns="{_URLSET_NS}">\n']
    for item in parts:
        if isinstance(item, tuple):
            name, part_mod = item
        else:
            name, part_mod = item, lastmod
        out.append("  <sitemap>\n")
        out.append(f"    <loc>{escape(f'{base}/{name}')}</loc>\n")
        if part_mod:
            out.append(f"    <lastmod>{part_mod}</lastmod>\n")
        out.append("  </sitemap>\n")
    out.append("</sitemapindex>\n")
    return "".join(out).encode("utf-8")


def _pack_chapter_chunks(chapter_groups: list[list[dict]], limit: int) -> list[list[dict]]:
    """Pack per-book chapter lists into chunks of at most ``limit`` URLs.

    Whole books stay together in one file whenever a book fits within ``limit``,
    keeping boundaries stable on book edges instead of slicing mid-book. If a
    single book exceeds ``limit`` (or tests lower MAX_URLS_PER_FILE), it is
    sliced cleanly so no file ever exceeds ``limit``.
    """
    chunks: list[list[dict]] = []
    current: list[dict] = []
    for group in chapter_groups:
        if len(group) > limit:
            if current:
                chunks.append(current)
                current = []
            for i in range(0, len(group), limit):
                chunks.append(group[i:i + limit])
            continue
        if current and len(current) + len(group) > limit:
            chunks.append(current)
            current = []
        current.extend(group)
    if current:
        chunks.append(current)
    return chunks


def build(db, base_url: str, include_chapters: bool = True) -> dict:
    """Generate the whole sitemap as a permanent <sitemapindex>.

    Returns {"files": [(filename, bytes), …], "url_count": int,
             "index": True} — files[0] is always sitemap.xml (the index),
    followed by sitemap-core.xml and sitemap-chapters-1.xml, ….
    """
    grouped = collect_grouped_urls(db, base_url, include_chapters=include_chapters)
    core_entries = grouped["core"]
    chapter_chunks = _pack_chapter_chunks(grouped["chapter_groups"], MAX_URLS_PER_FILE)

    parts: list[tuple[str, bytes, str | None]] = []
    if len(core_entries) <= MAX_URLS_PER_FILE:
        parts.append(("sitemap-core.xml", render_urlset(core_entries), _part_lastmod(core_entries)))
    else:
        # Unlikely (45k+ books), but respect the schema limit regardless.
        for i in range(0, len(core_entries), MAX_URLS_PER_FILE):
            sub = core_entries[i:i + MAX_URLS_PER_FILE]
            idx = (i // MAX_URLS_PER_FILE) + 1
            name = "sitemap-core.xml" if idx == 1 else f"sitemap-core-{idx}.xml"
            parts.append((name, render_urlset(sub), _part_lastmod(sub)))

    for i, chunk in enumerate(chapter_chunks, 1):
        parts.append((f"sitemap-chapters-{i}.xml", render_urlset(chunk), _part_lastmod(chunk)))

    index = render_index([(name, mod) for name, _, mod in parts], base_url)
    url_count = len(core_entries) + sum(len(c) for c in chapter_chunks)
    files = [("sitemap.xml", index)] + [(name, data) for name, data, _ in parts]
    return {"files": files, "url_count": url_count, "index": True}


def resolve_output_dir(config=None) -> str:
    """Directory the generated files are served from.

    Overridable with SITEMAP_DIR; otherwise <project root>/sitemaps. Kept
    out of web/frontend/dist deliberately — `npm run build` empties that
    directory, which would silently delete a live sitemap on the next
    frontend deploy.
    """
    env = os.getenv("SITEMAP_DIR", "").strip()
    if env:
        return env.rstrip("/")
    root = getattr(config, "script_dir", None) if config else None
    root = root or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, "sitemaps")


def write_files(files, out_dir: str) -> list[str]:
    """Write the generated files into out_dir, atomically, and drop stale ones.

    Two properties matter, because a crawler may fetch mid-rebuild:
      - part files land BEFORE sitemap.xml so an index never references a part
        that isn't on disk yet, and each file uses a unique temp file +
        os.replace so concurrent rebuilds never clobber each other;
      - sitemap*.xml files this build did not produce are deleted, so retired
        names (e.g. old flat sitemap-1.xml / sitemap-2.xml parts) aren't left
        being served forever.
    """
    import tempfile
    os.makedirs(out_dir, exist_ok=True)
    # Write part files first, sitemap.xml last so the index never points at a
    # not-yet-written part.
    ordered = sorted(files, key=lambda item: item[0] == "sitemap.xml")
    written = []
    keep = set()
    for name, data in ordered:
        path = os.path.join(out_dir, name)
        fd, tmp = tempfile.mkstemp(prefix=f".{name}.", suffix=".partial", dir=out_dir)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        written.append(path)
        keep.add(name)

    for existing in os.listdir(out_dir):
        if (existing.startswith("sitemap") and existing.endswith((".xml", ".xml.partial"))
                and existing not in keep):
            try:
                os.unlink(os.path.join(out_dir, existing))
            except OSError:
                pass
    return written


def resolve_base_url(config=None) -> str:
    """The public reader's origin, e.g. https://reader.boondollars.com.

    SITE_BASE_URL is the same value the reply-notification emails use to
    build absolute chapter links. Never derive it from the request: the
    sitemap is generated on the ADMIN host, and stamping every URL with
    t9.boondollars.com would advertise a login wall to Google.
    """
    for candidate in (getattr(config, "site_base_url", "") if config else "",
                      os.getenv("SITE_BASE_URL", ""),
                      os.getenv("READER_BASE_URL", "")):
        if candidate and candidate.strip():
            return candidate.strip().rstrip("/")
    return ""


def _main():
    import argparse
    parser = argparse.ArgumentParser(description="Generate the public reader sitemap.")
    parser.add_argument("-o", "--output-dir",
                        help="Write here instead of the served directory (SITEMAP_DIR)")
    parser.add_argument("--stdout", action="store_true",
                        help="Print sitemap.xml and write nothing")
    parser.add_argument("--base", help="Public base URL (default: SITE_BASE_URL)")
    parser.add_argument("--no-chapters", action="store_true",
                        help="Library and book pages only")
    args = parser.parse_args()

    from config import TranslationConfig
    from logger import Logger
    from database import DatabaseManager

    config = TranslationConfig()
    db = DatabaseManager(config, Logger(config))
    base = args.base or resolve_base_url(config)
    if not base:
        parser.error("No base URL: pass --base or set SITE_BASE_URL in .env")

    result = build(db, base, include_chapters=not args.no_chapters)
    if args.stdout:
        import sys
        sys.stdout.buffer.write(result["files"][0][1])
        if result["index"]:
            print(f"\n[{len(result['files']) - 1} part files not printed — "
                  f"drop --stdout to write them]", file=sys.stderr)
        return

    out_dir = args.output_dir or resolve_output_dir(config)
    for path in write_files(result["files"], out_dir):
        print(f"{path}  ({os.path.getsize(path):,} bytes)")
    print(f"{result['url_count']:,} URLs")


if __name__ == "__main__":
    _main()
