"""
Reader activity stats endpoint (admin, session-auth via AuthMiddleware).

Returns the same aggregated data as the reader_stats.py CLI, shaped for the
web GUI.
"""

import asyncio

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from reader_stats_core import collect_reader_stats, parse_duration, resolve_ips

router = APIRouter(tags=["reader-stats"])

# Hard cap on IPs accepted per ip-info request, to bound DNS/IPInfo fan-out.
_MAX_IPS_PER_REQUEST = 5000

_db_manager = None


def init(db_manager):
    global _db_manager
    _db_manager = db_manager


@router.get("/api/reader-stats")
async def get_reader_stats(
    duration: str = Query("24h"),
    group_by: str = Query("ip", pattern="^(ip|book)$"),
    book_id: int | None = None,
):
    try:
        parse_duration(duration)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # resolve=False: pure SQL + aggregation, no per-IP DNS/geo. The page paints
    # immediately and enriches IPs via POST /api/reader-stats/ip-info below.
    # to_thread keeps the blocking SQLite work off the event loop.
    return await asyncio.to_thread(
        collect_reader_stats, _db_manager, duration, group_by=group_by, resolve=False, book_id=book_id
    )


class IpInfoRequest(BaseModel):
    ips: list[str]


@router.post("/api/reader-stats/ip-info")
async def get_reader_stats_ip_info(req: IpInfoRequest):
    """Resolve a batch of IPs to hostname/geo. Parallelized + cached server-side."""
    ips = req.ips[:_MAX_IPS_PER_REQUEST]
    return await asyncio.to_thread(resolve_ips, ips)


@router.get("/api/reader-stats/overview")
def overview(duration: str = "24h", book_id: int | None = Query(None, ge=1)):
    """Bounded time series, ranked books and last persistent activity. No IPs leave this query."""
    from datetime import datetime, timezone, timedelta
    from contextlib import closing
    import math

    now = datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)
    try:
        delta = parse_duration(duration)
        start = now - delta
        if start >= now:
            raise ValueError("Choose a positive window such as 30m, 12h or 7d")
    except (OverflowError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    seconds = int(delta.total_seconds())
    step = next(
        (s for s in (60, 300, 900, 3600, 21600, 43200, 86400) if seconds <= s * 48),
        math.ceil(seconds / 48 / 86400) * 86400,
    )
    buckets = [
        dict(at=(start + timedelta(seconds=i)).isoformat() + "Z", views=0, downloads=0)
        for i in range(0, seconds, step)
    ]
    db = _db_manager
    sqlite = db.backend.name == "sqlite"
    where = " WHERE viewed_at >= ? AND viewed_at <= ?"
    args = [start.isoformat(), now.isoformat()]
    if book_id is not None:
        where += " AND book_id=?"
        args.append(book_id)
    connect = db.backend.get_readonly_connection if sqlite else db.get_connection
    with closing(connect()) as conn:
        cursor = conn.cursor()
        if sqlite:
            cursor.execute("BEGIN")
        cursor.execute("SELECT id,title FROM books")
        titles = dict(cursor.fetchall())
        cursor.execute(
            "SELECT MAX(viewed_at) FROM reader_log" + (" WHERE book_id=?" if book_id else ""),
            (book_id,) if book_id else (),
        )
        latest = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(DISTINCT ip) FROM reader_log" + where + " AND chapter_number>0", args
        )
        ips = cursor.fetchone()[0]
        cursor.execute(
            """SELECT book_id, SUM(chapter_number>0), SUM(chapter_number=0), SUM(chapter_number=-1),
            COUNT(DISTINCT CASE WHEN chapter_number>0 THEN ip END),MAX(viewed_at)
            FROM reader_log""" + where + " GROUP BY book_id ORDER BY 2 DESC,3 DESC,1",
            args,
        )
        books = [
            dict(
                id=b,
                title=titles.get(b, f"Book {b}"),
                views=int(v),
                epub=int(e),
                azw3=int(a),
                addresses=n,
                last=last + "Z",
            )
            for b, v, e, a, n, last in cursor.fetchall()
        ]
        # All stored reader timestamps are UTC. Group at the database to keep
        # even a multi-month range out of the browser and Python heap.
        elapsed = (
            "strftime('%s',viewed_at) - strftime('%s',?)"
            if sqlite
            else "TIMESTAMPDIFF(SECOND,?,viewed_at)"
        )
        slot = f"CAST(({elapsed}) / ? AS INTEGER)" if sqlite else f"floor(({elapsed}) / ?)"
        cursor.execute(
            f"""SELECT {slot}, SUM(chapter_number>0),
                         SUM(chapter_number<=0) FROM reader_log""" + where + " GROUP BY 1",
            [start.isoformat(), step, *args],
        )
        for index, views, downloads in cursor.fetchall():
            bucket = buckets[min(int(index), len(buckets) - 1)]
            bucket["views"] += int(views)
            bucket["downloads"] += int(downloads)
        top = []
        if book_id is not None:
            cursor.execute(
                "SELECT chapter_number,COUNT(*),COUNT(DISTINCT ip) FROM reader_log"
                + where
                + " AND chapter_number>0 GROUP BY chapter_number ORDER BY 2 DESC,1 LIMIT 12",
                args,
            )
            top = [dict(chapter=n, views=v, addresses=a) for n, v, a in cursor.fetchall()]
    return dict(
        books=books,
        addresses=ips,
        latest=latest + "Z" if latest else None,
        now=now.isoformat() + "Z",
        buckets=buckets,
        step=step,
        top=top,
    )
