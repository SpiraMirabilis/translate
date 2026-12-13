"""
Footnote-candidate review endpoints (admin GUI).

Candidates are LLM-collected footnote SUGGESTIONS (footnote_scan.py CLI /
footnote_scan module) awaiting human triage. The inline scan places its own
candidates as real footnotes (status "applied", linked by footnote_id), so a
review action here may touch a chapter: rejecting a placed candidate deletes
its footnote, editing one rewrites or re-anchors it, and "place" puts an
unplaced one in. All of that goes through footnote_scan_core's curation
helpers, shared with the MCP tools and the CLI TUI.
"""
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from web.api.deps import get_book_or_404

router = APIRouter(prefix="/api")

_db = None

# Filterable. "applied" is set only by the auto-apply code, never by a client.
VALID_STATUSES = ("pending", "applied", "accepted", "rejected")
REVIEW_STATUSES = ("pending", "accepted", "rejected")


def init(entity_manager):
    global _db
    _db = entity_manager


class CandidateUpdate(BaseModel):
    status: Optional[str] = None
    term_en: Optional[str] = None
    body: Optional[str] = None


class BatchStatus(BaseModel):
    ids: List[int]
    status: str


@router.get("/footnote-candidates/books")
def candidate_books():
    """Books that have collected candidates, with per-status counts."""
    return {"books": _db.footnote_candidate_book_counts()}


@router.get("/books/{book_id}/footnote-candidates")
def list_candidates(book_id: int, status: Optional[str] = None):
    """All candidate rows for a book (optionally one status), plus the same
    review flags the CLI TUI computes: `dup` (a later repeat of a term first
    collected in an earlier chapter) and `already` (the term is already a real
    footnote anchor in this book), and a scan-coverage summary."""
    get_book_or_404(book_id)
    if status is not None and status not in VALID_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid status filter.")
    from footnote_scan_core import dedupe_first_mention, footnote_link_status

    # Flags are computed over ALL rows (dup/first-mention structure must not
    # change with the filter), then filtered.
    rows = _db.list_footnote_candidates(book_id)
    _, repeats = dedupe_first_mention(rows)
    footnotes = _db.get_book_footnotes(book_id)
    by_id = {f["id"]: f for f in footnotes}
    anchors = {(f.get("anchor") or "").strip().lower(): f for f in footnotes}
    bodies = {(f.get("body") or "").strip(): f for f in footnotes}
    first_chapters = {d["id"]: r["chapter_number"] for r in rows
                      for d in repeats.get(r["id"], [])}
    for r in rows:
        r["dup"] = r["id"] in first_chapters
        r["first_chapter"] = first_chapters.get(r["id"])
        r["footnote_status"] = footnote_link_status(r, by_id)
        term = (r.get("term_en") or "").strip().lower()
        match = (anchors.get(term) if term else None) or bodies.get(r["body"].strip())
        r["already"] = bool(match and r["footnote_status"] in (None, "missing"))
        r["covered_chapter"] = match["chapter_number"] if r["already"] else None
    if status:
        rows = [r for r in rows if r["status"] == status]

    scans = _db.get_footnote_scans(book_id)
    return {
        "candidates": rows,
        "scan": {
            "chapters_scanned": len(scans),
            "last_scanned_at": max((s["scanned_at"] for s in scans.values()),
                                   default=None),
        },
    }


@router.put("/footnote-candidates/{cand_id}")
def update_candidate(cand_id: int, payload: CandidateUpdate):
    """Review action: set status and/or inline-edit term_en / body. On a
    placed candidate the footnote follows (see module docstring)."""
    from footnote_scan_core import (CandidateActionError, decide_candidates,
                                    edit_candidate)
    if payload.status is not None and payload.status not in REVIEW_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid status.")
    if payload.body is not None and not payload.body.strip():
        raise HTTPException(status_code=422, detail="Body cannot be empty.")
    existing = _db.get_footnote_candidate(cand_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    if (payload.status, payload.term_en, payload.body) == (None, None, None):
        return {"candidate": existing}
    results = []
    try:
        if payload.term_en is not None or payload.body is not None:
            existing = edit_candidate(_db, cand_id, term_en=payload.term_en, body=payload.body)
        if payload.status == "accepted":
            from footnote_scan_core import review_placements
            results = review_placements(_db, existing["book_id"], [existing], keep=True)
        elif payload.status is not None:
            decide_candidates(_db, [cand_id], payload.status)
    except CandidateActionError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"candidate": _db.get_footnote_candidate(cand_id), "results": results}


@router.post("/footnote-candidates/{cand_id}/place")
def place(cand_id: int):
    """Place an unplaced candidate as a footnote in its chapter (anchored on
    its term_en; first match, skipping a heading line 0). 422 says why when it can't."""
    from footnote_scan_core import CandidateActionError, place_candidate
    if not _db.get_footnote_candidate(cand_id):
        raise HTTPException(status_code=404, detail="Candidate not found.")
    try:
        row = place_candidate(_db, cand_id)
    except CandidateActionError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"candidate": row}


@router.post("/books/{book_id}/footnote-candidates/batch")
def batch_status(book_id: int, payload: BatchStatus):
    """Bulk approve/reject/unmark a set of this book's candidates. Rejecting
    a placed candidate removes its footnote from the chapter."""
    from footnote_scan_core import decide_candidates, review_placements
    get_book_or_404(book_id)
    if payload.status not in (*REVIEW_STATUSES, "place"):
        raise HTTPException(status_code=422, detail="Invalid status.")
    wanted = set(payload.ids)
    rows = [r for r in _db.list_footnote_candidates(book_id) if r["id"] in wanted]
    if payload.status in ("accepted", "place"):
        keep = payload.status == "accepted"
        results = review_placements(_db, book_id, rows, keep=keep)
        updated = sum(r.get("kept", False) if keep else r["outcome"] == "placed"
                      for r in results)
        return {"updated": updated, "results": results}
    return {"updated": decide_candidates(_db, [r["id"] for r in rows], payload.status)}


@router.get("/footnote-candidates/{cand_id}/context")
def candidate_context(cand_id: int):
    """Load clean translation on demand so a reviewer can select an exact anchor."""
    from footnotes import content_to_list, strip_footnotes, is_heading_line
    from footnote_scan_core import book_heading_languages

    row = _db.get_footnote_candidate(cand_id)
    if not row:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    chapter = _db.get_chapter(book_id=row["book_id"], chapter_number=row["chapter_number"])
    if not chapter:
        raise HTTPException(status_code=404, detail="Chapter not found.")
    lines = strip_footnotes(content_to_list(chapter.get("content")))
    source = strip_footnotes(content_to_list(chapter.get("untranslated")))
    term = row.get("term_zh")
    index = next((i for i, line in enumerate(source) if term and term in line), 0)
    start = int(bool(lines) and is_heading_line(lines[0], book_heading_languages(_db, row["book_id"])))
    return {"lines": lines[start:], "source_index": max(0, index - start)}
