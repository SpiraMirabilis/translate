"""Site Ad Stripper module — removes obfuscated source-site spam from raws.

Scraped raws (twkan.com and friends) splice the source site's own domain into
the chapter text, usually hidden behind Unicode lookalike / obfuscation tricks
(combining "zalgo" marks, full-width forms, confusable codepoints, zero-width
spaces). This module removes that spam, confusable-aware, via two strategies:

  * **Whole-line delete** — for ads that occupy a *dedicated* line (a banner the
    site injects between paragraphs), the entire line is dropped. This is the
    original twkan behavior. For the TWKAN site markers, a fresh double-width
    paragraph indent can also separate a banner from prose on the same line:

        本书由𝕥𝕨𝕜𝕒𝕟.𝕔𝕠𝕞全网首发            → (line removed)
        （请记住 台湾小说网…twkan.com…）     → (line removed)
        「走吧。」  GOOGLE搜索TWKAN       → 「走吧。」

  * **Inline substring excise** — for ads that are *spliced into a real story
    line* (appended to a sentence, or injected mid-sentence before the next
    clause), only the marker span is cut out and the surrounding text is kept.
    Deleting the whole line here would destroy real content:

        …宜出行。𝟨𝟫𝓈𝒽𝓊𝓍.𝒸𝑜𝓂            → …宜出行。
        「没忘东西吧。𝟨𝟫𝘴𝘩𝘶𝘹.𝘤𝘰𝘮」陆阳… → 「没忘东西吧。」陆阳…

Both strategies match on the Unicode TR39 *skeleton* of the text (via
``strip_queue_confusable_lines``'s helpers, reused verbatim so matching stays in
lockstep with the ``strip_queue_confusable_lines.py`` CLI), so every homoglyph
font variant of a marker (𝟨𝟫𝓈𝒽𝓊𝓍, 𝟨𝟫ⓢⓗⓤⓧ, 𝟨𝟫ˢʰᵘˣ, …) collapses to the
same canonical form before matching. Patterns are confusable-aware globs
(``*``/``?``/``[...]`` supported).

Both defaults ship as *editable per-book settings*: the whole-line list defaults
to ``twkan`` plus twkan's page-break notice, its 台灣小說網 banner and
novels.com.tw's watermark line and suduguu's banners,
and the substring list to ``69shux.com`` (also with twkan's trailing ``閱讀``),
uukanshu's ``.\\nＣＯＭ`` remnant and ixdzs's ``新笔趣阁``; CJK patterns come in
both scripts.
Users add site-specific markers to either list (one glob per line, ``#`` for
comments) through the Modules settings dialog; clearing a list disables that
strategy. When a book has no stored settings, the schema defaults apply; a book
whose lists were saved keeps them, so new defaults don't reach it.

It is on for every book (``default_enabled``) unless disabled per book, so
other sites' markers belong here too. Like all transform hooks it is idempotent: a
delete-matched line is gone (can't re-match), and an excised line no longer
contains the marker skeleton (can't re-excise). It runs at source ingest only —
enabling it does not retroactively rewrite already-stored chapters.
"""
import json
import re
import unicodedata

from .base import TranslationModule

# Reuse the CLI's confusable-skeleton + glob helpers verbatim so this module's
# matching is, by construction, identical to running
# ``strip_queue_confusable_lines.py``. (Pinned by tests/test_twkan_import_chain.py.)
from strip_queue_confusable_lines import (
    build_matcher,
    glob_to_regex,
    load_confusables,
    make_skeletonizer,
)

# Built-in exemplar patterns, exposed as the editable settings defaults.
# Trad→Simp runs before this module (registry order), so a book that converts
# reaches it in Simplified and one that doesn't in Traditional: CJK patterns
# come in both forms. The skeleton folds Latin/digit lookalikes, not scripts.
_DEFAULT_LINE_PATTERNS = "\n".join([
    "twkan",
    "# twkan page-break notice inside a merged chapter",
    "這章沒有結束*下一頁*",
    "这章没有结束*下一页*",
    "# twkan's banner names the site in plain text even when the domain is in",
    "# lookalike letters the skeleton can't fold (էաҟąղ.çօʍ — book 182 ch7)",
    "台灣小說網",
    "台湾小说网",
    "# TWKAN banners surviving domain removal (book 242)",
    "【默唸三遍網址*最好幫我分享到Facebook哦】",
    "【默念三遍网址*最好帮我分享到Facebook哦】",
    "【章節開始的時候讓你默唸三遍*分享臉書可能有驚喜哦】",
    "【章节开始的时候让你默念三遍*分享脸书可能有惊喜哦】",
    "【如果您喜歡本小說*分享到臉書Facebook，作者感激不盡。】",
    "【如果您喜欢本小说*分享到脸书Facebook，作者感激不尽。】",
    "請記住本書首發域名：。_",
    "请记住本书首发域名：。_",
    "中文域名一鍵直達",
    "中文域名一键直达",
    "# novels.com.tw watermark line",
    "繁體小說網首發",
    "繁体小说网首发",
    "# suduguu / sudugu520 / deqixs banners, their domain already lost to literal",
    "# question marks (book 153). `[?]` is a real ?; never match a bare run of",
    "# them, dialogue has those (「……？？？？？」)",
    "本書首發*提供給你無錯章節，無亂序章節的閱讀體驗",
    "本书首发*提供给你无错章节，无乱序章节的阅读体验",
    "寫到這裡我希望讀者記一下我們域名*[?][?][?]",
    "写到这里我希望读者记一下我们域名*[?][?][?]",
    "（*[?][?][?][?]*網站，）",
    "（*[?][?][?][?]*网站，）",
])
_DEFAULT_SUBSTRING_PATTERNS = "\n".join([
    "69shux.com",
    "# twkan appends 閱讀 after the marker: …。𝟨𝟫𝙨𝙝𝙪𝙭.𝙘𝙤𝙢閱讀",
    "69shux.com閱讀",
    "69shux.com阅读",
    "# uukanshu: a literal backslash-n, then a lookalike COM (…。.\\nＣＯＭ)",
    ".\\ncom",
    "# ixdzs.tw: the site name glued onto a sentence (…最离谱的。新笔趣阁)",
    "新筆趣閣",
    "新笔趣阁",
    "# twkan: the page's ad-slot script call glued onto a line (…忙碌着。loadAdv(11,0);)",
    "# (book 203). `?` per digit, never `*`: a greedy run would eat to the line's last `;`",
    "# …sometimes still inside its tag (book 147): longest forms first",
    "<script>loadAdv(??,?);</script>",
    "<script>loadAdv(?,?);</script>",
    "loadAdv(??,?);",
    "loadAdv(?,?);",
    "loadAdv(??,?)",
    "loadAdv(?,?)",
    "# suduguu: an arrow and a domain lost to literal question marks (book 153)",
    "→[?][?][?][?][?][?][?][?][?][?].[?][?][?][?][?][?]",
])


# --------------------------------------------------------------------------- #
# Lazily-built skeletonizer + compiled-matcher caches. Building the skeletonizer
# loads the (cached) confusables table, which we don't want at import time.
# --------------------------------------------------------------------------- #
_skeleton = None
_line_matcher_cache = {}   # pattern -> predicate(line)->bool
_substr_regex_cache = {}   # pattern -> compiled regex over the skeleton (or None)


def _get_skeleton():
    global _skeleton
    if _skeleton is None:
        try:
            _skeleton = make_skeletonizer(load_confusables())
        except Exception as e:
            # No bundled confusables_skeleton.json AND the unicode.org fetch
            # failed. This module is default-on and runs inside chapter/queue
            # ingest — degrade to a no-op skeleton (patterns still match
            # literally, just not confusable-aware) instead of failing the
            # whole ingest. Ship confusables_skeleton.json with the deploy to
            # avoid the fetch entirely.
            print(f"[twkan] confusables table unavailable ({e}); "
                  f"matching without confusable folding")
            _skeleton = lambda s: s
    return _skeleton


def _line_matcher(pattern):
    """Confusable-aware substring predicate for the whole-line-delete strategy."""
    m = _line_matcher_cache.get(pattern)
    if m is None:
        # whole_line=False -> substring glob (a line "…twkan.com…" matches "twkan").
        m, _ = build_matcher(pattern, _get_skeleton(), whole_line=False)
        _line_matcher_cache[pattern] = m
    return m


def _substr_regex(pattern):
    """Regex (over the skeleton) locating a marker span for inline excision.

    Returns ``None`` for patterns too short to excise safely (guards against an
    over-broad user pattern nuking real text): the skeletonized pattern, minus
    glob metacharacters, must be at least two characters.

    A *single* character is allowed through only when it is a Unicode symbol
    (category ``S*`` — ``→``, ``✌``, ``❻``, ``₮``). Symbols never carry meaning
    in ordinary prose the way a lone letter, digit or punctuation mark does, so
    excising one cannot silently eat real text. Note ``。`` and ``.`` are ``Po``
    (punctuation), not ``S*``, so they stay blocked. Nothing ships with a
    one-character default — this only makes such a pattern *possible* to
    configure per book, and a book whose prose really does use ``→`` (LitRPG
    stat lines: ``HP 50→30``) simply must not add it.
    """
    if pattern in _substr_regex_cache:
        return _substr_regex_cache[pattern]
    skel_pat = _get_skeleton()(pattern)
    literal = skel_pat.replace("*", "").replace("?", "")
    rx = None
    if len(literal) >= 2 or (len(literal) == 1 and unicodedata.category(literal)[0] == "S"):
        rx = re.compile("(?s:" + glob_to_regex(skel_pat) + ")")
    _substr_regex_cache[pattern] = rx
    return rx


def _parse_patterns(raw):
    """Split a textarea setting into a list of patterns (one per non-blank line).

    Lines starting with ``#`` are treated as comments and ignored.
    """
    if not raw:
        return []
    out = []
    for line in str(raw).splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


# --------------------------------------------------------------------------- #
# Inline substring excision
# --------------------------------------------------------------------------- #

def _skeleton_alignment(raw, skel):
    """Map ``raw`` to its concatenated per-character skeleton.

    Returns ``(skel_str, idx_map)`` where ``idx_map[k]`` is the index in ``raw``
    of the character that produced ``skel_str[k]``. Per-character skeletonization
    reproduces the whole-string skeleton for the independent homoglyph runs these
    markers are made of, and gives us the raw span to cut for each match.
    """
    skel_chars = []
    idx_map = []
    for i, ch in enumerate(raw):
        for c in skel(ch):
            skel_chars.append(c)
            idx_map.append(i)
    return "".join(skel_chars), idx_map


def _excise_markers(line, regexes):
    """Remove every span matching any of ``regexes`` from ``line``. Idempotent."""
    if not isinstance(line, str) or not line or not regexes:
        return line
    skel = _get_skeleton()
    skel_str, idx_map = _skeleton_alignment(line, skel)
    remove = set()
    for rx in regexes:
        for m in rx.finditer(skel_str):
            a, b = m.span()
            if b > a:
                # Cut the raw characters spanning the matched skeleton range.
                remove.update(range(idx_map[a], idx_map[b - 1] + 1))
    if not remove:
        return line
    return "".join(c for i, c in enumerate(line) if i not in remove)


# --------------------------------------------------------------------------- #
# Trailing junk (opt-in per book)
# --------------------------------------------------------------------------- #
# twkan serves some books (book 187, 2026-12-01) with a decorated 69shux marker
# glued after the last sentence of ~2 lines in 3: "…九月初十。ıllıllı ❻➈รⒽ𝓤x.¢𝔬𝔪
# ıllıllı", "…说出来。♡👽 ➅➈𝐒Ħ𝔲Ⓧ.ᑕ𝓸ᗰ 🍬🍬", sometimes before a closing 」. The
# glyphs (Thai ร, Hebrew א, ᑕ, ᗰ, 丂, 匚, 乂…) are outside the confusables table, so
# no pattern can match them. What they share is position: nothing Chinese comes
# after them. This strips such a tail, keeping the sentence's own end punctuation
# and closing quotes. Off by default — a book whose prose ends lines in emoji or
# kaomoji must not turn it on.

def _is_ideograph(ch):
    return "㐀" <= ch <= "鿿" or "豈" <= ch <= "﫿"


_CJK_PUNCT = set("，。！？、：；「」『』“”‘’（）《》【】…—～·〈〉〔〕")
_SENTENCE_END = set("。！？…—～~，、：；")
_CLOSERS = set("」』”’）》】")


def _is_real_cjk(line, i):
    """An ideograph that sits in Chinese text. Lookalike glyphs inside a marker
    (丂 for s, 匚 for c, 乂 for x) have no Chinese neighbour on either side."""
    if not _is_ideograph(line[i]):
        return False
    for j in (i - 1, i + 1):
        if 0 <= j < len(line) and (_is_ideograph(line[j]) or line[j] in _CJK_PUNCT):
            return True
    return False


def _junk_count(s):
    """Characters that are neither ASCII, whitespace, Chinese punctuation nor
    fullwidth ASCII (ＩＤ：１２３ is real text)."""
    return sum(1 for ch in s
               if ord(ch) > 127 and not ch.isspace() and ch not in _CJK_PUNCT
               and ch != "﻿" and not ("！" <= ch <= "～"))


def _drop_inner_markers(line):
    """Remove every non-Chinese run carrying 4+ junk glyphs, wherever it sits —
    a marker can be spliced mid-paragraph (…慎学。▀▄▀▄ ➅９𝔰ʰยx.𝕔𝐎ϻ ▄▀▄▀若是…)."""
    out, run = [], []

    def flush():
        if run and _junk_count("".join(run)) < 4:
            out.extend(run)
        run.clear()

    for i, ch in enumerate(line):
        # · doesn't end a run (decorations like (¯`·.¸¸.·´¯) are full of it), but
        # _junk_count never counts it, so 约翰·史密斯 is never touched.
        if _is_real_cjk(line, i) or (ch in _CJK_PUNCT and ch != "·"):
            flush()
            out.append(ch)
        else:
            run.append(ch)
    flush()
    return "".join(out)


def strip_trailing_junk(line):
    """Drop decorated markers from a line: any non-Chinese run of 4+ junk glyphs,
    and a non-Chinese tail of 2+ junk glyphs after the last Chinese text.

    Returns the cleaned line, the line unchanged, or ``None`` for a line that is
    nothing but a marker (no Chinese at all and 4+ glyphs). Idempotent.
    """
    if not isinstance(line, str) or not line.strip():
        return line
    if not any(_is_real_cjk(line, i) for i in range(len(line))):
        return None if _junk_count(line) >= 4 else line
    line = _drop_inner_markers(line)
    last = next((i for i in range(len(line) - 1, -1, -1) if _is_real_cjk(line, i)), None)
    if last is None:
        return None if _junk_count(line) >= 4 else line
    head_end = last + 1
    while head_end < len(line) and line[head_end] in _SENTENCE_END:
        head_end += 1
    rest = line[head_end:]
    closer_start = len(rest)
    while closer_start > 0 and (rest[closer_start - 1] in _CLOSERS or rest[closer_start - 1].isspace()):
        closer_start -= 1
    middle, closers = rest[:closer_start], rest[closer_start:]
    if _junk_count(middle) < 2:
        return line
    return line[:head_end] + "".join(ch for ch in closers if not ch.isspace())


# TWKAN sometimes omits a newline before the next indented paragraph. Keep
# the indent with its paragraph so removing a banner leaves prose untouched.
_JOINED_PARAGRAPH = re.compile(r"(?<=\S)(?=[\u2003\u3000]{2})")
_TWKAN_SITE_PATTERNS = ("twkan", "台灣小說網", "台湾小说网")


def _remove_joined_banner(line, line_matchers):
    """Only the configured TWKAN site rules can treat an indent as a newline."""
    parts = _JOINED_PARAGRAPH.split(line)
    if len(parts) == 1:
        return None
    # _line_matcher caches one predicate per pattern. Custom whole-line
    # rules still apply to the entire original line, even across indents.
    site = [_line_matcher(p) for p in _TWKAN_SITE_PATTERNS if _line_matcher(p) in line_matchers]
    if not site or any(m(line) for m in line_matchers if m not in site):
        return None
    kept = "".join(part for part in parts if not any(m(part) for m in site))
    return kept if kept.strip() else None


def _process_line(line, line_matchers, substr_regexes, trailing=False):
    """Return the cleaned line, or ``None`` to drop it (whole-line ad)."""
    if not isinstance(line, str):
        return line
    if any(m(line) for m in line_matchers):
        line = _remove_joined_banner(line, line_matchers)
        if line is None:
            return None
    line = _excise_markers(line, substr_regexes)
    if trailing:
        line = strip_trailing_junk(line)
    return line


# Some TWKAN exports have already lost the domain at the first full stop.
# Match the literal Cyrillic М before skeleton folding can conflate it with
# Latin M or "rn". Bare 閱讀 before ordinary prose is ambiguous, so keep it.
_OPENING_READING = re.compile(r"(?:閱讀|阅读)(?:М|(?=\s*$|[」』】”]))")


def _process_list(lines, line_matchers, substr_regexes, trailing=False, opening=False):
    out = []
    for l in lines:
        r = _process_line(l, line_matchers, substr_regexes, trailing)
        if r is not None:
            if opening and isinstance(r, str) and "。" in r:
                opening = False
                start = r.index("。") + 1
                marker = _OPENING_READING.match(r, start)
                if marker:
                    r = r[:start] + r[marker.end():]
            out.append(r)
    return out


def strip_ad_lines(content, line_matchers, substr_regexes, trailing=False, opening=False):
    """Apply both strategies to a content blob, preserving its shape.

    Accepts a list of lines, a JSON-serialized list string, or a newline-joined
    string, and returns the same shape. Returns the original object unchanged
    when nothing was rewritten (so callers can cheaply detect no-ops).
    """
    if isinstance(content, list):
        new = _process_list(content, line_matchers, substr_regexes, trailing, opening)
        return new if new != content else content

    if isinstance(content, str):
        try:
            data = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            data = None
        if isinstance(data, list):
            new = _process_list(data, line_matchers, substr_regexes, trailing, opening)
            return json.dumps(new, ensure_ascii=False) if new != data else content
        parts = content.split("\n")
        new = _process_list(parts, line_matchers, substr_regexes, trailing, opening)
        return "\n".join(new) if new != parts else content

    return content


class TwkanModule(TranslationModule):
    id = "twkan"
    default_enabled = True
    name = "Site Ad Stripper"
    description = ("Strip obfuscated source-site ad spam from source text "
                  "(confusable-aware). Whole-line ads are deleted; inline ad "
                  "markers spliced into real sentences are excised in place. "
                  "Defaults cover twkan.com / 69shux.com; add site-specific "
                  "patterns per book. Defaults also cover uukanshu and "
                  "novels.com.tw leftovers.")
    auto_url_patterns = ["twkan.com"]

    settings_schema = [
        {"key": "line_delete_patterns", "type": "textarea",
         "default": _DEFAULT_LINE_PATTERNS,
         "label": "Whole-line ad patterns (one per line)",
         "help": ("Confusable-aware glob patterns. Any source line whose text "
                  "matches one is deleted entirely. For twkan, 台灣小說網 and "
                  "台湾小说网, a new double em-space or ideographic indent also "
                  "starts a separate line. Lines starting with # are comments. Clear to "
                  "disable. Defaults: twkan, twkan's page-break notice and "
                  "台灣小說網 banner, novels.com.tw's watermark, suduguu's banners.")},
        {"key": "substring_patterns", "type": "textarea",
         "default": _DEFAULT_SUBSTRING_PATTERNS,
         "label": "Inline ad markers to excise (one per line)",
         "help": ("Confusable-aware glob patterns. Each match is cut out in "
                  "place, keeping the rest of the line — use for markers spliced "
                  "into real sentences. Lines starting with # are comments. "
                  "Clear to disable. Defaults: 69shux.com (with twkan's "
                  "trailing 閱讀), uukanshu's .\\nCOM remnant, ixdzs's "
                  "新笔趣阁.")},
        {"key": "strip_opening_reading", "type": "bool", "default": False,
         "label": "Strip TWKAN reading marker after the first 。",
         "help": ("For chapters with a stray 閱讀 or 阅读 after the first 。, "
                  "optionally followed by Cyrillic М. Bare markers are removed "
                  "only at line end or before a closing quote or bracket.")},
        {"key": "strip_trailing_junk", "type": "bool", "default": False,
         "label": "Strip decorated markers after a line's last Chinese text",
         "help": ("For books whose raws end lines with an emoji-wrapped site "
                  "marker in glyphs no pattern can match (…。♡👽 ➅➈𝐒Ħ𝔲Ⓧ.ᑕ𝓸ᗰ 🍬🍬). "
                  "Removes any non-Chinese tail of 2+ symbols after the last "
                  "Chinese text, keeping the closing punctuation and quotes, and "
                  "drops lines that are only such a marker. Leave off for books "
                  "whose prose ends lines in emoji or kaomoji.")},
    ]

    def _matchers(self, ctx):
        """Resolve patterns and optional filters for this book."""
        settings = self.resolve_settings((ctx.get("module_settings") or {}).get(self.id))
        line_matchers = [_line_matcher(p)
                         for p in _parse_patterns(settings.get("line_delete_patterns"))]
        substr_regexes = [rx for rx in
                          (_substr_regex(p)
                           for p in _parse_patterns(settings.get("substring_patterns")))
                          if rx is not None]
        return (line_matchers, substr_regexes, bool(settings.get("strip_trailing_junk")),
                bool(settings.get("strip_opening_reading")))

    def transform_source_lines(self, content, ctx):
        line_matchers, substr_regexes, trailing, opening = self._matchers(ctx)
        if not line_matchers and not substr_regexes and not trailing and not opening:
            return content
        return strip_ad_lines(content, line_matchers, substr_regexes, trailing, opening)
