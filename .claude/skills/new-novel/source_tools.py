"""Search supported mirrors, compare TOCs, or capture a range by one-based TOC position."""

from difflib import SequenceMatcher
from workup import Workup, dump, parser, require, load
from novel_links import check_mirror
import scrape_sync
from trad_simp import convert_text


def differences(left, right, chinese):
    def key(t):
        s = t.get("title") or ""
        return "".join((convert_text(s) if chinese else s).split())

    seq = SequenceMatcher(
        None, list(map(key, left)), list(map(key, right)), autojunk=False
    )
    return [
        (op, [i + 1, j], [x + 1, y])
        for op, i, j, x, y in seq.get_opcodes()
        if op != "equal"
    ]


def main():
    cli = parser(__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    search = sub.add_parser("search")
    search.add_argument("variants", nargs="*")
    search.add_argument("--author")
    prepare = sub.add_parser(
        "prepare", help="convert a reviewed capture to a queue_repair range"
    )
    prepare.add_argument("file")
    prepare.add_argument("--after-id", type=int, required=True)
    prepare.add_argument("--first", type=int, required=True)
    for name in ("compare", "capture"):
        cmd = sub.add_parser(name)
        cmd.add_argument("url")
        if name == "capture":
            cmd.add_argument("position", type=int)
            cmd.add_argument("--count", type=int, default=1)
    args = cli.parse_args()
    w = Workup(args)
    if args.action == "prepare":
        from modules import resolve_modules_for_book
        from queue_repair import numbered
        from queue_audit import HEADING

        data = load(w.file(args.file))
        check_mirror(data["url"], w.book.get("original_url"))
        ctx = dict(
            book=w.book,
            config=w.db.config,
            logger=w.db.logger,
            db=w.db,
            module_settings=w.db.get_module_settings(w.id),
        )
        chapters = []
        require(data["toc"] and args.first > 0, "Empty capture or invalid first number")
        for n, (entry, ch) in enumerate(
            zip(data["toc"], data["chapters"], strict=True), args.first
        ):
            require(scrape_sync.entry_url(ch) == entry["url"], "Mismatched capture URL")
            title = entry["title"]
            if w.book.get("trad_to_simp"):
                title = convert_text(title)
            if HEADING.match(title):
                title = numbered(title, n)
            lines = ch["text"].splitlines()
            ctx["chapter_number"] = n
            for module in resolve_modules_for_book(w.book, ctx):
                lines = module.transform_source_lines(lines, ctx)
            chapters.append(dict(number=n, title=title, lines=lines, url=entry["url"]))
        dump(
            w.path / "range.json",
            [dict(op="range", id=args.after_id, chapters=chapters)],
        )
        print("Review range.json before previewing with queue_repair.py")
        return
    client = scrape_sync.make_client(timeout=60)
    if args.action == "search":
        variants = list(
            dict.fromkeys(filter(None, [w.book.get("source_title"), *args.variants]))
        )
        require(variants, "Supply a search title")
        author = args.author or (w.book.get("author") or "").split("(")[-1].rstrip(")")
        result = client.search(variants, author=author, timeout=600)
        dump(w.path / "search.json", result)
        print(result.get("matches"))
        return
    url = check_mirror(args.url, w.book.get("original_url"))
    require(
        scrape_sync.site_supported(
            url, load((w.path.parent / "scraper_sites.json"))["sites"]
        ),
        "Unsupported mirror",
    )
    entries = client.toc(url, timeout=900)["chapters"]
    if args.action == "compare":
        base = (w.scrape().get("last_toc") or {}).get("chapters", [])
        diff = differences(base, entries, w.book.get("source_language") == "zh")
        dump(
            w.path / "alternate.json", dict(url=url, chapters=entries, differences=diff)
        )
        print(
            "Primary and alternate counts",
            len(base),
            len(entries),
            "edits",
            len(diff),
            diff[:15],
        )
        return
    start = args.position - 1
    require(start >= 0 and 0 < args.count <= len(entries) - start, "Range outside TOC")
    expected = entries[start : start + args.count]
    result = client.chapters(
        url, from_url=expected[0]["url"], max_chapters=args.count, timeout=900
    )
    require(
        [scrape_sync.entry_url(ch) for ch in result["chapters"]]
        == [e["url"] for e in expected],
        "Export does not match requested TOC range",
    )
    out = w.path / f"capture-{args.position}-{args.count}.json"
    dump(out, dict(url=url, toc=expected, chapters=result["chapters"]))
    print(out)


if __name__ == "__main__":
    main()
