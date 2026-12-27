"""Preview exact queue edits. Applying requires the digest of the reviewed plan and an idle book."""

import copy
import hashlib
import json
import re
from datetime import datetime
from workup import Workup, parser, load, dump, require
from queue_audit import snapshot, tidy, HEADING
from novel_links import check_mirror


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def numbered(title, number):
    require(HEADING.match(title or ""), f"Missing numbered heading: {title}")
    return f"第{number}章 " + HEADING.sub("", title).strip()


def insert(op, original):
    url = check_mirror(op["url"], original)
    require(op["title"].strip(), "Empty chapter title")
    lines = op["lines"]
    require(
        isinstance(lines, list)
        and all(isinstance(x, str) for x in lines)
        and any(x.strip() for x in lines),
        "Expected processed chapter lines",
    )
    return dict(
        id=None,
        number=op["number"],
        title=op["title"],
        lines=lines,
        metadata={"source_url": url, "source_title": op["title"]},
        status="queued",
    )


def prepare(rows, saved, operations, *, markers=False, sequential=False, original=None):
    """Transform a copy only. Row IDs disambiguate repeated source numbers."""
    result = copy.deepcopy(rows)
    require(
        all(
            r["status"] in ("queued", "pending") and not r.get("retranslation")
            for r in result
        ),
        "Processing, retranslation or unsupported queue state",
    )
    for op in operations:
        kind = op["op"]
        hits = [
            i
            for i, r in enumerate(result)
            if r["id"] == op["id"] and r["id"] is not None
        ]
        require(len(hits) == 1, f"Missing queue ID {op['id']}")
        i = hits[0]
        row = result[i]
        if kind == "drop":
            require(
                op.get("title") == row["title"] and op.get("title"),
                "Drop requires exact title",
            )
            result.pop(i)
        elif kind == "split":
            heading = op["heading"]
            require(
                heading and row["lines"].count(heading) == 1,
                "Missing or repeated split heading",
            )
            k = row["lines"].index(heading)
            extra = insert({**op, "lines": row["lines"][k + 1 :]}, original)
            row["lines"] = row["lines"][:k]
            while row["lines"] and not row["lines"][-1].strip():
                row["lines"].pop()
            while extra["lines"] and not extra["lines"][0].strip():
                extra["lines"].pop(0)
            require(row["lines"], "Split empties first chapter")
            extra["metadata"]["splitFrom"] = row["number"]
            result.insert(i + 1, extra)
        elif kind == "insert":
            result.insert(i + 1, insert(op, original))
        elif kind == "range":
            entries = op["chapters"]
            require(entries and isinstance(entries, list), "Empty range")
            result[i + 1 : i + 1] = [insert(entry, original) for entry in entries]
        elif kind == "move":
            target = op["position"]
            require(
                type(target) is int and 1 <= target <= len(result),
                "Expected one-based queue index",
            )
            result.insert(target - 1, result.pop(i))
        elif kind == "line":
            k = op["index"]
            require(
                0 <= k < len(row["lines"])
                and row["lines"][k] == op["old"]
                and isinstance(op["new"], str),
                "Stale line",
            )
            row["lines"][k] = op["new"]
            require(any(x.strip() for x in row["lines"]), "Empty chapter")
        elif kind == "replace":
            old, new = op["old"], op["new"]
            require(
                old and sum(x.count(old) for x in row["lines"]) == op.get("count", 1),
                f"Unexpected hit count in {row['id']}",
            )
            row["lines"] = [x.replace(old, new) for x in row["lines"]]
            require(any(x.strip() for x in row["lines"]), "Empty chapter")
        elif kind == "rename":
            require(
                row["title"] == op["old"] and op["title"].strip(),
                "Stale or empty title",
            )
            row["title"] = op["title"]
        elif kind == "renumber":
            row["number"] = op["number"]
            row["title"] = numbered(row["title"], row["number"])
        else:
            raise SystemExit(f"Unknown operation {kind}")
    if sequential:
        require(
            saved == list(range(1, len(saved) + 1)),
            "Saved chapters must be a continuous prefix",
        )
        for n, row in enumerate(result, len(saved) + 1):
            if n != row["number"]:
                row["title"] = numbered(row["title"], n)
                row["number"] = n
    if markers:
        for row in result:
            row["title"] = tidy(row["title"])
    require(result or not rows, "Refusing to empty the whole queue")
    if sequential or any(
        op["op"] in ("split", "insert", "range", "move", "drop", "renumber")
        for op in operations
    ):
        numbers = saved + [r["number"] for r in result]
        require(
            all(type(n) is int and n > 0 for n in numbers)
            and numbers == sorted(set(numbers)),
            "Plan would leave collisions or out-of-order rows",
        )
    for row in result:
        match = HEADING.match(row["title"] or "")
        if match:
            require(
                int(re.search(r"\d+", match[0])[0]) == row["number"],
                "Number and title disagree",
            )
    return result


def changes(rows, result):
    before = {r["id"]: r for r in rows}
    remaining = {r["id"] for r in result}
    edits = [("drop", r["id"], r["title"]) for r in rows if r["id"] not in remaining]
    for i, r in enumerate(result):
        old = before.get(r["id"])
        if not old:
            edits.append(("insert", i + 1, r["title"], r["metadata"]))
            continue
        if i >= len(rows) or rows[i]["id"] != r["id"]:
            edits.append(("move", r["id"], i + 1))
        if (old["number"], old["title"]) != (r["number"], r["title"]):
            edits.append(
                (
                    "heading",
                    r["id"],
                    old["number"],
                    old["title"],
                    r["number"],
                    r["title"],
                )
            )
        if r["lines"] != old["lines"]:
            from difflib import unified_diff

            edits.append(
                (
                    "text",
                    r["id"],
                    list(unified_diff(old["lines"], r["lines"], n=0, lineterm="")),
                )
            )
    return edits


def write(w, rows, result, saved):
    """Re-read and lock live rows. Park moves away from globally unique queue positions."""
    lock = " FOR UPDATE" if w.db.backend.name == "mysql" else ""
    with w.db._conn() as conn:
        cur = conn.cursor()

        def one(sql, params):
            cur.execute(sql, params)
            if cur.rowcount != 1:
                raise RuntimeError("Concurrent queue change")

        query = (
            "SELECT id,chapter_number,title,position,status,retranslation_reason,content,metadata "
            "FROM queue WHERE book_id=? ORDER BY position"
        )

        def read_rows():
            cur.execute(query + lock, (w.id,))
            return [
                dict(
                    id=q,
                    number=n,
                    title=t,
                    position=p,
                    status=s,
                    retranslation=rr,
                    lines=json.loads(body),
                    metadata=json.loads(meta or "{}"),
                )
                for q, n, t, p, s, rr, body, meta in cur.fetchall()
            ]

        cur.execute(
            "SELECT chapter_number FROM chapters WHERE book_id=? ORDER BY chapter_number"
            + lock,
            (w.id,),
        )
        if [r[0] for r in cur.fetchall()] != saved or read_rows() != rows:
            raise RuntimeError("Stale queue snapshot")
        cur.execute(
            "SELECT id FROM scrape_tasks WHERE book_id=? AND status IN ('queued','running')"
            + lock,
            (w.id,),
        )
        if cur.fetchall():
            raise RuntimeError("Scraper started during review")
        cur.execute("SELECT MAX(position) FROM queue")
        top = cur.fetchone()[0] or 0
        slots = [r["position"] for r in rows] + list(
            range(top + 1, top + 1 + max(0, len(result) - len(rows)))
        )
        park = top + len(result) + 1000
        where = " WHERE id=? AND book_id=? AND status IN ('queued','pending') AND retranslation_reason IS NULL"
        kept = {r["id"] for r in result}
        before = {r["id"]: r for r in rows}
        for qid in before.keys() - kept:
            one("DELETE FROM queue" + where, (qid, w.id))
        for i, r in enumerate(result):
            if r["id"] is None:
                one(
                    "INSERT INTO queue(book_id,chapter_number,title,source,content,metadata,position,created_date) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        w.id,
                        r["number"],
                        r["title"],
                        "workup",
                        json.dumps(r["lines"], ensure_ascii=False),
                        json.dumps(r["metadata"], ensure_ascii=False),
                        park + i,
                        datetime.now().isoformat(),
                    ),
                )
                r.update(id=cur.lastrowid, position=park + i, retranslation=None)
            elif r["position"] != slots[i]:
                one("UPDATE queue SET position=?" + where, (park + i, r["id"], w.id))
        for r, pos in zip(result, slots):
            qid = r["id"]
            old = before.get(qid)
            if old and r["lines"] != old["lines"]:
                one(
                    "UPDATE queue SET content=?" + where,
                    (json.dumps(r["lines"], ensure_ascii=False), qid, w.id),
                )
            if old and (old["number"], old["title"]) != (r["number"], r["title"]):
                one(
                    "UPDATE queue SET chapter_number=?,title=?" + where,
                    (r["number"], r["title"], qid, w.id),
                )
            if r["position"] != pos:
                one("UPDATE queue SET position=?" + where, (pos, qid, w.id))
                r["position"] = pos
        if read_rows() != result:
            raise RuntimeError("Queue verification failed")


def main():
    cli = parser(__doc__, write=True)
    cli.add_argument("--operations", help="JSON array relative to logs/bN/")
    cli.add_argument(
        "--markers", action="store_true", help="remove recognized posting suffixes"
    )
    cli.add_argument(
        "--sequential",
        action="store_true",
        help="number all remaining rows by queue order",
    )
    cli.add_argument("--reviewed", help="digest from preview")
    args = cli.parse_args()
    w = Workup(args)
    saved, rows = snapshot(w)
    # An active first row can be counted with the fixed prefix for a read-only
    # preview. Never accept this snapshot for a write, even after it finishes.
    busy = bool(
        rows and rows[0]["status"] == "processing" and not rows[0]["retranslation"]
    )
    if busy:
        require(not args.apply, "Processing row. Wait for idle and preview again.")
        print("Read-only preview. Skipping the processing row at the front.")
        saved.append(rows.pop(0))
    nums = [r["number"] for r in saved]
    operations = load(w.file(args.operations)) if args.operations else []
    result = prepare(
        rows,
        nums,
        operations,
        markers=args.markers,
        sequential=args.sequential,
        original=w.book.get("original_url"),
    )
    edits = changes(rows, result)
    key = None if busy else digest([w.record(), nums, rows, result])
    print(len(edits), "edits", *edits[:8], sep="\n")
    if not edits:
        return
    if not args.apply:
        dump(w.path / "repair-preview.json", dict(digest=key, edits=edits))
        if key:
            print("Review repair-preview.json before using --apply --reviewed", key)
        else:
            print("Preview only. Rerun once idle.")
        return
    require(key == args.reviewed, "Plan changed. Preview again.")
    w.check_idle()
    w.refresh()
    dump(w.path / f"queue-before-{key}.json", rows)
    write(w, rows, result, nums)
    print("Verified", len(result), "queued rows. Recheck TOC, cursor and warnings.")


if __name__ == "__main__":
    main()
