"""Validate notes, preserve the genre prompt, set categories and optional notification settings."""

import re
from workup import ROOT, Workup, parser, read, require
from genres import get_genre, read_genre_prompt

HEADER = "BOOK-SPECIFIC NOTES:"


def parse_notes(text, book, keep=()):
    start = [
        HEADER,
        f"Title: {book['title']} ({book['source_title']})",
        f"Author: {book['author']}",
    ]
    require(
        text.splitlines()[:3] == start,
        "Check notes title, source title and author against this book",
    )
    if book.get("source_language") == "zh":
        from trad_simp import convert_text

        checked = text
        for term in keep:
            require(term and term in text, f"Unknown protected spelling {term!r}")
            checked = checked.replace(term, " ")
        require(convert_text(checked) == checked, "Review Traditional Chinese in notes")
    parts = re.split(r"^ENTITY CATEGORIES:[ \t]*$", text, flags=re.M)
    require(
        len(parts) == 2 and "**Lastly:**" in parts[1],
        "Missing category block or Lastly line",
    )
    block = parts[1].split("**Lastly:**")[0]
    names = re.findall(r"^- \*\*([^:*]+):\*\* +\S", block, re.M)
    require(
        len(names) == len(set(names)) == len(re.findall("^- ", block, re.M)) >= 10
        and {"characters", "texts"} <= set(names),
        "Malformed, duplicate or missing categories",
    )
    require(
        all(
            "_" not in n and all(t.islower() or t.isupper() for t in n.split())
            for n in names
        ),
        "Use lowercase words or acronyms for categories",
    )
    return [
        {"name": n, "attributes": ["gender"] if n == "characters" else []}
        for n in names
    ]


def prompt(w, text, genre_id=None, replace=False):
    current = w.db.get_book_prompt_template(w.id) or ""
    prefix, sep, _ = current.partition("\n" + HEADER)
    if genre_id:
        genre = get_genre(ROOT, genre_id)
        require(
            genre and genre.get("source_language") == w.book.get("source_language"),
            "Wrong genre or language",
        )
        base = read_genre_prompt(ROOT, genre) or ""
        prefix, sep, _ = base.partition("\n" + HEADER)
    require(
        sep and prefix.strip(), "Missing prompt header. Specify --genre explicitly."
    )
    dest = prefix + "\n" + text.rstrip() + "\n"
    if current.strip() and current.strip() != dest.strip() and not replace:
        from genres import load_genres

        defaults = [
            (read_genre_prompt(ROOT, g) or "").strip()
            for g in load_genres(ROOT)
            if g.get("source_language") == w.book.get("source_language")
        ]
        require(
            current.strip() in defaults,
            "Custom prompt exists. Review before using --replace.",
        )
    return dest


def main():
    cli = parser(__doc__, write=True)
    cli.add_argument("--notes")
    cli.add_argument(
        "--keep-term",
        action="append",
        default=[],
        help="confirmed spelling to exclude from conversion check",
    )
    cli.add_argument(
        "--genre", help="explicit preset, otherwise preserve existing prompt prefix"
    )
    cli.add_argument("--replace", action="store_true")
    cli.add_argument("--notifications", choices=("on", "off"))
    cli.add_argument("--footnote-cap", type=int, help="historical workups use 1000")
    args = cli.parse_args()
    w = Workup(args)
    import footnote_scan_core as f

    text = read(w.file(args.notes or f"b{w.id}_notes.txt"))
    cats = parse_notes(text, w.book, args.keep_term)
    dest = prompt(w, text, args.genre, args.replace)
    print("Prompt length", len(dest), "Categories", [c["name"] for c in cats])
    print(
        "Notifications",
        args.notifications or "unchanged",
        "Footnote cap",
        args.footnote_cap,
    )
    if args.footnote_cap is not None:
        require(args.footnote_cap >= 0, "Invalid cap")
    if args.apply:
        b = w.refresh()
        if w.db.get_book_prompt_template(w.id) != dest:
            w.db.set_book_prompt_template(w.id, dest)
        if categories(b) != cats:
            w.db.set_book_categories(w.id, cats)
        if args.notifications and (b.get("modules") or {}).get(
            "markdown_notifications"
        ) != (args.notifications == "on"):
            from modules.task_runner import module_task_runner

            w.db.update_book(
                w.id,
                modules={
                    **(b.get("modules") or {}),
                    "markdown_notifications": args.notifications == "on",
                },
            )
            module_task_runner.join(w.id)
            last = module_task_runner.status(w.id)["last"] or {}
            require(last.get("state") != "error", last.get("error"))
        if (
            args.footnote_cap is not None
            and f.auto_apply_settings(w.db, w.id)[1] != args.footnote_cap
        ):
            from modules import apply_module_settings_change

            settings = dict(w.db.get_module_settings(w.id, f.SCAN_MODULE_ID) or {})
            settings[f.AUTO_APPLY_MAX_SETTING] = args.footnote_cap
            apply_module_settings_change(
                w.db, w.refresh(), f.SCAN_MODULE_ID, settings, w.db.config, w.db.logger
            )
        b = w.refresh()
        require(
            w.db.get_book_prompt_template(w.id) == dest
            and categories(b) == cats
            and f.book_notes(w.db, w.id) == f.extract_book_notes(dest),
            "Notes verification failed",
        )
        if args.notifications:
            require(
                b["modules"]["markdown_notifications"] == (args.notifications == "on"),
                "Module mismatch",
            )
        if args.footnote_cap is not None:
            require(
                f.auto_apply_settings(w.db, w.id)[1] == args.footnote_cap,
                "Footnote cap mismatch",
            )
    print(
        "Stored modules",
        w.refresh().get("modules"),
        "Footnotes",
        f.auto_apply_settings(w.db, w.id),
    )


def categories(book):
    return [
        dict(name=c["name"], attributes=c.get("attributes") or [])
        for c in book.get("categories") or []
    ]


if __name__ == "__main__":
    main()
