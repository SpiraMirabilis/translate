"""Read-only editorial checks plus opt-in gating of incoming translations."""

from collections import Counter, defaultdict
from datetime import datetime
import json
import re
from db.recovery import digest
from footnotes import prose_end_index
from illustrations import markers_in


def findings(number, source, body, *, anchors=(), names=(), previous=()):
    def issue(kind, message, line=1, high=False):
        return dict(
            chapter=number,
            line=line,
            kind=kind,
            message=message,
            high=high,
            fingerprint=digest(number, kind, message, source, body, line),
        )

    # Ingest may add blank paragraph separators independently on either side.
    src_count = sum(bool(line.strip()) for line in source)
    tr_count = sum(bool(line.strip()) for line in body)
    if not tr_count:
        yield issue("Empty", "Translation is empty", high=True)
    elif src_count >= 6 and not 0.55 <= tr_count / src_count <= 1.8:
        yield issue("Length", f"{src_count} source paragraphs, {tr_count} translated", high=True)
    missing = Counter(markers_in(source)) - Counter(markers_in(body))
    for marker in missing:
        yield issue("Illustration", f"Missing illustration {marker}", high=True)
    prose = "\n".join(body)
    for anchor, occurrence in anchors:
        if prose.count(anchor) < occurrence:
            yield issue("Footnote", f"Missing anchor “{anchor}”", high=True)
    for original, expected in names:
        if expected and expected.casefold() not in prose.casefold():
            line = next((i for i, text in enumerate(source, 1) if original in text), 1)
            yield issue("Name", f"{original} may have changed from “{expected}”", line)
    seen = set(previous)
    prose_end = prose_end_index(body)
    # Explicit [n]: definitions can also start at a number other than 1.
    while prose_end:
        line = body[prose_end - 1]
        if line.strip() and not re.match(r"^\[\d+\]:", line):
            break
        prose_end -= 1
    for i, line in enumerate(body, 1):
        if len(line.strip()) >= 80 and line in seen:
            yield issue("Repeated", line[:110], i, True)
        seen.add(line)
        if i <= prose_end and re.search(r"[一-鿿ぁ-ヿ가-힣]{6,}", line):
            yield issue("Untranslated", line[:110], i, True)


def policy(db, book_id):
    if db.backend.name != "sqlite":
        return False, {}
    with db._conn() as conn:
        enabled = conn.execute("SELECT hold FROM review_settings WHERE book_id=?", (book_id,)).fetchone()
        exceptions = dict(
            conn.execute(
                "SELECT fingerprint,reason FROM review_exceptions WHERE book_id=?", (book_id,)
            ).fetchall()
        )
    return bool(enabled and enabled[0]), exceptions


def should_hold(db, book_id, number, source, body):
    enabled, ignored = policy(db, book_id)
    if not enabled:
        return False
    with db._conn() as conn:
        anchors = conn.execute(
            """SELECT f.anchor,f.occurrence FROM footnotes f JOIN chapters c ON c.id=f.chapter_id
                         WHERE c.book_id=? AND c.chapter_number=? AND f.is_source=0""",
            (book_id, number),
        ).fetchall()
    prev = db.get_chapter(book_id=book_id, chapter_number=number - 1) or {}
    return any(
        w["high"] and w["fingerprint"] not in ignored
        for w in findings(number, source, body, anchors=anchors, previous=prev.get("content", []))
    )


def _references(conn, ids):
    anchors, names = defaultdict(list), defaultdict(list)
    if ids:
        marks = ",".join("?" for _ in ids)
        for chapter_id, anchor, occurrence in conn.execute(
            f"SELECT chapter_id,anchor,occurrence FROM footnotes WHERE is_source=0 AND chapter_id IN ({marks})",
            ids,
        ):
            anchors[chapter_id].append((anchor, occurrence))
        for chapter_id, original, translation in conn.execute(
            f"""SELECT ce.chapter_id,e.untranslated,e.translation FROM chapter_entities ce
                JOIN entities e ON e.id=ce.entity_id
                WHERE ce.chapter_id IN ({marks}) AND e.category='characters'""",
            ids,
        ):
            names[chapter_id].append((original, translation))
    return anchors, names


def _gap(number, message):
    return dict(chapter=number, line=1, kind="Order", message=message,
                high=False, fingerprint=digest(number, message))


def recent_review(db, offset, limit=10):
    """Page by chapter save time. Findings are computed on demand, not timestamped."""
    now = datetime.now().isoformat()
    with db._conn() as conn:
        # Page the date index before fetching any text. Repetition checks need
        # the preceding chapter in *book order*, even when it isn't on the page.
        page = conn.execute(
            """SELECT c.id,c.book_id,b.title,c.chapter_number,c.translation_date,
                      (SELECT max(p.chapter_number) FROM chapters p
                       WHERE p.book_id=c.book_id AND p.chapter_number<c.chapter_number),
                      CASE WHEN c.published_at<=? THEN
                        (SELECT max(p.chapter_number) FROM chapters p
                         WHERE p.book_id=c.book_id AND p.chapter_number<c.chapter_number
                           AND p.published_at<=?) END
               FROM chapters c JOIN books b ON b.id=c.book_id
               WHERE c.translation_date IS NOT NULL
               ORDER BY c.translation_date DESC,c.id DESC LIMIT ? OFFSET ?""",
            (now, now, limit + 1, offset),
        ).fetchall()
        rows = page[:limit]
        anchors, names = _references(conn, [row[0] for row in rows])
        needed = defaultdict(set)
        for _, book, _, n, _, previous, _ in rows:
            needed[book].add(n)
            if previous is not None:
                needed[book].add(previous)
        ignored = {}
        if needed:
            marks = ",".join("?" for _ in needed)
            ignored = {(book, key): reason for book, key, reason in conn.execute(
                f"SELECT book_id,fingerprint,reason FROM review_exceptions WHERE book_id IN ({marks})",
                list(needed),
            )}

    chapters = {
        (book, ch["chapter"]): ch
        for book, numbers in needed.items()
        for ch in db.get_chapters_bulk(book, numbers, include_untranslated=True)
    }
    results = []
    for cid, book, title, n, timestamp, previous, public_previous in rows:
        ch = chapters.get((book, n))
        if not ch or ch["id"] != cid:
            continue
        issues = list(findings(
            n, ch["untranslated"], ch["content"], anchors=anchors[cid], names=names[cid],
            previous=chapters.get((book, previous), {}).get("content", []),
        ))
        for label, before in [("Saved", previous), ("Public", public_previous)]:
            if before is not None and n > before + 1:
                issues.append(_gap(n, f"{label} sequence skips {before+1}–{n-1}"))
        for issue in issues:
            issue["reason"] = ignored.get((book, issue["fingerprint"]))
        results.append(dict(book_id=book, book_title=title, chapter=n, title=ch["title"],
                            translation_date=timestamp, warnings=issues))
    return dict(chapters=results, offset=offset, next=offset + limit if len(page) > limit else None)


def review(db, book_id, offset, limit=40, *, chapter_filter=None):
    hold, ignored = policy(db, book_id)
    summaries = db.list_chapters(book_id)
    now = datetime.now().isoformat()
    numbers = [ch["chapter"] for ch in summaries]
    public = [ch["chapter"] for ch in summaries if ch["published_at"] and ch["published_at"] <= now]
    selected = numbers if chapter_filter is None else [n for n in numbers if chapter_filter(n)]
    page = selected[offset : offset + limit]
    # Repetition is relative to book order, even for disjoint chapter selections.
    preceding = dict(zip(numbers[1:], numbers))
    needed = set(page) | {preceding[n] for n in page if n in preceding}
    chapters = {ch["chapter"]: ch for ch in db.get_chapters_bulk(
        book_id, needed, include_untranslated=True
    )}
    rows = [chapters[n] for n in page if n in chapters]
    with db._conn() as conn:
        anchors, names = _references(conn, [row["id"] for row in rows])
    warnings = []
    for ch in rows:
        previous = chapters.get(preceding.get(ch["chapter"]), {}).get("content", [])
        warnings.extend(
            findings(
                ch["chapter"],
                ch["untranslated"],
                ch["content"],
                anchors=anchors[ch["id"]],
                names=names[ch["id"]],
                previous=previous,
            )
        )
    scrape = db.get_book_scrape(book_id, include_toc=True)
    toc = (scrape.get("last_toc") or {}).get("chapters") or []
    if offset == 0:
        from scrape_sync import title_number

        def gap(n, message):
            if chapter_filter is None or chapter_filter(n):
                warnings.append(_gap(n, message))

        for label, sequence in [("Saved", numbers), ("Public", public)]:
            for a, b in zip(sequence, sequence[1:]):
                if b > a + 1:
                    gap(b, f"{label} sequence skips {a+1}–{b-1}")
        seen = set(numbers)
        queued = {q["chapter_number"] for q in db.list_queue(book_id, include_processing=True)}
        last = None
        for entry in toc:
            n, _ = title_number(entry.get("title") or "")
            if n is None:
                continue
            n += scrape.get("number_offset") or 0
            if n not in seen and n not in queued:
                gap(n, f"Source entry absent from book and queue · {entry.get('title', '')}")
            if last is not None and n <= last:
                gap(n, f"Source order changes from {last} to {n}")
            last = n
    for w in warnings:
        w["reason"] = ignored.get(w["fingerprint"])
    return dict(
        hold=hold,
        saved=len(numbers),
        public=len(public),
        source=len(toc),
        warnings=warnings,
        offset=offset,
        next=offset + limit if offset + limit < len(selected) else None,
        **({"chapters": page} if chapter_filter is not None else {}),
    )


def impact(db, book_id, source, translation, alias, entity_id):
    terms = [x for x in (source, alias) if x]
    with db._conn() as conn:
        overlaps, notes, samples, affected = [], [], [], []
        counts = Counter()
        for ent, key, name, note in conn.execute(
            "SELECT id,untranslated,translation,note FROM entities WHERE book_id=? OR book_id IS NULL",
            (book_id,),
        ):
            if ent != entity_id and (
                any(t in key or key in t for t in terms) or (translation and name == translation)
            ):
                overlaps.append(f"{key} → {name}")
            if note and any(t in note for t in terms + ([translation] if translation else [])):
                notes.append(f"{key} · {note[:100]}")
        for num, raw_source, raw_body, title in conn.execute(
            "SELECT chapter_number,untranslated_content,translated_content,title FROM chapters "
            "WHERE book_id=? ORDER BY chapter_number",
            (book_id,),
        ):
            found = False
            for field, raw, needles in [
                ("source", raw_source, terms),
                ("translation", raw_body, [translation]),
            ]:
                try:
                    lines = json.loads(raw)
                except ValueError:
                    lines = raw.splitlines()
                if field == "translation":
                    lines = [title or "", *lines]
                for i, line in enumerate(lines, int(field == "source")):
                    if any(t and t.casefold() in line.casefold() for t in needles):
                        found = True
                        counts[field] += 1
                        if len(samples) < 20:
                            samples.append(dict(chapter=num, line=i, field=field, text=line[:200]))
            if found:
                affected.append(num)
        footnotes = [
            a
            for a, b in conn.execute("SELECT anchor,body FROM footnotes WHERE book_id=?", (book_id,))
            if any(t and (t in a or t in b) for t in terms + [translation])
        ]
    return dict(
        counts=counts,
        samples=samples,
        affected=affected,
        overlaps=overlaps[:30],
        notes=notes[:30],
        footnotes=footnotes[:30],
    )
