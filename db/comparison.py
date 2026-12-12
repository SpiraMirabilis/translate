"""Freeze inputs at c-1. Recorded comparisons never initialize a provider."""

from datetime import datetime
from difflib import SequenceMatcher
import json
import time


def metrics(reference, output, terms):
    expected, actual = reference.split(), output.split()
    matcher = SequenceMatcher(None, expected, actual, autojunk=True)
    corrections = sum(max(b - a, d - c) for tag, a, b, c, d in matcher.get_opcodes() if tag != "equal")
    present = sum(t["translation"].casefold() in output.casefold() for t in terms)
    return dict(
        corrections=round(1000 * corrections / max(len(expected), 1), 1),
        missing=max(0, len(reference.splitlines()) - len(output.splitlines())),
        consistent=present,
        names=len(terms),
    )


def add_case(db, book, req):
    chapter = db.get_chapter(book_id=book["id"], chapter_number=req.chapter)
    if not chapter:
        raise ValueError("Choose a stored chapter")
    start = req.line - 1
    source = "\n".join(chapter["untranslated"][start : start + req.lines])
    reference = req.reference.strip() or "\n".join(chapter["content"][start : start + req.lines])
    if not source.strip() or not reference.strip() or max(len(source), len(reference)) > 12000:
        raise ValueError("Select a nonempty source and reference of up to 12,000 characters each")
    with db._conn() as conn:
        entries = conn.execute(
            """SELECT id,untranslated,translation FROM entities WHERE
         (book_id=? OR book_id IS NULL) AND (origin_chapter IS NULL OR origin_chapter<?)
         AND instr(?,untranslated)>0""",
            (book["id"], req.chapter, source),
        ).fetchall()
    notes = (
        db.notes_as_of(book["id"], req.chapter - 1, entity_ids=[r[0] for r in entries])
        if entries
        else {}
    )
    glossary = [dict(source=k, translation=t, note=notes.get(i)) for i, k, t in entries]
    with db._conn() as conn:
        return conn.execute(
            """INSERT INTO comparison_cases(book_id,chapter_number,language,difficulty,
            source,reference,glossary,prompt) VALUES (?,?,?,?,?,?,?,?)""",
            (
                book["id"],
                req.chapter,
                book.get("source_language"),
                req.difficulty,
                source,
                reference,
                json.dumps(glossary, ensure_ascii=False),
                req.prompt,
            ),
        ).lastrowid


def run(db, case, req):
    terms = json.loads(case["glossary"])
    prompt = req.prompt or case["prompt"]
    output = req.output.strip()
    elapsed, cost, retries = req.seconds, req.cost, req.retries
    if req.model:
        if not req.approve_charge or output:
            raise ValueError("Live comparisons require explicit approval and an empty recorded output")
        provider, model = db.config.get_client(req.model)
        start = time.monotonic()
        response = provider.chat_completion(
            messages=[
                {"role": "system", "content": prompt + "\nGlossary: " + case["glossary"]},
                {"role": "user", "content": case["source"]},
            ],
            model=model,
            temperature=0,
            stream=False,
        )
        elapsed = round(time.monotonic() - start, 2)
        output = provider.get_response_content(response)
        usage = response.get("usage") or {}
        cost = usage.get("cost", cost)
        retries = usage.get("retries", retries)
    if not output:
        raise ValueError("Provide recorded output or select a model")
    scores = metrics(case["reference"], output, terms)
    scores.update(seconds=elapsed, cost=cost, retries=retries, model=req.model)
    with db._conn() as conn:
        conn.execute(
            "INSERT INTO comparison_results(case_id,variant,output,metrics,at,prompt) VALUES (?,?,?,?,?,?)",
            (case["id"], req.variant, output, json.dumps(scores), datetime.now().isoformat(), prompt),
        )
    return scores
