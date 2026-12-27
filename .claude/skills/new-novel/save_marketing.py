"""Validate approved blurb paragraphs, genres and tags. Preview by default."""

import json
from workup import Workup, parser, read, require
from check_tags import validate


def tag_text(text):
    # Early workups kept check_tags.py output. Never silently lose rejected tags.
    if "set_book_tags list:" in text:
        header, text = text.split("set_book_tags list:", 1)
        require(
            not any(s in header for s in ("UNKNOWN", "MISSING", "dropped (retired)")),
            "Resolve old validation errors first",
        )
    if text.lstrip().startswith("["):
        values = json.loads(text)
        require(
            isinstance(values, list) and all(isinstance(t, str) for t in values),
            "Expected tag list",
        )
        return ", ".join(values)
    return text


def marketing(w, blurb="blurb.txt", tags="tags.txt"):
    desc = read(w.file(blurb))
    require(
        desc
        and desc.splitlines()[0]
        not in (w.book["title"], "**" + w.book["title"] + "**"),
        "Include only blurb paragraphs",
    )
    genres, rest, notes, errors = validate(tag_text(read(w.file(tags))))
    require(not errors, "\n".join(errors))
    require(genres, "Missing genre")
    print(
        *notes,
        f"Genres ({len(genres)}): {genres}",
        f"Tags ({len(rest)}): {rest}",
        sep="\n",
    )
    return desc, genres + rest


def main():
    cli = parser(__doc__, write=True)
    cli.add_argument("--blurb", default="blurb.txt")
    cli.add_argument("--tags", default="tags.txt")
    cli.add_argument("--replace", action="store_true")
    args = cli.parse_args()
    w = Workup(args)
    desc, tags = marketing(w, args.blurb, args.tags)
    print(desc)
    b = w.refresh()
    change_desc = b.get("description") != desc
    change_tags = set(b.get("tags") or []) != set(tags)
    print("Change blurb:", change_desc, "Change tags:", change_tags)
    require(
        args.replace
        or not (
            (change_desc and b.get("description")) or (change_tags and b.get("tags"))
        ),
        "Different metadata exists. Review before using --replace.",
    )
    if args.apply:
        if change_desc:
            w.db.update_book(w.id, description=desc)
        if change_tags:
            w.db.set_book_tags(w.id, tags)
        b = w.refresh()
        require(
            b["description"] == desc and set(b["tags"]) == set(tags),
            "Marketing verification failed",
        )


if __name__ == "__main__":
    main()
