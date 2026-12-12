"""Local delivery evidence for the studio. Never performs network calls."""

from datetime import datetime
import os
import json
import ebook_build


def record_epub(db, book_id, chapters, version):
    if getattr(getattr(db, "backend", None), "name", None) != "sqlite":
        return
    from web.services.wp_client import compute_hash

    manifest = {ch["chapter"]: compute_hash(ch["content"], title=ch["title"]) for ch in chapters}
    with db._conn() as conn:
        conn.execute(
            """INSERT INTO release_events(book_id,channel,revision,status,at)
                     VALUES (?,'epub',?,?,?)""",
            (book_id, json.dumps(manifest), str(version or ""), datetime.now().isoformat()),
        )


def release_view(db, book, offset, limit=50):
    from web.services.wp_client import compute_hash

    book_id = book["id"]
    now = datetime.now().astimezone()
    stamp = now.replace(tzinfo=None).isoformat()
    summaries = db.list_chapters(book_id)
    wp = {r["chapter_number"]: r for r in db.get_all_wp_states(book_id)}
    nu = db.get_book_nu(book_id)
    with db._conn(dict_rows=True) as conn:
        releases = {
            r["chapter_number"]: dict(r)
            for r in conn.execute("SELECT * FROM nu_releases WHERE book_id=?", (book_id,))
        }
        events = [
            dict(event)
            for event in conn.execute(
                """SELECT channel, chapter_number, status, at,
                CASE WHEN channel='epub' THEN NULL ELSE revision END AS revision
                FROM release_events WHERE book_id=? ORDER BY id DESC LIMIT 60""",
                (book_id,),
            )
        ]
        build = conn.execute(
            "SELECT * FROM release_events WHERE book_id=? AND channel='epub' "
            "ORDER BY id DESC LIMIT 1",
            (book_id,),
        ).fetchone()
    path = os.path.join(db._epub_cache_dir(), f"{book_id}.epub")
    version = ebook_build.served_version(path)
    hashes = json.loads(build["revision"]) if version and build and build["status"] == version else {}
    rows = []
    selected = summaries[offset : offset + limit]
    for ch in db.get_chapters_bulk(book_id, [r["chapter"] for r in selected]):
        n = ch["chapter"]
        revision = compute_hash(ch["content"], title=ch.get("title") or f"Chapter {n}")
        at = ch["published_at"]
        reader = "draft" if not at else "scheduled" if at > stamp else "live"
        if not book.get("is_public"):
            reader = "private"
        when = max(at or stamp, stamp)
        sequence = [r["chapter"] for r in summaries if r["published_at"] and r["published_at"] <= when]
        prev = max((k for k in sequence if k < n), default=None)
        nxt = min((k for k in sequence if k > n), default=None)
        wp_hash = (wp.get(n) or {}).get("content_hash")
        ebook = hashes.get(str(n))

        def state(value):
            return "current" if value == revision else "stale" if value else "unknown"

        release = releases.get(n, {})
        status = release.get("status") or (
            "waiting"
            if nu.get("mode") == "auto" and n >= (nu.get("start_chapter") or 1) and reader == "live"
            else "off"
        )
        if status == "check":
            status = "uncertain"
        elif status in ("queued", "waiting") and nu.get("hold_reason"):
            status = "blocked"
        rows.append(
            dict(
                chapter=n,
                title=ch["title"],
                published_at=at,
                reader=reader,
                revision=revision,
                previous=prev,
                next=nxt,
                wordpress=state(wp_hash),
                wp_hash=wp_hash,
                epub=state(ebook),
                epub_hash=ebook,
                release=status,
                error=release.get("error"),
                submitted=release.get("submitted_at"),
            )
        )
    return dict(
        rows=rows,
        events=events,
        now=now.isoformat(timespec="seconds"),
        zone=now.tzname(),
        version=version,
        hold=nu.get("hold_detail") or nu.get("hold_reason"),
        total=len(summaries),
    )
