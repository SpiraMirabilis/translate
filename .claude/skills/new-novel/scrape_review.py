"""Review pending posts, resolve one by ID, or update a verified scrape cursor after queue repairs."""

from workup import Workup, parser, dump, require
from queue_audit import snapshot
from queue_repair import digest
import scrape_sync


def main():
    cli = parser(__doc__, write=True)
    cli.add_argument("--reviewed", help="digest of the exact preview")
    sub = cli.add_subparsers(dest="action", required=True)
    for action in ("discard", "queue", "append"):
        cmd = sub.add_parser(action)
        cmd.add_argument("item_id")
        if action != "discard":
            cmd.add_argument("number", type=int)
    cmd = sub.add_parser("cursor")
    cmd.add_argument("position", type=int, help="one-based TOC position")
    cmd.add_argument("number", type=int)
    cmd.add_argument("--clear-warnings", action="store_true")
    args = cli.parse_args()
    w = Workup(args)
    s = w.scrape()
    saved, queue = snapshot(w)
    require(not s.get("hold_reason"), "Review scrape hold first")
    require(
        all(r["status"] == "queued" and not r["retranslation"] for r in queue),
        "Queue busy",
    )
    if args.action == "cursor":
        toc = s["last_toc"]["chapters"]
        require(1 <= args.position <= len(toc), "Invalid TOC position")
        entry = toc[args.position - 1]
        numbers = [r["number"] for r in saved + queue]
        require(
            numbers == list(range(1, len(numbers) + 1)) and args.number in numbers,
            "Verify the complete chapter sequence before updating the cursor",
        )
        require(not s.get("unplaced_pending"), "Resolve pending posts first")
        heading = scrape_sync.parse_title_number(entry.get("title"))
        offset = (
            args.number - heading
            if heading is not None
            else s.get("number_offset") or 0
        )
        plan = dict(
            position=args.position,
            target_offset=offset,
            entry=entry,
            number=args.number,
            clear=args.clear_warnings,
            warnings=s.get("warnings"),
            cursor=s.get("cursor_url"),
            offset=s.get("number_offset"),
            current=s.get("cursor_number"),
        )
    else:
        items = [
            u
            for u in s.get("unplaced") or []
            if u["id"] == args.item_id and u["status"] == "pending"
        ]
        require(len(items) == 1, "Missing or already resolved item")
        item = items[0]
        number = getattr(args, "number", None)
        if args.action == "append":
            require(
                sum(r["number"] == number for r in queue) == 1
                and not any(r["number"] == number for r in saved),
                "Append only to one waiting queue row",
            )
        if args.action == "queue":
            require(
                number > 0 and not any(r["number"] == number for r in saved + queue),
                "Number unavailable",
            )
            print(
                "Queued at tail. Audit order and use a move operation for an interior gap."
            )
        plan = dict(action=args.action, number=number, item=item)
    print(plan)
    key = digest([w.record(), plan, saved, queue])
    if not args.apply:
        print("Review before adding --apply --reviewed", key, "before the subcommand")
        return
    require(key == args.reviewed, "Preview changed")
    w.check_idle()
    w.refresh()
    require(w.scrape() == s and snapshot(w) == (saved, queue), "Book changed")
    dump(w.path / f"scrape-before-{key}.json", plan)
    if args.action == "cursor":
        if (
            entry["url"] != s.get("cursor_url")
            or args.number != s.get("cursor_number")
            or offset != s.get("number_offset")
        ):
            print(scrape_sync.link_book(w.db, w.id, args.position - 1, args.number))
        current = w.scrape()
        require(
            current["cursor_url"] == entry["url"]
            and current["cursor_number"] == args.number
            and current["number_offset"] == offset,
            "Cursor mismatch",
        )
        if args.clear_warnings:
            require(current.get("warnings") == s.get("warnings"), "New warnings")
            w.db.update_book_scrape(w.id, warnings=None)
            require(not w.scrape().get("warnings"), "Warnings remain")
    else:
        print(
            scrape_sync.resolve_unplaced(w.db, w.id, args.item_id, args.action, number)
        )
        require(
            not any(
                u["id"] == args.item_id and u["status"] == "pending"
                for u in w.db.get_unplaced(w.id)
            ),
            "Still pending",
        )
        if args.action == "queue":
            require(w.db.queue_row_for_chapter(w.id, number), "No queue row created")


if __name__ == "__main__":
    main()
