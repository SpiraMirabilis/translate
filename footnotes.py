#!/usr/bin/env python3
"""Shared helpers for the chapter footnote system.

Footnotes are persisted in the `footnotes` table (see db_backend.py). The body
lives there; the inline "[n]" marker plus the trailing "[n] body" definition
block in a chapter's content is a *derived rendering* that is re-applied on every
chapter save by anchor — the term the marker hugs. This module owns the rendering
logic so the table can stay the single source of truth and footnotes survive
retranslation.

Footnote convention (matches the project's manual style — no special markup):
  - inline marker hugs the term:   "...the Calabash Brothers[3] rushing in..."
  - definition at the bottom:       [3] Calabash Brothers (葫芦兄弟): a 1980s ...
"""

import json
import re

# A definition line at the bottom of a chapter: "[n] body text".
DEF_RE = re.compile(r"^\[(\d+)\]\s?(.*)$")
# An inline marker "[n]" anywhere in prose.
MARKER_RE = re.compile(r"\[(\d+)\]")

# Private-use sentinels wrap a freshly-inserted (not-yet-numbered) marker so it
# can be told apart from real text during the renumber scan.
SENT_OPEN, SENT_CLOSE = "", ""
SENT_RE = re.compile(SENT_OPEN + r"(\d+)" + SENT_CLOSE)
# Legacy: recognise either a real "[n]" marker or a sentinel (used by
# renumber_chapter, kept for the scripts that still insert markers inline).
PLACEHOLDER_RE = re.compile(r"\[(\d+)\]|" + SENT_OPEN + r"(\d+)" + SENT_CLOSE)


# Bracket/quote pairs a marker should sit OUTSIDE of. When the anchored term is
# wrapped in a matching pair, the marker hops the closer so a work's title stays
# intact:  《Rhapsody on the Epang Palace》[2]  — not  《Rhapsody on the Epang[2]》.
# Only hops when the character *before* the anchor is the opener matching the
# character *after* it, so ordinary trailing punctuation is untouched:
# "Decree Extending Grace[2]." keeps the marker before the period, as it should.
CLOSER_FOR = {
    "《": "》", "〈": "〉", "「": "」", "『": "』", "（": "）", "〔": "〕",
    "【": "】", "〖": "〗", "〘": "〙", "〚": "〛",
    "“": "”", "‘": "’", '"': '"', "'": "'", "(": ")", "[": "]", "{": "}",
}

# Notification bracket styles that modules/markdown_notifications_module.py
# consumes when converting notification lines into Markdown tables. A marker
# sitting OUTSIDE one of these outer closers (e.g. `【…】[1]`) prevents the
# line from matching as a notification, so markers on notification lines stay
# INSIDE the closing bracket (`【…[1]】`). Inline prose mentions like
# `【Skill Acquired】 flashed past` are not notification lines and still hop.
_NOTIF_BRACKETS = (("【", "】"), ("[", "]"))
_SPEAKER_PREFIX_RE = re.compile(r"^[^【】\[\]|]*[^\s:：【】\[\]|][:：]\s*")
_PIPE_ROW_RE = re.compile(r"^(\s*\|)(.*)(\|\s*)$")
_PIPE_SEP_RE = re.compile(r"^:?-+:?$")


def _scan_notif_spans(s, offset=0):
    """If ``s`` is a whitespace-separated run of 1+ balanced, non-numeric
    ``【…】`` / ``[...]`` spans, return ``[(open_idx, close_idx), ...]`` shifted
    by ``offset``, else None."""
    spans = []
    i, n = 0, len(s)
    while i < n:
        if s[i].isspace():
            i += 1
            continue
        pair = next((p for p in _NOTIF_BRACKETS if s[i] == p[0]), None)
        if pair is None:
            return None
        opener, closer = pair
        depth = 0
        j = i
        while j < n:
            if s[j] == opener:
                depth += 1
            elif s[j] == closer:
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if depth != 0:
            return None
        if opener == "[" and s[i + 1:j].strip().isdigit():
            return None
        spans.append((offset + i, offset + j))
        i = j + 1
    return spans or None


def _notification_bracket_spans(line):
    """Return ``[(open_idx, close_idx), ...]`` for the outer notification
    brackets that ``markdown_notifications_module`` consumes on ``line``.

    ``open_idx`` is None when the line only carries the closing bracket of a
    multi-line notification opened on an earlier line. Inline prose mentions
    (``【Skill Acquired】 flashed past``) return ``[]``.
    """
    if not isinstance(line, str):
        return []
    ls = len(line) - len(line.lstrip())
    rs = len(line.rstrip())
    s = line[ls:rs]
    if not s:
        return []

    # 1. Whole-line single or multi-span notification: 【…】, 【A】 【B】, [A] [B].
    spans = _scan_notif_spans(s, ls)
    if spans is not None:
        return spans

    # 2. Speaker-labeled notification: `Molly: 【…】`, `Bullet comments: 【…】`.
    m = _SPEAKER_PREFIX_RE.match(s)
    if m:
        rest_spans = _scan_notif_spans(s[m.end():], ls + m.end())
        if rest_spans is not None and len(rest_spans) == 1:
            return rest_spans

    # 3. Trailing-description / stat-panel heading: `【Label】: …` or `【Label】:`.
    pair = next((p for p in _NOTIF_BRACKETS if s[0] == p[0]), None)
    if pair is not None:
        opener, closer = pair
        depth = 0
        for j, ch in enumerate(s):
            if ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    if not (opener == "[" and s[1:j].strip().isdigit()):
                        tail = s[j + 1:]
                        if tail.startswith((":", "：")):
                            after_colon = tail[1:].lstrip()
                            if not after_colon or _scan_notif_spans(after_colon) is None:
                                return [(ls, ls + j)]
                    break

    # 4. Multi-line notification closing line: `…the richer the rewards.】`.
    for opener, closer in _NOTIF_BRACKETS:
        if s.endswith(closer) and s.count(closer) > s.count(opener):
            return [(None, ls + len(s) - 1)]

    return []


def trim_notification_anchor(line, start, end):
    """If ``line[start:end]`` includes the outer closing (and optionally
    opening) bracket of a notification wrapper on ``line``, return the inner
    text without those consumed wrapper brackets; else return ``line[start:end]``.

    ``markdown_notifications`` consumes the outer ``【…】`` / ``[...]`` when
    turning the line into a table row, so an anchor stored with those brackets
    would orphan on the next footnote re-render. Inline prose brackets are
    untouched.
    """
    spans = _notification_bracket_spans(line)
    if not spans:
        return line[start:end]
    new_start, new_end = start, end
    for open_idx, close_idx in spans:
        if new_end > new_start and new_end - 1 == close_idx:
            new_end -= 1
            if open_idx is not None and new_start == open_idx and new_start < new_end:
                new_start += 1
            break
    trimmed = line[new_start:new_end]
    return trimmed if trimmed.strip() else line[start:end]


def find_table_fallback_match(line, term):
    """When ``term`` ends with a notification closer (``【…】`` or ``…】``) and
    was not found verbatim because ``markdown_notifications`` already converted
    the line into a pipe-table row ``| … |``, locate the corresponding inner
    text inside ``line``. Returns ``(start, end, inner_anchor)`` or None."""
    if not isinstance(line, str) or not term or not term.endswith("】"):
        return None
    m = _PIPE_ROW_RE.match(line)
    if not m:
        return None
    cell = m.group(2)
    if _PIPE_SEP_RE.match(cell.strip()):
        return None
    # Single-column notification table row has no unescaped interior pipe.
    prev = ""
    for ch in cell:
        if ch == "|" and prev != "\\":
            return None
        prev = ch
    cell_offset = len(m.group(1))
    if term.startswith("【") and len(term) > 2:
        inner = term[1:-1]
        if not inner.strip():
            return None
        idx = cell.find(inner)
        if idx == -1:
            return None
        return cell_offset + idx, cell_offset + idx + len(inner), inner
    inner = term[:-1]
    if not inner.strip():
        return None
    trimmed_cell = cell.rstrip()
    if trimmed_cell.endswith(inner):
        idx = len(trimmed_cell) - len(inner)
        return cell_offset + idx, cell_offset + idx + len(inner), inner
    return None


def marker_position(line, start, end):
    """Where a footnote marker for line[start:end] should be inserted.

    Normally that is `end` (immediately after the term). Three adjustments:

    1. A marker never lands *inside* a word. An anchor that happens to match a
       prefix of a longer word — "widow" in "widowed", "Licentiate" in
       "Licentiates" — advances to the end of that word, so the rendering is
       "widowed[3]" rather than "widow[3]ed".
    2. On a notification line (whole-line ``【…】`` / ``[...]``, multi-span
       notification, speaker-labeled or trailing-description notification, or
       multi-line closer), a marker never lands *outside* the notification's
       closing bracket — whether the anchor itself ended with ``】`` or sits
       just before it — so ``markdown_notifications`` still converts the line
       into a table.
    3. Otherwise, if the term is wrapped in a matching bracket/quote pair, the
       marker hops outside the closer — repeatedly, so nested wrappers like
       ``《"Title"》`` or ``【"Quote"】`` (hopping ``"`` but stopping inside
       ``】``) are handled too. This runs after (1), so "(Licentiates)" still
       hops the paren.
    """
    if 0 < end < len(line) and line[end - 1].isalnum() and line[end].isalnum():
        while end < len(line) and line[end].isalnum():
            end += 1
    notif_closers = {close_idx for _, close_idx in _notification_bracket_spans(line)}
    if end > start and (end - 1) in notif_closers:
        end -= 1
    while 0 < start and end < len(line) and CLOSER_FOR.get(line[start - 1]) == line[end]:
        if end in notif_closers:
            break
        start -= 1
        end += 1
    return end


# The word for "chapter", per language. Most stored chapters start straight
# into prose — the title lives in chapters.title — so line 0 is only treated as
# a heading (and kept free of markers) when it names a chapter. CJK forms need
# the number in front: a bare 章 is ordinary prose (文章, 印章, 规章).
_CJK_NUM = r"[0-9０-９零〇一二三四五六七八九十百千万萬两兩]+"
CHAPTER_WORDS = {
    "zh": rf"第?\s*{_CJK_NUM}\s*[章回节節]",
    "ja": rf"第?\s*{_CJK_NUM}\s*[章話话]",
    "ko": r"제?\s*\d+\s*[장화]",
    "ru": r"(?i:\bглава\b)",
    "en": r"(?i:\bchapter\b)",
}
# A Markdown heading ("# Prologue") is a heading whatever it says.
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s")


def is_heading_line(line, languages=None):
    """True when ``line`` — a chapter's line 0 — reads as its heading: a
    Markdown heading, or a line naming a chapter in one of ``languages``
    (codes as in books.source_language / books.language). None checks every
    known language. Not perfect: prose that mentions "the previous chapter"
    on line 0 reads as a heading too, which only costs a marker that line."""
    if not line:
        return False
    if _MD_HEADING_RE.match(line):
        return True
    langs = CHAPTER_WORDS if languages is None else languages
    return any(re.search(CHAPTER_WORDS[lang], line)
               for lang in dict.fromkeys(langs) if lang in CHAPTER_WORDS)


def heading_languages(book):
    """The languages a book's heading line could be written in: its source
    language (the source side, or a heading left untranslated) and its target
    language. None when the book row carries neither."""
    book = book or {}
    langs = tuple(dict.fromkeys(
        l for l in (book.get("source_language"), book.get("target_language"),
                    book.get("language")) if l))
    return langs or None


def content_to_list(raw):
    """Normalize chapter content (JSON string / list / str) to a list of lines."""
    if isinstance(raw, list):
        return list(raw)
    try:
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, list) else str(loaded).split("\n")
    except (ValueError, TypeError):
        return (raw or "").split("\n")


def prose_end_index(lines):
    """Index where the trailing definition block begins (blank + '[n] body' lines
    only). Searching for a term above this point keeps markers out of any existing
    footnote body.

    A rendered definition block is always numbered 1..N ascending, so the block
    is only recognised when, reading bottom-up, the numbers count down N..1 and
    reach exactly 1. A lone prose line like "[3] lol" (danmaku, citation) at the
    end of a chapter therefore stays prose instead of being eaten as a
    definition; a real block below it is still detected."""
    i = len(lines) - 1
    # Skip trailing blank lines.
    while i >= 0 and lines[i].strip() == "":
        i -= 1
    after_prose = i + 1  # fallback: no block, trim just the blanks

    expect = None
    j = i
    block_start = None
    while j >= 0:
        s = lines[j]
        if s.strip() == "":
            j -= 1
            continue
        m = DEF_RE.match(s)
        if not m:
            break
        n = int(m.group(1))
        if expect is not None and n != expect:
            break
        if expect is None:
            expect = n
        if n == 1:
            block_start = j
            break
        expect = n - 1
        j -= 1

    if block_start is None:
        return after_prose
    # Swallow blank lines directly above the block (they separate it from prose).
    while block_start > 0 and lines[block_start - 1].strip() == "":
        block_start -= 1
    return block_start


def split_prose_and_defs(lines):
    """Return (prose_lines, defs) where defs maps footnote number -> body."""
    prose_end = prose_end_index(lines)
    defs = {}
    for line in lines[prose_end:]:
        m = DEF_RE.match(line)
        if m:
            defs[int(m.group(1))] = m.group(2).strip()
    return lines[:prose_end], defs


_STRIP_MARKER_RE = re.compile(r'(`+)[\s\S]*?\1|\[(\d+)\](?!\()')


def strip_footnotes(lines):
    """Return clean prose: the trailing definition block removed AND the inline
    "[n]" markers stripped from the remaining prose lines.

    Only markers whose number has a definition in the trailing block are
    stripped — a bracketed numeric with no matching definition (danmaku counts
    like "[666]", citations), markers inside inline/fenced code, and markdown
    links like `[1](url)` survive verbatim."""
    prose, defs = split_prose_and_defs(lines)
    if not defs:
        return list(prose)
    nums = set(defs)

    def _sub(m):
        if m.group(1) is not None:
            return m.group(0)
        return "" if int(m.group(2)) in nums else m.group(0)

    out = []
    fence = None
    for line in prose:
        stripped = line.lstrip()
        if fence is None:
            fm = re.match(r'^(`{3,}|~{3,})', stripped)
            if fm:
                fence = fm.group(1)[0] * len(fm.group(1))
                out.append(line)
            else:
                out.append(_STRIP_MARKER_RE.sub(_sub, line))
        else:
            out.append(line)
            if stripped.startswith(fence) and stripped.strip(fence[0]).strip() == "":
                fence = None
    return out


def find_occurrence(prose_lines, anchor, occurrence):
    """Return (line_idx, marker_col) for the `occurrence`-th (1-based) appearance
    of `anchor` across `prose_lines`, or None if not found.

    marker_col is bracket-aware (see marker_position), so a term wrapped in 《》
    or quotes gets its marker placed outside the pair."""
    if not anchor:
        return None
    count = 0
    for li, line in enumerate(prose_lines):
        start = 0
        while True:
            idx = line.find(anchor, start)
            if idx == -1:
                break
            count += 1
            if count == occurrence:
                return (li, marker_position(line, idx, idx + len(anchor)))
            start = idx + len(anchor)
    return None


def occurrence_at(prose_lines, anchor, line_idx, col_end):
    """How many times `anchor` appears in `prose_lines` up to and including the
    match whose MARKER sits at (line_idx, col_end). Used to record the right
    occurrence when backfilling from an existing marker position.

    The inverse of find_occurrence, so it must apply the same bracket-aware
    placement — otherwise a marker outside 《》 would fail to map back to the
    term inside it. Returns 1 if not matched."""
    if not anchor:
        return 1
    count = 0
    for li, line in enumerate(prose_lines):
        start = 0
        while True:
            idx = line.find(anchor, start)
            if idx == -1:
                break
            count += 1
            if li == line_idx and marker_position(line, idx, idx + len(anchor)) == col_end:
                return count
            start = idx + len(anchor)
    return 1


def render_footnotes(lines, rows):
    """Re-render a chapter's footnotes from the table rows.

    The table is authoritative: all existing markers + the definition block are
    discarded, then each row is re-placed by finding the `occurrence`-th match of
    its `anchor` in the prose, markers are renumbered 1..N in reading order, and
    the definition block is rebuilt.

    Args:
        lines: chapter content (list of lines, JSON string, or str).
        rows:  list of dicts with at least 'anchor', 'body'; optional
               'occurrence' (default 1), 'sort_order', 'id'.

    Returns:
        (new_lines, orphan_rows) where orphan_rows are the rows whose anchor was
        not found (their markers are absent from the output).
    """
    prose = strip_footnotes(content_to_list(lines))

    placements = []  # (line_idx, col, row)
    orphans = []
    for row in rows:
        anchor = (row.get("anchor") or "").strip()
        occ = int(row.get("occurrence") or 1)
        pos = find_occurrence(prose, anchor, occ)
        if pos is None:
            orphans.append(row)
            continue
        placements.append((pos[0], pos[1], row))

    if not placements:
        # Nothing to place — return the clean prose (markers stripped).
        out = list(prose)
        while out and not out[-1].strip():
            out.pop()
        return out, orphans

    # Reading order; sort_order then id break ties at the same position.
    def sortkey(p):
        li, col, row = p
        so = row.get("sort_order")
        return (li, col, so if so is not None else 0, row.get("id") or 0)
    placements.sort(key=sortkey)

    # Insert sentinels right-to-left per line so earlier offsets stay valid.
    work = list(prose)
    byline = {}
    for k, (li, col, _row) in enumerate(placements):
        byline.setdefault(li, []).append((col, k))
    for li, pts in byline.items():
        line = work[li]
        for col, k in sorted(pts, reverse=True):
            line = line[:col] + f"{SENT_OPEN}{k}{SENT_CLOSE}" + line[col:]
        work[li] = line

    # Walk sentinels in reading order, replace with [n].
    ordered = []  # placement index k, in reading order
    out_lines = []
    for line in work:
        out, last = [], 0
        for m in SENT_RE.finditer(line):
            n = len(ordered) + 1
            out.append(line[last:m.start()])
            out.append(f"[{n}]")
            last = m.end()
            ordered.append(int(m.group(1)))
        out.append(line[last:])
        out_lines.append("".join(out))

    # Rebuild the definition block in reading order.
    while out_lines and not out_lines[-1].strip():
        out_lines.pop()
    result = out_lines + [""]
    for n, k in enumerate(ordered, start=1):
        body = placements[k][2].get("body") or ""
        result.append(f"[{n}] {body}")
    return result, orphans


# ---------------------------------------------------------------------------
# Legacy inline renumberer — kept for callers that still insert "[n]" markers
# directly into content (and preserve pre-existing markers). New code should use
# render_footnotes against the table instead.
# ---------------------------------------------------------------------------
def renumber_chapter(lines, items):
    """Insert new footnotes into a chapter, then renumber ALL footnotes by
    reading-order position so markers and the definition block stay in document
    order.

    items: list of (term, body, line_idx, insert_pos).
    Returns (new_lines, final_for_item, changed_existing).
    """
    lines = list(lines)
    prose_end = prose_end_index(lines)

    existing_defs = {}
    for idx in range(prose_end, len(lines)):
        m = DEF_RE.match(lines[idx])
        if m:
            existing_defs[int(m.group(1))] = m.group(2)

    prose = lines[:prose_end]

    new_bodies = {}
    byline = {}
    for k, (term, body, li, pos) in enumerate(items):
        new_bodies[k] = body
        byline.setdefault(li, []).append((pos, k))
    for li, pts in byline.items():
        line = prose[li]
        for pos, k in sorted(pts, reverse=True):
            line = line[:pos] + f"{SENT_OPEN}{k}{SENT_CLOSE}" + line[pos:]
        prose[li] = line

    ordered = []
    changed_existing = False
    new_prose = []
    for line in prose:
        out, last = [], 0
        for m in PLACEHOLDER_RE.finditer(line):
            n = len(ordered) + 1
            out.append(line[last:m.start()])
            out.append(f"[{n}]")
            last = m.end()
            if m.group(1) is not None:
                old = int(m.group(1))
                ordered.append(("old", old))
                if old != n:
                    changed_existing = True
            else:
                ordered.append(("new", int(m.group(2))))
        out.append(line[last:])
        new_prose.append("".join(out))

    while new_prose and not new_prose[-1].strip():
        new_prose.pop()
    result = new_prose + [""]
    final_for_item = {}
    n = 0
    for kind, value in ordered:
        n += 1
        if kind == "old":
            body = existing_defs.get(value, "")
        else:
            body = new_bodies[value]
            final_for_item[value] = n
        result.append(f"[{n}] {body}")

    consumed = {v for kind, v in ordered if kind == "old"}
    for num in sorted(existing_defs):
        if num not in consumed:
            n += 1
            result.append(f"[{n}] {existing_defs[num]}")

    return result, final_for_item, changed_existing
