"""Missing-chapter ranges and their repair (gap_repair.py, the Gaps window).

The scenario is book 28's: a 请假条 took our ch10, so ch11–15 hold the
source's 第10–14章; ch16–24 were never scraped; ch25 on is right again. The
primary lists 第15–24章 — ten chapters for nine free numbers — so nothing
fits until ch11–15 move down one. A second site dropped 第20章 and lists a
note in its place: the count fits there, the numbering doesn't."""

import pytest

import alt_sources
import gap_check
import gap_repair
import scrape_sync

from tests.test_alt_sources import SETTINGS, Clock, FakeAdmin, MultiScraper, body, drain

PRIMARY = "https://69shuba.com/book/28/"
ALT = "https://wfxs.tw/book/28/"


def toc_entries(site, numbers, *, note_after=None, note_for=None):
    out = []
    for n in numbers:
        if n == note_for:
            out.append({"title": "请假", "url": f"{site}/note{n}.html", "text": "请假一天"})
            continue
        out.append({"title": f"第{n}章 时代推手之{n}", "url": f"{site}/{n}.html", "text": body(n)})
        if n == note_after:
            out.append({"title": "请假条", "url": f"{site}/leave.html", "text": "请假一天，明天补上"})
    return out


@pytest.fixture(autouse=True)
def fixed_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(scrape_sync, "setting", lambda k: SETTINGS[k])
    monkeypatch.setattr(gap_check, "setting", lambda k: SETTINGS[k])
    monkeypatch.setattr(alt_sources, "gap_setting", lambda k: SETTINGS[k])
    monkeypatch.setattr(scrape_sync, "SITES_CACHE", str(tmp_path / "scraper_sites.json"))
    monkeypatch.setattr(scrape_sync, "PAUSE_FILE", str(tmp_path / "scrape_paused.json"))


def save(db, book, n, src_n):
    lines = [f"第{src_n}章 时代推手之{src_n}"] + body(src_n).split("\n")
    db.save_chapter(book, n, f"Pusher {src_n}", lines, [f"E{src_n}"])


@pytest.fixture
def book28(db):
    primary = toc_entries("p", range(1, 31), note_after=9)
    alt = toc_entries("a", range(1, 31), note_for=20)        # dropped 第20章, a note instead
    book = db.create_book("Iron Rice Bowl")
    db.update_book(book, source_urls=[PRIMARY, ALT])
    db.update_book_scrape(book, mode="off", linked=1, cursor_url="p/30.html", cursor_number=30,
                          last_toc={"chapters": [{"title": e["title"], "url": e["url"]} for e in primary]})
    alt_src = next(s for s in db.list_book_sources(book) if s["url"] == ALT)
    db.update_book_source(alt_src["id"], last_toc={"chapters": [{"title": e["title"], "url": e["url"]}
                                                                for e in alt]})
    for n in range(1, 10):
        save(db, book, n, n)
    for n in range(11, 16):
        save(db, book, n, n - 1)          # one ahead: the leave note took ch10
    for n in range(25, 31):
        save(db, book, n, n)
    scraper = MultiScraper({PRIMARY: primary, ALT: alt})
    return book, scraper


def ranges(db, book):
    return {(r["first"], r["last"]): r for r in gap_repair.analyze_ranges(db, book)}


def test_a_shift_then_a_fill_from_the_primary(db, book28):
    book, scraper = book28
    rs = ranges(db, book)
    assert set(rs) == {(10, 10), (16, 24)}
    big = rs[(16, 24)]
    p, a = big["options"]
    assert p["primary"] and not p["fits"] and p["count"] == 10 and "10 chapters for 9" in p["problem"]
    assert a["count"] == 9 and not a["fits"] and "第19章 → 第21章" in a["problem"]
    assert big["best"] is None
    assert big["shift"] == {"first": 11, "last": 15, "into": 10, "by": -1, "evidence": 5}
    assert rs[(10, 10)]["kind"] == "hole" and rs[(10, 10)]["closed_by_shift"] == 16

    # Only the suggested shift is accepted, and never while translating.
    with pytest.raises(gap_repair.RepairError):
        gap_repair.shift_run(db, book, 12, 15)
    with pytest.raises(gap_repair.RepairError):
        gap_repair.shift_run(db, book, 11, 15, translating=True)
    out = gap_repair.shift_run(db, book, 11, 15)
    assert out["moved"] == [11, 12, 13, 14, 15]
    assert gap_repair.our_heading(db, book, 14).startswith("第14章")

    rs = ranges(db, book)
    assert set(rs) == {(15, 24)}
    big = rs[(15, 24)]
    assert big["best"] == big["options"][0]["source_id"] and big["options"][0]["count"] == 10

    # The fill fetches in chunks and queues each at its number.
    SETTINGS_CHUNK = SETTINGS["scrape_chunk_size"]
    SETTINGS["scrape_chunk_size"] = 4
    try:
        tid = gap_repair.fill_range(db, book, 15, 24)
        with pytest.raises(gap_repair.RepairError):
            gap_repair.fill_range(db, book, 15, 24)          # one fill at a time
        engine = scrape_sync.ScrapeEngine(db, client_factory=lambda: scraper, admin=FakeAdmin(), clock=Clock())
        drain(engine)
    finally:
        SETTINGS["scrape_chunk_size"] = SETTINGS_CHUNK
    fetches = [c[1] for c in scraper.calls if c[0] == "chapters"]
    assert [(f["from_url"], f["max_chapters"]) for f in fetches] == [
        ("p/15.html", 4), ("p/19.html", 4), ("p/23.html", 2)]
    held = gap_repair.held_numbers(db, book)
    assert all(held.get(n) == "queued" for n in range(15, 25))
    for n in (15, 20, 24):
        row = db.queue_row_for_chapter(book, n)
        assert any(f"第{n}章的第0段" in l for l in row[2])
    assert gap_repair.analyze_ranges(db, book) == []
    assert db.get_scrape_task(tid)["result_summary"]["added"] == [15, 16, 17, 18]


def test_a_fill_refuses_a_taken_number_and_a_wrong_page(db, book28):
    book, scraper = book28
    gap_repair.shift_run(db, book, 11, 15)
    tid = gap_repair.fill_range(db, book, 15, 24)
    # Meanwhile ch17 was queued by hand, and the site serves 第99章 for 第21章.
    db.add_to_queue(book_id=book, content=["by hand"], title="ch17", chapter_number=17)
    e21 = next(e for e in scraper.books[PRIMARY] if e["url"] == "p/21.html")
    e21["title"] = "第99章 别的"
    drain(scrape_sync.ScrapeEngine(db, client_factory=lambda: scraper, admin=FakeAdmin(), clock=Clock()))
    summary = db.get_scrape_task(tid)["result_summary"]
    assert sorted(summary["added"]) == [15, 16, 18, 19, 20, 22, 23, 24]
    assert {r["n"] for r in summary["refused"]} == {17, 21}
    assert db.queue_row_for_chapter(book, 17)[2] == ["by hand"]
    assert set(ranges(db, book)) == {(21, 21)}


def test_a_range_no_source_fits_is_not_fillable(db, book28):
    book, _ = book28
    with pytest.raises(gap_repair.RepairError):
        gap_repair.fill_range(db, book, 16, 24)


def test_numbering_skew():
    toc = [{"title": t} for t in ("第1章 a", "第2章 b", "请假", "第4章 d", "番外", "第5章 e")]
    assert gap_repair._numbering_skew(toc, [0, 1, 3]) == "第2章 → 第4章"
    assert gap_repair._numbering_skew(toc, [3, 5]) is None
    assert gap_repair._numbering_skew(toc, [0, 1, 4]) is None      # unnumbered entries aren't judged


def test_fetching_an_alt_gap_adds_it_at_its_free_number(db):
    book = db.create_book("Alt gap")
    for n in (1, 2, 4):
        db.save_chapter(book, n, f"T{n}", body(n).split("\n"), [f"E{n}"])
    db.update_book(book, source_urls=[PRIMARY, ALT])
    alt_src = next(s for s in db.list_book_sources(book) if s["url"] == ALT)
    fid = db.upsert_gap_finding(book, 3, "alt_gap", {"after": 2, "free": True, "title": "第3章 x",
                                                       "url": "a/3.html", "site": "wfxs.tw",
                                                       "source_id": alt_src["id"]})
    f = db.get_gap_finding(fid)
    tid = alt_sources.fetch_alt_gap(db, book, f)
    assert tid and alt_sources.fetch_alt_gap(db, book, f) is None        # already queued
    db.update_gap_finding(fid, status="ready",
                          detail={**f["detail"], "alt": {"site": "wfxs.tw", "title": "第3章 x",
                                                         "lines": alt_sources.text_lines(body(3))}})
    out = alt_sources.replace_chapter(db, book, fid)
    assert out["action"] == "added"
    assert db.queue_row_for_chapter(book, 3)
    assert db.get_gap_finding(fid)["status"] == "fixed"


def test_the_window_endpoints(admin_client, db, book28):
    book, _ = book28
    body = admin_client.get(f"/api/books/{book}/gaps/ranges").json()
    big = next(r for r in body["ranges"] if r["first"] == 16)
    assert big["shift"]["first"] == 11 and "entries" not in big["options"][0]
    assert body["fills"] == [] and body["translating"] is False
    assert admin_client.post(f"/api/books/{book}/gaps/fill", json={"first": 16, "last": 24}).status_code == 409
    assert admin_client.post(f"/api/books/{book}/gaps/shift", json={"first": 12, "last": 15}).status_code == 409
    r = admin_client.post(f"/api/books/{book}/gaps/shift", json={"first": 11, "last": 15})
    assert r.status_code == 200, r.text
    r = admin_client.post(f"/api/books/{book}/gaps/fill", json={"first": 15, "last": 24})
    assert r.status_code == 200, r.text
    fills = admin_client.get(f"/api/books/{book}/gaps/ranges").json()["fills"]
    assert [(f["first"], f["last"], f["site"]) for f in fills] == [(15, 24, "69shuba.com")]
    gaps = admin_client.get(f"/api/books/{book}/gaps").json()
    assert gaps["title"] == "Iron Rice Bowl"


def headless(db, book, n, src_n):
    """Saved the way the scraper saves: no 第N章 line in the source."""
    db.save_chapter(book, n, f"T{n}", body(src_n).split("\n"), [f"E{n}"])


@pytest.fixture
def book212(db):
    """第20章 is posted twice and there's no 第26章; ours run on through both.
    The source also has no 第5章, and we never got 第10章."""
    numbers = [n for n in range(1, 21) if n != 5] + [20] + [n for n in range(21, 31) if n != 26]
    toc = toc_entries("p", numbers)
    toc[19].update(title="第20章 又一个", url="p/20b.html", text=body(200))
    book = db.create_book("Starter Village")
    db.update_book(book, source_urls=[PRIMARY])
    db.update_book_scrape(book, mode="off", linked=1, cursor_url="p/30.html", cursor_number=30,
                          last_toc={"chapters": [{"title": e["title"], "url": e["url"]} for e in toc]})
    for n in range(1, 31):
        if n not in (5, 10):
            headless(db, book, n, n if n <= 20 or n > 26 else 200 if n == 21 else n - 1)
    return book, MultiScraper({PRIMARY: toc})


def test_a_repeated_number_does_not_offer_the_next_chapter(db, book212):
    book, scraper = book212
    # The number map alone is one off below the repeat.
    toc, _, rev = alt_sources._primary_context(db, book)
    assert toc[rev[9]]["title"].startswith("第10章")
    rs = ranges(db, book)
    assert rs[(5, 5)]["kind"] == "hole"                         # the source has no 第5章
    opt, = rs[(10, 10)]["options"]
    assert opt["fits"] and opt["first_title"].startswith("第10章")
    gap_repair.fill_range(db, book, 10, 10)
    drain(scrape_sync.ScrapeEngine(db, client_factory=lambda: scraper, admin=FakeAdmin(), clock=Clock()))
    assert any("第10章的第0段" in l for l in db.queue_row_for_chapter(book, 10)[2])


def test_a_fill_refuses_a_chapter_we_already_have(db, book212, monkeypatch):
    book, scraper = book212
    # Without the correction the fill picks 第11章, whose text is our ch11.
    monkeypatch.setattr(gap_repair, "_undrifted", lambda toc, i, n, offset: i)
    assert ranges(db, book)[(10, 10)]["options"][0]["first_title"].startswith("第11章")
    tid = gap_repair.fill_range(db, book, 10, 10)
    drain(scrape_sync.ScrapeEngine(db, client_factory=lambda: scraper, admin=FakeAdmin(), clock=Clock()))
    summary = db.get_scrape_task(tid)["result_summary"]
    assert summary["added"] == [] and "already have" in summary["refused"][0]["reason"]
    assert db.queue_row_for_chapter(book, 10) is None


def test_already_held_follows_the_pages_own_number(db):
    book = db.create_book("Far")
    headless(db, book, 90, 90)
    headless(db, book, 5, 5)
    held = gap_repair._already_held
    assert held(db, book, 40, "第90章 x", body(90), 0)             # far from 40, found by its number
    assert held(db, book, 40, "第80章 x", body(90), 10)            # through the book's offset
    assert not held(db, book, 40, "第5章 二卷", body(405), 0)      # volume restart: number taken, text new
    assert not held(db, book, 40, "第5章 x", "嗯。\n好。", 0)       # nothing to compare


def test_undrifted_leaves_what_it_cannot_settle():
    toc = [{"title": f"第{n}章 a"} for n in (1, 2, 4, 5, 5, 6)] + [{"title": "第7 b", "number": None}]
    fix = gap_repair._undrifted
    assert fix(toc, 2, 2, 0) == 1 and fix(toc, 1, 2, 0) == 1
    assert fix(toc, 6, 6, 0) == 5                                # the map's entry has no number
    assert fix(toc, 2, 5, 0) == 2                                # two entries numbered 5
    assert fix(toc, 2, 2, 4) == 2                                # an offset may hold for part of the book
    far = [{"title": f"第{n}章 a"} for n in range(1, 40)]
    assert fix(far, 30, 2, 0) == 30                              # not a small drift
    assert fix(toc, None, 2, 0) is None
