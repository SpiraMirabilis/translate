#!/usr/bin/env python3
"""Gap checker: find chapters we're missing, and chapters whose source is a
placeholder standing in for a real one.

    python3 gap_check.py -b 136            # one book
    python3 gap_check.py --linked          # every scrape-linked book
    python3 gap_check.py --all --json      # every book, machine-readable
    python3 gap_check.py -b 136 --no-classify

Read-only unless --store. Detectors, each a pure function over data the loader reads:

  number_gap  integers missing from 1..max over saved chapters ∪ queue rows.
  toc_gap     the primary source's TOC (book_scrape.last_toc, up to the cursor)
              has more numbered entries between two chapters we can place in it
              than we hold between them. Chapters are placed by their source
              title (chapters.source_heading or the queue row's title) and the
              cursor (its URL is our cursor_number). Without titles only the
              stretch from the last placed chapter to the cursor is compared.
  tiny        a source under max(gap_tiny_min_chars, gap_tiny_ratio × the book's
              median). Book 136's 第1106章 was 18 characters — the author's
              leave notice (请假一天…) under the real chapter's title, never
              replaced on uukanshu while twkan had the chapter. Each tiny
              chapter is scored for "this is a notice, not the chapter":
              the translation's own summary saying so, and Jev's story/filler
              verdict (chapter_triage.classify_chapter, --no-classify skips it).
              A chapter whose title is itself a notice (第50章 上架感言 —
              "A Few Words on Going VIP") is reported as expected, not suspect:
              the author numbered the note, every source has the same note.

  duplicate   a chapter whose source is another chapter's text, anywhere in the
              book (detect_duplicates).

  source_mismatch
              the translator's summary says the source text is wrong: another
              novel, a repeat, scrambled. Also raised, with an alert, the
              moment such a chapter is saved (note_translated).

  alt_gap     a confirmed alternate source (book_sources) lists a story chapter
              between two chapters both sources share that the primary lacks.

A finding is "go look", never a verdict. The fix for a suspect tiny chapter is
the real text from another source (scrape_sync.replace_chapter_source, once
alternate sources exist); a real gap with a free number is queued under it; a
gap that needs renumbering goes through QueueNumberingRepair.md by hand.
"""

import argparse
import json
import re
import statistics
import sys
import warnings

warnings.filterwarnings("ignore")

# Titles that announce a notice rather than a story chapter. Only consulted for
# chapters that are already tiny, so a story title that happens to contain one
# of these words costs nothing.
NOTICE_TITLE_ZH = re.compile(
    r"请假|請假|休息|感言|上架|通知|公告|说明|說明|致歉|抱歉|道歉|断更|斷更|停更|"
    r"月票|推荐票|推薦票|新书|新書|完本|完结感|完結感|加更说明|告读者|告讀者|"
    r"未命名|人物信息|人物介绍|人物介紹|设定集|設定集|求追读|求追讀|求票|推荐|推薦|"
    r"中奖|中獎|名单公布|名單公布|问个事|問個事")
NOTICE_TITLE_EN = re.compile(
    r"author'?s? (note|notice|announcement)|leave notice|day off|taking a (day|break)|"
    r"announcement|going vip|on hiatus|update schedule|^a few words|request for (votes|tickets)|"
    r"\bnotice\b|\bthank(s| you)\b.*\breaders\b|going (paid|on sale|premium)|on sale\b|"
    r"new book|begging|monthly tickets|word (from|on)|letter to (my )?readers|launch event|"
    r"site message|\bcover\b.*!|recommendations? start|winners? list", re.I)
# Error pages a source served instead of the chapter, saved as its text: a
# daily quota (B151: 用户…今日共享章节访问已达上限), a failed fetch or proxy
# (B157 正文获取失败, B173 代理失败), rate limiting (B154 请求频繁), a page
# withheld from the web (B133 暂不支持网页阅读). Always a real chapter lost.
FETCH_ERROR = re.compile(
    r"请稍后(重试|再试)|請稍後(重試|再試)|访问已达上限|訪問已達上限|获取失败|獲取失敗|"
    r"代理失败|代理失敗|请求频繁|請求頻繁|暂不支持网页阅读|暫不支持網頁閱讀|"
    r"本章(内容)?(正在|还在)?(手打|更新)中|章节内容加载失败|章節內容加載失敗|"
    r"请(关闭|關閉)(广告|廣告)屏蔽|内容加载中|內容加載中")
# What our translation model writes in a chapter summary when the source isn't
# a story chapter (see ch1106's: "This isn't a story chapter. It's the author's
# leave notice…").
NOTICE_SUMMARY = re.compile(
    r"(isn'?t|is not|not) a story chapter|no story (content|narrative|events)|"
    r"author'?s? (note|notice|leave|announcement|message)|leave notice|"
    r"placeholder|no (narrative|plot) (content|events)", re.I)

DEFAULTS = {"gap_tiny_min_chars": 300, "gap_tiny_ratio": 0.3}


def setting(key):
    try:
        import settings_store
        v = settings_store.get(key)
        return DEFAULTS.get(key) if v is None else v
    except Exception:
        return DEFAULTS.get(key)


# ---------------------------------------------------------------------------
# Pure detectors
# ---------------------------------------------------------------------------

def ranges(nums):
    """[1,2,3,7,9,10] → [(1,3),(7,7),(9,10)]"""
    out = []
    for n in sorted(set(nums)):
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def number_gaps(numbers):
    """Missing integers in 1..max(numbers), as (first, last) runs."""
    nums = {n for n in numbers if isinstance(n, int) and n > 0}
    if not nums:
        return []
    return ranges(set(range(1, max(nums) + 1)) - nums)


def notice_title(*titles):
    for t in titles:
        t = (t or "").strip()
        if not t:
            continue
        if NOTICE_TITLE_ZH.search(t) or NOTICE_TITLE_EN.search(t):
            return True
    return False


def tiny_threshold(sizes, min_chars, ratio):
    """(threshold, median): a chapter under `threshold` is tiny. Sizes are
    whatever unit the caller measures in; min_chars applies separately to the
    exact character count (see detect_tiny)."""
    sizes = [s for s in sizes if s]
    if not sizes:
        return 0, 0
    med = statistics.median(sizes)
    return ratio * med, med


def tiny_verdict(rec):
    """How suspect a tiny chapter is. rec carries fetch_error, notice_title,
    summary_notice, jev ({"choice","confidence"} or None)."""
    if rec.get("fetch_error"):
        return "fetch_error"       # the site's error page was saved as the chapter
    if rec.get("notice_title"):
        return "expected"          # the author numbered a note; every source has it
    jev = rec.get("jev") or {}
    if rec.get("summary_notice") or (jev.get("choice") == "filler"):
        return "suspect"           # a real chapter's title over a notice: look elsewhere
    if jev.get("choice") == "story":
        return "short"             # a genuinely short chapter, or a truncated one
    return "unknown"


def longest_chain(pairs):
    """The longest subsequence of (n, i) pairs (sorted by n) whose i strictly
    increases: matches that agree with each other on the order. One stray
    title match (a recap chapter reusing an old title) then drops out instead
    of cutting the chain."""
    import bisect
    tails, tails_i, prev = [], [], [None] * len(pairs)
    for k, (n, i) in enumerate(pairs):
        j = bisect.bisect_left(tails_i, i)
        if j > 0:
            prev[k] = tails[j - 1]
        if j == len(tails):
            tails.append(k)
            tails_i.append(i)
        else:
            tails[j] = k
            tails_i[j] = i
    out, k = [], (tails[-1] if tails else None)
    while k is not None:
        out.append(pairs[k])
        k = prev[k]
    return out[::-1]


def place_chapters(toc_chapters, our_keys, cursor_index=None, cursor_number=None):
    """Anchors (chapter_number, toc_index), increasing in both, from our source
    title keys that match exactly one TOC entry; the cursor is the last one."""
    from scrape_sync import title_key
    by_key = {}
    for i, c in enumerate(toc_chapters):
        if cursor_index is not None and i > cursor_index:
            break
        k = title_key(c.get("title"))
        if len(k) >= 2:
            by_key.setdefault(k, []).append(i)
    raw = []
    for n in sorted(our_keys):
        hits = by_key.get(our_keys[n]) or []
        if len(hits) == 1:
            raw.append((n, hits[0]))
    # The cursor (its URL is chapter cursor_number) competes like any match:
    # book_scrape.cursor_number can be stale (B106: 29 at TOC entry 731 of a
    # 700-chapter book), and then it simply drops out of the chain.
    if cursor_index is not None and cursor_number is not None:
        raw = sorted([p for p in raw if p[0] != cursor_number] + [(cursor_number, cursor_index)])
    return longest_chain(raw)


def toc_gaps(toc_chapters, cursor_index, cursor_number, have, our_keys):
    """Stretches where the TOC lists more numbered entries than we hold.
    Unnumbered entries (请假, 今天休息) don't count: the scraper skips confident
    notices and parks the rest, so they never had a number of ours."""
    from scrape_sync import parse_title_number, title_key
    if cursor_index is None or cursor_number is None or not toc_chapters:
        return []
    # Numbered notices (第21章 说明, 请假条, 完本感言) and reposts are left out of
    # the count: the queue may or may not hold them, so they prove nothing.
    anchors = place_chapters(toc_chapters, our_keys, cursor_index, cursor_number)
    known_keys = set(our_keys.values())
    out = []
    prev = None
    for n, i in anchors:
        if prev is not None:
            n0, i0 = prev
            between, seen = [], set()
            for c in toc_chapters[i0 + 1:i]:
                t = c.get("title")
                if parse_title_number(t) is None or notice_title(t):
                    continue
                k = title_key(t)
                if k and k in seen:      # a repost listed twice: one chapter
                    continue
                seen.add(k)
                between.append(c)
            ours = sum(1 for k in range(n0 + 1, n) if k in have)
            if len(between) > ours:
                unknown = [c for c in between if title_key(c.get("title")) not in known_keys]
                out.append({"from": n0, "to": n, "toc_entries": len(between), "held": ours,
                            "missing": len(between) - ours,
                            "titles": [c.get("title") for c in (unknown or between)][:10],
                            "urls": [c.get("url") for c in (unknown or between)][:10]})
        prev = (n, i)
    return out


# ---------------------------------------------------------------------------
# Loading (read-only)
# ---------------------------------------------------------------------------

def _lines(raw):
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    s = str(raw)
    if s.startswith("["):
        try:
            v = json.loads(s)
            if isinstance(v, list):
                return v
        except ValueError:
            pass
    return s.split("\n")


def _chars(lines):
    return sum(len(str(l).strip()) for l in lines)


def load_book(db, book_id):
    """Everything the detectors need, in a few queries. Source sizes come from
    LENGTH() of the stored JSON line array (sources are stored unescaped, so
    it tracks the character count); exact counts are taken for candidates."""
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT chapter_number, title, source_heading, LENGTH(untranslated_content), summary "
                    "FROM chapters WHERE book_id = ?", (book_id,))
        saved = {r[0]: {"n": r[0], "title": r[1], "heading": r[2], "size": r[3] or 0,
                        "summary": r[4], "where": "saved"}
                 for r in cur.fetchall() if isinstance(r[0], int)}
        cur.execute("SELECT id, chapter_number, title, LENGTH(content), status FROM queue "
                    "WHERE book_id = ? AND chapter_number IS NOT NULL", (book_id,))
        queued = {}
        for qid, n, title, size, status in cur.fetchall():
            if isinstance(n, int):
                queued.setdefault(n, {"n": n, "queue_id": qid, "title": title, "heading": title,
                                      "size": size or 0, "summary": None, "where": "queued",
                                      "status": status})
    book = db.get_book(book_id) or {}
    state = db.get_book_scrape(book_id, include_toc=True)
    return {"book_id": book_id, "title": book.get("title"), "source_url": book.get("source_url"),
            "saved": saved, "queued": queued, "scrape": state}


def _content(db, rec, book_id):
    with db.get_connection() as conn:
        cur = conn.cursor()
        if rec["where"] == "saved":
            cur.execute("SELECT untranslated_content FROM chapters WHERE book_id = ? AND chapter_number = ?",
                        (book_id, rec["n"]))
        else:
            cur.execute("SELECT content FROM queue WHERE id = ?", (rec["queue_id"],))
        row = cur.fetchone()
    return [str(l) for l in _lines(row[0] if row else None) if str(l).strip()]


# ---------------------------------------------------------------------------
# Detectors over a loaded book
# ---------------------------------------------------------------------------

def detect_number_gaps(data):
    have = set(data["saved"]) | set(data["queued"])
    return [{"kind": "number_gap", "book_id": data["book_id"], "chapter_number": a,
             "detail": {"first": a, "last": b, "count": b - a + 1}}
            for a, b in number_gaps(have)]


def detect_toc_gaps(data):
    from scrape_sync import title_key, toc_index
    st = data["scrape"] or {}
    toc = ((st.get("last_toc") or {}).get("chapters")) or []
    if not st.get("linked") or not toc or not st.get("cursor_url"):
        return []
    ci = toc_index(toc, st["cursor_url"])
    if ci is None:
        return [{"kind": "toc_cursor_missing", "book_id": data["book_id"],
                 "chapter_number": st.get("cursor_number"),
                 "detail": {"cursor_url": st["cursor_url"]}}]
    have = set(data["saved"]) | set(data["queued"])
    keys = {}
    for src in (data["queued"], data["saved"]):
        for n, rec in src.items():
            k = title_key(rec.get("heading") or "")
            if len(k) >= 2:
                keys.setdefault(n, k)
    return [{"kind": "toc_gap", "book_id": data["book_id"], "chapter_number": g["from"] + 1,
             "detail": g}
            for g in toc_gaps(toc, ci, st.get("cursor_number"), have, keys)]


def detect_tiny(db, data, *, classify=True, min_chars=None, ratio=None, known=None):
    """`known`: {chapter_number: an earlier finding's detail} — Jev's verdict
    is reused while the chapter's text is the same length, so a weekly audit
    doesn't ask again about every short chapter."""
    min_chars = int(setting("gap_tiny_min_chars") if min_chars is None else min_chars)
    ratio = float(setting("gap_tiny_ratio") if ratio is None else ratio)
    recs = list(data["saved"].values()) + [q for n, q in data["queued"].items()
                                           if n not in data["saved"]]
    thr, med = tiny_threshold([r["size"] for r in data["saved"].values()], min_chars, ratio)
    # Raw LENGTH() includes the JSON quoting (~20% for prose), so prefilter
    # generously and decide on the exact count.
    pre = [r for r in recs if r["size"] < max(thr, min_chars * 2 + 200)]
    jev_ok = False
    if classify:
        try:
            import chapter_triage
            jev_ok = chapter_triage.enabled()
        except Exception:
            jev_ok = False
    out = []
    for r in sorted(pre, key=lambda r: r["n"]):
        lines = _content(db, r, data["book_id"])
        chars = _chars(lines)
        if not (chars < min_chars or r["size"] < thr):
            continue
        # The first line is a heading only if it reads as one ("# 第45章 …",
        # 第N章 …): a placeholder's own first line (请假一天) is the notice, and
        # taking it for the title would excuse exactly what we're looking for.
        first = lines[0].strip() if lines else ""
        try:
            from source_heading import is_source_heading
            heading_line = first if is_source_heading(first) else ""
        except Exception:
            heading_line = first if first.startswith("#") else ""
        rec = {"chars": chars, "median_size": med, "where": r["where"],
               "title": r.get("title"), "heading": r.get("heading") or heading_line or None,
               "fetch_error": bool(FETCH_ERROR.search("\n".join(lines))) and chars < 400,
               "notice_title": notice_title(r.get("heading"), heading_line, r.get("title")),
               "summary_notice": bool(NOTICE_SUMMARY.search(r.get("summary") or "")),
               "preview": "\n".join(lines[:3])[:160], "jev": None}
        prior = (known or {}).get(r["n"]) or {}
        if prior.get("chars") == chars and (prior.get("jev") or {}).get("choice"):
            rec["jev"] = prior["jev"]
        elif jev_ok and not rec["notice_title"] and not rec["fetch_error"]:
            try:
                import chapter_triage
                v = chapter_triage.classify_chapter(r.get("heading") or r.get("title") or "", lines)
                rec["jev"] = {"choice": v.get("choice"), "confidence": round(float(v.get("confidence") or 0), 3)}
            except Exception as e:
                rec["jev"] = {"error": f"{type(e).__name__}: {e}"[:200]}
        rec["verdict"] = tiny_verdict(rec)
        out.append({"kind": "tiny", "book_id": data["book_id"], "chapter_number": r["n"], "detail": rec})
    return out


def detect_alt_gaps(db, data):
    """alt_gap: a story chapter a confirmed alternate lists between two
    chapters both sources share, that the primary lacks. Placed after our
    chapter n via the primary's TOC (alt_sources.primary_number_map); `free`
    says whether n+1 is unused here, i.e. whether it could go in without
    renumbering."""
    import alt_sources
    from scrape_sync import title_key, toc_index
    st = data["scrape"] or {}
    primary = ((st.get("last_toc") or {}).get("chapters")) or []
    if not primary or not st.get("cursor_url"):
        return []
    alts = [s for s in db.list_book_sources(data["book_id"], include_toc=True)
            if s["status"] == "confirmed" and not s["primary"] and (s.get("last_toc") or {}).get("chapters")]
    if not alts:
        return []
    ci = toc_index(primary, st["cursor_url"])
    keys = {}
    for src in (data["queued"], data["saved"]):
        for n, rec in src.items():
            k = title_key(rec.get("heading") or "")
            if len(k) >= 2:
                keys.setdefault(n, k)
    nmap = alt_sources.primary_number_map(primary, ci, st.get("cursor_number"),
                                          place_chapters(primary, keys, ci, st.get("cursor_number")))
    if not nmap:
        return []
    have = set(data["saved"]) | set(data["queued"])
    out = {}
    for s in alts:
        for g in alt_sources.alt_gaps(primary, s["last_toc"]["chapters"]):
            after = nmap.get(g["after_primary_index"])
            if after is None or (ci is not None and g["after_primary_index"] >= ci):
                continue
            out.setdefault(after + 1, {"kind": "alt_gap", "book_id": data["book_id"],
                                       "chapter_number": after + 1,
                                       "detail": {"after": after, "free": (after + 1) not in have,
                                                  "title": g["title"], "url": g["url"],
                                                  "site": s["site"], "source_id": s["id"]}})
    return list(out.values())


DUP_SIMILARITY = 0.60        # this alike = the same chapter. Different chapters of one book share a few
                             # percent; a garbled or part-repeated copy (books 89, 165) scores 0.6-0.9
DUP_LOOKBACK = 2             # a copy of n-1 or n-2 is named before one further back
DUP_STUB_GROUP = 4           # one text under this many chapters belongs to none of them (book 177: another
                             # novel's ending under ch573-576, 597, 610 and 611): the first is flagged too


def _dup_norm(lines):
    """A chapter's text for comparison: no heading line, no whitespace."""
    try:
        from source_heading import is_source_heading
    except Exception:
        is_source_heading = lambda s: s.startswith("#")
    if lines and is_source_heading(lines[0].strip()):
        lines = lines[1:]
    return re.sub(r"\s+", "", "".join(lines))


DUP_SHINGLE = 8              # characters per shingle


def shingles(text):
    return {text[i:i + DUP_SHINGLE] for i in range(max(0, len(text) - DUP_SHINGLE + 1))}


def similarity(a, b):
    """0..1: the share of 8-character runs two chapter texts have in common
    (over the larger set). Linear, unbothered by a split paragraph or an
    extra ad line; different chapters of one book share a few percent."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    sa, sb = (a if isinstance(a, set) else shingles(a)), (b if isinstance(b, set) else shingles(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(len(sa), len(sb))


def _all_sources(db, book_id):
    """{n: [lines]} for every saved chapter and queued item, in one pass."""
    out = {}
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT chapter_number, untranslated_content FROM chapters WHERE book_id = ?", (book_id,))
        for n, raw in cur.fetchall():
            if isinstance(n, int):
                out[n] = ("saved", raw)
        cur.execute("SELECT chapter_number, content FROM queue WHERE book_id = ? AND chapter_number IS NOT NULL",
                    (book_id,))
        for n, raw in cur.fetchall():
            if isinstance(n, int) and n not in out:
                out[n] = ("queued", raw)
    return {n: [str(l) for l in _lines(raw) if str(l).strip()] for n, (_, raw) in out.items()}


# Ten characters after a very common one: samples that land on the same spots in
# two copies of a text wherever the copies sit, and survive an inserted ad.
_DUP_SAMPLE = re.compile(r"(?<=[的了是一不다는이ое])(?=(.{10}))", re.S)
DUP_SAMPLE_SHARE = 0.25      # share of the smaller chapter's samples in common before texts are compared
DUP_SAMPLE_SPREAD = 40       # a sample in more chapters than this is boilerplate


def candidate_pairs(texts):
    """{n: {earlier m, ...}}: chapters that share enough text samples to be
    worth comparing, over the whole book in one pass."""
    samples = {n: set(_DUP_SAMPLE.findall(t)) for n, t in texts.items()}
    held, out = {}, {}
    for n in sorted(texts):
        shared = {}
        for s in samples[n]:
            at = held.setdefault(s, [])
            if len(at) <= DUP_SAMPLE_SPREAD:
                for m in at:
                    shared[m] = shared.get(m, 0) + 1
                at.append(n)
        near = {m for m, k in shared.items()
                if k >= max(3, DUP_SAMPLE_SHARE * min(len(samples[n]), len(samples[m])))}
        if near:
            out[n] = near
    return out


def detect_duplicates(db, data, *, min_chars=None, sources=None):
    """duplicate: chapter n whose source is (nearly) the text of an earlier
    chapter, however far back — a source that served the previous chapter
    again under the next title (book 136's ch1160 held ch1159), was four
    chapters off for a stretch (book 89), or listed the book twice (book 145).
    The later chapter is the one flagged; `of` names the chapter it copies:
    n-1 or n-2 if either matches, else the closest match. When DUP_STUB_GROUP
    chapters share one text the first of them is flagged as well, with a later
    one as `of`. Chapters under the tiny threshold are left to detect_tiny
    (two identical leave notices aren't a duplicate)."""
    min_chars = int(setting("gap_tiny_min_chars") if min_chars is None else min_chars)
    recs = dict(data["saved"])
    for n, q in data["queued"].items():
        recs.setdefault(n, q)
    src = sources if sources is not None else _all_sources(db, data["book_id"])
    texts = {n: _dup_norm(lines) for n, lines in src.items() if n in recs}
    texts = {n: t for n, t in texts.items() if len(t) >= min_chars}

    def finding(n, of, sim, **extra):
        r, p = recs[n], recs[of]
        return {"kind": "duplicate", "book_id": data["book_id"], "chapter_number": n,
                "detail": {"of": of, "similarity": round(sim, 3), "chars": len(texts[n]),
                           "where": r["where"], "title": r.get("title"),
                           "heading": r.get("heading"), "of_title": p.get("title"),
                           "preview": "\n".join((src.get(n) or [])[:3])[:160], **extra}}

    out, first_of, copies = [], {}, {}
    for n, near in sorted(candidate_pairs(texts).items()):
        alike = {m: s for m in near if (s := similarity(texts[n], texts[m])) >= DUP_SIMILARITY}
        if not alike:
            continue
        of = next((n - back for back in range(1, DUP_LOOKBACK + 1) if n - back in alike),
                  None) or max(alike, key=lambda m: (alike[m], -m))
        out.append(finding(n, of, alike[of]))
        first_of[n] = first = first_of.get(of, of)
        copies.setdefault(first, []).append((n, similarity(texts[first], texts[n])))
    for first, later in copies.items():
        if len(later) + 1 >= DUP_STUB_GROUP:
            out.append(finding(first, *later[0], shared_by=[n for n, _ in later]))
    return sorted(out, key=lambda f: f["chapter_number"])


# ---------------------------------------------------------------------------
# The translator's own warning that a source is wrong
# ---------------------------------------------------------------------------

# Models say so at the start of the chapter summary, in their own words:
#   [SOURCE MISMATCH: NEEDS REVIEW] The supplied text is not this novel. …
#   [Source text appears to belong to a different novel …; check the scrape.]
#   [Source issue: the text supplied for this chapter duplicates chapter 1592 …]
#   The source text of this chapter is scrambled: …
# and use the same brackets for unrelated notes ([Flag for human review: the
# source sexualizes …]), so the source and what is wrong with it must both be named.
_SOURCE_NOUN = r"(?:source|supplied|provided|input|raw|scraped?)\b"
_SOURCE_FAULT = (r"(?:mismatch|(?:source|text) (?:issue|problem|error)|(?:different|another|wrong|unrelated|other) "
                 r"(?:novel|book|work|story|chapter)|not (?:this|the) (?:novel|book|chapter)|"
                 r"(?:does not|doesn't|not) (?:belong|match|continue)|duplicat|repeats|same text|scrambl|garbled|"
                 r"corrupt|truncat|placeholder|error (?:message|page)|copyright notice|re-?fetch|"
                 r"re-?scrap|check the (?:scrape|source))")
_SOURCE_FLAG_BRACKET = re.compile(
    rf"^\s*[\[(【](?=[^\])】]*\b{_SOURCE_NOUN})(?=[^\])】]*{_SOURCE_FAULT})", re.I)
_SOURCE_FLAG_SENTENCE = re.compile(
    rf"^\s*(?:warning|note)?:?\s*the {_SOURCE_NOUN}(?: \w+)? (?:of|for|under|given for|supplied for|provided for)?"
    rf"[^.!?]*{_SOURCE_FAULT}", re.I)


def source_flag(summary):
    """The translator's warning that the source text is wrong, or None."""
    s = str(summary or "").strip()
    if _SOURCE_FLAG_BRACKET.search(s) or _SOURCE_FLAG_SENTENCE.search(s):
        return s[:300]
    return None


def _mismatch(book_id, n, title, heading, flag):
    return {"kind": "source_mismatch", "book_id": book_id, "chapter_number": n,
            "detail": {"flag": flag, "where": "saved", "title": title, "heading": heading}}


def detect_source_mismatch(data):
    """source_mismatch: a saved chapter whose summary carries the translator's
    warning. One already queued again is being fixed."""
    return [_mismatch(data["book_id"], n, r.get("title"), r.get("heading"), flag)
            for n, r in sorted(data["saved"].items())
            if n not in data["queued"] and (flag := source_flag(r.get("summary")))]


def note_translated(db, book_id, chapter_number, title, summary, logger=None):
    """Called when a translation is saved, whatever gap_check_enabled says:
    record the translator's warning about the source and alert the editor
    once, or close the finding when a retranslation comes back clean.
    Never raises. Returns the finding id when it alerted."""
    try:
        flag = source_flag(summary)
        old = next((f for f in db.list_gap_findings(book_id, kinds=("source_mismatch",))
                    if f["chapter_number"] == chapter_number), None)
        if not flag:
            if old and old["status"] in ("open", "ready"):
                db.update_gap_finding(old["id"], status="resolved")
            return None
        fid = db.upsert_gap_finding(book_id, chapter_number, "source_mismatch",
                                    _mismatch(book_id, chapter_number, title, None, flag)["detail"])
        if old and old["status"] in ("open", "ready", "dismissed"):
            return None                     # already reported, or the editor said it's fine
        book = (db.get_book(book_id) or {}).get("title") or f"Book {book_id}"
        db.add_activity_log("error", f"ch{chapter_number}: the translator says the source text is wrong — "
                                     f"see Gaps. {flag}", book_id=book_id, chapter=chapter_number, book_name=book)
        import nu_alerts
        text = (f"{book} (book {book_id}), chapter {chapter_number}: the translator flagged the source text.\n\n"
                f"{flag}\n\nThe chapter was saved as translated. Fix or dismiss it under Scraping → Gaps.")
        nu_alerts.send_email(db, f"[T9] Wrong source text? {book} ch{chapter_number}", text)
        nu_alerts.send_ntfy(f"Wrong source text? {book} ch{chapter_number}", flag)
        return fid
    except Exception as e:
        if logger:
            logger.warning(f"source-mismatch check of book {book_id} ch{chapter_number} failed: {e}")
        return None


def audit_book(db, book_id, *, classify=True, known=None):
    data = load_book(db, book_id)
    findings = (detect_number_gaps(data) + detect_toc_gaps(data)
                + detect_tiny(db, data, classify=classify, known=known)
                + detect_duplicates(db, data))
    # A copy or an error page already says what is wrong with the chapter.
    explained = {f["chapter_number"] for f in findings
                 if f["kind"] == "duplicate" or (f["kind"] == "tiny" and is_actionable(f))}
    findings += [f for f in detect_source_mismatch(data) if f["chapter_number"] not in explained]
    try:
        findings += detect_alt_gaps(db, data)
    except Exception:          # no book_sources table on an old copy, or a bad TOC
        pass
    return data, sorted(findings, key=lambda f: (f["chapter_number"] or 0, f["kind"]))


ACTIONABLE_KINDS = {"number_gap", "toc_gap", "toc_cursor_missing", "alt_gap", "duplicate",
                    "source_mismatch"}
ACTIONABLE_TINY = {"fetch_error", "suspect", "unknown"}


def is_actionable(finding):
    if finding["kind"] == "tiny":
        return finding["detail"].get("verdict") in ACTIONABLE_TINY
    return finding["kind"] in ACTIONABLE_KINDS


def store_audit(db, book_id, *, classify=True, now=None):
    """Audit one book and keep the result in gap_findings: new findings open,
    a dismissal sticks, what's no longer found is resolved. Tiny chapters
    that aren't suspect are kept as `info` so their Jev verdict is reused.
    Returns the findings."""
    import datetime
    known = {f["chapter_number"]: f.get("detail") or {}
             for f in db.list_gap_findings(book_id, kinds=("tiny",))}
    _, findings = audit_book(db, book_id, classify=classify, known=known)
    ids = [db.upsert_gap_finding(book_id, f["chapter_number"], f["kind"], f["detail"],
                                 actionable=is_actionable(f))
           for f in findings]
    db.resolve_missing_findings(book_id, ids)
    stamp = (now or datetime.datetime.now()).isoformat(timespec="seconds")
    db.update_book_scrape(book_id, gap_audited_at=stamp)
    return findings


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _book_ids(db, args):
    if args.book:
        return args.book
    with db.get_connection() as conn:
        cur = conn.cursor()
        if args.linked:
            cur.execute("SELECT book_id FROM book_scrape WHERE linked = 1 ORDER BY book_id")
        else:
            cur.execute("SELECT DISTINCT book_id FROM chapters ORDER BY book_id")
        return [r[0] for r in cur.fetchall()]


def _fmt(f):
    d = f["detail"]
    n = f["chapter_number"]
    if f["kind"] == "number_gap":
        return f"  number_gap  ch{d['first']}" + (f"–{d['last']}" if d["last"] != d["first"] else "") + \
               f"  ({d['count']} missing)"
    if f["kind"] == "toc_gap":
        t = "; ".join(d["titles"][:4])
        return (f"  toc_gap     ch{d['from']}→ch{d['to']}: TOC lists {d['toc_entries']}, we hold {d['held']} "
                f"(−{d['missing']})  {t}")
    if f["kind"] == "alt_gap":
        return (f"  alt_gap     after ch{d['after']}: {d['site']} lists {d['title']}"
                + ("  (number free)" if d.get("free") else "  (needs renumbering)"))
    if f["kind"] == "duplicate":
        return (f"  duplicate   ch{n} ({d['where']}) is ch{d['of']}'s text ({d['similarity']:.0%} alike, "
                f"{d['chars']} chars)  {(d.get('title') or '')[:40]}")
    if f["kind"] == "source_mismatch":
        return f"  mismatch    ch{n}: {d['flag'][:150]}"
    if f["kind"] == "toc_cursor_missing":
        return f"  cursor      ch{n}: cursor URL not in the stored TOC ({d['cursor_url']})"
    if f["kind"] == "tiny":
        jev = d.get("jev") or {}
        j = (f" jev={jev['choice']}@{jev['confidence']}" if jev.get("choice")
             else (" jev=error" if jev.get("error") else ""))
        s = " summary=notice" if d["summary_notice"] else ""
        head = d.get("heading") or d.get("title") or ""
        prev = d["preview"].replace("\n", " / ")
        return (f"  tiny        ch{n} [{d['verdict']}] {d['chars']} chars ({d['where']}){j}{s}  "
                f"{head[:40]}  | {prev[:70]}")
    return f"  {f['kind']} ch{n}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find missing and placeholder chapters (read-only).")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("-b", "--book", type=int, nargs="+", help="book id(s)")
    g.add_argument("--linked", action="store_true", help="every scrape-linked book")
    g.add_argument("--all", action="store_true", help="every book with chapters")
    ap.add_argument("--no-classify", action="store_true", help="skip Jev's story/filler call on tiny chapters")
    ap.add_argument("--kinds", default="", help="comma list to show: number_gap,toc_gap,tiny,duplicate,"
                                                 "source_mismatch,alt_gap")
    ap.add_argument("--suspect-only", action="store_true",
                    help="tiny: only fetch_error/suspect/unknown")
    ap.add_argument("--show-short", action="store_true",
                    help="tiny: also list real chapters that are merely short (Jev: story)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--store", action="store_true",
                    help="also save the findings to gap_findings (what the worker's audit does)")
    args = ap.parse_args(argv)

    from config import TranslationConfig
    from db import DatabaseManager
    from logger import Logger
    cfg = TranslationConfig()
    db = DatabaseManager(cfg, Logger(cfg))
    kinds = {k.strip() for k in args.kinds.split(",") if k.strip()}

    report = []
    for bid in _book_ids(db, args):
        if args.store:
            findings = store_audit(db, bid, classify=not args.no_classify)
            data = load_book(db, bid)
        else:
            data, findings = audit_book(db, bid, classify=not args.no_classify)
        if kinds:
            findings = [f for f in findings if f["kind"] in kinds or
                        (f["kind"] == "toc_cursor_missing" and "toc_gap" in kinds)]
        if args.suspect_only:
            findings = [f for f in findings if f["kind"] != "tiny"
                        or f["detail"]["verdict"] in ("fetch_error", "suspect", "unknown")]
        elif not args.show_short:
            findings = [f for f in findings if f["kind"] != "tiny" or f["detail"]["verdict"] != "short"]
        report.append({"book_id": bid, "title": data["title"], "findings": findings})
        if not args.json and findings:
            print(f"B{bid} {data['title']}")
            for f in findings:
                print(_fmt(f))
    if args.json:
        json.dump(report, sys.stdout, ensure_ascii=False, indent=1)
        print()
    else:
        total = sum(len(r["findings"]) for r in report)
        print(f"{total} finding(s) in {sum(1 for r in report if r['findings'])} of {len(report)} book(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
