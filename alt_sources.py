"""Alternate sources: find other sites carrying a book, verify they are the
same book, and fetch a chapter from them when ours is missing or a placeholder.

Three scraper-lane task kinds (scrape_tasks, run by ScrapeEngine one job at a
time like every other scraper job, after backfills at PRIORITY_GAP):

  search        POST /search with the book's original title (and author).
                Exact-title hits on other sites become `candidate` rows in
                book_sources and each gets an alt_toc task.
  alt_toc       Read a source's TOC (candidate or confirmed) and score how well
                it lines up with the primary's (`align_score`). ≥ CONFIRM_SCORE
                (and no author mismatch) confirms it into the book's source
                list; under REJECT_SCORE rejects it; in between it stays a
                candidate for the admin. Then queues fetches for open findings.
  alt_chapters  Fetch one chapter (the TOC entry matching ours) from a source —
                an alternate, or the primary itself for a recent placeholder
                the author may have replaced since — and attach it to the gap
                finding when it passes the checks (`check_replacement`). The
                finding becomes `ready`; nothing replaces the chapter until the
                admin clicks Replace (`replace_chapter`).

An exact title is not the same book: sites carry same-titled books by other
authors and spin-offs, and some show the protagonist as the author. Only the
TOC comparison confirms a source, and a source is never made primary here.
"""

import datetime
import json
import re
import urllib.error

from gap_check import NOTICE_SUMMARY, longest_chain, notice_title, setting as gap_setting
from scrape_sync import (ALT_KINDS, PRIORITY_GAP, ScraperError, compact_toc, entry_url,  # noqa: F401
                         normalize_title, parse_title_number, site_of, toc_index, url_key)

CONFIRM_SCORE = 0.8
REJECT_SCORE = 0.3
MIN_OVERLAP = 30             # matched titles needed before a score counts in full
RECENT_DAYS = 7              # a placeholder this new is first re-read from the primary
PRIMARY_RECHECK_DAYS = 30    # an unresolved finding's primary is re-read daily this long: sites
                             # (twkan) fix a duplicate or placeholder themselves, after a while
ACTIONABLE_TINY = ("fetch_error", "suspect", "unknown")
FETCHABLE_KINDS = ("tiny", "duplicate", "source_mismatch")   # findings whose fix is the chapter's text from elsewhere


def _now(clock=None):
    return (clock() if clock else datetime.datetime.now()).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Titles and TOC alignment (pure)
# ---------------------------------------------------------------------------

# Decorations sites add to the same chapter title: donation/vote tags
# （給…盟主加更）, （二合一）, （月票…）, an ellipsis, trailing "（上）" kept.
_DECOR = re.compile(r"[（(【\[][^）)】\]]*(更|求|合一|月票|盟主|推荐|推薦|打赏|打賞|爆更|加更)[^）)】\]]*[）)】\]]?")
_PUNCT = re.compile(r"[\s，。！？!?…·.,、：:；;“”\"'‘’（）()【】\[\]《》<>~～\-—_*/]+")
_POS_PREFIX = re.compile(r"^\d+[.、．]")


def match_key(title):
    """A chapter title folded for matching across sites: simplified script, no
    第N章, no TOC-position prefix (twkan's "1111."), no donation tags or
    punctuation. "" when nothing is left."""
    t = _POS_PREFIX.sub("", (title or "").strip().lstrip("#").strip())
    k = normalize_title(t)
    k = _POS_PREFIX.sub("", k)
    k = _DECOR.sub("", k)
    return _PUNCT.sub("", k)


def is_story_entry(title):
    return parse_title_number(title) is not None and not notice_title(title)


def _find(key, exact, keys):
    """Index of the entry matching `key`: exact first, else a unique prefix
    match either way (one site truncates long titles)."""
    if not key:
        return None
    hits = exact.get(key)
    if hits:
        return hits[0] if len(hits) == 1 else None
    if len(key) < 4:
        return None
    pref = [i for i, k in keys if len(k) >= 4 and (k.startswith(key) or key.startswith(k))]
    return pref[0] if len(pref) == 1 else None


def align(primary, alt, indices=None):
    """[(primary_index, alt_index)] for primary story entries (or `indices`)
    found in the alternate, reduced to the longest run that agrees on the order."""
    exact, keys = {}, []
    for i, c in enumerate(alt):
        k = match_key(c.get("title"))
        if k:
            exact.setdefault(k, []).append(i)
            keys.append((i, k))
    idx = indices if indices is not None else [i for i, c in enumerate(primary)
                                                if is_story_entry(c.get("title"))]
    pairs = []
    for i in idx:
        j = _find(match_key(primary[i].get("title")), exact, keys)
        if j is not None:
            pairs.append((i, j))
    return longest_chain(sorted(pairs))


def align_overlap(primary, alt):
    """How the alternate lines up with the primary over the stretch both
    list: {pairs, span, covers_to}. `span` = the primary's story entries
    between the first and last matched one — a site that stopped updating
    (book 157's mirrors end at 第118章 of 198) is judged on what it has."""
    pairs = align(primary or [], alt or [])
    if not pairs:
        return {"pairs": 0, "span": 0, "covers_to": None}
    lo, hi = pairs[0][0], pairs[-1][0]
    span = sum(1 for i in range(lo, hi + 1) if is_story_entry(primary[i].get("title")))
    return {"pairs": len(pairs), "span": max(span, len(pairs)), "covers_to": hi}


def align_score(primary, alt):
    """Share of the primary's story chapters, over the stretch both TOCs
    cover, found in order in the alternate. Scaled down below MIN_OVERLAP
    matches, so two coincidentally equal titles (第1章 开始) score near 0.
    None when there is nothing to compare."""
    if not primary or not alt:
        return None
    story = sum(1 for c in primary if is_story_entry(c.get("title")))
    if not story:
        return None
    o = align_overlap(primary, alt)
    if not o["pairs"]:
        return 0.0
    score = o["pairs"] / o["span"]
    need = min(MIN_OVERLAP, story)
    if o["pairs"] < need:
        score *= o["pairs"] / need
    return round(score, 3)


def decide_candidate(score, author_match):
    """confirmed / candidate / rejected for a scored source."""
    if score is None:
        return "candidate"
    if score >= CONFIRM_SCORE and author_match is not False:
        return "confirmed"
    if score < REJECT_SCORE:
        return "rejected"
    return "candidate"


def alt_index_for(primary, alt, pi, pairs=None):
    """The alternate's entry for primary entry `pi`: matched directly, or the
    slot between two matched neighbours that are exactly one apart there too
    (a placeholder keeps the real title, but a site may also retitle it)."""
    pairs = pairs if pairs is not None else align(primary, alt)
    m = dict(pairs)
    if pi in m:
        return m[pi]
    if pi - 1 in m and pi + 1 in m and m[pi + 1] - m[pi - 1] == 2:
        return m[pi - 1] + 1
    return None


def alt_gaps(primary, alt, pairs=None):
    """Story entries the alternate lists between two chapters both sources
    share, that the primary lacks: chapters the primary dropped. Each is
    {alt_index, title, url, after_primary_index}."""
    pairs = pairs if pairs is not None else align(primary, alt)
    matched_alt = {j for _, j in pairs}
    primary_keys = {match_key(c.get("title")) for c in primary}
    out = []
    for (i0, j0), (i1, j1) in zip(pairs, pairs[1:]):
        if j1 - j0 <= 1:
            continue
        for j in range(j0 + 1, j1):
            c = alt[j]
            if j in matched_alt or not is_story_entry(c.get("title")):
                continue
            if match_key(c.get("title")) in primary_keys:
                continue
            out.append({"alt_index": j, "title": c.get("title"), "url": c.get("url"),
                        "after_primary_index": i0})
    return out


def primary_number_map(toc, cursor_index, cursor_number, anchors=None):
    """{toc_index: our chapter number}, counting back from the cursor (its URL
    is chapter cursor_number) over the numbered entries — every one of them was
    queued in source order. None when titled anchors (n, index) contradict it:
    the stored cursor_number is stale or the book was renumbered."""
    if cursor_index is None or cursor_number is None or not toc:
        return None
    # Ingest numbers by 第N章 (+ the book's offset), so a number the source
    # skips is skipped here too: step back by the title-number difference when
    # it's a small step forward, by one otherwise (a volume restarting at 第1章,
    # a repost under the same number).
    out, n, prev_num = {}, cursor_number, None
    for i in range(min(cursor_index, len(toc) - 1), -1, -1):
        num = parse_title_number(toc[i].get("title"))
        if num is None:
            continue
        if prev_num is not None:
            step = prev_num - num
            n -= step if 0 < step <= 3 else 1
        if n < 1:
            break
        out[i] = n
        prev_num = num
    if anchors:
        checked = [(n, i) for n, i in anchors if i in out]
        if checked and sum(1 for n, i in checked if out[i] != n) > 0.2 * len(checked):
            return None
    return out


def author_cjk(author):
    """The original pen name from our "English (原名)" author field."""
    a = (author or "").strip()
    m = re.search(r"[（(]([^）)]*[㐀-鿿가-힯぀-ヿ][^）)]*)[）)]\s*$", a)
    if m:
        return m.group(1).strip()
    return a if re.search(r"[㐀-鿿가-힯぀-ヿ]", a) else None


_JUNK_LINE = re.compile(r"^[<>/\\|\s]*$")   # markup leftovers (twkan's trailing ">"), not a "……" paragraph


def tidy_lines(lines, title=None):
    """Drop what a site wraps around the chapter: a first line that is only
    the chapter's title (twkan repeats it as a bare 上门), and leading or
    trailing markup leftovers (twkan's trailing ">")."""
    out = list(lines or [])
    while out and (not out[0].strip() or _JUNK_LINE.match(out[0].strip())):
        out.pop(0)
    key = match_key(title or "")
    if out and key and match_key(out[0]) == key:
        out.pop(0)
        while out and not out[0].strip():
            out.pop(0)
    while out and (not out[-1].strip() or _JUNK_LINE.match(out[-1].strip())):
        out.pop()
    return out


def text_lines(raw):
    """Scraped chapter text -> stored-source line list: paragraphs separated
    by blank lines, full-width indents stripped."""
    paras = [l.strip().strip("　").strip() for l in str(raw or "").split("\n")]
    paras = [p for p in paras if p]
    out = []
    for p in paras:
        out += [p, ""]
    return out[:-1]


def chars_of(lines):
    return sum(len(str(l).strip()) for l in lines or [])


def _is_text_of(db, book_id, lines, n):
    """Whether `lines` are chapter n's own stored text (window 0)."""
    from scrape_sync import chapter_text_held
    return bool(lines) and chapter_text_held(db, book_id, "\n".join(lines), n, window=0)


def check_replacement(db, book_id, n, lines, our_chars, *, min_chars, min_ratio, tiny_threshold):
    """(ok, reason) for using `lines` as chapter n's source: long enough to be
    a chapter (min_ratio × ours and over the book's tiny threshold), not an
    error page or notice itself, and not the text of chapter n−1 or n+1 (an
    off-by-one alignment). Chapter n itself is in that window, so for a
    duplicate the copied text is refused however far back the original is."""
    from gap_check import FETCH_ERROR
    from scrape_sync import chapter_text_held
    chars = chars_of(lines)
    if chars < max(min_chars, tiny_threshold, min_ratio * max(our_chars, 1)):
        return False, f"only {chars} characters"
    text = "\n".join(lines)
    if chars < 400 and FETCH_ERROR.search(text):
        return False, "an error page"
    if chapter_text_held(db, book_id, text, n, window=1):
        return False, "matches a neighbouring chapter we already hold"
    return True, None


# ---------------------------------------------------------------------------
# Planning: what to search or fetch for a book's open findings
# ---------------------------------------------------------------------------

def _primary_context(db, book_id):
    """(toc, number map, reverse map) for the primary, or Nones."""
    from gap_check import load_book, place_chapters
    from scrape_sync import title_key
    st = db.get_book_scrape(book_id, include_toc=True)
    toc = ((st.get("last_toc") or {}).get("chapters")) or []
    if not toc or not st.get("cursor_url"):
        return toc, None, None
    ci = toc_index(toc, st["cursor_url"])
    data = load_book(db, book_id)
    keys = {}
    for src in (data["queued"], data["saved"]):
        for n, rec in src.items():
            k = title_key(rec.get("heading") or "")
            if len(k) >= 2:
                keys.setdefault(n, k)
    anchors = place_chapters(toc, keys, ci, st.get("cursor_number"))
    nmap = primary_number_map(toc, ci, st.get("cursor_number"), anchors)
    rev = {n: i for i, n in nmap.items()} if nmap else None
    return toc, nmap, rev


def _open_task(db, book_id, kind, match):
    for t in db.list_scrape_tasks(statuses=("queued", "running", "blocked", "cancelling", "suspending"),
                                  book_id=book_id, limit=200):
        if t["kind"] == kind and all((t.get("options") or {}).get(k) == v for k, v in match.items()):
            return t
    return None


def last_search(db, book_id):
    for t in db.list_scrape_tasks(book_id=book_id, limit=200):
        if t["kind"] == "search":
            return t
    return None


def enqueue_search(db, book_id, *, force=False, clock=None):
    """Queue a title search unless one is open or ran within
    gap_search_retry_days (force = the admin's "Find other sources")."""
    book = db.get_book(book_id) or {}
    names = [n for n in [(book.get("source_title") or "").strip()] if n]
    if not names:
        return None
    if _open_task(db, book_id, "search", {}):
        return None
    prev = last_search(db, book_id)
    if prev and not force:
        days = int(gap_setting("gap_search_retry_days") or 7)
        when = prev.get("finished_at") or prev.get("created_at") or ""
        now = clock() if clock else datetime.datetime.now()
        try:
            if now - datetime.datetime.fromisoformat(when) < datetime.timedelta(days=days):
                return None
        except ValueError:
            pass
    opts = {"names": names}
    who = author_cjk(book.get("author"))
    if who:
        opts["author"] = who
    return db.create_scrape_task(book_id, "search", reason="gap", priority=PRIORITY_GAP, options=opts)


def enqueue_alt_toc(db, book_id, source_id):
    if _open_task(db, book_id, "alt_toc", {"source_id": source_id}):
        return None
    src = db.get_book_source(source_id) or {}
    return db.create_scrape_task(book_id, "alt_toc", reason="gap", priority=PRIORITY_GAP,
                                 options={"source_id": source_id, "site": src.get("site")})


def plan_fetches(db, book_id, *, clock=None):
    """For each open tiny or duplicate finding without replacement text, queue one fetch:
    from the primary when the chapter is recent (the author may have replaced
    the placeholder there), else from the first confirmed alternate whose TOC
    has the chapter. No alternate with a TOC → a title search. Returns the
    task ids queued."""
    findings = [f for f in db.list_gap_findings(book_id, statuses=("open",))
                if f["kind"] in FETCHABLE_KINDS and not (f.get("detail") or {}).get("alt")]
    if not findings:
        return []
    toc, nmap, rev = _primary_context(db, book_id)
    sources = db.list_book_sources(book_id, include_toc=True)
    primary = next((s for s in sources if s["primary"]), None)
    alts = [s for s in sources if s["status"] == "confirmed" and not s["primary"]
            and ((s.get("last_toc") or {}).get("chapters"))]
    source_ids = sorted(([primary["id"]] if primary and toc else []) + [s["id"] for s in alts])
    queued = []
    now = clock() if clock else datetime.datetime.now()
    for f in findings:
        n = f["chapter_number"]
        if _open_task(db, book_id, "alt_chapters", {"finding_id": f["id"]}):
            continue
        if f["kind"] == "duplicate":
            detail = dict(f.get("detail") or {})
            if (detail.get("triage") or {}).get("sources") != source_ids:
                # Again whenever a source is confirmed or dropped.
                detail["triage"] = {**triage_duplicate(db, book_id, f, (toc, nmap, rev)), "sources": source_ids}
                db.update_gap_finding(f["id"], detail=detail)
                f = {**f, "detail": detail}
            t = detail["triage"]
            if t.get("owner") == "n" and not detail.get("target") and detail["of"] < n:
                # The text is ch n's by its title: ch `of` is the copy.
                detail["target"] = detail["of"]
                db.update_gap_finding(f["id"], detail=detail)
                f = {**f, "detail": detail}
            if t.get("action") == "remove":
                detail["resolution"] = "remove"
                db.update_gap_finding(f["id"], status="ready", detail=detail)
                continue
            if t.get("action") == "fetch":
                if t["source_id"] not in set(detail.get("tried") or []):
                    src = db.get_book_source(t["source_id"])
                    if src:
                        queued.append(_queue_fetch(db, book_id, f, src, t["entry"]))
                        continue
        tried = set((f.get("detail") or {}).get("tried") or [])
        d = f.get("detail") or {}
        if d.get("target"):           # the flip: ch `of` is the copy, look for its own text
            pi = primary_entry_for(toc, rev, d["target"], {"heading": (d.get("triage") or {}).get("of_title")})
        else:
            pi = primary_entry_for(toc, rev, n, d)
        if pi is None:
            continue
        # 1. the primary again, for a recent chapter, once a day has passed
        try:
            age = now - datetime.datetime.fromisoformat(f.get("created_at") or "")
        except ValueError:
            age = None
        recheck_after = datetime.timedelta(hours=int(gap_setting("gap_recheck_hours") or 24))
        if ((f.get("detail") or {}).get("verdict") == "fetch_error" or f["kind"] in ("duplicate", "source_mismatch")) \
                and primary and primary["id"] not in tried:
            # A site error page (rate limit, proxy failure) is transient, and a
            # duplicate may have been a one-off mix-up: read the primary again
            # at once, whatever the chapter's age (a repeat is rejected and the
            # alternates are next).
            queued.append(_queue_fetch(db, book_id, f, primary, toc[pi]))
            continue
        if primary and primary["id"] not in tried and age is not None \
                and age < datetime.timedelta(days=RECENT_DAYS):
            if age >= recheck_after:
                queued.append(_queue_fetch(db, book_id, f, primary, toc[pi]))
            continue          # too soon to re-read the primary; alternates wait their turn
        # 2. a confirmed alternate that lists the chapter
        for s in alts:
            if s["id"] in tried:
                continue
            alt_toc = s["last_toc"]["chapters"]
            ai = alt_index_for(toc, alt_toc, pi)
            if ai is not None:
                queued.append(_queue_fetch(db, book_id, f, s, alt_toc[ai]))
                break
        else:
            # 3. nothing left to try: the primary again, once a day, while the
            # finding is under a month old — the site may have fixed it.
            last = _last_try_at(d, primary)
            if primary and age is not None and age < datetime.timedelta(days=PRIMARY_RECHECK_DAYS) \
                    and (last is None or now - last >= recheck_after):
                queued.append(_queue_fetch(db, book_id, f, primary, toc[pi]))
                continue
            t = enqueue_search(db, book_id, clock=clock)
            if t:
                queued.append(t)
    return [q for q in queued if q]


def _last_try_at(detail, source):
    """When `source` was last fetched for this finding (None: never)."""
    if not source:
        return None
    times = [r.get("fetched_at") for r in detail.get("rejected_alts") or []
             if r.get("source_id") == source["id"] and r.get("fetched_at")]
    try:
        return max(datetime.datetime.fromisoformat(t) for t in times) if times else None
    except ValueError:
        return None


def books_to_recheck(db):
    """Books with an open placeholder or duplicate still waiting for its text."""
    return sorted({f["book_id"] for f in db.list_gap_findings(statuses=("open",), kinds=FETCHABLE_KINDS)
                   if not (f.get("detail") or {}).get("alt")})


# ---------------------------------------------------------------------------
# Duplicates: which chapter is the copy
# ---------------------------------------------------------------------------

DUP_TRIAGE_REACH = 30      # how far before the next chapter's entry a repeat is looked for


def title_at(db, book_id, n, toc, rev):
    """Chapter n's source title: its stored heading (a queued item's title),
    else the primary TOC entry it maps to."""
    import gap_repair
    h = gap_repair.our_heading(db, book_id, n)
    if h:
        return h
    i = primary_entry_for(toc, rev, n, {}) if toc else None
    return toc[i].get("title") if i is not None else None


def _source_tocs(db, book_id, ptoc):
    out = [(s, ptoc if s["primary"] else ((s.get("last_toc") or {}).get("chapters") or []))
           for s in db.list_book_sources(book_id, include_toc=True)
           if s["primary"] or s["status"] == "confirmed"]
    return [(s, t) for s, t in out if t]


_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")


def _title_terms(title):
    """A title's two-character terms (simplified), for finding it in a text."""
    k = match_key(_from_chapter_marker(title or ""))
    k = re.sub(r"^第[0-9零〇一二三四五六七八九十百千两]+[章节回]", "", k)
    return {run[i:i + 2] for run in _CJK_RUN.findall(k) for i in range(len(run) - 1)
            if not (set(run[i:i + 2]) & _COMMON_CHARS)}


# Particles and pronouns: a two-character term with one of these (的主, 一个)
# turns up in any chapter and says nothing about which title owns a text.
_COMMON_CHARS = set("的了是一个人在不和有我你他她它这那也就都而与之其吗呢吧啊")


def title_owner(title_n, title_of, lines):
    """Which title the shared text belongs to, by the title words it contains:
    "of", "n" or None. Book 15: the text shared by 第1045章 獻上忠誠，古神？
    and 第1046章 有效期矩陣成型，法旨 mentions 古神 and none of 1046's words,
    so it is ch1045's (and ch1046 the copy). Decisive only when one title has
    a word in the text and the other none."""
    from scrape_sync import normalize_title
    a, b = _title_terms(title_n), _title_terms(title_of)
    a, b = a - b, b - a
    text = normalize_title("".join(str(l) for l in lines or []))
    hit_n = sorted(t for t in a if t in text)
    hit_of = sorted(t for t in b if t in text)
    owner = "of" if hit_of and not hit_n else "n" if hit_n and not hit_of else None
    return owner, {"n": hit_n, "of": hit_of}


def triage_duplicate(db, book_id, finding, ctx=None):
    """Which side of a duplicate is the copy, from the untranslated titles.

    - the same title on both (第336章/第337章 懸念編織 on every site, book
      199): the author or site posted the chapter twice; ch `of` is the
      chapter and ch n the repeat. Each source is asked what it lists between
      the repeat and our next chapter: a different chapter there is the real
      ch n (action "fetch"); nothing anywhere means nothing is missing — the
      repeat just goes (action "remove").
    - different titles: the alternates decide (on_alt_chapters): if the text
      fetched under ch n's title is the shared text, ch n is right and ch
      `of` is the copy.
    Returns {"by": "titles_same"|"titles_differ"|"unknown", ...}."""
    d = finding.get("detail") or {}
    n, of = finding["chapter_number"], d.get("of")
    toc, _, rev = ctx or _primary_context(db, book_id)
    t_n, t_of = title_at(db, book_id, n, toc, rev), title_at(db, book_id, of, toc, rev) if of else None
    out = {"title": t_n, "of_title": t_of}
    k = match_key(_from_chapter_marker(t_n or ""))
    if not t_n or not t_of or len(k) < 2:
        return {**out, "by": "unknown"}
    if k != match_key(_from_chapter_marker(t_of)):
        src = db.chapter_source(book_id, n)
        lines = src[1] if src else ((db.queue_row_for_chapter(book_id, n) or (None, None, []))[2])
        owner, hits = title_owner(t_n, t_of, lines)
        return {**out, "by": "titles_differ", "owner": owner, "hits": hits}
    import gap_repair
    held = gap_repair.held_numbers(db, book_id)
    nxt = next((m for m in range(n + 1, n + 50) if m in held), None)
    k_next = match_key(_from_chapter_marker(title_at(db, book_id, nxt, toc, rev) or "")) if nxt else ""
    if len(k_next) < 2:
        return {**out, "by": "titles_same"}          # no next chapter to bound the search
    checked, found, alt_checked = [], None, False
    for src, stoc in _source_tocs(db, book_id, toc):
        keys = [match_key(_from_chapter_marker(e.get("title") or "")) for e in stoc]
        span = None
        for j, kj in enumerate(keys):
            if kj != k_next:
                continue
            back = [i for i in range(max(0, j - DUP_TRIAGE_REACH), j) if keys[i] == k]
            if back:
                span = (back[-1], j)
                break
        if not span:
            continue
        checked.append(src["site"])
        alt_checked = alt_checked or not src["primary"]
        between = [i for i in range(span[0] + 1, span[1])
                   if is_story_entry(stoc[i].get("title") or "") and keys[i] not in ("", k)]
        if between and found is None:
            e = stoc[between[0]]
            found = {"source_id": src["id"], "site": src["site"],
                     "entry": {"url": e.get("url"), "title": e.get("title")}}
    if found:
        return {**out, "by": "titles_same", "action": "fetch", **found}
    if alt_checked and of < n:
        # Only the later one is ever the repeat to remove. The primary alone can't vouch for this: it made the repeat.
        return {**out, "by": "titles_same", "action": "remove", "checked": checked}
    return {**out, "by": "titles_same", "checked": checked}


def primary_entry_for(toc, rev, n, detail):
    """The primary TOC index of our chapter n. In order: the one entry whose
    title matches the chapter's stored heading (it outranks the number map,
    which can drift — book 177's was three off); the number map; the one
    entry between ch n-1 and ch n+1 (an unnumbered 番外 we numbered); a short
    title whose number agrees; the one entry the site numbers n."""
    if not toc:
        return None
    heading = _from_chapter_marker(detail.get("heading") or detail.get("title") or "")
    key = match_key(heading)
    if len(key) >= 4:
        hits = [i for i, e in enumerate(toc) if match_key(e.get("title") or "") == key]
        if len(hits) == 1:
            return hits[0]
    if rev:
        if rev.get(n) is not None:
            return rev[n]
        a, b = rev.get(n - 1), rev.get(n + 1)
        if a is not None and b is not None and b - a == 2:
            return a + 1
    # A short title (大财神) is trusted when the heading's number agrees too.
    num = parse_title_number(heading) if heading else None
    if key and num is not None:
        hits = [i for i, e in enumerate(toc)
                if match_key(e.get("title") or "") == key and _entry_number(e) == num]
        if len(hits) == 1:
            return hits[0]
    # Last resort: the one entry the site itself numbers n (a book whose
    # numbering restarts per volume has two, and gets nothing). An entry
    # one off is caught later: check_replacement refuses text we hold at
    # n-1..n+1, and nothing is replaced without the admin.
    if num is None or num == n:
        hits = [i for i, e in enumerate(toc) if _entry_number(e) == n]
        if len(hits) == 1:
            return hits[0]
    return None


_CHAPTER_MARKER = re.compile(r"第[0-9０-９零〇一二两三四五六七八九十百千万]+章")


def _from_chapter_marker(heading):
    """A heading from its 第N章 on: some sites prefix the book's own title
    (book 177: "满门反派疯批，唯有师妹逗比 第574章 …")."""
    m = _CHAPTER_MARKER.search(heading or "")
    return heading[m.start():] if m and m.start() > 0 else (heading or "")


_CJK = re.compile(r"[\u4e00-\u9fff]")


def title_mismatch(heading, fetched_title):
    """Why a fetched chapter isn't ours by its title, or None. Only a real
    Chinese chapter heading is compared — not a notice (请假一天, whose real
    chapter is titled otherwise) and never our English title. Catches an
    entry two or more chapters off, which the text check can't (book 177)."""
    if not heading or not fetched_title or not _CJK.search(heading) or notice_title(heading):
        return None
    want = match_key(_from_chapter_marker(heading))
    got = match_key(_from_chapter_marker(fetched_title))
    if len(want) < 2 or len(got) < 2 or want == got:
        return None
    short, long_ = sorted((want, got), key=len)
    if len(short) >= 4 and long_.startswith(short):
        return None           # a TOC cuts long titles short (69shuba: …你也要咬狗一 / …咬狗一口？)
    return f"titled “{fetched_title}”, not “{heading}”"


def _entry_number(entry):
    n = entry.get("number")
    return n if isinstance(n, int) else parse_title_number(entry.get("title") or "")


def fetch_alt_gap(db, book_id, finding):
    """Queue a fetch of the chapter an alt_gap finding says only another site
    lists. Returns the task id, or None when one is already open."""
    d = finding.get("detail") or {}
    if finding["kind"] != "alt_gap" or finding["status"] != "open":
        raise ReplaceError("only an open 'only on another source' finding can be fetched")
    if _open_task(db, book_id, "alt_chapters", {"finding_id": finding["id"]}):
        return None
    source = db.get_book_source(d.get("source_id"))
    if not source or not d.get("url"):
        raise ReplaceError("the source that listed it is gone")
    return _queue_fetch(db, book_id, finding, source, {"url": d["url"], "title": d.get("title")})


def _queue_fetch(db, book_id, finding, source, entry):
    return db.create_scrape_task(
        book_id, "alt_chapters", reason="gap", priority=PRIORITY_GAP,
        from_url=entry.get("url"), max_chapters=1,
        options={"finding_id": finding["id"], "source_id": source["id"], "site": source.get("site"),
                 "chapter_number": finding["chapter_number"], "entry_title": entry.get("title")})


# ---------------------------------------------------------------------------
# Lane hooks (called by ScrapeEngine)
# ---------------------------------------------------------------------------

def submit(engine, sc, task, scrape_engine=None):
    """Submit an alt task's job; returns the scraper job."""
    opts = task.get("options") or {}
    if task["kind"] == "search":
        return sc.submit_search(opts.get("names") or [], author=opts.get("author"),
                                engine=scrape_engine, priority="low")
    source = engine.db.get_book_source(opts.get("source_id"))
    if not source:
        raise ScraperError("the source this task was for is gone")
    if task["kind"] == "alt_toc":
        return sc.submit_toc(source["url"], engine=scrape_engine, priority="low")
    return sc.submit_chapters(source["url"], from_url=task.get("from_url"),
                              max_chapters=task.get("max_chapters") or 1,   # a gap fill fetches a chunk
                              engine=scrape_engine, priority="low")


def finish(engine, task, job, sc):
    """A finished alt job: read its result and act on it. Failures retry on
    the lane's backoff but never count against the book's scraping."""
    status = job.get("status")
    db = engine.db
    if status != "done":
        if status == "cancelled" or task["status"] == "cancelling":
            db.update_scrape_task(task["id"], status="cancelled", finished_at=engine._now())
        else:
            engine._fail(task, job.get("error") or f"{task['kind']} job failed", retryable=True,
                         drop_job=True, count_book=False)
        return
    try:
        result = sc.result(job["id"]) or {}
    except (urllib.error.URLError, OSError):
        return
    except ScraperError as e:
        engine._fail(task, f"could not read the result: {e}", retryable=True, drop_job=True,
                     count_book=False)
        return
    handler = {"search": on_search, "alt_toc": on_alt_toc, "alt_chapters": on_alt_chapters}[task["kind"]]
    summary = handler(engine, task, result)
    replan = summary.pop("_replan", False)
    audit = summary.pop("_audit", False)
    db.update_scrape_task(task["id"], status="done", finished_at=engine._now(), result_summary=summary)
    if audit:      # a gap fill's last chunk: the findings it closed resolve now
        try:
            engine.audit_book(task["book_id"])
        except Exception as e:
            engine._log("warning", f"book {task['book_id']}: audit after the gap fill failed: {e}")
    # Only now that this task is done: plan_fetches skips findings with a fetch still open.
    if replan:
        planned = plan_fetches(db, task["book_id"], clock=engine.clock)
        if planned:
            db.update_scrape_task(task["id"], result_summary={**summary, "planned": planned})


def on_search(engine, task, result):
    db, book_id = engine.db, task["book_id"]
    book = db.get_book(book_id) or {}
    known = {url_key(s["url"]) for s in db.list_book_sources(book_id)}
    primary_site = site_of(book.get("source_url") or "")
    site_status, added = {}, []
    for entry in result.get("sites") or []:
        site_status[entry.get("site")] = entry.get("status")
        if entry.get("status") != "ok":
            continue
        hits = [h for h in entry.get("hits") or [] if h.get("exact") and h.get("url")]
        hits.sort(key=lambda h: (h.get("authorMatch") is not True, h.get("authorMatch") is False))
        for h in hits[:1]:            # the best exact hit per site
            k = url_key(h["url"])
            if k in known or site_of(h["url"]) == primary_site:
                continue
            known.add(k)
            sid = db.add_book_source(book_id, h["url"], status="candidate", found_via="search",
                                     detail={"site_name": entry.get("site"), "title": h.get("title"),
                                             "author": h.get("author"), "authorMatch": h.get("authorMatch"),
                                             "latest": h.get("latest")})
            enqueue_alt_toc(db, book_id, sid)
            added.append(sid)
    if added:
        engine._activity(book_id, f"title search found {len(added)} possible other source(s)")
    return {"site_status": site_status, "candidates": added,
            "queries": result.get("queries")}


def on_alt_toc(engine, task, toc):
    db, book_id = engine.db, task["book_id"]
    source = db.get_book_source((task.get("options") or {}).get("source_id"))
    if not source:
        return {"error": "source gone"}
    toc = compact_toc(toc or {})
    chs = toc["chapters"]
    primary = ((db.get_book_scrape(book_id, include_toc=True).get("last_toc") or {}).get("chapters")) or []
    score = align_score(primary, chs) if not source["primary"] else None
    overlap = align_overlap(primary, chs) if score else None
    detail = dict(source.get("detail") or {})
    if overlap and overlap["covers_to"] is not None:
        # How far this source goes: a mirror that stopped updating can't fill
        # a later chapter, and the UI says so.
        detail["covers_to_title"] = primary[overlap["covers_to"]].get("title")
        detail["covers_to_index"] = overlap["covers_to"]
    fields = {"last_toc": toc, "toc_count": len(chs), "checked_at": engine._now(), "detail": detail}
    if score is not None:
        fields["match_score"] = score
    summary = {"toc_count": len(chs), "score": score}
    # A source the score rejected is scored again on each read (the scoring
    # can improve); one the admin rejected stays rejected.
    rescore = source["status"] == "candidate" or (
        source["status"] == "rejected" and detail.get("rejected_by") == "score")
    if rescore:
        verdict = decide_candidate(score, detail.get("authorMatch"))
        summary["verdict"] = verdict
        if verdict == "rejected":
            fields["status"] = "rejected"
            detail["rejected_by"] = "score"
        else:
            fields["status"] = "candidate"
            detail.pop("rejected_by", None)
        db.update_book_source(source["id"], **fields)
        if verdict == "confirmed":
            urls = db.book_source_urls(book_id) + [source["url"]]
            try:
                db.update_book(book_id, source_urls=urls)
                engine._activity(book_id, f"confirmed {source['site']} as another source "
                                          f"({round(score * 100)}% of the chapters both list line up)")
            except Exception as e:   # a module backfill holds the book: confirm on a later read
                summary["confirm_error"] = str(e)
    else:
        db.update_book_source(source["id"], **fields)
    if source["status"] == "confirmed" or summary.get("verdict") == "confirmed":
        summary["_replan"] = True
    return summary


def on_alt_chapters(engine, task, result):
    import gap_check
    db, book_id = engine.db, task["book_id"]
    opts = task.get("options") or {}
    if opts.get("fill"):
        import gap_repair
        return gap_repair.on_fill(engine, task, result)
    finding = db.get_gap_finding(opts.get("finding_id"))
    source = db.get_book_source(opts.get("source_id"))
    if not finding or not source:
        return {"error": "finding or source gone"}
    detail = dict(finding.get("detail") or {})
    detail["tried"] = sorted(set(detail.get("tried") or []) | {source["id"]})
    chs = result.get("chapters") or []
    want = url_key(task.get("from_url"))
    ch = next((c for c in chs if url_key(entry_url(c)) == want), chs[0] if chs else None)
    if not ch:
        db.update_gap_finding(finding["id"], detail=detail)
        return {"error": "nothing came back"}
    lines = tidy_lines(text_lines(ch.get("text") or ch.get("content") or ""),
                       ch.get("title") or (task.get("options") or {}).get("entry_title"))
    data = gap_check.load_book(db, book_id)
    thr, _ = gap_check.tiny_threshold([r["size"] for r in data["saved"].values()],
                                      int(gap_setting("gap_tiny_min_chars")), float(gap_setting("gap_tiny_ratio")))
    dup = finding["kind"] == "duplicate"
    triage = detail.get("triage") or {}
    target = detail.get("target") or finding["chapter_number"]
    if triage.get("action") == "fetch" and triage.get("source_id") == source["id"]:
        title_why = None          # the chapter between the repeats: a different title on purpose
    elif detail.get("target"):
        title_why = title_mismatch(triage.get("of_title"), ch.get("title") or opts.get("entry_title"))
    else:
        title_why = title_mismatch(detail.get("heading"), ch.get("title") or opts.get("entry_title"))
    ok, why = (False, title_why) if title_why else check_replacement(
        db, book_id, target, lines, int(detail.get("chars") or 0),
        min_chars=int(gap_setting("gap_tiny_min_chars")),
        # A duplicate is full length already: the real chapter needn't be
        # longer, only not the copied text again.
        # (Nor for a source the translator called wrong: any length can be right.)
        min_ratio=0.0 if finding["kind"] in ("duplicate", "source_mismatch") else float(gap_setting("gap_alt_min_ratio")),
        tiny_threshold=thr * 0.8)
    attempt = {"source_id": source["id"], "site": source["site"], "url": entry_url(ch),
               "title": ch.get("title"), "chars": chars_of(lines), "fetched_at": engine._now()}
    if ok:
        detail["alt"] = {**attempt, "lines": lines}
        db.update_gap_finding(finding["id"], status="ready", detail=detail, source_id=source["id"])
        engine._activity(book_id, f"ch{finding['chapter_number']}: found the real chapter on "
                                  f"{source['site']} ({attempt['chars']} characters) — Replace in Source")
    else:
        detail.setdefault("rejected_alts", []).append({**attempt, "reason": why})
        # Only an independent site can tell: the primary serving the shared
        # text under ch n's title is how the duplicate came about.
        if dup and detail.get("flip_site") and not source["primary"] and detail.get("target") \
                and why and why.startswith("matches a neighbouring") \
                and _is_text_of(db, book_id, lines, detail["target"]):
            # An alternate serves the shared text under ch `of`'s title too:
            # the copy is on both titles there, so ch n's "confirmation" (from
            # a site like it) proves nothing. Back to ch n as the copy.
            detail.pop("target"); detail.pop("flip_site")
            detail.setdefault("copy_on_both", []).append(source["site"])
            detail["tried"] = sorted(set(detail.pop("tried_for_n", []) or []) | {source["id"]})
            db.update_gap_finding(finding["id"], detail=detail)
            return {"ok": False, "reason": f"{source['site']} has the copy under both titles",
                    "chars": attempt["chars"], "_replan": True}
        if dup and not detail.get("target") and triage.get("by") == "titles_differ" \
                and triage.get("owner") is None and not detail.get("copy_on_both") \
                and not source["primary"] \
                and why and why.startswith("matches a neighbouring") and detail.get("of") \
                and detail["of"] < finding["chapter_number"] \
                and _is_text_of(db, book_id, lines, finding["chapter_number"]):
            # Fetched under ch n's own title, the shared text came back: ch n
            # is right, and ch `of` is the copy. Look for ch `of`'s text now.
            detail["target"] = detail["of"]
            detail["flip_site"] = source["id"]
            detail["tried_for_n"] = detail.get("tried") or []
            detail["tried"] = [s for s in (detail.get("tried") or []) if s != source["id"]]
            db.update_gap_finding(finding["id"], detail=detail)
            engine._activity(book_id, f"ch{finding['chapter_number']}/ch{detail['of']}: {source['site']} "
                                      f"confirms ch{finding['chapter_number']}'s text — ch{detail['of']} is the copy")
            return {"ok": False, "reason": f"ch{detail['of']} is the copy", "chars": attempt["chars"],
                    "_replan": True}
        if finding["kind"] == "alt_gap" and why and why.startswith("matches a neighbouring"):
            # The chapter "only the other site lists" is one we hold under a
            # neighbouring number (the TOCs just title it differently).
            detail["held"] = True
            db.update_gap_finding(finding["id"], status="resolved", detail=detail)
            return {"ok": False, "reason": "we already hold it", "chars": attempt["chars"]}
        db.update_gap_finding(finding["id"], detail=detail)
    return {"ok": ok, "reason": why, "chars": attempt["chars"], "_replan": not ok}   # not ok: try the next source


# ---------------------------------------------------------------------------
# Repair (the admin's Replace)
# ---------------------------------------------------------------------------

class ReplaceError(ValueError):
    pass


def _replace_reason(finding, site):
    d = finding.get("detail") or {}
    if finding["kind"] == "duplicate" and d.get("target"):
        was = f"a copy of chapter {finding['chapter_number']} (the source site repeated it)"
    elif finding["kind"] == "duplicate":
        was = (f"a copy of chapter {d['of']} (the source site repeated it)"
               if d.get("of") else "a copy of another chapter")
    elif finding["kind"] == "source_mismatch":
        was = "not this chapter (the last translation flagged it as the wrong text)"
    else:
        was = "not the chapter (an author's notice or a site error page)"
    return (f"The previously stored source for this chapter was {was}. This is the real chapter "
            f"text from {site}. Translate the whole chapter.")


def replace_chapter(db, book_id, finding_id, *, translating=False):
    """Put a ready finding's replacement text in place of the chapter's source.

    A queued chapter just gets the new text (its turn comes in order). A saved
    chapter is re-queued at the front with the new source and a note for the
    model, and its stored source is set to exactly the queued text so the
    retranslation's conflict check passes silently. Returns
    {"action": "requeued"|"queue_updated", "queue_id": …}; the caller starts
    the translation for "requeued". Refuses while the book is translating."""
    f = db.get_gap_finding(finding_id)
    if not f or f["book_id"] != book_id:
        raise ReplaceError("no such finding")
    if f["status"] == "ready" and (f.get("detail") or {}).get("resolution") == "remove":
        return remove_repeat(db, book_id, f, translating=translating)
    alt = (f.get("detail") or {}).get("alt") or {}
    lines = tidy_lines(alt.get("lines"), alt.get("title"))   # also for text fetched before tidy_lines
    if f["status"] != "ready" or not lines:
        raise ReplaceError("this finding has no replacement text yet")
    n = (f.get("detail") or {}).get("target") or f["chapter_number"]
    row = db.queue_row_for_chapter(book_id, n)
    if row:
        if row[1] != "queued":
            raise ReplaceError(f"ch{n} is being translated right now")
        from modules import apply_source_ingest
        book = db.get_book(book_id)
        db.set_queue_content(row[0], apply_source_ingest(book, lines, db.config, db.logger, db=db,
                                                         chapter_number=n))
        db.update_gap_finding(f["id"], status="fixed")
        return {"action": "queue_updated", "queue_id": row[0]}
    if f["kind"] == "alt_gap":
        # A chapter only another site lists: it goes in at its number if
        # that's free; otherwise renumbering is needed (QueueNumberingRepair.md).
        if db.chapter_source(book_id, n):
            raise ReplaceError(f"ch{n} is taken — making room needs renumbering (QueueNumberingRepair.md)")
        qid = db.add_to_queue(book_id=book_id, content=lines, title=alt.get("title") or f"Chapter {n}",
                              chapter_number=n, source=f"gap:{alt.get('site')}")
        if not qid:
            raise ReplaceError("could not queue the chapter")
        db.update_gap_finding(f["id"], status="fixed")
        return {"action": "added", "queue_id": qid}
    if translating:
        raise ReplaceError("the book is translating — try again when it stops")
    src = db.chapter_source(book_id, n)
    if not src:
        raise ReplaceError(f"there is no chapter {n}")
    title = src[0]
    qid = db.add_to_queue(
        book_id=book_id, content=lines, title=title, chapter_number=n,
        source=f"gap:{alt.get('site')}", priority=True,
        retranslation_reason=_replace_reason(f, alt.get("site")))
    if not qid:
        raise ReplaceError("could not queue the chapter")
    queued = db.queue_row_for_chapter(book_id, n)
    if queued:
        db.set_chapter_source(book_id, n, queued[2])
    db.update_gap_finding(f["id"], status="fixed")
    return {"action": "requeued", "queue_id": qid}


def remove_repeat(db, book_id, f, *, translating=False):
    """A duplicate that is the same chapter posted twice (same title, and no
    source has another chapter in its place): drop the repeat. A queued one
    leaves the queue; a saved one is deleted, leaving a skipped number."""
    n = f["chapter_number"]
    row = db.queue_row_for_chapter(book_id, n)
    if row:
        if row[1] != "queued":
            raise ReplaceError(f"ch{n} is being translated right now")
        db.remove_from_queue(row[0])
        db.update_gap_finding(f["id"], status="fixed")
        _accept_hole(db, book_id, f)
        return {"action": "removed", "where": "queued"}
    if translating:
        raise ReplaceError("the book is translating — try again when it stops")
    if not db.chapter_source(book_id, n):
        raise ReplaceError(f"there is no chapter {n}")
    if not db.delete_chapter(book_id=book_id, chapter_number=n):
        raise ReplaceError(f"could not delete ch{n}")
    db.update_gap_finding(f["id"], status="fixed")
    _accept_hole(db, book_id, f)
    return {"action": "removed", "where": "saved"}


def _accept_hole(db, book_id, f):
    """The number a removed repeat leaves is a skipped number, not a gap:
    record it dismissed (dismissals stick across audits)."""
    n = f["chapter_number"]
    try:
        fid = db.upsert_gap_finding(book_id, n, "number_gap", {
            "first": n, "last": n, "count": 1,
            "note": f"a repeat of ch{(f.get('detail') or {}).get('of')} was removed"})
        db.update_gap_finding(fid, status="dismissed")
    except Exception:
        pass


def replace_ready(db, book_id, *, translating=False):
    """Replace every ready finding of a book, highest chapter first so the
    re-queued ones (each placed at the front) translate in ascending order.
    While the book translates only queued chapters are swapped; saved ones
    are left for later. Returns {"requeued": n, "results": [...]} — the
    caller starts one job for `requeued` chapters."""
    def at(f):
        return (f.get("detail") or {}).get("target") or f["chapter_number"] or 0
    # A repeat to remove deletes a chapter: that one is always its own click.
    ready = sorted((f for f in db.list_gap_findings(book_id, statuses=("ready",))
                    if (f.get("detail") or {}).get("resolution") != "remove"), key=lambda f: -at(f))
    out = {"requeued": 0, "results": []}
    for f in ready:
        n = at(f)
        if translating and not db.queue_row_for_chapter(book_id, n):
            out["results"].append({"chapter_number": n, "action": "waiting",
                                   "detail": "the book is translating"})
            continue
        try:
            r = replace_chapter(db, book_id, f["id"], translating=translating)
        except ReplaceError as e:
            out["results"].append({"chapter_number": n, "action": "refused", "detail": str(e)})
            continue
        out["results"].append({"chapter_number": n, **r})
        out["requeued"] += r["action"] == "requeued"
    return out
