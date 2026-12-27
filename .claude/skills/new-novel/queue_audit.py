"""Export saved and queued sources, check continuity, TOC coverage, headings, script and artifacts."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from workup import Workup, dump, parser
from trad_simp import convert_text

HEADING = re.compile(r"^\s*第\s*\d+\s*章")
MARKER = re.compile(
    r"\s*(?:【(?:加更|第[一二三四五六七八九十\d]+更|跨年|二合一)?[，、]?(?:求(?:首订、?)?(?:月票|订阅)?)?】|[（(](?:\d+(?:\.\d+)?[kKＫ千w万]|二合一|加更|求月票)[）)])$"
)
AD = re.compile(
    r"twkan|台湾小说|台灣小說|loadAdv|69shu|筆趣|笔趣|小说网|https?://|www\.|首发域名|免费阅读|^\s*(?:7017k|銆愯|銆愭|谷[一-鿿䝙]$)|追书app|强牺|制大制枭|章汜|/span>|\(-_-\)\s*\(-_-\)|,-\*\x27|吧书69新|丂卄|『6』『9』|[\u0300-\u036f]|[。！？][→•]|\ufeff",
    re.I,
)


def tidy(title):
    return MARKER.sub("", title or "")


def decoded(raw):
    if raw is None:
        return []
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        value = raw
    return value if isinstance(value, list) else str(value).splitlines()


def snapshot(w):
    with w.db._conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT chapter_number, source_heading, untranslated_content FROM chapters "
            "WHERE book_id=? ORDER BY chapter_number",
            (w.id,),
        )
        saved = [
            dict(number=n, title=t, lines=decoded(raw), status="saved")
            for n, t, raw in cur.fetchall()
        ]
        cur.execute(
            "SELECT id, chapter_number, title, content, status, position, metadata, retranslation_reason "
            "FROM queue WHERE book_id=? ORDER BY position",
            (w.id,),
        )
        rows = [
            dict(
                id=q,
                number=n,
                title=t,
                lines=decoded(raw),
                status=st,
                position=pos,
                metadata=json.loads(meta or "{}"),
                retranslation=rr,
            )
            for q, n, t, raw, st, pos, meta, rr in cur.fetchall()
        ]
    return saved, rows


def provenance(entries, tasks):
    # The scraper stores added_urls as a sorted set, not in chapter order.
    positions = defaultdict(list)
    for i, entry in enumerate(entries, 1):
        positions[entry.get("url")].append(i)
    indexes, unknown, ambiguous = [], [], []
    for task in sorted(tasks, key=lambda t: t["id"]):
        if task["kind"] != "chapters":
            continue
        batch = []
        for url in (task.get("result_summary") or {}).get("added_urls", []):
            hits = positions.get(url, [])
            if not hits:
                unknown.append(url)
            elif len(hits) > 1:
                ambiguous.append(url)
            else:
                batch.append(hits[0])
        indexes.extend(sorted(batch))
    return indexes, unknown, ambiguous


def analyze(rows, entries, tasks, offset=0, chinese=True):
    report = defaultdict(list)
    nums = [r["number"] for r in rows]
    counts = Counter(nums)
    report["duplicate_numbers"] = [n for n, c in counts.items() if c > 1]
    report["nonpositive"] = [n for n in nums if not n or n < 1]
    previous = 0
    for n in sorted(k for k in counts if k and k > 0):
        if n > previous + 1:
            report["gap_ranges"].append([previous + 1, n - 1])
        previous = n
    report["descending"] = [(a, b) for a, b in zip(nums, nums[1:]) if a and b and b < a]
    indexes, report["unknown_urls"], report["ambiguous_urls"] = provenance(
        entries, tasks
    )
    numbered = [i for i, e in enumerate(entries, 1) if e.get("number") is not None]
    report["unnumbered"] = [
        (i, e["title"]) for i, e in enumerate(entries, 1) if e.get("number") is None
    ]
    report["toc_slips"] = [
        (pos, entries[pos - 1]["number"], expected)
        for expected, pos in enumerate(numbered, 1)
        if entries[pos - 1]["number"] != expected
    ]
    report["missing_batch_positions"] = sorted(set(numbered) - set(indexes))
    report["repeated_batch_positions"] = [
        k for k, c in Counter(indexes).items() if c > 1
    ]
    report["batch_order"] = indexes == numbered[: len(indexes)]
    report["batch_count"] = len(indexes)
    report["batch_ids"] = [
        t["id"]
        for t in tasks
        if t["kind"] == "chapters" and (t.get("result_summary") or {}).get("added_urls")
    ]
    report["batch_positions"] = indexes
    if len(rows) != len(indexes):
        report["unmatched_counts"] = [len(rows), len(indexes)]
    readings, tails, seen, headings = Counter(), Counter(), {}, defaultdict(list)
    for j, row in enumerate(rows):
        n, title, lines = row["number"], row["title"] or "", row["lines"]
        label = [n, row.get("id")]
        if j < len(indexes):
            i = indexes[j]
            entry = entries[i - 1]
            want = entry.get("number")
            expected = entry.get("title") or ""
            if chinese:
                expected = convert_text(expected)
            if want is not None and n != want + offset:
                report["number_mismatches"].append([label, i, want])
            if title and "".join(tidy(title).split()) != "".join(
                tidy(expected).split()
            ):
                report["title_mismatches"].append([label, i, title, expected])
            meta = row.get("metadata") or {}
            url = meta.get("source_url") or (meta.get("sourceUrls") or [None])[0]
            if url and url != entry["url"]:
                report["url_mismatches"].append([label, i, url])
        if tidy(title) != title:
            report["markers"].append([label, title])
        heading = HEADING.sub("", tidy(title)).strip()
        if heading:
            headings[heading].append(label)
        text = "\n".join(lines)
        compact = "".join(text.split())
        if len(compact) < 800:
            report["short"].append([label, len(compact)])
        key = hashlib.sha256(compact.encode()).hexdigest()
        if key in seen:
            report["duplicate_text"].append([seen[key], label])
        seen[key] = label
        for k, line in enumerate(lines):
            if HEADING.match(line):
                report["embedded" if k else "prefix"].append([label, k, line[:60]])
            match = AD.search(line)
            if match:
                report["possible_ads"].append(
                    [label, k, line[max(0, match.start() - 20) : match.end() + 25]]
                )
        tails.update(
            re.findall(r"[。！？」”…]([^。！？」”…，、\s]{2,18})$", text, re.M)
        )
        if chinese:
            readings.update(re.findall(r".{0,3}[乾著徵於].{0,3}", text))
            converted = convert_text(text)
            if converted != text:
                report["conversion"].append(label)
    report["readings"] = dict(readings)
    report["tails"] = dict(tails.most_common())
    report["repeated_titles"] = {h: v for h, v in headings.items() if len(v) > 1}
    return dict(report)


def main():
    cli = parser(__doc__)
    cli.add_argument("--opening", type=int, default=4)
    cli.add_argument(
        "--strict",
        action="store_true",
        help="fail on unresolved order or coverage checks",
    )
    args = cli.parse_args()
    w = Workup(args)
    s = w.scrape()
    toc = s.get("last_toc") or {}
    if isinstance(toc, str):
        toc = json.loads(toc)
    saved, queued = snapshot(w)
    rows = saved + [r for r in queued if not r["retranslation"]]
    tasks = w.tasks()
    report = analyze(
        rows,
        toc.get("chapters", []),
        tasks,
        s.get("number_offset") or 0,
        w.book.get("source_language") == "zh",
    )
    report["retranslations"] = [r["id"] for r in queued if r["retranslation"]]
    report["open_tasks"] = [
        t["id"] for t in tasks if t["status"] in ("queued", "running")
    ]
    report["pending"] = s.get("unplaced_pending") or 0
    report["hold"] = s.get("hold_reason")
    report["warnings"] = s.get("warnings")
    dump(w.path / "toc.json", toc)
    dump(w.path / "snapshot.json", rows)
    dump(w.path / "queue.json", [[r["number"], r["title"], r["lines"]] for r in queued])
    dump(w.path / "audit.json", report)
    for i, r in enumerate(rows[: max(0, args.opening)], 1):
        (w.path / f"opening-{i}.txt").write_text(
            (r["title"] or "") + "\n" + "\n".join(r["lines"])
        )
    print("saved", len(saved), "queue", Counter(r["status"] for r in queued))
    for k, v in report.items():
        if v or k == "batch_order":
            print(k, len(v) if isinstance(v, (list, dict)) else "", str(v)[:180])
    info = {
        "batch_count",
        "batch_ids",
        "batch_positions",
        "batch_order",
        "unnumbered",
        "toc_slips",
        "readings",
        "tails",
        "repeated_titles",
        "short",
        "possible_ads",
        "markers",
    }
    if args.strict and (
        not rows
        or not report["batch_order"]
        or any(v for k, v in report.items() if k not in info)
    ):
        raise SystemExit("Review audit.json")


if __name__ == "__main__":
    main()
