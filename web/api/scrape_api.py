"""
Admin endpoints for automated source scraping.

The work itself happens in scrape_worker.py (t9-scraper.service), a separate
process that owns the scraper lane. These endpoints only read state and write
rows for it — book_scrape config, scrape_tasks — which it picks up within
seconds. Admin process only.
"""
import json
import os
import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

import scrape_sync

router = APIRouter()

_db = None
_hub = None

HEARTBEAT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         "logs", "scrape_worker.json")
# The worker writes a heartbeat every tick (~10 s); older than this = down.
HEARTBEAT_STALE_SECONDS = 120


def init(db_manager, hub=None):
    global _db, _hub
    _db = db_manager
    _hub = hub


def _worker_status():
    try:
        with open(HEARTBEAT) as f:
            hb = json.load(f)
    except (OSError, ValueError):
        return {"running": False, "age_seconds": None}
    age = time.time() - float(hb.get("at") or 0)
    return {"running": age < HEARTBEAT_STALE_SECONDS, "age_seconds": int(age),
            "state": hb.get("state"), "lane_task_id": hb.get("lane_task_id")}


def _book_or_404(book_id):
    book = _db.get_book(book_id=book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


@router.get("/api/scrape/overview")
def overview():
    known = scrape_sync.load_supported_sites()
    sites = known["sites"] if known else None
    books = _db.list_book_scrapes()
    try:
        gaps = _db.gap_attention_by_book() if scrape_sync.setting("gap_check_enabled") else {}
    except Exception:
        gaps = {}
    for b in books:
        b["site_supported"] = scrape_sync.site_supported(b.get("source_url") or "", sites)
        b["gap_attention"] = gaps.get(b["book_id"], 0)
    return {
        "settings": {
            "enabled": bool(scrape_sync.setting("scrape_enabled")),
            "sweep_hours": scrape_sync.sweep_hours(),
            "chunk_size": scrape_sync.setting("scrape_chunk_size"),
            "default_gap": scrape_sync.setting("scrape_default_gap"),
            "scraper_url": scrape_sync.setting("scraper_url"),
            "has_token": bool(scrape_sync.scraper_token()),
            "failure_limit": scrape_sync.FAILURE_LIMIT,
        },
        "worker": _worker_status(),
        "paused": scrape_sync.load_pause(),
        "supported_sites": known,
        "lane": _db.lane_task(),
        "queued": _db.list_scrape_tasks(statuses=("queued",), order="t.priority, t.id", limit=200),
        "recent": _db.list_scrape_tasks(
            statuses=("done", "failed", "cancelled", "skipped"), limit=40,
            order="t.finished_at DESC, t.id DESC"),
        "books": books,
    }


@router.post("/api/scrape/pause")
def pause():
    """Hold the whole lane, e.g. before restarting the worker or the scraper.
    The worker suspends the job on the scraper (it resumes from its last page
    on Resume), submits nothing new and starts no translations. Persisted, so
    a paused worker comes back up paused."""
    already = scrape_sync.load_pause()
    state = scrape_sync.set_paused(True)
    # The worker does this too on its next tick; doing it here makes the
    # page show "suspending" at once.
    lane = _db.lane_task()
    if lane and lane["status"] in ("running", "blocked"):
        _db.update_scrape_task(lane["id"], status="suspending")
    if not already:
        _db.add_activity_log("scrape", "Scrape: paused"
                             + (f" — suspending {lane.get('book_title') or 'book ' + str(lane['book_id'])}'s job"
                                if lane else ""))
    return {"paused": state, "lane": _db.lane_task()}


@router.post("/api/scrape/resume")
def resume():
    was = scrape_sync.load_pause()
    scrape_sync.set_paused(False)
    if was:
        _db.add_activity_log("scrape", "Scrape: resumed")
    return {"paused": None, "lane": _db.lane_task()}


@router.post("/api/scrape/sites/refresh")
def refresh_sites():
    """Re-read the scraper's /supported_sites now (the worker does it daily).
    A newly listed site onboards its books exactly as the worker's read would."""
    sites = scrape_sync.ScrapeEngine(_db, admin=object()).refresh_sites(force=True)
    known = scrape_sync.load_supported_sites()
    if sites is None or not known:
        raise HTTPException(status_code=502, detail="Could not read the scraper's supported sites.")
    return known


@router.post("/api/scraper-notify")
async def scraper_notify(request: Request):
    """The scraper's "a human is needed" callback: a job stuck on a Cloudflare
    challenge it couldn't clear by itself. Outside session auth (the scraper
    has no cookie); instead every POST must carry X-Scraper-Signature, an
    HMAC-SHA256 of the raw body under SCRAPER_NOTIFY_SECRET, with a timestamp
    no older than five minutes. Writes a red activity-log line naming the book,
    with a noVNC link when scraper_vnc_url is set."""
    from scraper_client import verify_signature
    secret = scrape_sync.notify_secret()
    body = await request.body()
    if not secret or not verify_signature(secret, body, request.headers.get("X-Scraper-Signature", "")):
        raise HTTPException(status_code=401, detail="Bad or missing signature")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="Body is not JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    book_id, title, line, url = await run_in_threadpool(scrape_sync.blocked_notice, _db, payload)
    entities = [{"label": "Solve it in noVNC", "href": url}] if url else None
    if _hub is not None:
        await _hub.log_activity_async("scrape_blocked", line, book_id=book_id, book_name=title,
                                      entities=entities)
    else:
        await run_in_threadpool(_db.add_activity_log, "scrape_blocked", line, book_id=book_id,
                                book_name=title, entities=entities)
    return {"status": "ok", "book_id": book_id}


@router.get("/api/scrape/count")
def attention_count():
    # A forgotten pause stops everything, so it counts too.
    gaps = 0
    if scrape_sync.setting("gap_check_enabled"):
        try:
            gaps = _db.count_gap_attention()
        except Exception:
            gaps = 0
    return {"count": _db.count_scrape_attention(scrape_sync.FAILURE_LIMIT)
            + (1 if scrape_sync.load_pause() else 0) + gaps}


@router.get("/api/books/{book_id}/scrape")
def get_book_scrape(book_id: int):
    book = _book_or_404(book_id)
    state = _db.get_book_scrape(book_id, include_toc=True)
    rows = _db.list_book_scrapes(book_id=book_id)
    heads = rows[0] if rows else {}
    toc = (state.pop("last_toc", None) or {}).get("chapters") or []
    unplaced = state.pop("unplaced", None) or []
    unplaced_pending = [i for i in unplaced if i.get("status") == "pending"]
    unplaced_recent = [{k: v for k, v in i.items() if k != "text"}
                       for i in unplaced if i.get("status") != "pending"][-10:][::-1]
    proposal = scrape_sync.propose_link(
        toc, heads.get("have_max"), state.get("number_offset") or 0,
        our_titles=_db.recent_source_titles(book_id)) if toc else None
    return {
        "book_id": book_id,
        "source_url": book.get("source_url"),
        "book_status": book.get("status"),
        "source_title": book.get("source_title"),
        # Every source row (primary first, confirmed alternates, then search
        # candidates and rejected ones) without their stored TOCs.
        "sources": _db.list_book_sources(book_id),
        "site": scrape_sync.site_of(book.get("source_url") or ""),
        "site_supported": scrape_sync.site_supported(
            book.get("source_url") or "", (scrape_sync.load_supported_sites() or {}).get("sites")),
        "state": state,
        "translated_max": heads.get("translated_max"),
        "queued_max": heads.get("queued_max"),
        "have_max": heads.get("have_max"),
        "queued_count": heads.get("queued_count") or 0,
        "toc": [{"index": i, "title": c.get("title"), "url": c.get("url"),
                 "number": scrape_sync.parse_title_number(c.get("title"))}
                for i, c in enumerate(toc)],
        "cursor_index": scrape_sync.cursor_index(state, toc) if toc else None,
        "proposal": proposal,
        # What an auto-start would use with no per-book override (the
        # override itself is state.run_options.translation_model).
        "default_model": scrape_sync.auto_translate_model(),
        "latest_model": _db.latest_translation_model(book_id),
        "default_gap": scrape_sync.setting("scrape_default_gap"),
        "tasks": _db.list_scrape_tasks(book_id=book_id, limit=15),
        "unplaced": unplaced_pending,
        "unplaced_recent": unplaced_recent,
    }


class RunOptions(BaseModel):
    # Blank/None = follow the global scrape_translation_model.
    translation_model: Optional[str] = None
    no_review: bool = True
    save_as_draft: bool = False


class BookScrapeUpdate(BaseModel):
    mode: Optional[str] = None
    auto_gap: Optional[int] = None
    clear_auto_gap: bool = False
    number_offset: Optional[int] = None
    run_options: Optional[RunOptions] = None
    clear_hold: bool = False
    clear_warnings: bool = False


@router.put("/api/books/{book_id}/scrape")
def update_book_scrape(book_id: int, req: BookScrapeUpdate):
    book = _book_or_404(book_id)
    fields = {}
    if req.mode is not None:
        if req.mode not in scrape_sync.MODES:
            raise HTTPException(status_code=400, detail="mode must be off, queue or auto")
        if req.mode != "off" and not (book.get("source_url") or "").strip():
            raise HTTPException(status_code=400, detail="Set the book's source URL first.")
        fields["mode"] = req.mode
        if req.mode != "off":
            fields["consecutive_failures"] = 0
    if req.clear_auto_gap:
        fields["auto_gap"] = None
    elif req.auto_gap is not None:
        if req.auto_gap < 0:
            raise HTTPException(status_code=400, detail="auto_gap must be >= 0")
        fields["auto_gap"] = req.auto_gap
    if req.number_offset is not None:
        fields["number_offset"] = req.number_offset
    if req.run_options is not None:
        opts = req.run_options.model_dump()
        model = (opts.get("translation_model") or "").strip()
        if model and not scrape_sync.valid_model_spec(model):
            raise HTTPException(status_code=400, detail="Model must be provider:model")
        opts["translation_model"] = model or None
        fields["run_options"] = opts
    if req.clear_hold:
        fields["hold_reason"] = None
        fields["last_error"] = None
        # Clearing a failed link check means "continue anyway".
        fields["cursor_unverified"] = 0
    if req.clear_warnings:
        fields["warnings"] = None
    if fields:
        _db.update_book_scrape(book_id, **fields)
    return get_book_scrape(book_id)


class CheckRequest(BaseModel):
    catchup: bool = False
    # Run it exactly as the daily check would (scrape new chapters and maybe
    # auto-translate when the book's mode says so), just now.
    like_daily: bool = False


@router.post("/api/books/{book_id}/scrape/check")
def check_now(book_id: int, req: CheckRequest = CheckRequest()):
    book = _book_or_404(book_id)
    if not (book.get("source_url") or "").strip():
        raise HTTPException(status_code=400, detail="This book has no source URL.")
    if _db.has_open_scrape_task(book_id, kinds=("toc",)):
        raise HTTPException(status_code=409, detail="A TOC check for this book is already queued.")
    task_id = scrape_sync.enqueue_check(_db, book_id, catchup=req.catchup,
                                        reason="forced" if req.like_daily else "manual")
    return {"status": "queued", "task_id": task_id}


class LinkRequest(BaseModel):
    index: int
    chapter_number: Optional[int] = None


@router.post("/api/books/{book_id}/scrape/link")
def link(book_id: int, req: LinkRequest):
    _book_or_404(book_id)
    try:
        result = scrape_sync.link_book(_db, book_id, req.index, req.chapter_number)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", **result}


class BackfillRequest(BaseModel):
    from_index: int
    to_index: Optional[int] = None


@router.post("/api/books/{book_id}/scrape/backfill")
def backfill(book_id: int, req: BackfillRequest):
    _book_or_404(book_id)
    state = _db.get_book_scrape(book_id)
    if _db.has_open_scrape_task(book_id, kinds=("chapters",)):
        raise HTTPException(status_code=409, detail="A chapter scrape for this book is already queued or running.")
    # A book with nothing in it yet: link before the first entry, so the
    # backfill moves the cursor and the daily check carries on from its end.
    if not state.get("linked") and not _db.existing_chapter_numbers(book_id):
        scrape_sync.link_book(_db, book_id, -1)
    try:
        task_id = scrape_sync.enqueue_backfill(_db, book_id, req.from_index, req.to_index)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "queued", "task_id": task_id}


class UnplacedDecision(BaseModel):
    action: str                         # discard | append | queue
    chapter_number: Optional[int] = None


@router.post("/api/books/{book_id}/scrape/unplaced/{item_id}")
def resolve_unplaced(book_id: int, item_id: str, req: UnplacedDecision):
    """Decide a parked unnumbered entry: discard it, append it to the end of a
    chapter (default: the one it followed), or queue it as its own chapter."""
    _book_or_404(book_id)
    try:
        done = scrape_sync.resolve_unplaced(_db, book_id, item_id, req.action, req.chapter_number)
    except scrape_sync.UnplacedError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    return {"status": "ok", "done": done}


@router.post("/api/scrape/tasks/{task_id}/cancel")
def cancel_task(task_id: int):
    task = _db.get_scrape_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["status"] == "queued":
        _db.update_scrape_task(task_id, status="cancelled", finished_at=scrape_sync.now_iso())
    elif task["status"] in ("running", "blocked", "suspending"):
        # The worker cancels the scraper job on its next poll.
        _db.update_scrape_task(task_id, status="cancelling")
    else:
        raise HTTPException(status_code=409, detail=f"Task is already {task['status']}.")
    return _db.get_scrape_task(task_id)


@router.post("/api/scrape/tasks/{task_id}/retry")
def retry_task(task_id: int):
    """Run a failed/cancelled task again, or a queued one now (skips its backoff)."""
    task = _db.get_scrape_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["status"] in ("running", "blocked", "cancelling", "suspending"):
        raise HTTPException(status_code=409, detail="Task is on the scraper right now.")
    if task["status"] == "done":
        raise HTTPException(status_code=409, detail="Task already finished.")
    _db.update_scrape_task(task_id, status="queued", not_before=None, attempts=0,
                           finished_at=None, last_error=None)
    return _db.get_scrape_task(task_id)


# ---------------------------------------------------------------------------
# Gap checker: findings, alternate sources, Replace (gap_check.py, alt_sources.py)
# ---------------------------------------------------------------------------

_LIVE_FINDINGS = ("open", "ready", "dismissed", "fixed")


def _translating(book_id):
    from web.api import queue_api
    reg = getattr(queue_api, "_registry", None)
    return bool(reg and book_id in reg.running_book_ids())


def _finding_view(f):
    d = dict(f.get("detail") or {})
    alt = d.pop("alt", None)
    if alt:
        lines = [l for l in alt.get("lines") or [] if str(l).strip()]
        d["alt"] = {k: v for k, v in alt.items() if k != "lines"}
        d["alt"]["preview"] = lines[:3]
    return {**{k: v for k, v in f.items() if k != "detail"}, "detail": d}


@router.get("/api/books/{book_id}/gaps")
def get_gaps(book_id: int, all: bool = False):
    """The book's gap findings (actionable ones unless all=true), its sources
    and the last title search."""
    import alt_sources
    book = _book_or_404(book_id)
    findings = _db.list_gap_findings(book_id, statuses=None if all else _LIVE_FINDINGS)
    search = alt_sources.last_search(_db, book_id)
    return {
        "book_id": book_id,
        "title": book.get("title"),
        "source_title": book.get("source_title"),
        "enabled": bool(scrape_sync.setting("gap_check_enabled")),
        "audited_at": _db.get_book_scrape(book_id).get("gap_audited_at"),
        "findings": [_finding_view(f) for f in findings],
        "sources": _db.list_book_sources(book_id),
        "search": search and {k: search.get(k) for k in
                              ("id", "status", "created_at", "finished_at", "result_summary", "last_error")},
        "translating": _translating(book_id),
    }


@router.post("/api/books/{book_id}/gaps/audit")
async def run_gap_audit(book_id: int):
    """Audit now (Jev may be asked about new short chapters) and plan the
    scraper work; the worker runs it."""
    import alt_sources
    import gap_check
    _book_or_404(book_id)

    def work():
        found = gap_check.store_audit(_db, book_id)
        planned = alt_sources.plan_fetches(_db, book_id)
        return {"findings": sum(1 for f in found if gap_check.is_actionable(f)), "planned": planned}
    return await run_in_threadpool(work)


def _start_retranslation(book_id, count):
    """Translate the `count` re-queued chapters now (they sit at the front of
    the queue), with the model auto-translate would use — never the
    chapters' own stamped model."""
    from web.api import queue_api
    opts = (_db.get_book_scrape(book_id).get("run_options") or {})
    req = queue_api.ProcessNextRequest(
        book_id=book_id, translation_model=scrape_sync.auto_translate_model(opts),
        no_review=opts.get("no_review", True), auto_process=True, max_chapters=count)
    try:
        return queue_api._submit(req)
    except HTTPException as e:
        return {"status": "not started", "detail": e.detail}


@router.get("/api/gaps")
def list_all_gaps(statuses: str = "open,ready", kinds: str = ""):
    """Gap findings across every book, grouped by book (the Gaps page)."""
    want = tuple(x for x in statuses.split(",") if x) or None
    kind_list = tuple(x for x in kinds.split(",") if x) or None
    findings = _db.list_gap_findings(statuses=want, kinds=kind_list)
    books = {}
    for f in findings:
        b = books.get(f["book_id"])
        if b is None:
            book = _db.get_book(f["book_id"]) or {}
            b = books[f["book_id"]] = {
                "book_id": f["book_id"], "title": book.get("title"),
                "translating": _translating(f["book_id"]),
                "audited_at": (_db.get_book_scrape(f["book_id"]) or {}).get("gap_audited_at"),
                "findings": []}
        b["findings"].append(_finding_view(f))
    # Every kind/status present across all findings, for the filter chips.
    counts = {"kind": {}, "status": {}}
    for f in _db.list_gap_findings(statuses=("open", "ready", "fixed", "dismissed", "resolved")):
        counts["kind"][f["kind"]] = counts["kind"].get(f["kind"], 0) + 1
        counts["status"][f["status"]] = counts["status"].get(f["status"], 0) + 1
    order = sorted(books.values(), key=lambda b: (-sum(f["status"] == "ready" for f in b["findings"]),
                                                  (b["title"] or "").lower()))
    return {"enabled": bool(scrape_sync.setting("gap_check_enabled")), "books": order, "counts": counts}


@router.get("/api/gaps/count")
def gaps_count():
    """Findings needing a look: text ready to Replace, or a placeholder or
    duplicate still waiting for it."""
    try:
        return {"count": _db.count_gap_findings_attention()}
    except Exception:
        return {"count": 0}


@router.post("/api/books/{book_id}/gaps/replace-all")
def replace_all_gaps(book_id: int):
    """Replace every ready finding of the book and retranslate the saved ones
    in one job (one Replace at a time would be refused from the second on,
    while the first translates)."""
    import alt_sources
    book = _book_or_404(book_id)
    out = alt_sources.replace_ready(_db, book_id, translating=_translating(book_id))
    done = [r for r in out["results"] if r["action"] in ("requeued", "queue_updated", "added")]
    if not done and out["results"]:
        raise HTTPException(status_code=409, detail="; ".join(
            f"ch{r['chapter_number']}: {r['detail']}" for r in out["results"]))
    if out["requeued"]:
        out["start"] = _start_retranslation(book_id, out["requeued"])
    if done:
        try:
            _db.add_activity_log("scrape", f"Gap fix ({book.get('title')}): replaced ch"
                                           + ", ch".join(str(r["chapter_number"]) for r in sorted(
                                               done, key=lambda r: r["chapter_number"])))
        except Exception:
            pass
    return out


@router.get("/api/books/{book_id}/gaps/ranges")
async def gap_ranges(book_id: int):
    """Missing-chapter ranges and what each source says about them (the Gaps
    window): which source lists exactly the missing chapters, and the
    renumbering that would make one fit."""
    import gap_repair
    _book_or_404(book_id)
    out = await run_in_threadpool(gap_repair.view, _db, book_id)
    return {**out, "translating": _translating(book_id)}


class RangeRequest(BaseModel):
    first: int
    last: int
    source_id: Optional[int] = None


@router.post("/api/books/{book_id}/gaps/fill")
def fill_gap_range(book_id: int, req: RangeRequest):
    """Fetch a missing range from a source that lists exactly those chapters
    and queue each at its number (the worker runs it, a chunk at a time)."""
    import gap_repair
    book = _book_or_404(book_id)
    try:
        task_id = gap_repair.fill_range(_db, book_id, req.first, req.last, req.source_id)
    except gap_repair.RepairError as e:
        raise HTTPException(status_code=409, detail=str(e))
    try:
        _db.add_activity_log("scrape", f"Gap fill ({book.get('title')}): fetching ch{req.first}–{req.last}")
    except Exception:
        pass
    return {"status": "queued", "task_id": task_id}


@router.post("/api/books/{book_id}/gaps/shift")
def shift_gap_run(book_id: int, req: RangeRequest):
    """Renumber our chapters first..last down by one — only the shift the
    range analysis suggests right now. Changes those chapters' URLs."""
    import gap_repair
    _book_or_404(book_id)
    try:
        out = gap_repair.shift_run(_db, book_id, req.first, req.last, translating=_translating(book_id))
    except gap_repair.RepairError as e:
        raise HTTPException(status_code=409, detail=str(e))
    try:
        import gap_check
        gap_check.store_audit(_db, book_id)    # the hole it closed resolves now
    except Exception:
        pass
    return out


class GapAction(BaseModel):
    action: str            # replace | dismiss | reopen | fetch (an alt_gap chapter)


@router.post("/api/books/{book_id}/gaps/{finding_id}")
def act_on_gap(book_id: int, finding_id: int, req: GapAction):
    import alt_sources
    _book_or_404(book_id)
    f = _db.get_gap_finding(finding_id)
    if not f or f["book_id"] != book_id:
        raise HTTPException(status_code=404, detail="No such finding")
    if req.action == "dismiss":
        _db.update_gap_finding(finding_id, status="dismissed")
        return {"status": "dismissed"}
    if req.action == "reopen":
        _db.update_gap_finding(finding_id, status="ready" if (f.get("detail") or {}).get("alt") else "open")
        return {"status": "reopened"}
    if req.action == "fetch":
        try:
            task_id = alt_sources.fetch_alt_gap(_db, book_id, f)
        except alt_sources.ReplaceError as e:
            raise HTTPException(status_code=409, detail=str(e))
        return {"status": "queued" if task_id else "already queued", "task_id": task_id}
    if req.action != "replace":
        raise HTTPException(status_code=400, detail="action must be replace, dismiss, reopen or fetch")
    try:
        out = alt_sources.replace_chapter(_db, book_id, finding_id, translating=_translating(book_id))
    except alt_sources.ReplaceError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if out["action"] == "requeued":
        out["start"] = _start_retranslation(book_id, 1)
    title = (_db.get_book(book_id) or {}).get("title")
    d = f.get("detail") or {}
    try:
        if out["action"] == "removed":
            msg = f"removed ch{f['chapter_number']}, a repeat of ch{d.get('of')} (same title, nothing between on any source)"
        else:
            msg = (f"ch{d.get('target') or f['chapter_number']} replaced with the text "
                   f"from {(d.get('alt') or {}).get('site')}")
        _db.add_activity_log("scrape", f"Gap fix ({title}): {msg}")
    except Exception:
        pass
    return out


@router.post("/api/books/{book_id}/sources/search")
def search_sources(book_id: int):
    import alt_sources
    book = _book_or_404(book_id)
    if not (book.get("source_title") or "").strip():
        raise HTTPException(status_code=400, detail="Set the book's original title first: the search uses it.")
    tid = alt_sources.enqueue_search(_db, book_id, force=True)
    if not tid:
        raise HTTPException(status_code=409, detail="A search for this book is already waiting or running.")
    return {"task_id": tid}


class SourceAction(BaseModel):
    action: str            # confirm | reject | forget | recheck
    url: Optional[str] = None


@router.post("/api/books/{book_id}/sources")
def add_source(book_id: int, req: SourceAction):
    """Add an alternate by hand (action=confirm with url): it joins the list
    and its TOC is read and scored."""
    import alt_sources
    book = _book_or_404(book_id)
    if not req.url:
        raise HTTPException(status_code=400, detail="url is required")
    from web.api.books import _normalize_source_urls
    urls = _normalize_source_urls((book.get("source_urls") or []) + [req.url])
    _db.update_book(book_id, source_urls=urls)
    from db.sources_repo import clean_source_urls
    key = scrape_sync.url_key(clean_source_urls([req.url])[0])
    row = next((s for s in _db.list_book_sources(book_id) if s["url_key"] == key), None)
    if row and not row["primary"]:
        alt_sources.enqueue_alt_toc(_db, book_id, row["id"])
    return {"source": row}


@router.post("/api/books/{book_id}/sources/{source_id}")
def act_on_source(book_id: int, source_id: int, req: SourceAction):
    import alt_sources
    book = _book_or_404(book_id)
    s = _db.get_book_source(source_id)
    if not s or s["book_id"] != book_id:
        raise HTTPException(status_code=404, detail="No such source")
    if req.action == "confirm":
        urls = book.get("source_urls") or []
        if s["url"] not in urls:
            _db.update_book(book_id, source_urls=urls + [s["url"]])
        alt_sources.plan_fetches(_db, book_id)
        return {"status": "confirmed"}
    if req.action == "reject":
        if s["primary"]:
            raise HTTPException(status_code=400, detail="The primary can't be rejected; change it in Edit Book.")
        if s["status"] == "confirmed":
            _db.update_book(book_id, source_urls=[u for u in book.get("source_urls") or []
                                                  if scrape_sync.url_key(u) != s["url_key"]])
            # Dropping it from the list deletes the row; keep it as rejected so a
            # later search doesn't offer it again.
            _db.add_book_source(book_id, s["url"], status="rejected", found_via=s["found_via"])
        else:
            _db.update_book_source(source_id, status="rejected",
                                   detail={**(s.get("detail") or {}), "rejected_by": "admin"})
        return {"status": "rejected"}
    if req.action == "forget":
        if not _db.delete_book_source(source_id):
            raise HTTPException(status_code=400, detail="Only a candidate or rejected source can be forgotten.")
        return {"status": "forgotten"}
    if req.action == "recheck":
        return {"task_id": alt_sources.enqueue_alt_toc(_db, book_id, source_id)}
    raise HTTPException(status_code=400, detail="action must be confirm, reject, forget or recheck")
