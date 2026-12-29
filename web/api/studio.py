"""Authenticated, book-scoped editorial tools."""

import json
import unicodedata
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, Field

from db import editorial, recovery, continuity, releases, comparison
from web.api import deps
from web.services import chapter_comparison

router = APIRouter(prefix="/api/studio")


def database():
    db = deps._db
    if db.backend.name != "sqlite":
        raise HTTPException(409, "Book studio requires the SQLite installation")
    return db


@router.get("/inbox")
def inbox(book: int | None = None):
    return recovery.inbox(database(), book)


@router.post("/inbox/{receipt}/{action}")
def recover(receipt: str, action: Literal["resume", "retry", "discard"]):
    from web.api import queue_api, translation

    db = database()
    with db._conn(dict_rows=True) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM interrupted_runs WHERE id=?", (receipt,)).fetchone()
        if not row or recovery.alive(row["owner"]):
            raise HTTPException(409, "Receipt already active or unavailable")
        if action == "discard":
            conn.execute("DELETE FROM interrupted_runs WHERE id=?", (receipt,))
            return {"discarded": True}
    options = json.loads(row["settings"])
    try:
        if row["queue_id"]:
            return queue_api.start_now(
                queue_api.ProcessNextRequest(**options),
                queue_id=row["queue_id"],
                resume=receipt,
                fresh=action == "retry",
            )
        request = translation.TranslateRequest(**options, text="\n".join(json.loads(row["source"])))
        return translation.start_now(request, resume=receipt, fresh=action == "retry")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{book}/history")
def history(book: int, before: int | None = None):
    return editorial.history(database(), book, before)


@router.post("/{book}/history/{token}/{action}")
def undo(book: int, token: str, action: Literal["preview", "restore"]):
    return editorial.restore(database(), book, token, apply=action == "restore")


@router.get("/review")
def recent_review(offset: int = Query(0, ge=0)):
    return continuity.recent_review(database(), offset)


@router.get("/{book}/review")
def review(book: int, offset: int = Query(0, ge=0)):
    return continuity.review(database(), book, offset)


class Policy(BaseModel):
    hold: bool


@router.post("/{book}/policy")
def policy(book: int, req: Policy):
    deps.get_book_or_404(book)
    with database()._conn() as conn:
        conn.execute("INSERT OR REPLACE INTO review_settings VALUES (?,?)", (book, req.hold))
    return req


class ExceptionReason(BaseModel):
    fingerprint: str
    reason: str = Field(max_length=500)


@router.post("/{book}/exceptions")
def exception(book: int, req: ExceptionReason):
    with database()._conn() as conn:
        if req.reason.strip():
            conn.execute(
                "INSERT OR REPLACE INTO review_exceptions VALUES (?,?,?)",
                (book, req.fingerprint, req.reason.strip()),
            )
        else:
            conn.execute(
                "DELETE FROM review_exceptions WHERE book_id=? AND fingerprint=?",
                (book, req.fingerprint),
            )
    return req


@router.get("/{book}/releases")
def release_view(book: int, offset: int = Query(0, ge=0)):
    return releases.release_view(database(), deps.get_book_or_404(book), offset)


@router.post("/{book}/reconcile/{chapter}/{action}")
def reconcile(book: int, chapter: int, action: Literal["sent", "resend"]):
    import nu_sync

    try:
        return nu_sync.resolve_release(database(), book, chapter, action)
    except nu_sync.NuActionError as exc:
        raise HTTPException(409, str(exc)) from exc


class Impact(BaseModel):
    source: str = Field(min_length=1, max_length=500)
    translation: str = ""
    alias: str = Field("", max_length=500)
    entity_id: int | None = None


@router.post("/{book}/impact")
def impact(book: int, req: Impact):
    db = database()
    out = continuity.impact(db, book, req.source, req.translation, req.alias, req.entity_id)
    with db._conn() as conn:
        out["aliases"] = [
            r[0]
            for r in conn.execute(
                "SELECT alias FROM term_aliases WHERE book_id=? AND entity_id=?", (book, req.entity_id)
            )
        ]
    return out


@router.post("/{book}/aliases/{action}")
def alias(book: int, action: Literal["add", "remove"], req: Impact):
    db = database()
    key = unicodedata.normalize("NFC", req.alias.strip())
    if not key:
        raise HTTPException(422, "Enter a source alias")
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        entry = conn.execute(
            "SELECT untranslated FROM entities WHERE id=? AND book_id=?", (req.entity_id, book)
        ).fetchone()
        if not entry or entry[0] != req.source:
            raise HTTPException(409, "The entity has changed")
        if action == "add":
            if conn.execute(
                "SELECT 1 FROM entities WHERE (book_id=? OR book_id IS NULL) AND untranslated=?",
                (book, key),
            ).fetchone():
                raise HTTPException(409, "An entity already uses that source name")
            result = conn.execute(
                "INSERT OR IGNORE INTO term_aliases VALUES (?,?,?)", (book, req.entity_id, key)
            )
            if not result.rowcount:
                raise HTTPException(409, "Alias already in use")
        else:
            conn.execute(
                "DELETE FROM term_aliases WHERE book_id=? AND entity_id=? AND alias=?",
                (book, req.entity_id, key),
            )
        names = [req.source] + [
            r[0]
            for r in conn.execute(
                "SELECT alias FROM term_aliases WHERE book_id=? AND entity_id=?", (book, req.entity_id)
            )
        ]
        # Only this term changes. Avoid re-matching thousands of unrelated names.
        conn.execute("DELETE FROM chapter_entities WHERE entity_id=?", (req.entity_id,))
        indexed = 0
        for chapter_id, raw in conn.execute(
            "SELECT id,untranslated_content FROM chapters WHERE book_id=?", (book,)
        ):
            try:
                lines = json.loads(raw)
            except (ValueError, TypeError):
                lines = (raw or "").splitlines()
            hits = db._match_entity_rows(lines, [(req.entity_id, k) for k in names])
            if hits:
                conn.execute("INSERT INTO chapter_entities VALUES (?,?,?)", (chapter_id, *hits[0]))
                indexed += 1
        db._refresh_last_chapters(conn.cursor(), book, [req.entity_id])
    db.enqueue_book_purge(book)
    return {"indexed": indexed}


class Case(BaseModel):
    chapter: int = Field(ge=1)
    line: int = Field(1, ge=1)
    lines: int = Field(5, ge=1, le=100)
    difficulty: str = "standard"
    reference: str = ""
    prompt: str = "Translate to English, preserving paragraph breaks. Return only the translation."


@router.post("/{book}/cases")
def add_case(book: int, req: Case):
    try:
        return comparison.add_case(database(), deps.get_book_or_404(book), req)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{book}/cases")
def cases(book: int):
    with database()._conn(dict_rows=True) as conn:
        result = []
        for row in conn.execute(
            "SELECT * FROM comparison_cases WHERE book_id=? ORDER BY id DESC", (book,)
        ):
            runs = [
                dict(r, metrics=json.loads(r["metrics"]))
                for r in conn.execute(
                    "SELECT * FROM comparison_results WHERE case_id=? ORDER BY id DESC", (row["id"],)
                )
            ]
            result.append(dict(row, runs=runs, glossary=json.loads(row["glossary"])))
        return result


class Run(BaseModel):
    variant: str = Field(min_length=1)
    output: str = Field("", max_length=24000)
    prompt: str = ""
    model: str = ""
    approve_charge: bool = False
    cost: float | None = Field(None, ge=0)
    seconds: float | None = Field(None, ge=0)
    retries: int | None = Field(None, ge=0)


@router.post("/{book}/cases/{case_id}")
def compare(book: int, case_id: int, req: Run):
    db = database()
    with db._conn(dict_rows=True) as conn:
        case = conn.execute(
            "SELECT * FROM comparison_cases WHERE book_id=? AND id=?", (book, case_id)
        ).fetchone()
    if not case:
        raise HTTPException(404, "Case not found")
    try:
        return comparison.run(db, case, req)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class ChapterTrial(BaseModel):
    source_type: Literal["queue", "chapter"]
    source_id: int = Field(gt=0)
    models: list[str] = Field(min_length=2, max_length=8)
    reviewers: list[str] = Field(min_length=1, max_length=2)
    approve_charge: Literal[True]


@router.get("/{book}/trials")
def trials(book: int):
    from providers.factory import get_factory

    deps.get_book_or_404(book)
    db = database()
    factory = get_factory()
    return {
        "queue": [dict(id=q["id"], chapter=q["chapter_number"], title=q["title"])
                  for q in db.list_queue(book)],
        "chapter": db.list_chapter_titles(book, include_ids=True),
        "models": [f"{name}:{model}" for name, cfg in factory.config["providers"].items()
                   for model in cfg.get("models", [])],
        "reviewers": chapter_comparison.REVIEWERS,
        "history": chapter_comparison.read(db, book),
    }


@router.post("/{book}/trials", status_code=202)
def start_trial(book: int, req: ChapterTrial, tasks: BackgroundTasks):
    from providers.factory import get_factory

    deps.get_book_or_404(book)
    factory = get_factory()
    from providers.effort import split_effort

    def base_spec(spec):
        provider, _, model = spec.partition(":")
        try:
            name, _ = split_effort(provider, model)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return f"{provider}:{name}"

    reviewers = {base_spec(spec) for spec in req.reviewers}
    if (len(set(req.models)) != len(req.models)
            or len(reviewers) != len(req.reviewers)
            or not reviewers.issubset(chapter_comparison.REVIEWERS)):
        raise HTTPException(422, "Choose distinct translators and supported reviewers.")
    for spec in req.models:
        provider, _, model = base_spec(spec).partition(":")
        if provider not in factory.config["providers"] or model not in factory.get_supported_models(provider):
            raise HTTPException(422, "Choose translation models from the provider list.")
    from web.api.harnesses import require_models
    require_models(*req.models, *req.reviewers)
    try:
        return chapter_comparison.start(database(), book, req, tasks)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{book}/trials/{run_id}")
def trial(book: int, run_id: str):
    rows = chapter_comparison.read(database(), book, run_id)
    if not rows:
        raise HTTPException(404, "Comparison not found.")
    return rows[0]
