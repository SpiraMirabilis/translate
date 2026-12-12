"""Static HTML for the reader routes, spliced into the served SPA shell.

The reader is a React SPA: the HTML Google (and every other non-JS client)
fetches for a chapter URL is the same 4 KB shell as every other URL — title
"Translator", no text, no links. Google's first-pass indexer works from that
raw HTML, so 45k byte-identical pages read as thin duplicates and never earn
the render budget that would show the prose ("Discovered - currently not
indexed", 38k pages, 2026-09).

This module builds, per route, the pieces the shell lacks: a real <title>, a
meta description, and a `#ssr` block carrying the actual page — the chapter
heading and prose with previous/next/book links, the book page with its
chapter list, the library with its book list. Everyone gets the same HTML
(no bot-specific variant — that is cloaking); `main.jsx` removes the block
once React mounts, exactly as it hides the `#spa-fallback` banner.

Visibility mirrors the public API: `is_public` books, `published_only`
chapters. Prose is rendered by `output_formatter.render_lines_html`, the same
renderer the HTML export and WordPress use, so tables, footnotes and inline
sentinels come out as they do everywhere else.
"""
from __future__ import annotations

import functools
import re
import json
from datetime import datetime
from html import escape, unescape

from output_formatter import render_lines_html

# Google truncates descriptions around here; we cut on a word boundary.
DESCRIPTION_MAX = 160

_IMG_PLACEHOLDER_RE = re.compile(r"<p>⟦IMG:([0-9a-f]+)⟧</p>")
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TITLE_RE = re.compile(r"<title>.*?</title>", re.DOTALL)

# Minimal, self-contained styling so the block is readable with no JS and no
# app CSS. Colors are explicit: the shell's <body> is a dark Tailwind class
# that only applies once the bundle's stylesheet has loaded.
#
# Theme: the block is on screen from first paint until React mounts, so it
# must match the theme the reader is about to show or it flashes. _THEME_SCRIPT
# runs inline before the block's content is parsed and copies the reader's
# saved theme (localStorage 'reader-prefs', useReaderPrefs.js — default
# 'dark') onto <html data-ssr-theme>. With JS off there is no attribute and
# the block stays light, which is what e-ink readers want.
#
# Hidden while the SPA boots: the block exists for crawlers and for browsers
# that can't run the app, but a modern browser would otherwise flash it (a bare
# book list on the Library) for the half second before React mounts and
# App.jsx removes it. So the same script marks <html data-ssr-hide> when the
# browser supports ES modules — i.e. it is about to run the bundle — and the
# style below hides the block. If the block is still in the page after
# SSR_REVEAL_MS (the bundle failed, or a very slow connection), the mark is
# removed and the block shows after all. No JS, or no module support (old
# e-ink browsers) → never marked, shown from first paint as before. Crawlers
# that don't run JS read the raw HTML, where nothing is hidden.
SSR_REVEAL_MS = 4000
_THEME_SCRIPT = (
    "<script>(function(){var d=document.documentElement,t='dark';"
    "try{var p=JSON.parse(localStorage.getItem('reader-prefs')||'{}');"
    "if(p.theme==='light'||p.theme==='sepia')t=p.theme}catch(e){}"
    "d.setAttribute('data-ssr-theme',t);"
    "if('noModule' in document.createElement('script')){d.setAttribute('data-ssr-hide','');"
    "setTimeout(function(){if(document.getElementById('ssr'))d.removeAttribute('data-ssr-hide')},"
    + str(SSR_REVEAL_MS) + ")}})()</script>"
)

_STYLE = (
    "<style>"
    "html[data-ssr-hide] #ssr{display:none}"
    "#ssr{background:#fff;color:#111;font-family:Georgia,'Times New Roman',serif;"
    "max-width:42rem;margin:0 auto;padding:24px 16px;line-height:1.6;font-size:18px}"
    "html[data-ssr-theme=dark] #ssr{background:#0f172a;color:#e2e8f0}"
    "html[data-ssr-theme=dark] #ssr h2{color:#94a3b8}"
    "html[data-ssr-theme=dark] #ssr a{color:#a5b4fc}"
    "html[data-ssr-theme=dark] #ssr td,html[data-ssr-theme=dark] #ssr th{border-color:#475569}"
    "html[data-ssr-theme=sepia] #ssr{background:#fffbeb;color:#451a03}"
    "html[data-ssr-theme=sepia] #ssr h2{color:#92400e}"
    "html[data-ssr-theme=sepia] #ssr a{color:#9a3412}"
    "html[data-ssr-theme=light] body,html[data-ssr-theme=sepia] body{background:#fff}"
    "#ssr h1{font-size:1.5em;margin:0 0 .25em}"
    "#ssr h2{font-size:1.1em;font-weight:normal;color:#555;margin:0 0 1.5em}"
    "#ssr nav{display:flex;flex-wrap:wrap;gap:1em;margin:1.5em 0;font-size:.9em}"
    "#ssr a{color:#1a4fa3}"
    "#ssr img{max-width:100%}"
    "#ssr table{border-collapse:collapse}#ssr td,#ssr th{border:1px solid #ccc;padding:.2em .5em}"
    "#ssr .books,#ssr .chapters{list-style:none;padding:0}"
    "#ssr .books li,#ssr .chapters li{margin:.3em 0}"
    "</style>"
)

# What every #ssr block opens with: theme script first, then the stylesheet.
_OPEN = '<div id="ssr">' + _THEME_SCRIPT + _STYLE


def _text(s) -> str:
    return escape(str(s or ""), quote=True)


def _plain(html: str) -> str:
    return _WS_RE.sub(" ", unescape(_TAG_RE.sub(" ", html))).strip()


def _truncate(text: str, limit: int = DESCRIPTION_MAX) -> str:
    text = _WS_RE.sub(" ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return (cut or text[: limit - 1]).rstrip(" ,;:") + "…"


def _chapter_label(ch: dict) -> str:
    n = ch.get("chapter")
    title = (ch.get("title") or "").strip()
    return f"Chapter {n}: {title}" if title else f"Chapter {n}"


def strip_leading_heading(lines: list) -> list:
    """Drop a leading 'Chapter N' line, as the public API does."""
    if lines and isinstance(lines[0], str) and re.fullmatch(r"Chapter\s+\d+(?:\s*[:—–-]\s*.+)?", lines[0].strip(), re.IGNORECASE):
        return lines[1:]
    return list(lines or [])


@functools.lru_cache(maxsize=2048)
def _render_lines_cached(lines_tuple: tuple[str, ...]) -> str:
    """Cache rendered chapter HTML by exact line tuple so repeat SSR renders
    skip python-markdown + bleach (~75ms -> <0.1ms) while staying 100%
    coherent whenever chapter prose changes."""
    return render_lines_html(list(lines_tuple))


def render_prose(lines: list, illustrations: dict | None = None) -> str:
    """Chapter lines → HTML, with ⟦IMG⟧ placeholders resolved or dropped."""
    stripped = strip_leading_heading(lines)
    try:
        html = _render_lines_cached(tuple(stripped))
    except TypeError:
        html = render_lines_html(stripped)

    def img(m):
        url = (illustrations or {}).get(m.group(1))
        return f'<p class="illustration"><img src="{_text(url)}" alt="" loading="lazy"></p>' if url else ""

    return _IMG_PLACEHOLDER_RE.sub(img, html)


def alternate_names(book: dict) -> list:
    """Other names the book goes by: the title NovelUpdates lists it under
    (when it isn't ours) and the original-language title. Shown on the book
    page and carried as schema.org alternateName on book and chapter pages,
    so a reader — or a bot — that knows the novel by another name matches it."""
    ours = (book.get("title") or "").strip().casefold()
    out = []
    for name in (book.get("nu_title"), book.get("source_title")):
        name = (name or "").strip()
        if name and name.casefold() != ours and name not in out:
            out.append(name)
    return out


def _json_ld(data: dict) -> str:
    """A <script type="application/ld+json"> block; `<`, `>`, `&` are
    unicode-escaped so no value can break out of the script element (including
    HTML5 `<!--` + `<script>` double-escape traps)."""
    blob = (
        json.dumps(data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return f'<script type="application/ld+json">{blob}</script>'


def _book_ld(book: dict, url: str = None, image_url: str = None) -> dict:
    data = {"@type": "Book", "name": book.get("title")}
    if alternate_names(book):
        data["alternateName"] = alternate_names(book)
    if book.get("author"):
        data["author"] = {"@type": "Person", "name": book["author"]}
    if url:
        data["url"] = url
    if image_url:
        data["image"] = image_url
    return data


def _iso(value) -> str | None:
    """A stored naive server-local timestamp as an ISO 8601 instant with its
    offset (schema.org dates without one are read as the crawler's zone)."""
    if not value:
        return None
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="seconds")


def _abs_url(path: str, base_url: str | None = None) -> str:
    if path.startswith(("http://", "https://")):
        return path
    base = (base_url or "").strip().rstrip("/")
    return f"{base}{path}" if base else path


def _resolve_cover_url(book: dict, cover_url: str | None = None,
                       base_url: str | None = None) -> str | None:
    if cover_url:
        return _abs_url(cover_url, base_url)
    if book.get("cover_image"):
        return _abs_url(f"/api/public/books/{book['id']}/cover/medium", base_url)
    return None


def _og_image_tag(image_url: str | None) -> str:
    if not image_url:
        return ""
    return f'<meta property="og:image" content="{_text(image_url)}" />'


def _social_tags(page: dict) -> str:
    """Open Graph / Twitter card tags from a page's own title and description,
    so a link shared on Discord, Reddit or NovelUpdates forums unfurls as the
    chapter or book rather than as a bare URL. og:url is emitted only when
    absolute (a base URL is configured)."""
    tags = [("og:type", page.get("og_type") or "website"),
            ("og:title", page.get("og_title") or page.get("title")),
            ("og:description", page.get("description")),
            ("og:site_name", page.get("site_name"))]
    url = page.get("url") or ""
    if url.startswith(("http://", "https://")):
        tags.append(("og:url", url))
    out = "".join(f'<meta property="{k}" content="{_text(v)}" />' for k, v in tags if v)
    card = "summary_large_image" if "og:image" in (page.get("head") or "") else "summary"
    return out + f'<meta name="twitter:card" content="{card}" />'


def _breadcrumb_ld(items: list[tuple[str, str]], base_url: str | None = None) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": idx,
                "name": name,
                "item": _abs_url(path, base_url),
            }
            for idx, (name, path) in enumerate(items, 1)
        ],
    }


def chapter_page(book: dict, ch: dict, chapters: list | None, site_name: str,
                 illustrations: dict | None = None, *,
                 prev_n: int | None = None, next_n: int | None = None,
                 base_url: str | None = None,
                 cover_url: str | None = None) -> dict:
    """{title, description, html} for /library/read/{book}/{n}."""
    book_id = book["id"]
    n = ch["chapter"]
    if chapters is not None and prev_n is None and next_n is None:
        nums = [c["chapter"] for c in chapters]
        try:
            i = nums.index(n)
            prev_n = nums[i - 1] if i > 0 else None
            next_n = nums[i + 1] if i + 1 < len(nums) else None
        except ValueError:
            prev_n = next_n = None

    prose = render_prose(ch.get("content") or [], illustrations)
    label = _chapter_label(ch)
    title = f"{label} — {book['title']} — {site_name}"
    description = (
        _truncate(_plain(prose))
        or _truncate(book.get("description") or "")
        or _truncate(f"{label} of {book['title']}, read online at {site_name}.")
    )

    links = [f'<a href="/">{_text(site_name)}</a>']
    if prev_n is not None:
        links.append(f'<a rel="prev" href="/library/read/{book_id}/{prev_n}">← Chapter {prev_n}</a>')
    links.append(f'<a href="/library/book/{book_id}">{_text(book["title"])}</a>')
    if next_n is not None:
        links.append(f'<a rel="next" href="/library/read/{book_id}/{next_n}">Chapter {next_n} →</a>')
    nav = "<nav>" + " ".join(links) + "</nav>"

    html = (
        f'{_OPEN}<article>'
        f"<h1>{_text(label)}</h1>"
        f'<h2><a href="/library/book/{book_id}">{_text(book["title"])}</a>'
        f'{" by " + _text(book["author"]) if book.get("author") else ""}</h2>'
        f"{nav}{prose}{nav}"
        f"</article></div>"
    )
    book_url = _abs_url(f"/library/book/{book_id}", base_url)
    chapter_url = _abs_url(f"/library/read/{book_id}/{n}", base_url)
    image_url = _resolve_cover_url(book, cover_url, base_url)
    ld = {
        "@context": "https://schema.org",
        "@type": "Chapter",
        "name": label,
        "position": n,
        "url": chapter_url,
        "isPartOf": _book_ld(book, book_url, image_url),
    }
    published = _iso(ch.get("published_at")) or _iso(ch.get("translation_date"))
    modified = max(filter(None, (_iso(ch.get("translation_date")), published)), default=None)
    if published:
        ld["datePublished"] = published
    if modified:
        ld["dateModified"] = modified
    crumbs = _breadcrumb_ld(
        [(site_name, "/"), (book["title"], f"/library/book/{book_id}"), (label, f"/library/read/{book_id}/{n}")],
        base_url,
    )
    head = _og_image_tag(image_url) + _json_ld(ld) + _json_ld(crumbs)
    return {"title": title, "description": description, "html": html, "head": head,
            "url": chapter_url, "og_type": "article", "site_name": site_name,
            "og_title": f"{label} — {book['title']}"}


def book_page(book: dict, chapters: list, site_name: str, *,
              base_url: str | None = None,
              cover_url: str | None = None) -> dict:
    """{title, description, html} for /library/book/{book}."""
    book_id = book["id"]
    title = f"{book['title']} — {site_name}"
    desc_src = book.get("description") or ""
    description = _truncate(desc_src) or _truncate(
        f"{book['title']}, {len(chapters)} chapters, read online at {site_name}.")
    items = "".join(
        f'<li><a href="/library/read/{book_id}/{c["chapter"]}">{_text(_chapter_label(c))}</a></li>'
        for c in chapters)
    desc_html = "".join(f"<p>{_text(p)}</p>" for p in re.split(r"\n\s*\n", desc_src) if p.strip())
    aka = alternate_names(book)
    aka_html = f'<p class="aka">Also known as: {" · ".join(_text(n) for n in aka)}</p>' if aka else ""
    image_url = _resolve_cover_url(book, cover_url, base_url)
    cover_html = (
        f'<p class="cover"><img src="{_text(image_url)}" alt="{_text(book["title"])}" /></p>'
        if image_url else ""
    )
    html = (
        f'{_OPEN}<article>'
        f"<h1>{_text(book['title'])}</h1>"
        f'<h2>{"by " + _text(book["author"]) if book.get("author") else ""}'
        f'{" · " if book.get("author") else ""}{len(chapters)} chapters</h2>'
        f'<nav><a href="/">← {_text(site_name)} Library</a></nav>'
        f"{cover_html}{aka_html}{desc_html}"
        f'<ol class="chapters">{items}</ol>'
        f"</article></div>"
    )
    book_url = _abs_url(f"/library/book/{book_id}", base_url)
    ld = dict(_book_ld(book, book_url, image_url), **{"@context": "https://schema.org"})
    crumbs = _breadcrumb_ld([(site_name, "/"), (book["title"], f"/library/book/{book_id}")], base_url)
    head = _og_image_tag(image_url) + _json_ld(ld) + _json_ld(crumbs)
    return {"title": title, "description": description, "html": html, "head": head,
            "url": book_url, "og_type": "book", "site_name": site_name,
            "og_title": book["title"]}


LIBRARY_TITLE_SUFFIX = "Translated Web Novels, Free to Read Online"


def library_title(site_name: str, configured: str = "") -> str:
    """The Library's <title>: the library_title setting, else the site name plus
    a short description of the site (a bare name is a poor search-result title)."""
    return (configured or "").strip() or f"{site_name} — {LIBRARY_TITLE_SUFFIX}"


def library_page(books: list, site_name: str, *, base_url: str | None = None,
                 title: str = "") -> dict:
    """{title, description, html} for /library and /."""
    items = "".join(
        f'<li><a href="/library/book/{b["id"]}">{_text(b["title"])}</a>'
        f'{" by " + _text(b["author"]) if b.get("author") else ""}'
        f' — {b.get("published_chapter_count", b.get("chapter_count", 0))} chapters</li>'
        for b in books)
    html = (
        f'{_OPEN}'
        f"<h1>{_text(site_name)}</h1>"
        f'<nav><a href="/library/about">About Us</a></nav>'
        f'<ul class="books">{items}</ul>'
        f"</div>"
    )
    description = _truncate(
        f"{site_name}: {len(books)} translated web novels, free to read online.")
    ld = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": site_name,
        "url": _abs_url("/", base_url),
    }
    return {"title": library_title(site_name, title), "description": description,
            "html": html, "head": _json_ld(ld),
            "url": _abs_url("/", base_url), "site_name": site_name}


def about_page(site_name: str, nu_forum_username: str = "", *, base_url: str | None = None,
               contact_email: str = "", abuse_email: str = "") -> dict:
    """{title, description, html} for /library/about. The contact addresses
    come from settings (contact_email / abuse_email); blank ones are left out."""
    title = f"About Us — {site_name}"
    description = _truncate(
        f"About {site_name}: translated web novels produced with language models, "
        f"a custom glossary pipeline, and human editing.")
    nuf_html = f"<p>NUF username: {_text(nu_forum_username)}</p>" if nu_forum_username else ""
    mails = [f'<a href="mailto:{_text(a)}">{_text(a)}</a>' for a in (contact_email, abuse_email) if a]
    contact_html = f"<p>Contact: {' · '.join(mails)}</p>" if mails else ""
    html = (
        f'{_OPEN}<article>'
        f'<nav><a href="/">← {_text(site_name)} Library</a></nav>'
        f"<h1>About {_text(site_name)}</h1>"
        f"<p>{_text(site_name)} is run by a small team of readers translating web novels "
        f"into English using language models, a custom glossary pipeline, and human editing.</p>"
        f"{contact_html}"
        f"{nuf_html}"
        f"</article></div>"
    )
    crumbs = _breadcrumb_ld([(site_name, "/"), ("About Us", "/library/about")], base_url)
    return {"title": title, "description": description, "html": html, "head": _json_ld(crumbs),
            "url": _abs_url("/library/about", base_url), "site_name": site_name}


def splice(shell: str, page: dict) -> str:
    """Put a page's title, description and #ssr block into the SPA shell."""
    head = (f'<meta name="description" content="{_text(page["description"])}" />'
            if page.get("description") else "") + _social_tags(page) + (page.get("head") or "")
    html = _TITLE_RE.sub(lambda _: f"<title>{_text(page['title'])}</title>", shell, count=1)
    if head:
        html = html.replace("</head>", head + "</head>", 1)
    marker = '<div id="root"></div>'
    if marker in html:
        return html.replace(marker, marker + page["html"], 1)
    # Shell without the root div (tests, hand-edited index.html): first thing in <body>.
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + page["html"], html, count=1)
