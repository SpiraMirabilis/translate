"""Check live metadata against the approved workup files without writing to the book."""

from workup import Workup, parser, read, require, ROOT
from apply_notes import categories, parse_notes
from cover_upload import verify
from save_marketing import marketing


def main():
    cli = parser(__doc__)
    cli.add_argument("--cover", help="approved original file")
    cli.add_argument("--blurb", default="blurb.txt")
    cli.add_argument("--tags", default="tags.txt")
    cli.add_argument("--notes")
    cli.add_argument("--keep-term", action="append", default=[])
    cli.add_argument("--original-url")
    cli.add_argument("--source-url", action="append")
    args = cli.parse_args()
    w = Workup(args)
    import footnote_scan_core as f

    b = w.book
    print(
        {
            k: b.get(k)
            for k in (
                "original_url",
                "source_urls",
                "is_public",
                "trad_to_simp",
                "cover_image",
                "modules",
            )
        }
    )
    print("Footnotes", f.auto_apply_settings(w.db, w.id))
    if args.original_url:
        require(b.get("original_url") == args.original_url, "Original URL differs")
    if args.source_url:
        require(b.get("source_urls") == args.source_url, "Mirror list differs")
    desc, tags = marketing(w, args.blurb, args.tags)
    require(
        b["description"] == desc and set(b["tags"]) == set(tags), "Marketing mismatch"
    )
    notes = read(w.file(args.notes or f"b{w.id}_notes.txt"))
    require(categories(b) == parse_notes(notes, b, args.keep_term), "Categories differ")
    require(f.book_notes(w.db, w.id) == f.extract_book_notes(notes), "Notes differ")
    if args.cover:
        require(b.get("cover_image"), "Cover absent")
        verify(ROOT, w.id, w.file(args.cover).read_bytes(), b["cover_image"])
    print("Verified")


if __name__ == "__main__":
    main()
