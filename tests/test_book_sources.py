"""book_sources (migration 47): a book's source URLs as an ordered list whose
first entry books.source_url mirrors. See db/sources_repo.py."""

import pytest

import scrape_sync
from db.migrations import _m047_book_sources
from modules import resolve_module_ids

PRIMARY = "https://uukanshu.cc/book/23222/"
TWKAN = "https://twkan.com/book/9486.html"
OTHER = "https://www.ixdzs.tw/read/1234/"


@pytest.fixture(autouse=True)
def no_scrape_settings(monkeypatch):
    # on_source_url_changed reads settings only when scraping is on; keep it inert.
    monkeypatch.setattr(scrape_sync, "setting", lambda k: {"scrape_enabled": False}.get(k))


@pytest.fixture
def book(db):
    return db.create_book("Beast Taming")


def confirmed(db, book_id):
    return [(r["position"], r["url"]) for r in db.list_book_sources(book_id) if r["status"] == "confirmed"]


def test_source_url_seeds_the_primary(db, book):
    db.update_book(book, source_url=PRIMARY)
    assert confirmed(db, book) == [(0, PRIMARY)]
    assert db.get_book(book)["source_urls"] == [PRIMARY]


def test_source_urls_writes_the_list_and_mirrors_the_primary(db, book):
    db.update_book(book, source_urls=[PRIMARY, "twkan.com/book/9486.html", TWKAN, "  ", OTHER])
    b = db.get_book(book)
    assert b["source_url"] == PRIMARY
    assert b["source_urls"] == [PRIMARY, TWKAN, OTHER]          # normalized, duplicate dropped
    assert confirmed(db, book) == [(0, PRIMARY), (1, TWKAN), (2, OTHER)]


def test_reordering_promotes_an_alternate_and_keeps_its_row(db, book):
    db.update_book(book, source_urls=[PRIMARY, TWKAN])
    twkan_id = next(r["id"] for r in db.list_book_sources(book) if r["url"] == TWKAN)
    db.update_book_source(twkan_id, toc_count=1749)
    db.update_book(book, source_urls=[TWKAN, PRIMARY])
    assert db.get_book(book)["source_url"] == TWKAN
    row = db.get_book_source(twkan_id)
    assert row["primary"] and row["toc_count"] == 1749


def test_dropping_a_chip_deletes_it(db, book):
    db.update_book(book, source_urls=[PRIMARY, TWKAN, OTHER])
    db.update_book(book, source_urls=[PRIMARY, OTHER])
    assert confirmed(db, book) == [(0, PRIMARY), (1, OTHER)]


def test_single_url_update_replaces_the_primary_and_keeps_alternates(db, book):
    db.update_book(book, source_urls=[PRIMARY, TWKAN])
    db.update_book(book, source_url=OTHER)
    assert confirmed(db, book) == [(0, OTHER), (1, TWKAN)]
    # Promoting an alternate through the single field doesn't duplicate it.
    db.update_book(book, source_url=TWKAN)
    assert confirmed(db, book) == [(0, TWKAN)]


def test_clearing_the_source(db, book):
    db.update_book(book, source_urls=[PRIMARY])
    db.update_book(book, source_urls=[])
    b = db.get_book(book)
    assert b["source_url"] is None and b["source_urls"] == []


def test_candidates_live_outside_the_list(db, book):
    db.update_book(book, source_urls=[PRIMARY])
    cid = db.add_book_source(book, TWKAN, match_score=None, detail={"site": "twkan"})
    assert db.add_book_source(book, TWKAN) == cid                 # idempotent
    assert db.get_book(book)["source_urls"] == [PRIMARY]
    # Saving the list without it leaves the candidate alone…
    db.update_book(book, source_urls=[PRIMARY])
    assert db.get_book_source(cid)["status"] == "candidate"
    # …confirming = adding it to the list.
    db.update_book(book, source_urls=[PRIMARY, TWKAN])
    row = db.get_book_source(cid)
    assert row["status"] == "confirmed" and row["position"] == 1 and row["detail"] == {"site": "twkan"}
    with pytest.raises(ValueError):
        db.update_book_source(cid, status="confirmed")


def test_reject_and_forget_a_candidate(db, book):
    db.update_book(book, source_urls=[PRIMARY, TWKAN])
    pid = next(r["id"] for r in db.list_book_sources(book) if r["primary"])
    with pytest.raises(ValueError):
        db.update_book_source(pid, status="rejected")
    cid = db.add_book_source(book, OTHER)
    db.update_book_source(cid, status="rejected", match_score=0.1)
    assert [r["status"] for r in db.list_book_sources(book)] == ["confirmed", "confirmed", "rejected"]
    assert db.delete_book_source(cid)
    assert not db.delete_book_source(pid)                         # the primary stays


def test_a_module_auto_enables_on_an_alternate(db, book):
    # novel543's boilerplate stripper is URL-matched (twkan's ad stripper is on
    # for every book anyway).
    db.update_book(book, source_urls=[PRIMARY])
    assert "novel543" not in resolve_module_ids(db.get_book(book))
    db.update_book(book, source_urls=[PRIMARY, "https://www.novel543.com/0413188175/"])
    assert "novel543" in resolve_module_ids(db.get_book(book))


def test_primary_change_through_the_list_resets_scraping(db, book):
    db.update_book(book, source_urls=[PRIMARY, TWKAN])
    db.update_book_scrape(book, linked=1, cursor_url=PRIMARY + "1.html", last_toc={"chapters": []})
    db.update_book(book, source_urls=[PRIMARY, OTHER])          # alternates only: no reset
    assert db.get_book_scrape(book)["linked"]
    db.update_book(book, source_urls=[TWKAN, PRIMARY])          # new primary: reset
    state = db.get_book_scrape(book, include_toc=True)
    assert not state["linked"] and state["cursor_url"] is None and state["last_toc"] is None


def test_migration_seeds_existing_books(db, book):
    with db._conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE books SET source_url = ? WHERE id = ?", (PRIMARY, book))
        cur.execute("DELETE FROM book_sources")
        _m047_book_sources(conn, cur, db.backend, db.logger)
        _m047_book_sources(conn, cur, db.backend, db.logger)     # re-run: no duplicate
    assert confirmed(db, book) == [(0, PRIMARY)]


def test_get_book_reports_a_mirror_without_a_row(db, book):
    with db._conn() as conn:
        conn.cursor().execute("UPDATE books SET source_url = ? WHERE id = ?", (PRIMARY, book))
    assert db.get_book(book)["source_urls"] == [PRIMARY]


def test_the_original_publication_is_never_a_source(db, book):
    """original_url is shown to readers and never scraped: it can't join the
    confirmed list by either route, and the list can't take it in later."""
    QIDIAN = "https://www.qidian.com/book/123/"
    db.update_book(book, source_urls=[PRIMARY, TWKAN])
    with pytest.raises(ValueError):
        db.update_book(book, original_url="twkan.com/book/9486.html")   # same url_key as TWKAN
    assert db.get_book(book)["original_url"] is None

    db.update_book(book, original_url=QIDIAN)
    for bad in ({"source_urls": [PRIMARY, QIDIAN]}, {"source_url": "qidian.com/book/123"}):
        with pytest.raises(ValueError):
            db.update_book(book, **bad)
    b = db.get_book(book)
    assert b["source_urls"] == [PRIMARY, TWKAN] and b["original_url"] == QIDIAN

    # Unrelated edits still go through, and clearing the original frees the URL.
    assert db.update_book(book, source_urls=[TWKAN, PRIMARY])
    assert db.update_book(book, original_url="")
    assert db.get_book(book)["original_url"] is None
    assert db.update_book(book, source_urls=[PRIMARY, QIDIAN])
