#!/usr/bin/env python3
"""Find and repair sentences split across two paragraphs.

The translator sometimes breaks one sentence into two paragraphs right after a
quotation, so a paragraph ends on a closing quote and the next one carries on
the same sentence, starting lowercase:

    "Hurry up! The white dragon is too strong!"

    the long-faced Heavenly King shouted.

It isn't only speech tags. Quoted terms split the same way
(`With a "thump,"` / `the shell closed…`).

It isn't only dialogue either. A narration sentence breaks the same way,
mid-clause, with no punctuation at all, or on a comma:

    Just as Xiang Wuji thought he was about to leave,

    the mechanical voice sounded once again.

DETECTION (no model). A non-blank line whose ending is one of the `--ends`
kinds, ignoring trailing footnote markers like [2]:
  quote  a closing quote (" ” ' ’ 」 』). The default, and the 2026-12-03 sweep.
  word   a letter or digit: no punctuation at all.
  comma  a comma (, ，).
Its next non-blank line must start with a lowercase ASCII letter.

One more kind looks at both lines, for one speech cut into two quotations:

    "At this stage,"

    "a martial artist's ability to recover improves dramatically."

  speech a comma inside a closing quote, then a line that opens a new
         quotation (any case: `"In that battle," / "Lin Yuan faced…"`); or a
         letter or digit inside it, then a quotation opening in lowercase
         (capitals there are chat spam and stat blocks).

Endings on — or … are deliberately not kinds: those are mostly suspense breaks
carried over from the source ("Then—" / "who has decreed…"). A chapter's line 0 that
reads as a heading is never a candidate. Markdown structure (table
rows, headings, list items, blockquotes, ⟦…⟧ sentinel lines, images, code
fences) is never a candidate on either side. A chain such as A / B / C, where B
also ends on a selected kind, becomes one candidate.

REPAIR (model). Each candidate gets one of three actions:
  merge  the parts are one paragraph; the model returns it rebuilt.
         It may change punctuation at the junction, capitalisation and clause
         order, so `"…" / the two said.` can become `The two said, "…"`.
  keep   the next line is genuinely separate (an author's PS, an emoticon,
         a list entry, verse laid out line by line…).
  flag   it is a continuation, but joining alone won't fix it (e.g. a verb with
         no subject: words were lost). Left for a human.
A merge is accepted only if it is LOSSLESS. It needs the same words as the
parts in any order (case and punctuation ignored), the same footnote markers,
the same ⟦…⟧ sentinels and the same number of double-quote marks (less the
closing and opening mark at each `speech` junction), all on one line. A merge that fails this is recorded as `rejected`, never applied.

APPLY. The model only sees the lines it was given; nothing else in the chapter
changes. Every write is also logged (old and new content) to
`<proposals>.undo.jsonl`, and `undo` restores each logged chapter whose
content is still what apply wrote. Each chapter is compare-and-set against the content hash recorded at
scan time, so a chapter retranslated or edited since then is skipped as
`stale` (re-scan it). Before writing, the old content is stored as a `manual`
chapter revision (restorable from the editor's History panel). The book's
ebooks are marked stale (soft invalidation). Footnotes are anchored by text,
not by line index, so removing the blank separator between the halves is safe.

Usage:
    python3 fix_split_dialogue.py scan --all --out /tmp/cands.jsonl
    python3 fix_split_dialogue.py scan --book 29 --book 115 --out cands.jsonl
    python3 fix_split_dialogue.py scan --all --ends quote,word,comma --out cands.jsonl
    python3 fix_split_dialogue.py scan --book 249 --ends quote,word,comma,speech --out cands.jsonl
    python3 fix_split_dialogue.py propose --in cands.jsonl --out props.jsonl \\
        [--model claudecode:claude-opus-5-5] [--workers 4] [--limit N]
    python3 fix_split_dialogue.py report --in props.jsonl [--show flag,rejected]
    python3 fix_split_dialogue.py apply --in props.jsonl            # dry run, diffs
    python3 fix_split_dialogue.py apply --in props.jsonl --apply
    python3 fix_split_dialogue.py undo --log props.jsonl.undo.jsonl [--apply]

`propose` is resumable: chapters already in --out (other than errored ones) are
skipped, so re-running the same command continues where it stopped.
"""

import argparse
import collections
import hashlib
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

DEFAULT_MODEL = "claudecode:claude-opus-5-5"

# ---------------------------------------------------------------------------
# Detection (pure)
# ---------------------------------------------------------------------------

CLOSE_QUOTES = "\"”'’」』"
QUOTE_END_RE = re.compile(r"[" + re.escape(CLOSE_QUOTES) + r"](?:\[\d+\])*\s*$")
TRAILING_MARKERS_RE = re.compile(r"(?:\[\d+\])*\s*$")
OPEN_QUOTES = "\"“「『'‘"
# `…stage,"` then `"a martial…`: one quotation closed and reopened mid-sentence.
_CLOSE = r"([" + re.escape(CLOSE_QUOTES) + r"])(?:\[\d+\])*\s*$"
_OPEN = r"^\s*([" + re.escape(OPEN_QUOTES) + r"])\s*"
SPEECH_COMMA_END_RE = re.compile(r"[,，](?:\[\d+\])*" + _CLOSE)
SPEECH_WORD_END_RE = re.compile(r"[^\W_](?:\[\d+\])*" + _CLOSE)
SPEECH_START_RE = re.compile(_OPEN + r"[^\W_]")
SPEECH_LOWER_START_RE = re.compile(_OPEN + r"[a-z]")
END_KINDS = ("quote", "word", "comma", "speech")


def ending_kind(line):
    """'quote', 'word', 'comma' or None for how a line ends (footnote markers
    and trailing space ignored)."""
    if QUOTE_END_RE.search(line):
        return "quote"
    body = TRAILING_MARKERS_RE.sub("", line.rstrip())
    if not body:
        return None
    last = body[-1]
    if last.isalnum():
        return "word"
    if last in ",，":
        return "comma"
    return None


STARTS_LOWER_RE = re.compile(r"^\s*[a-z]")


def speech_junction(la, lb):
    """(closing mark, opening mark) if `la` closes a quotation mid-sentence and
    `lb` reopens it, else None."""
    for end_re, start_re in ((SPEECH_COMMA_END_RE, SPEECH_START_RE),
                             (SPEECH_WORD_END_RE, SPEECH_LOWER_START_RE)):
        end, start = end_re.search(la), start_re.match(lb)
        if end and start:
            return end.group(1), start.group(1)
    return None


def split_kind(la, lb):
    """Which END_KINDS kind of split sits between two prose lines, or None."""
    if STARTS_LOWER_RE.match(lb):
        return ending_kind(la)
    return "speech" if speech_junction(la, lb) else None


# Lines that are Markdown structure, not prose paragraphs.
STRUCTURAL_RE = re.compile(r"^\s*(?:\||#{1,6}\s|>|[-*+]\s|\d+[.)]\s|⟦|!\[|```|~~~)")


def _is_prose(line):
    return isinstance(line, str) and line.strip() and not STRUCTURAL_RE.match(line)


def _is_heading(idx, line):
    if idx != 0:
        return False
    from footnotes import is_heading_line
    return is_heading_line(line)


def find_split_runs(lines, ends=("quote",)):
    """Return runs of line indices, e.g. [[12, 14], [30, 32, 34]].

    Each run is a sequence of non-blank lines where every line but the last
    is split from the next by one of the `ends` kinds (see split_kind). Only blank lines may sit between members of a run.
    """
    ends = set(ends)
    nonblank = [i for i, l in enumerate(lines) if isinstance(l, str) and l.strip()]
    runs = []
    current = None
    for k in range(len(nonblank) - 1):
        a, b = nonblank[k], nonblank[k + 1]
        la, lb = lines[a], lines[b]
        is_split = (_is_prose(la) and _is_prose(lb)
                    and split_kind(la, lb) in ends
                    and not _is_heading(a, la))
        if is_split:
            if current and current[-1] == a:
                current.append(b)
            else:
                current = [a, b]
                runs.append(current)
        else:
            current = None
    return runs


def _nonblank_neighbours(lines, idx, direction, count):
    out = []
    i = idx + direction
    while 0 <= i < len(lines) and len(out) < count:
        if isinstance(lines[i], str) and lines[i].strip():
            out.append(lines[i])
        i += direction
    return out[::-1] if direction < 0 else out


def source_hint(src_lines, tr_lines, run, window=5, cap=400):
    """Best-effort source text for a run. Returns (lines, exact).

    Translated lines rarely align 1:1 with the source (only ~15% of affected
    chapters do), so outside the aligned cases this is the source region at the
    same relative position. It is context for the model, not an anchor.
    """
    src_lines = [s for s in (src_lines or []) if isinstance(s, str)]
    if not src_lines:
        return [], False
    if len(src_lines) == len(tr_lines):
        picked = [src_lines[i] for i in range(run[0], run[-1] + 1) if src_lines[i].strip()]
        return [s[:cap] for s in picked], True
    s_nb = [s for s in src_lines if s.strip()]
    t_nb = [i for i, t in enumerate(tr_lines) if isinstance(t, str) and t.strip()]
    if not s_nb or not t_nb:
        return [], False
    pos = t_nb.index(run[0]) if run[0] in t_nb else 0
    if len(s_nb) == len(t_nb):
        lo, hi = pos, pos + len(run)
        return [s[:cap] for s in s_nb[lo:hi]], True
    centre = round(pos / len(t_nb) * len(s_nb))
    lo, hi = max(0, centre - window), min(len(s_nb), centre + window + 1)
    return [s[:cap] for s in s_nb[lo:hi]], False


def content_sha(raw):
    return hashlib.sha1((raw or "").encode("utf-8")).hexdigest()


def _decode_lines(raw):
    if raw is None:
        return []
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else str(raw).split("\n")
    except (json.JSONDecodeError, TypeError):
        return str(raw).split("\n")


def candidates_for_chapter(row, ends=("quote",)):
    """Build candidate records for one chapter row (dict with id, book_id,
    chapter_number, translated_content, untranslated_content)."""
    raw = row["translated_content"]
    lines = _decode_lines(raw)
    runs = find_split_runs(lines, ends)
    if not runs:
        return []
    src = _decode_lines(row.get("untranslated_content"))
    sha = content_sha(raw)
    out = []
    for run in runs:
        hint, exact = source_hint(src, lines, run)
        out.append({
            "key": f"{row['book_id']}:{row['chapter_number']}:{run[0]}",
            "book_id": row["book_id"],
            "chapter_id": row["id"],
            "chapter_number": row["chapter_number"],
            "content_sha": sha,
            "lines": run,
            "parts": [lines[i] for i in run],
            "ends": [split_kind(lines[a], lines[b]) for a, b in zip(run, run[1:])],
            "before": _nonblank_neighbours(lines, run[0], -1, 2),
            "after": _nonblank_neighbours(lines, run[-1], +1, 2),
            "source": hint,
            "source_exact": exact,
        })
    return out


# ---------------------------------------------------------------------------
# Validation (pure)
# ---------------------------------------------------------------------------

MARKER_RE = re.compile(r"\[\d+\]")
SENTINEL_RE = re.compile(r"⟦[^⟧]*⟧")
WORD_RE = re.compile(r"\w+")
DQUOTE_CHARS = "\"“”「」『』"


def _word_bag(text):
    return collections.Counter(w.lower() for w in WORD_RE.findall(text))


def validate_merge(parts, text):
    """Return None if `text` is a lossless rebuild of `parts`, else a reason."""
    if not isinstance(text, str) or not text.strip():
        return "empty text"
    if "\n" in text:
        return "multi-line text"
    joined = " ".join(parts)
    if collections.Counter(MARKER_RE.findall(joined)) != collections.Counter(MARKER_RE.findall(text)):
        return "footnote markers changed"
    if collections.Counter(SENTINEL_RE.findall(joined)) != collections.Counter(SENTINEL_RE.findall(text)):
        return "sentinels changed"
    # Rejoining one speech removes the closing and opening mark at the junction.
    dropped = sum(mark in DQUOTE_CHARS for a, b in zip(parts, parts[1:])
                  for mark in speech_junction(a, b) or ())
    if (sum(joined.count(c) for c in DQUOTE_CHARS) - dropped
            != sum(text.count(c) for c in DQUOTE_CHARS)):
        return "quote marks changed"
    before, after = _word_bag(joined), _word_bag(text)
    if before != after:
        lost = list((before - after).elements())[:6]
        added = list((after - before).elements())[:6]
        return f"words changed (lost {lost}, added {added})"
    return None


def splice(lines, merges):
    """Apply [(run, text), ...] to a copy of `lines`, highest run first."""
    new = list(lines)
    for run, text in sorted(merges, key=lambda m: m[0][0], reverse=True):
        new[run[0]:run[-1] + 1] = [text]
    return new


# ---------------------------------------------------------------------------
# Model step
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You repair one formatting defect in English translations of web novels: a sentence was broken across two paragraphs. One paragraph stops mid-sentence (on a closing quote, on a comma, or with no punctuation at all) and the next paragraph continues the same sentence, usually starting with a lowercase letter. Sometimes both paragraphs are quotations: one speech was closed mid-sentence and reopened, and the second may then start with a capital ("I", a name).

For each numbered item, choose an action:
- "merge": the parts belong to one paragraph. Return the rebuilt paragraph in "text".
- "keep": the second part is genuinely separate and must stay its own paragraph (an author's note or "ps:", an emoticon, a watermark, a username, a list or quiz entry such as "b) rational", verse or lyrics laid out line by line, a chat log or forum post...). Two quotations by different speakers, one cutting in on or finishing the other's sentence, are also "keep", as are separate quoted terms or list entries.
- "flag": it is a continuation, but joining cannot fix it, e.g. words seem to be missing (a verb with no subject), or the parts don't fit together. Say why in "reason".

Rules for "text":
- Use every word of the parts exactly as written. Add no words, drop no words, change no spelling. You may change punctuation at the junction, change capitalisation, and reorder clauses.
- Make the smallest change that gives correct English:
    "Wait!" + "he shouted." -> "Wait!" he shouted.
    "All right." + "he said." -> "All right," he said.
    With a "thump," + "the shell closed." -> With a "thump," the shell closed.
    Just as he thought he was about to leave, + the voice sounded again. -> Just as he thought he was about to leave, the voice sounded again.
    The sight of it + left everyone frozen. -> The sight of it left everyone frozen.
- When both parts are quotations and one speaker is carrying on the same sentence, make them a single quotation: remove the closing mark of the first and the opening mark of the second.
    "At this stage," + "a martial artist's ability to recover improves dramatically." -> "At this stage, a martial artist's ability to recover improves dramatically."
- You may instead put the speaker first when it reads better, for example when it introduces a long or multi-sentence quote:
    "This is worlds apart from what you were before. You need to appreciate it." + "the two said."
    -> The two said, "This is worlds apart from what you were before. You need to appreciate it."
- Keep footnote markers such as [2] attached to the same word, keep any ⟦...⟧ markers verbatim, and keep every quotation mark other than a pair removed by the rule above.
- Fix nothing else in the text.

The surrounding paragraphs and the source text are context only. The source is the Chinese/Korean/Japanese/Russian original; when marked approximate, it is only the region near the passage. Never edit the context.

Reply with JSON only:
{"items": [{"id": 1, "action": "merge", "text": "...", "reason": "short reason"}]}"""


def build_user_message(cands):
    blocks = []
    for n, c in enumerate(cands, 1):
        parts = "\n".join(f"  P{i}: {p}" for i, p in enumerate(c["parts"], 1))
        before = "\n".join(f"  {b}" for b in c["before"]) or "  (start of chapter)"
        after = "\n".join(f"  {a}" for a in c["after"]) or "  (end of chapter)"
        src_label = "Source" if c["source_exact"] else "Source (approximate region)"
        src = "\n".join(f"  {s}" for s in c["source"]) or "  (none)"
        blocks.append(
            f"### Item {n}\nBefore:\n{before}\nPARTS TO REPAIR:\n{parts}\n"
            f"After:\n{after}\n{src_label}:\n{src}")
    return "\n\n".join(blocks)


def _parse_reply(content):
    from pronoun_repair import parse_last_json_object
    return parse_last_json_object(content)


_thread_local = threading.local()


def _client(spec):
    if getattr(_thread_local, "spec", None) != spec:
        from config import TranslationConfig
        _thread_local.client = TranslationConfig().get_client(spec)
        _thread_local.spec = spec
    return _thread_local.client


def review_chapter(cands, spec, retries=2):
    """Ask the model about one chapter's candidates. Returns the chapter
    record written to the proposals file."""
    head = cands[0]
    record = {
        "book_id": head["book_id"], "chapter_id": head["chapter_id"],
        "chapter_number": head["chapter_number"], "content_sha": head["content_sha"],
        "model": spec, "items": [],
    }
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_message(cands)},
    ]
    last_err = None
    for _ in range(retries + 1):
        try:
            provider, model = _client(spec)
            response = provider.chat_completion(messages=messages, model=model,
                                                response_format={"type": "json_object"})
            data = _parse_reply(provider.get_response_content(response) or "")
            answers = {int(a.get("id")): a for a in data.get("items", []) if isinstance(a, dict)}
            break
        except Exception as e:  # provider error or unparseable reply: retry
            last_err = e
    else:
        record["error"] = f"{type(last_err).__name__}: {str(last_err)[:300]}"
        return record

    for n, c in enumerate(cands, 1):
        a = answers.get(n, {})
        action = a.get("action")
        item = dict(c, action=action, text=a.get("text", ""), reason=a.get("reason", ""))
        if action == "merge":
            problem = validate_merge(c["parts"], item["text"])
            item["status"] = "rejected" if problem else "ok"
            if problem:
                item["problem"] = problem
        elif action in ("keep", "flag"):
            item["status"] = action
        else:
            item["status"] = "rejected"
            item["problem"] = "no answer" if not a else f"unknown action {action!r}"
        record["items"].append(item)
    return record


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _db(strict=False):
    from config import TranslationConfig
    from db import DatabaseManager
    from logger import Logger
    config = TranslationConfig()
    return DatabaseManager(config, Logger(config), strict_writes=strict)


def _read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def cmd_scan(args):
    ends = tuple(e.strip() for e in args.ends.split(",") if e.strip())
    bad = [e for e in ends if e not in END_KINDS]
    if bad:
        sys.exit(f"unknown --ends kind(s): {bad}; choose from {END_KINDS}")
    db = _db()
    with db._conn(dict_rows=True) as conn:
        cur = conn.cursor()
        if args.all:
            cur.execute("SELECT DISTINCT book_id FROM chapters ORDER BY book_id")
            books = [r["book_id"] for r in cur.fetchall()]
        else:
            books = args.book
    total = 0
    per_book = collections.Counter()
    with open(args.out, "w", encoding="utf-8") as out:
        for b in books:
            with db._conn(dict_rows=True) as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT id, book_id, chapter_number, translated_content, untranslated_content "
                    "FROM chapters WHERE book_id = ? AND translated_content IS NOT NULL "
                    "ORDER BY chapter_number", (b,))
                rows = [dict(r) for r in cur.fetchall()]
            for row in rows:
                for c in candidates_for_chapter(row, ends):
                    out.write(json.dumps(c, ensure_ascii=False) + "\n")
                    total += 1
                    per_book[b] += 1
    print(f"{total} candidate(s) in {len(per_book)} book(s) -> {args.out}")
    for b, n in per_book.most_common():
        print(f"  book {b}: {n}")


def cmd_propose(args):
    cands = _read_jsonl(args.inp)
    by_chapter = collections.OrderedDict()
    for c in cands:
        by_chapter.setdefault((c["book_id"], c["chapter_number"]), []).append(c)

    done = set()
    try:
        for rec in _read_jsonl(args.out):
            if "error" not in rec:
                done.add((rec["book_id"], rec["chapter_number"]))
    except FileNotFoundError:
        pass
    todo = [(k, v) for k, v in by_chapter.items() if k not in done]
    if args.limit:
        todo = todo[:args.limit]
    print(f"{len(by_chapter)} chapter(s), {len(done)} already done, {len(todo)} to review "
          f"with {args.model} ({args.workers} worker(s))", flush=True)

    lock = threading.Lock()
    tally = collections.Counter()
    with open(args.out, "a", encoding="utf-8") as out, \
            ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(review_chapter, v, args.model): k for k, v in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            rec = fut.result()
            with lock:
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                out.flush()
            if "error" in rec:
                tally["chapter errors"] += 1
            for it in rec["items"]:
                tally[it["status"]] += 1
            b, n = futures[fut]
            note = rec.get("error") or ", ".join(it["status"] for it in rec["items"])
            print(f"[{i}/{len(todo)}] book {b} ch{n}: {note}", flush=True)
    print("Totals:", dict(tally))


def _latest(records):
    """Last record per chapter wins (a retried chapter is appended again)."""
    latest = {}
    for rec in records:
        latest[(rec["book_id"], rec["chapter_number"])] = rec
    return latest


def cmd_report(args):
    latest = _latest(_read_jsonl(args.inp))
    tally = collections.Counter()
    show = set(args.show.split(",")) if args.show else set()
    for (b, n), rec in sorted(latest.items()):
        if "error" in rec:
            tally["chapter errors"] += 1
            if "error" in show:
                print(f"book {b} ch{n}: ERROR {rec['error']}")
        for it in rec["items"]:
            tally[it["status"]] += 1
            if it["status"] in show:
                print(f"--- book {b} ch{n} L{it['lines'][0]} [{it['status']}] "
                      f"{it.get('problem') or it.get('reason', '')}")
                for p in it["parts"]:
                    print(f"    | {p}")
                if it.get("text"):
                    print(f"    > {it['text']}")
    print("Totals:", dict(tally))


def cmd_apply(args):
    latest = _latest(_read_jsonl(args.inp))
    db = _db(strict=True)
    tally = collections.Counter()
    touched_books = set()
    undo_log = open(args.inp + ".undo.jsonl", "a", encoding="utf-8") if args.apply else None
    for (b, n), rec in sorted(latest.items()):
        merges = [(it["lines"], it["text"]) for it in rec.get("items", []) if it["status"] == "ok"]
        if not merges:
            continue
        with db._conn(dict_rows=True) as conn:
            cur = conn.cursor()
            cur.execute("SELECT title, translated_content FROM chapters WHERE id = ?",
                        (rec["chapter_id"],))
            row = cur.fetchone()
        if not row or content_sha(row["translated_content"]) != rec["content_sha"]:
            print(f"book {b} ch{n}: STALE (changed since scan), skipped")
            tally["stale chapters"] += 1
            continue
        old_raw = row["translated_content"]
        old_lines = _decode_lines(old_raw)
        new_lines = splice(old_lines, merges)
        for run, text in merges:
            print(f"--- book {b} ch{n} L{run[0]}")
            for i in run:
                print(f"  - {old_lines[i]}")
            print(f"  + {text}")
        tally["merges"] += len(merges)
        tally["chapters"] += 1
        if not args.apply:
            continue
        db.add_chapter_revision(b, n, row["title"], old_lines, kind="manual")
        new_raw = json.dumps(new_lines, ensure_ascii=False)
        with db._conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE chapters SET translated_content = ? WHERE id = ? AND translated_content = ?",
                (new_raw, rec["chapter_id"], old_raw))
            if cur.rowcount != 1:
                print(f"book {b} ch{n}: changed during apply, skipped")
                tally["stale chapters"] += 1
                continue
        undo_log.write(json.dumps({"book_id": b, "chapter_number": n,
                                   "chapter_id": rec["chapter_id"],
                                   "old": old_raw, "new": new_raw}, ensure_ascii=False) + "\n")
        undo_log.flush()
        touched_books.add(b)
    if undo_log:
        undo_log.close()
    for b in sorted(touched_books):
        db.invalidate_epub_cache(b)
    verb = "Applied" if args.apply else "Would apply (dry run; pass --apply)"
    print(f"{verb}: {dict(tally)}")


def cmd_undo(args):
    db = _db(strict=True)
    tally = collections.Counter()
    touched_books = set()
    for rec in reversed(_read_jsonl(args.log)):
        with db._conn(dict_rows=True) as conn:
            cur = conn.cursor()
            cur.execute("SELECT translated_content FROM chapters WHERE id = ?", (rec["chapter_id"],))
            row = cur.fetchone()
        if not row or row["translated_content"] != rec["new"]:
            print(f"book {rec['book_id']} ch{rec['chapter_number']}: changed since apply, skipped")
            tally["skipped"] += 1
            continue
        tally["restored"] += 1
        if not args.apply:
            continue
        with db._conn() as conn:
            conn.cursor().execute(
                "UPDATE chapters SET translated_content = ? WHERE id = ? AND translated_content = ?",
                (rec["old"], rec["chapter_id"], rec["new"]))
        touched_books.add(rec["book_id"])
    for b in sorted(touched_books):
        db.invalidate_epub_cache(b)
    verb = "Restored" if args.apply else "Would restore (dry run; pass --apply)"
    print(f"{verb}: {dict(tally)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="find candidates (no model)")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--all", action="store_true")
    g.add_argument("--book", type=int, action="append")
    s.add_argument("--out", required=True)
    s.add_argument("--ends", default="quote",
                   help="comma list of line endings to treat as a split: "
                        f"{','.join(END_KINDS)} (default: quote)")
    s.set_defaults(func=cmd_scan)

    p = sub.add_parser("propose", help="ask the model; resumable")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--limit", type=int, help="review at most N chapters this run")
    p.set_defaults(func=cmd_propose)

    r = sub.add_parser("report", help="summarise a proposals file")
    r.add_argument("--in", dest="inp", required=True)
    r.add_argument("--show", help="comma list of statuses to print: ok,keep,flag,rejected,error")
    r.set_defaults(func=cmd_report)

    a = sub.add_parser("apply", help="write accepted merges (dry run by default)")
    a.add_argument("--in", dest="inp", required=True)
    a.add_argument("--apply", action="store_true")
    a.set_defaults(func=cmd_apply)

    u = sub.add_parser("undo", help="restore chapters from an apply's undo log (dry run by default)")
    u.add_argument("--log", required=True)
    u.add_argument("--apply", action="store_true")
    u.set_defaults(func=cmd_undo)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
