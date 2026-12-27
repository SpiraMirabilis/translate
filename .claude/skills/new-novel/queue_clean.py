"""Derive reviewable queue_repair operations from an audit snapshot. Never edits the DB."""

import re
from workup import ROOT, parser, load, dump, require
from modules.twkan import strip_trailing_junk
from queue_audit import HEADING


def clean(lines, title, args):
    out = list(lines)
    if (
        args.strip_prefix
        and out
        and title
        and HEADING.match(title)
        and out[0].startswith(title)
    ):
        out[0] = out[0][len(title) :]
    if args.trailing_junk:
        out = [strip_trailing_junk(line) or "" for line in out]
    for old, new in args.replace:
        require(old, "Empty search string")
        out = [line.replace(old, new) for line in out]
    for pattern, new in getattr(args, "rules", []):
        out = [pattern.sub(new, line) for line in out]
    return out


def main():
    cli = parser(__doc__)
    cli.add_argument(
        "--rules",
        help="JSON array of [line regex, replacement] pairs in the book directory",
    )
    cli.add_argument("--strip-prefix", action="store_true")
    cli.add_argument("--trailing-junk", action="store_true")
    cli.add_argument(
        "--replace", nargs=2, action="append", default=[], metavar=("OLD", "NEW")
    )
    args = cli.parse_args()
    path = ROOT / "logs" / f"b{args.book_id}"
    args.rules = (
        [(re.compile(pattern), new) for pattern, new in load(path / args.rules)]
        if args.rules
        else []
    )
    ops = []
    for row in load(path / "snapshot.json"):
        if row["status"] not in ("queued", "pending") or row.get("retranslation"):
            continue
        lines = row["lines"]
        for k, (old, new) in enumerate(zip(lines, clean(lines, row["title"], args))):
            if old != new:
                ops.append(dict(op="line", id=row["id"], index=k, old=old, new=new))
    dump(path / "cleanup.json", ops)
    print(
        len(ops),
        "changed lines. Review cleanup.json and preview with queue_repair.py BID --operations cleanup.json",
    )


if __name__ == "__main__":
    main()
