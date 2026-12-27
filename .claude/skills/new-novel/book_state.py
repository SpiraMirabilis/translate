"""Inspect metadata, queue, saved chapters, modules, scrape tasks and parked entries."""

from workup import Workup, parser, dump


def main():
    cli = parser(__doc__)
    cli.add_argument(
        "--init",
        action="store_true",
        help="pin current identity in logs/bN/identity.json",
    )
    cli.add_argument("--tasks", type=int, default=5)
    cli.add_argument(
        "--unplaced", action="store_true", help="include full text of parked posts"
    )
    args = cli.parse_args()
    w = Workup(args)
    if args.init and not w.manifest.exists():
        dump(w.manifest, w.record())
    import footnote_scan_core as f

    print(
        {
            k: w.book.get(k)
            for k in (
                "source_language",
                "original_url",
                "source_urls",
                "trad_to_simp",
                "is_public",
                "status",
                "cover_image",
                "modules",
                "tags",
            )
        }
    )
    print("categories", [c["name"] for c in w.book.get("categories") or []])
    print(
        "footnotes",
        f.auto_apply_settings(w.db, w.id),
        "notes length",
        len(f.book_notes(w.db, w.id) or ""),
    )
    with w.db._conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*),MIN(chapter_number),MAX(chapter_number) FROM chapters WHERE book_id=?",
            (w.id,),
        )
        print("saved count/min/max", cur.fetchone())
        cur.execute(
            "SELECT status,COUNT(*),MIN(chapter_number),MAX(chapter_number) FROM queue WHERE book_id=? GROUP BY status",
            (w.id,),
        )
        print("queue status/count/min/max", cur.fetchall())
    s = w.scrape()
    print(
        {
            k: s.get(k)
            for k in (
                "mode",
                "toc_count",
                "cursor_number",
                "cursor_url",
                "number_offset",
                "hold_reason",
                "warnings",
                "unplaced_pending",
            )
        }
    )
    for u in s.get("unplaced") or []:
        print(
            u["id"],
            u["status"],
            u.get("after"),
            u["title"],
            u.get("url"),
            u.get("text") if args.unplaced else "",
        )
    for t in w.tasks()[: args.tasks]:
        r = t.get("result_summary") or {}
        print(
            t["id"],
            t["kind"],
            t["reason"],
            t["status"],
            t.get("last_error"),
            "added",
            len(r.get("added") or []),
            "skipped",
            r.get("skipped_unnumbered"),
        )


if __name__ == "__main__":
    main()
