"""Check candidate titles and URLs against the library before creation. Optionally search mirrors."""

import argparse
from workup import database, require
from scrape_sync import make_client, url_key
from trad_simp import convert_text


def matches(db, titles, urls):
    keys = {url_key(u) for u in urls}
    names = {convert_text(t).casefold() for t in titles}
    with db._conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT book_id,url FROM book_sources WHERE status='confirmed'")
        source_ids = {i for i, u in cur.fetchall() if u and url_key(u) in keys}
        cur.execute(
            "SELECT id,title,author,source_title,source_url,original_url FROM books"
        )
        for bid, title, author, source, mirror, original in cur.fetchall():
            if (
                bid in source_ids
                or any(u and url_key(u) in keys for u in (original, mirror))
                or any(
                    t and convert_text(t).casefold() in names for t in (title, source)
                )
            ):
                yield bid, title, author, source, mirror, original


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("titles", nargs="*", help="supply spelling and script variants")
    cli.add_argument(
        "--url", action="append", default=[], help="library lookup only, never fetched"
    )
    cli.add_argument(
        "--search", action="store_true", help="also search scraper mirrors by title"
    )
    cli.add_argument("--author")
    args = cli.parse_args()
    require(args.titles or args.url, "Supply a title or URL")
    found = list(matches(database(), args.titles, args.url))
    print("Library matches", found)
    if found:
        raise SystemExit(1)
    if args.search:
        require(args.titles, "Mirror search needs a title")
        print(
            make_client(timeout=60).search(
                args.titles, author=args.author, timeout=600
            )["matches"]
        )


if __name__ == "__main__":
    main()
