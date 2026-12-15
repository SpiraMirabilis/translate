"""The chapter heading at the top of a stored source, and taking it off.

Scraped and imported raws usually open with the chapter's own heading
(`# 第284章 化雨决`, `# 733.第716章 震惊`, `제5화`, `Глава 27. …`) and a blank
line. Most translations don't reproduce it, because the title lives in
`chapters.title`, so the source runs two lines ahead of the translation and
nothing lines up by index. When the translation doesn't open with a heading
of its own, the source heading is moved out of the text and into
`chapters.source_heading`.

The heading isn't thrown away. `source_titles_at` (the scraper's backfill
dedup) compares it with TOC titles, and `add_to_queue` puts it back in front
of a chapter's stored source when that source is queued again (retranslation,
batch requeue, scrape append), so the model still sees the chapter's title.

The test is deliberately stricter than `footnotes.is_heading_line`, which
only decides where a footnote marker may go. Here a false match deletes a line.
  * The whole line must be a heading: at most 60 characters, and either a
    Markdown heading or opening with the chapter word. Prose like 有一回… or
    Глава города… is ruled out by the anchor and the length.
  * A heading fused with the first paragraph (`第1797章 欣欣向榮【…】`) is
    left alone.
  * 节/節 needs a separator after it (第三节课 is "third class period").
  * 卷 (volume) isn't a chapter word. `第二卷终于写完了。` is an author's note.
"""

import re

_NUM = r"[0-9０-９零〇一二三四五六七八九十百千万萬两兩]+"
_SEP_AHEAD = r"(?=[\s　:：.．、,，\-—–(（]|$)"
_CHAPTER = (
    r"(?:第\s*" + _NUM + r"\s*(?:[章回话話]|[节節]" + _SEP_AHEAD + r")"
    r"|제?\s*\d+\s*[장화]"
    r"|(?i:глава|chapter)\s*\d+)"
)
# Optional Markdown hashes, optional TOC position ("733." / "733、"), chapter word.
_HEADING_RE = re.compile(r"^#{0,6}\s*(?:\d+\s*[.、]\s*)?" + _CHAPTER)
_MD_HEADING_RE = re.compile(r"^#{1,6}\s")
MAX_HEADING_CHARS = 60
_SENTENCE_ENDS = ("。", "：", ":", "，", ",", "；", ";")

# A translation that opens with any of these keeps its heading, so the source
# keeps its own and the two stay line-for-line.
_TR_HEADING_RE = re.compile(
    r"(?i)\bchapter\b|^#|^(?:prologue|epilogue|interlude|afterword|side story)\b")


def _heading_shape(s):
    """A short line that is a Markdown heading or opens with the chapter word."""
    if not s or len(s) > MAX_HEADING_CHARS or "【" in s:
        return False
    return bool(_MD_HEADING_RE.match(s) or _HEADING_RE.match(s))


def is_source_heading(line):
    """True when `line` is nothing but a chapter heading."""
    if not isinstance(line, str):
        return False
    s = line.strip()
    if not _heading_shape(s):
        return False
    if _MD_HEADING_RE.match(s):
        return True
    # Without the Markdown hashes the scraper writes, a line ending the way a
    # sentence does is a heading glued onto the first sentence
    # ("第349章在锁定了进攻目标后，…："), not a heading.
    if s.endswith(_SENTENCE_ENDS):
        return False
    return bool(_HEADING_RE.match(s))


def _first_nonblank(lines):
    return next((l.strip() for l in lines or [] if isinstance(l, str) and l.strip()), "")


def translation_has_heading(tr_lines, title=None):
    """True when the translation opens with a heading of its own: it mentions
    "Chapter", is a Markdown heading, repeats the chapter title, or kept the
    source heading untranslated."""
    t0 = _first_nonblank(tr_lines)
    if not t0:
        return False
    if _TR_HEADING_RE.search(t0) or is_source_heading(t0):
        return True
    return bool(title) and t0.lower() == str(title).strip().lower()


_CHAPTER_PREFIX_RE = re.compile(
    r"^(?:title\s*[:：]\s*)?(?:\d+\s*[.、]\s*)?(?:" + _CHAPTER + r"|(?i:chapter)\s*[:：]\s*\d+)",
    re.I)
# Import metadata written as Markdown headings above the text (book 1:
# "# Title: …", "# Chapter: 187", "# Book ID: 1", "# Source: /path/book.epub").
_META_RE = re.compile(r"^#{1,6}\s*[A-Za-z][A-Za-z ]{1,20}[:：]")


def _title_part(heading):
    """A heading's title with hashes, TOC position, chapter word and every
    non-word character removed: `#  第708章 打造‘寅虎’！ (1/2)` -> `打造寅虎12`."""
    s = re.sub(r"^#+\s*", "", heading.strip())
    s = _CHAPTER_PREFIX_RE.sub("", s, count=1)
    return re.sub(r"[\W_]+", "", s)


def _repeats(line, first):
    """True when `line`, just below the heading `first`, is another copy of it.
    The copies on these sites differ cosmetically: a page suffix "(1/2)",
    punctuation the Markdown line dropped (5.2k / 52k), a different number
    format (第二百八十四章 / 第285章), or just the bare chapter number."""
    if not isinstance(line, str):
        return False
    if _META_RE.match(line.strip()):
        return True
    # Shape only: a copy is identified by its title matching the heading above,
    # so the sentence-ending test is_source_heading applies isn't needed here
    # (第199章 他是个小孩子，跟萧墨一样。 is a copy).
    if not _heading_shape(line.strip()):
        return False
    a, b = _title_part(first), _title_part(line)
    if not b:                    # a bare chapter number: 第八章
        return True
    if not a:                    # "# 第676章" over "第六百七十六章海潮": a short title
        return is_source_heading(line) and len(b) <= 20
    if a.startswith(b):          # the copy dropped a suffix: "(1/2)", "（求月票）"
        return True
    if not b.startswith(a):
        return False
    # The copy is longer. That is either a truncated Markdown heading
    # ("# …（七里香小指白銀盟加更" over "…加更1620）") or the heading glued to
    # the first sentence ("第14章 刘老头不一般这个世界上……。"), whose prose
    # must survive (the prefix trim below handles it).
    extra, s, f = b[len(a):], line.strip(), first.strip()
    unclosed = ((f.count("（") + f.count("(")) > (f.count("）") + f.count(")"))
                or f.endswith(("，", ",", "、")))    # cut off mid-phrase
    return (unclosed or s.endswith((")", "）", "】", "」", "』"))
            or bool(re.fullmatch(r"[0-9A-Za-z]{1,3}", extra))
            or (len(extra) <= 2 and s.endswith(("”", '"'))))


def _heading_key(line):
    """Ignore Markdown, TOC position, pagination and punctuation, keeping the number."""
    s = re.sub(r"^#{0,6}\s*(?:\d+\s*[.、]\s*(?=" + _CHAPTER + r"))?", "", line.strip())
    s = re.sub(r"\s+[(（]\d+/\d+[)）]$", "", s)
    return re.sub(r"[\W_]+", "", s)


def _collapse_mirrored_heading(src, translation, title):
    """Keep one source heading opposite one translated heading."""
    headings = (line.strip() for line in translation if isinstance(line, str) and line.strip())
    first = next(headings, "")
    second = next(headings, "")
    if not second or second == first or translation_has_heading([second], title):
        return src
    key = _heading_key(src[0])
    if not key:
        return src
    i = 1
    copies = 0
    while i < len(src) and isinstance(src[i], str):
        line = src[i].strip()
        if line:
            if not _heading_shape(line) or _heading_key(line) != key:
                if copies:
                    gap = src[1:2] if not src[1].strip() else []
                    return src[:1] + gap + src[i:]
                break
            copies += 1
        i += 1
    return src


def split_source_heading(src_lines, tr_lines, title=None, known_heading=None):
    """Return (cleaned source, heading to store separately or None).

    When the translation has a heading, keep one copy in the source.

    Strips line 0 and the blank line after it when line 0 is a heading, the
    blank line is there, and the translation has no heading of its own. Any
    further copies of the same heading right below it (some sites print the
    title two or three times) go too, with the blank lines between them.
    Never leaves a source with no text in it.

    `known_heading` is the heading already stored for this chapter. When given,
    only that exact heading is taken off (it is the copy add_to_queue put back
    in front of a requeued source). A source that was already stripped must
    not lose its new first line on every later save.
    """
    if not isinstance(src_lines, list) or len(src_lines) < 3:
        return src_lines, None
    if not _first_nonblank(tr_lines):
        return src_lines, None
    first = src_lines[0]
    if known_heading:
        if not isinstance(first, str) or first.strip() != known_heading.strip():
            return src_lines, None
    elif not is_source_heading(first):
        return src_lines, None
    if translation_has_heading(tr_lines, title):
        return _collapse_mirrored_heading(src_lines, tr_lines, title), None
    if not isinstance(src_lines[1], str) or src_lines[1].strip():
        return src_lines, None
    i = 2
    while True:
        j = i
        while j < len(src_lines) and isinstance(src_lines[j], str) and not src_lines[j].strip():
            j += 1
        if j < len(src_lines) and _repeats(src_lines[j], first):
            i = j + 1
            continue
        if j > i and i > 2:      # blank lines left behind by a removed copy
            i = j
        break
    rest = list(src_lines[i:])
    # A last copy fused onto the first sentence ("第1680章 你是个什么东西半个时辰后。")
    # loses the heading text and keeps the prose. Only an exact prefix counts.
    base = re.sub(r"^#+\s*", "", first.strip())
    base = re.sub(r"\s*[(（]\d+/\d+[)）]\s*$", "", base).strip()
    k = next((n for n, l in enumerate(rest) if isinstance(l, str) and l.strip()), None)
    if k is not None and len(base) >= 4 and _HEADING_RE.match(base):
        line = rest[k].strip()
        if line.startswith(base) and line[len(base):].strip():
            rest[k] = line[len(base):].strip()
    if not _first_nonblank(rest):
        return src_lines, None
    return rest, first.strip()


def drop_leading_headings(lines):
    """Lines with any leading blank/heading lines removed. Used to compare two
    copies of a source when only one of them may still carry its heading."""
    i = 0
    while i < len(lines) and (not str(lines[i]).strip() or is_source_heading(str(lines[i]))):
        i += 1
    return list(lines[i:])
