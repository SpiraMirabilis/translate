"""Match downloaded exports to scraper receipts and compare reprocessed text with the audit snapshot."""

from workup import Workup, parser, dump, load, require
from modules import resolve_modules_for_book
from scrape_sync import make_client, entry_url, _receipt


def exports(w, tasks, offline):
    client = None
    for task in sorted(tasks, key=lambda t: t["id"]):
        if task["kind"] != "chapters" or task["status"] != "done":
            continue
        report = task.get("result_summary") or {}
        urls = set(report.get("added_urls") or [])
        receipts = set(report.get("receipts") or [])
        if not urls:
            continue
        path = w.path / f"export-{task['id']}.json"
        if path.exists():
            raw = load(path)
        else:
            require(not offline, f"Missing export {path}")
            client = client or make_client(timeout=120)
            raw = list(client.iter_chapters(task["scraper_job_id"]))
        batch = [ch for ch in raw if entry_url(ch) in urls]
        require(
            {entry_url(ch) for ch in batch} == urls
            and len(batch) == len(report["added"]),
            f"Incomplete or ambiguous export for task {task['id']}",
        )
        for ch in batch:
            require(
                _receipt(entry_url(ch), ch["text"].splitlines()) in receipts,
                f"Receipt mismatch in task {task['id']}: {entry_url(ch)}",
            )
        if not path.exists():
            dump(path, raw)
        yield from batch


def main():
    cli = parser(__doc__)
    cli.add_argument(
        "--offline", action="store_true", help="only use cached scraper exports"
    )
    args = cli.parse_args()
    w = Workup(args)
    rows = load(w.path / "snapshot.json")
    entries = load(w.path / "toc.json")["chapters"]
    report = load(w.path / "audit.json")
    require(
        not report.get("unmatched_counts"),
        "Refresh audit after the current batch finishes",
    )
    batch_ids = set(report["batch_ids"])
    tasks = [t for t in w.tasks() if t["id"] in batch_ids]
    chapters = list(exports(w, tasks, args.offline))
    urls = [entry_url(ch) for ch in chapters]
    require(
        rows and len(rows) == len(chapters) == len(set(urls)),
        "Refresh audit or inspect count / repeated URLs",
    )
    set_urls = set(urls)
    require(
        [e["url"] for e in entries if e["url"] in set_urls] == urls,
        "Export order differs from TOC",
    )
    # Reuse transforms without recording activity in a read-only audit.
    ctx = dict(
        book=w.book,
        config=w.db.config,
        logger=w.db.logger,
        db=w.db,
        module_settings=w.db.get_module_settings(w.id),
    )
    diff = []
    for row, ch in zip(rows, chapters):
        ctx["chapter_number"] = row["number"]
        lines = ch["text"].splitlines()
        for module in resolve_modules_for_book(w.book, ctx):
            lines = module.transform_source_lines(lines, ctx)
        src, got = ("".join("".join(v).split()) for v in [lines, row["lines"]])
        if src != got:
            k = next(
                (i for i, (a, b) in enumerate(zip(src, got)) if a != b),
                min(len(src), len(got)),
            )
            diff.append(
                [
                    row["number"],
                    entry_url(ch),
                    len(src) - len(got),
                    src[max(0, k - 16) : k + 30],
                    got[max(0, k - 16) : k + 30],
                ]
            )
    dump(w.path / "raw-diff.json", diff)
    print(
        "Ordered, receipt-checked URLs",
        len(urls),
        "Text differences",
        len(diff),
        diff[:5],
    )
    require(
        not diff,
        "Review raw-diff.json for cleanup, saved headings or source differences",
    )


if __name__ == "__main__":
    main()
