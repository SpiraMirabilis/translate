"""Missing-chapter ranges and how to fill them (the Gaps window).

A *range* is a run of chapter numbers we hold neither as a chapter nor in the
queue, between two we do hold. For each source with a TOC (the primary, then
confirmed alternates) the range is placed by finding our neighbours in that
TOC — ch a-1 and ch b+1 — by their stored Chinese heading (or, on the
primary, the number map / the site's own numbering). The source's story
entries between them are what's missing:

- as many entries as free numbers → it **fits**: entry i becomes ch a+i, and
  ``fill_range`` fetches them (``alt_chapters`` tasks in fill mode, chunked)
  and queues each at its number. Nothing is numbered from titles.
- one entry more than free numbers, and a nearby single free number h below
  with our chapters h+1..a-1 reading one ahead of their source titles (book
  28: a 请假条 took ch244, so ch245–250 hold 第244–249章) → a **shift**
  suggestion: renumber h+1..a-1 down by one (``shift_run``), after which the
  range fits. Renumbering changes those chapters' URLs, so it's always the
  admin's click.
- anything else is reported, not guessed at.

A single free number with only notes (请假条) between its neighbours is a
**hole**, not a missing chapter.
"""
import json

from alt_sources import (_entry_number, _from_chapter_marker, _primary_context, is_story_entry, match_key,
                         primary_entry_for, text_lines, tidy_lines, title_mismatch)
from gap_check import FETCH_ERROR, _lines, number_gaps
from scrape_sync import (HELD_TEXT_WINDOW, PRIORITY_GAP, _text_lines, chapter_text_held, entry_url,
                         parse_title_number, url_key)

SHIFT_LOOKBACK = 60        # how far below a range a hole is looked for
SHIFT_MAX_RUN = 100        # the longest run a shift suggestion renumbers
FILL_MIN_CHARS = 50        # a fetched chapter shorter than this is refused


class RepairError(ValueError):
    pass


# ---------------------------------------------------------------------------
# What we hold
# ---------------------------------------------------------------------------

def held_numbers(db, book_id):
    """{n: "saved" | "queued"} for every chapter number we hold."""
    out = {}
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT chapter_number FROM chapters WHERE book_id = ?", (book_id,))
        for (n,) in cur.fetchall():
            if isinstance(n, int):
                out[n] = "saved"
        cur.execute("SELECT chapter_number FROM queue WHERE book_id = ? AND chapter_number IS NOT NULL",
                    (book_id,))
        for (n,) in cur.fetchall():
            if isinstance(n, int):
                out.setdefault(n, "queued")
    return out


def our_heading(db, book_id, n):
    """Chapter n's source heading (第N章 …): the stored source_heading, else a
    heading line at the top of its source, else a queued item's title."""
    from source_heading import is_source_heading
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT source_heading, untranslated_content FROM chapters "
                    "WHERE book_id = ? AND chapter_number = ?", (book_id, n))
        row = cur.fetchone()
        if row:
            if row[0]:
                return str(row[0]).lstrip("#").strip()
            lines = [str(l).strip() for l in _lines(row[1]) if str(l).strip()]
            if lines and is_source_heading(lines[0]):
                return lines[0].lstrip("#").strip()
            return None
        cur.execute("SELECT title FROM queue WHERE book_id = ? AND chapter_number = ? ORDER BY id LIMIT 1",
                    (book_id, n))
        row = cur.fetchone()
    return str(row[0]).strip() if row and row[0] else None


def heading_number(heading):
    if not heading:
        return None
    return parse_title_number(_from_chapter_marker(heading))


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def _sources(db, book_id):
    """[(source row, toc entries, rev map or None)] — the primary first."""
    out = []
    ptoc, _, rev = _primary_context(db, book_id)
    for s in db.list_book_sources(book_id, include_toc=True):
        if s["primary"]:
            if ptoc:
                out.insert(0, (s, ptoc, rev))
        elif s["status"] == "confirmed":
            toc = ((s.get("last_toc") or {}).get("chapters")) or []
            if toc:
                out.append((s, toc, None))
    return out


def _undrifted(toc, i, n, offset):
    """The number map's entry i for our chapter n, or the entry the site itself
    numbers n when the map is a few off. The map counts back from the cursor,
    so a repeated number and a later skip we closed up (book 212: 第890章
    twice, no 第951章) leave everything below one off. Ingest numbers by
    第N章, so that number wins when just one entry has it. Only nearby: a
    wrong pick that close is still caught by `_already_held`. A book with an
    offset is left to the map: the offset often holds for only part of it
    (books 135 and 184), so the site's number proves nothing."""
    if i is None or offset or _entry_number(toc[i]) == n:
        return i
    hits = [k for k, e in enumerate(toc) if _entry_number(e) == n]
    return hits[0] if len(hits) == 1 and abs(hits[0] - i) <= HELD_TEXT_WINDOW else i


def _already_held(db, book_id, n, title, text, offset):
    """Whether a page fetched for chapter n is a chapter we already have: its
    text is compared with our chapters around n, and around the number its own
    title gives. The number alone proves nothing (a volume restarts at 第1章)."""
    if not _text_lines(text):
        return False                      # nothing long enough to compare
    own = parse_title_number(_from_chapter_marker(title or ""))
    near = {n} if own is None else {n, own, own + offset}      # an offset may hold for part of the book
    return any(chapter_text_held(db, book_id, text, k) for k in near)


def _locate(db, book_id, n, toc, rev, primary, cache, offset=0):
    """Our chapter n's index in `toc`, or None. Alternates only by heading."""
    if n not in cache:
        cache[n] = our_heading(db, book_id, n)
    heading = cache[n]
    if primary:
        i = primary_entry_for(toc, rev, n, {"heading": heading} if heading else {})
        return i if heading else _undrifted(toc, i, n, offset)
    if not heading:
        return None
    key = match_key(_from_chapter_marker(heading))
    if len(key) < 2:
        return None
    hits = [i for i, e in enumerate(toc) if match_key(e.get("title") or "") == key]
    if len(hits) > 1:
        num = heading_number(heading)
        hits = [i for i in hits if parse_title_number(toc[i].get("title") or "") == num]
    return hits[0] if len(hits) == 1 else None


def _repeats_previous(toc, i):
    if i <= 0:
        return False
    k = match_key(_from_chapter_marker(toc[i].get("title") or ""))
    return len(k) >= 2 and k == match_key(_from_chapter_marker(toc[i - 1].get("title") or ""))


def _numbering_skew(toc, story):
    """Where the source's own chapter numbers stop running one by one across
    `story` (e.g. "第482章 → 第484章"), or None. Entries without a number
    are not judged. A count that matches only because the site dropped one
    chapter and added another would shift everything after the drop."""
    prev = None                      # (position in story, its number)
    for k, i in enumerate(story):
        n = parse_title_number(toc[i].get("title") or "")
        if n is None:
            continue
        if prev is not None and n != prev[1] + (k - prev[0]):
            return f"第{prev[1]}章 → 第{n}章"
        prev = (k, n)
    return None


def _shift_suggestion(db, book_id, a, held, cache, offset):
    """A run h+1..a-1 one ahead of the source with a free number h below it,
    or None. Evidence: every chapter in the run whose heading is readable
    reads one behind its number (and at least one is readable)."""
    lo = max(1, a - SHIFT_LOOKBACK)
    holes = [h for h in range(a - 2, lo - 1, -1) if h not in held]
    if not holes:
        return None
    h = holes[0]
    if h - 1 >= 1 and (h - 1) not in held:
        return None                       # a wider hole: not a one-off slip
    run = list(range(h + 1, a))
    if not run or len(run) > SHIFT_MAX_RUN or any(n not in held for n in run):
        return None
    readable = 0
    for n in run:
        if n not in cache:
            cache[n] = our_heading(db, book_id, n)
        t = heading_number(cache[n])
        if t is None:
            continue
        if t + offset != n - 1:
            return None
        readable += 1
    if not readable:
        return None
    below = h - 1
    if below >= 1:
        if below not in cache:
            cache[below] = our_heading(db, book_id, below)
        t = heading_number(cache[below])
        if t is not None and t + offset != below:
            return None
    return {"first": h + 1, "last": a - 1, "into": h, "by": -1, "evidence": readable}


def analyze_ranges(db, book_id):
    """The book's missing ranges, each with what every source says about it."""
    held = held_numbers(db, book_id)
    if not held:
        return []
    state = db.get_book_scrape(book_id) or {}
    offset = state.get("number_offset") or 0
    sources = _sources(db, book_id)
    cache = {}
    out = []
    for a, b in number_gaps(held):
        free = b - a + 1
        rng = {"first": a, "last": b, "free": free, "options": [], "kind": "missing", "shift": None}
        for s, toc, rev in sources:
            opt = {"source_id": s["id"], "site": s["site"], "primary": bool(s["primary"])}
            L = _locate(db, book_id, a - 1, toc, rev, s["primary"], cache, offset) if a > 1 else -1
            R = _locate(db, book_id, b + 1, toc, rev, s["primary"], cache, offset)
            if L is None or R is None or R <= L:
                opt["problem"] = (f"can't find our ch{a - 1 if L is None else b + 1} in its table of contents"
                                  if L is None or R is None else "its table of contents runs the other way here")
                rng["options"].append(opt)
                continue
            between = list(range(L + 1, R))
            # An entry repeating the title just before it is the same chapter
            # posted twice (book 199's 第336/337章 懸念編織), not a missing one.
            story = [i for i in between if is_story_entry(toc[i].get("title") or "")
                     and not _repeats_previous(toc, i)]
            notes = [toc[i].get("title") for i in between if i not in story]
            opt.update(count=len(story), notes=notes[:5], note_count=len(notes),
                       from_index=story[0] if story else None, to_index=story[-1] if story else None,
                       first_title=toc[story[0]]["title"] if story else None,
                       last_title=toc[story[-1]]["title"] if story else None)
            # Only inside the run: sites jump or mistype numbers right at a
            # border (B174 第246→267章, B134 第1100章 for 1110) and position
            # is still right there; a skip *inside* means a dropped chapter.
            skew = _numbering_skew(toc, story)
            if len(story) == free and skew:
                opt["fits"] = False
                opt["problem"] = f"the right count, but its numbering skips or repeats ({skew})"
            elif len(story) == free:
                opt["fits"] = True
                opt["entries"] = [{"index": i, "url": toc[i].get("url"), "title": toc[i].get("title"),
                                   "n": a + k} for k, i in enumerate(story)]
            else:
                opt["fits"] = False
                if not story:
                    opt["problem"] = "nothing but notes between our neighbours" if notes \
                        else "nothing between our neighbours"
                else:
                    opt["problem"] = (f"lists {len(story)} chapter{'s' if len(story) != 1 else ''} "
                                      f"for {free} free number{'s' if free != 1 else ''}")
                if len(story) == free + 1 and rng["shift"] is None:
                    rng["shift"] = _shift_suggestion(db, book_id, a, held, cache, offset)
            rng["options"].append(opt)
        placed = [o for o in rng["options"] if "count" in o]
        if placed and all(o["count"] == 0 for o in placed):
            # No source has a chapter between our neighbours: nothing is
            # missing, our numbering just skips here (often a 请假条 took the number).
            rng["kind"] = "hole"
            rng["notes"] = any(o.get("note_count") for o in placed)
        rng["best"] = next((o["source_id"] for o in rng["options"] if o.get("fits")), None)
        out.append(rng)
    # A hole that a suggested shift closes is shown with that shift.
    shifts = {r["shift"]["into"]: r for r in out if r.get("shift")}
    for r in out:
        if r["first"] == r["last"] and r["first"] in shifts:
            r["closed_by_shift"] = shifts[r["first"]]["first"]
    return out


def open_fill_tasks(db, book_id):
    return [t for t in db.list_scrape_tasks(statuses=("queued", "running", "blocked"), book_id=book_id,
                                            limit=200)
            if t["kind"] == "alt_chapters" and (t.get("options") or {}).get("fill")]


def view(db, book_id):
    """For the API: ranges without the per-entry lists, plus fills in progress."""
    ranges = analyze_ranges(db, book_id)
    for r in ranges:
        for o in r["options"]:
            o.pop("entries", None)
    fills = [{"task_id": t["id"], "status": t["status"],
              "first": (t["options"].get("fill") or {}).get("first"),
              "last": (t["options"].get("fill") or {}).get("last"),
              "site": t["options"].get("site")} for t in open_fill_tasks(db, book_id)]
    return {"ranges": ranges, "fills": fills}


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def _chunks(entries, size):
    """Split entries so each chunk spans at most `size` TOC positions."""
    out, cur = [], []
    for e in entries:
        if cur and e["index"] - cur[0]["index"] >= size:
            out.append(cur)
            cur = []
        cur.append(e)
    if cur:
        out.append(cur)
    return out


def _fill_task(db, book_id, source, chunk, rest, fill):
    span = chunk[-1]["index"] - chunk[0]["index"] + 1
    return db.create_scrape_task(
        book_id, "alt_chapters", reason="gap", priority=PRIORITY_GAP,
        from_url=chunk[0]["url"], max_chapters=span,
        options={"fill": fill, "source_id": source["id"], "site": source.get("site"),
                 "entries": chunk, "rest": rest})


def fill_range(db, book_id, first, last, source_id=None):
    """Fetch a fitting range from a source and queue each chapter at its
    number. Returns the first task id."""
    if open_fill_tasks(db, book_id):
        raise RepairError("a fill for this book is already running — wait for it to finish")
    rng = next((r for r in analyze_ranges(db, book_id) if r["first"] == first and r["last"] == last), None)
    if not rng:
        raise RepairError(f"ch{first}–{last} isn't a missing range any more — refresh")
    opt = next((o for o in rng["options"] if o.get("fits")
                and (source_id is None or o["source_id"] == source_id)), None)
    if not opt:
        raise RepairError("no source lists exactly these chapters — see the range's notes")
    source = db.get_book_source(opt["source_id"])
    chunks = _chunks(opt["entries"], max(1, _chunk_size()))
    fill = {"first": first, "last": last}
    rest = [e for c in chunks[1:] for e in c]
    return _fill_task(db, book_id, source, chunks[0], rest, fill)


def _chunk_size():
    from scrape_sync import setting
    try:
        return int(setting("scrape_chunk_size"))
    except Exception:
        return 50


def on_fill(engine, task, result):
    """A fill chunk came back: queue each mapped chapter at its number, then
    queue the next chunk (or, after the last, re-audit the book)."""
    db, book_id = engine.db, task["book_id"]
    opts = task.get("options") or {}
    held = held_numbers(db, book_id)
    offset = (db.get_book_scrape(book_id) or {}).get("number_offset") or 0
    by_url = {}
    for ch in result.get("chapters") or []:
        by_url.setdefault(url_key(entry_url(ch)), ch)
    added, refused = [], []
    for e in opts.get("entries") or []:
        n = e["n"]
        ch = by_url.get(url_key(e["url"]))
        if ch is None:
            refused.append({"n": n, "reason": "not in what came back"})
            continue
        if n in held:
            refused.append({"n": n, "reason": "the number is taken now"})
            continue
        title = ch.get("title") or e.get("title")
        why = title_mismatch(e.get("title"), title)
        lines = tidy_lines(text_lines(ch.get("text") or ch.get("content") or ""), title)
        text = "\n".join(lines)
        chars = sum(len(l.strip()) for l in lines)
        if not why and chars < FILL_MIN_CHARS:
            why = f"only {chars} characters"
        if not why and chars < 400 and FETCH_ERROR.search(text):
            why = "an error page"
        if not why and _already_held(db, book_id, n, title, text, offset):
            why = "it's the text of a chapter we already have"
        if why:
            refused.append({"n": n, "reason": why})
            continue
        qid = db.add_to_queue(book_id=book_id, content=lines, title=title, chapter_number=n,
                              source=f"gap:{opts.get('site')}")
        if qid:
            added.append(n)
            held[n] = "queued"
        else:
            refused.append({"n": n, "reason": "could not queue it"})
    try:
        from modules import module_activity
        module_activity.flush(book_id)
    except Exception:
        pass
    fill = opts.get("fill") or {}
    rest = opts.get("rest") or []
    summary = {"fill": fill, "added": added, "refused": refused}
    if added:
        engine._activity(book_id, f"Gap fill: queued ch{_ranges(added)} from {opts.get('site')}"
                         + (f"; refused ch{_ranges([r['n'] for r in refused])}" if refused else ""))
    if rest:
        source = db.get_book_source(opts.get("source_id"))
        chunks = _chunks(rest, max(1, _chunk_size()))
        summary["next_task"] = _fill_task(db, book_id, source, chunks[0],
                                          [e for c in chunks[1:] for e in c], fill)
    else:
        summary["_audit"] = True       # alt_sources.finish re-audits the book
        state = db.get_book_scrape(book_id) or {}
        if state.get("mode") == "auto" and _fill_added(db, book_id, task, added):
            engine.request_autostart(book_id)   # it runs after the audit, like a catch-up's
    return summary


def _fill_added(db, book_id, task, added):
    """Did this fill queue anything (this chunk or an earlier one)?"""
    if added:
        return True
    fill = (task.get("options") or {}).get("fill") or {}
    held = held_numbers(db, book_id)
    return any(held.get(n) == "queued" for n in range(fill.get("first", 0), fill.get("last", -1) + 1))


def _ranges(nums):
    from scrape_sync import format_ranges
    return format_ranges(nums)


def shift_run(db, book_id, first, last, *, translating=False):
    """Renumber our chapters first..last down by one (the suggested shift).
    Refused unless it is the suggestion the analysis makes right now."""
    if translating:
        raise RepairError("the book is translating — try again when it stops")
    suggestion = next((r["shift"] for r in analyze_ranges(db, book_id)
                       if r.get("shift") and r["shift"]["first"] == first and r["shift"]["last"] == last), None)
    if not suggestion:
        raise RepairError(f"shifting ch{first}–{last} isn't suggested any more — refresh")
    held = held_numbers(db, book_id)
    moved = []
    for n in range(first, last + 1):
        if held.get(n) == "saved":
            ok, why = db.renumber_chapter(book_id, n, n - 1)
            if not ok:
                raise RepairError(f"ch{n} → ch{n - 1} failed ({why}) after moving {moved}")
        else:
            row = db.queue_row_for_chapter(book_id, n)
            if not row:
                raise RepairError(f"ch{n} is neither saved nor queued")
            db.update_queue_chapter_number(row[0], n - 1)
        moved.append(n)
    db.invalidate_epub_cache(book_id)
    try:
        db.add_activity_log("scrape", f"Gap fix ({(db.get_book(book_id) or {}).get('title')}): "
                                      f"renumbered ch{first}–{last} to ch{first - 1}–{last - 1}")
    except Exception:
        pass
    return {"moved": moved, "into": first - 1}
