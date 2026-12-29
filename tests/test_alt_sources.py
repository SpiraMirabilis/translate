"""Alternate sources (alt_sources.py) and the gap checker's lane work.

The scenario is book 136's: the primary (uukanshu) serves the author's leave
notice under 第12章's real title, another site (twkan) has the chapter. The
fake scraper serves both sites and a title search; tasks for one book still run
one at a time."""

import random
import datetime

import pytest

import alt_sources
import gap_check
import scrape_sync

PRIMARY = "https://uukanshu.cc/book/1/"
ALT = "https://twkan.com/book/9.html"
OTHER = "https://ixdzs.tw/read/5/"
NOTICE = "请假一天\n今晚有事，大家晚上早点睡～"


def body(n, site="p"):
    # ~1,000 characters of distinct prose per chapter: like real chapters, two
    # of these share next to nothing (a template with only the numbers changed
    # would be a 67% copy).
    rnd = random.Random(n)
    chars = "山水火木金土日月星辰云雾花草树海风雨雷电天空大地看着说话走来过去的了是一不"
    return "\n".join(f"第{n}章的第{k}段正文，清宝" + "".join(rnd.choice(chars) for _ in range(75)) + "。"
                     for k in range(12))


def entries(site, numbers, *, placeholder=None, extra=None, decorate=False):
    out = []
    for n in numbers:
        title = f"第{n}章 清宝之{n}号" + ("（二合一）" if decorate and n % 3 == 0 else "")
        text = NOTICE if n == placeholder else body(n, site)
        out.append({"title": title, "url": f"{site}/{n}.html", "text": text})
        if extra and n == extra[0]:
            out.append({"title": extra[1], "url": f"{site}/x{n}.html", "text": body(1000 + n, site)})
    return out


class MultiScraper:
    """Two sites by book URL, a title search, one job at a time."""

    def __init__(self, books, search_result=None):
        self.books = books               # {book_url: [entries]}
        self.search_result = search_result or {"sites": []}
        self.jobs, self.calls, self._n = {}, [], 0

    def _new(self, kind, **params):
        assert not [j for j in self.jobs.values() if j["status"] == "running"], "two jobs at once"
        self._n += 1
        jid = f"j{self._n}"
        self.jobs[jid] = {"id": jid, "kind": kind, "status": "running", "params": params}
        self.calls.append((kind, params))
        return {"id": jid, "status": "queued"}

    def supported_sites(self):
        return ["uukanshu.cc", "twkan.com", "ixdzs.tw"]

    def submit_toc(self, url, engine=None, priority=None, **kw):
        return self._new("toc", url=url, priority=priority)

    def submit_chapters(self, url, from_url=None, max_chapters=None, priority=None, engine=None, **kw):
        return self._new("chapters", url=url, from_url=from_url, max_chapters=max_chapters, priority=priority)

    def submit_search(self, names, author=None, sites=None, engine=None, priority=None):
        return self._new("search", names=names, author=author, priority=priority)

    def status(self, jid):
        j = self.jobs[jid]
        if j["status"] == "running":
            j["status"] = "done"
        out = {"id": jid, "status": j["status"], "progress": {}}
        if j["kind"] == "chapters":
            self.result(jid)
            out["stopReason"] = j["stopReason"]
        return out

    def result(self, jid):
        j = self.jobs[jid]
        p = j["params"]
        if j["kind"] == "search":
            return self.search_result
        es = self.books[p["url"]]
        if j["kind"] == "toc":
            chs = [{"position": i + 1, "title": e["title"], "url": e["url"]} for i, e in enumerate(es)]
            return {"chapterCount": len(chs), "chapters": chs}
        start = next(i for i, e in enumerate(es) if e["url"] == p["from_url"])
        picked = es[start:start + (p["max_chapters"] or len(es))]
        j["stopReason"] = "maxChapters" if start + len(picked) < len(es) else "end"
        return {"chapters": [{"title": e["title"], "text": e["text"], "sourceUrls": [e["url"]]}
                             for e in picked]}

    def retry(self, jid):
        raise scrape_sync.ScraperError("gone")

    def cancel(self, jid):
        self.jobs[jid]["status"] = "cancelled"


class Clock:
    def __init__(self):
        # Findings are stamped with the wall clock, so the engine's must agree.
        self.now = datetime.datetime.now().replace(microsecond=0)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += datetime.timedelta(**kw)


SETTINGS = {
    "scrape_enabled": True, "scrape_sweep_hours": "", "scrape_chunk_size": 50,
    "scrape_default_gap": 10, "scrape_toc_spacing_seconds": 0, "scraper_url": "http://x",
    "scrape_engine": "", "scrape_notify_url": "", "scraper_vnc_url": "",
    "scrape_translation_model": "claudecode:global-model",
    "gap_check_enabled": True, "gap_audit_days": 7, "gap_tiny_min_chars": 300, "gap_tiny_ratio": 0.3,
    "gap_alt_min_ratio": 3.0, "gap_recheck_hours": 24, "gap_search_retry_days": 7,
}


@pytest.fixture(autouse=True)
def fixed_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(scrape_sync, "setting", lambda k: SETTINGS[k])
    monkeypatch.setattr(gap_check, "setting", lambda k: SETTINGS[k])
    monkeypatch.setattr(alt_sources, "gap_setting", lambda k: SETTINGS[k])
    monkeypatch.setattr(scrape_sync, "SITES_CACHE", str(tmp_path / "scraper_sites.json"))
    monkeypatch.setattr(scrape_sync, "PAUSE_FILE", str(tmp_path / "scrape_paused.json"))


@pytest.fixture
def jev_says_filler_when_short(monkeypatch):
    import chapter_triage
    monkeypatch.setattr(chapter_triage, "enabled", lambda: True)
    monkeypatch.setattr(chapter_triage, "classify_chapter",
                        lambda title, lines: {"choice": "filler" if sum(map(len, lines)) < 200 else "story",
                                              "confidence": 1.0})


class FakeAdmin:
    def jobs(self):
        return set(), 3

    def process_next(self, payload):
        return 200, {"status": "started"}


def drain(engine, limit=200):
    for _ in range(limit):
        if engine.tick() == "idle" and engine.db.lane_task() is None \
                and engine.db.next_scrape_task(engine._now()) is None:
            return
    raise AssertionError("lane never went idle")


def setup_book(db, scraper, clock, *, mode="queue"):
    book = db.create_book("Beast Taming")
    db.update_book(book, source_url=PRIMARY, source_title="御兽从零分开始",
                   author="Extra Scallions, Please (给我加葱)")
    db.update_book_scrape(book, mode=mode)
    engine = scrape_sync.ScrapeEngine(db, client_factory=lambda: scraper, admin=FakeAdmin(), clock=clock)
    scrape_sync.enqueue_check(db, book, reason="forced")
    drain(engine)
    return book, engine


# -- pure helpers ---------------------------------------------------------------

def test_match_key_folds_site_decorations():
    k = alt_sources.match_key
    assert k("1111.第1106章 清寶的目標（二合一）") == k("第1106章 清宝的目标") == "清宝的目标"
    assert k("第619章 演戲的料（給寬檐禮帽盟主加第六更！）") == k("第619章 演戲的料（給寬檐禮帽盟主加第六更")
    assert k("第786章 要不我們...(太短，建議跟下一章一起看）") == "要不我们太短建议跟下一章一起看"


def test_align_score_and_verdicts():
    p = [{"title": f"第{n}章 题{n}"} for n in range(1, 101)]
    same = [{"title": f"{n + 5}.第{n}章 题{n}（二合一）"} for n in range(1, 101)]
    other = [{"title": f"第{n}章 别的{n}"} for n in range(1, 101)]
    assert alt_sources.align_score(p, same) == 1.0
    assert alt_sources.align_score(p, other) == 0.0
    assert alt_sources.align_score([], same) is None
    # A mirror that stopped at 第40章 is judged on the 40 it has.
    assert alt_sources.align_score(p, same[:40]) == 1.0
    # Two shared generic titles aren't a match.
    assert alt_sources.align_score(p, other[:5] + [{"title": "第1章 题1"}, {"title": "第2章 题2"}]) < 0.1
    assert alt_sources.decide_candidate(1.0, True) == "confirmed"
    assert alt_sources.decide_candidate(1.0, False) == "candidate"   # same titles, other author
    assert alt_sources.decide_candidate(0.5, None) == "candidate"
    assert alt_sources.decide_candidate(0.1, None) == "rejected"
    assert alt_sources.decide_candidate(None, True) == "candidate"


def test_alt_index_for_a_retitled_placeholder():
    p = [{"title": "第1章 一"}, {"title": "第2章 请假"}, {"title": "第3章 三"}]
    a = [{"title": "第1章 一"}, {"title": "第2章 真正的二"}, {"title": "第3章 三"}]
    assert alt_sources.alt_index_for(p, a, 1) == 1


def test_alt_gaps_finds_what_the_primary_dropped():
    p = [{"title": f"第{n}章 题{n}", "url": f"p{n}"} for n in (1, 2, 4, 5)]
    a = [{"title": f"第{n}章 题{n}", "url": f"a{n}"} for n in (1, 2, 3, 4, 5)] + [{"title": "请假", "url": "ax"}]
    gaps = alt_sources.alt_gaps(p, a)
    assert [(g["title"], g["after_primary_index"]) for g in gaps] == [("第3章 题3", 1)]


def test_primary_number_map_counts_back_from_the_cursor():
    toc = [{"title": "第1章 a"}, {"title": "请假"}, {"title": "第2章 b"}, {"title": "第3章 c"}]
    assert alt_sources.primary_number_map(toc, 3, 3) == {0: 1, 2: 2, 3: 3}
    assert alt_sources.primary_number_map(toc, 3, 3, anchors=[(1, 2), (2, 3)]) is None   # stale
    # A number the source skips is skipped by ingest too; a new volume restarts at 第1章.
    toc = [{"title": "第1章 a"}, {"title": "第3章 c"}, {"title": "第1章 二卷a"}, {"title": "第2章 二卷b"}]
    assert alt_sources.primary_number_map(toc, 3, 5) == {0: 1, 1: 3, 2: 4, 3: 5}


def test_author_cjk():
    assert alt_sources.author_cjk("Extra Scallions, Please (给我加葱)") == "给我加葱"
    assert alt_sources.author_cjk("三九音域") == "三九音域"
    assert alt_sources.author_cjk("Some Author") is None


# -- the lane, end to end -------------------------------------------------------

def search_hit(url, author_match=True):
    return {"sites": [
        {"site": "twkan", "status": "ok", "hits": [
            {"title": "御獸從零分開始", "author": "给我加葱", "url": url, "exact": True,
             "authorMatch": author_match}]},
        {"site": "ixdzs", "status": "blocked", "hits": []},
        {"site": "uukanshu", "status": "unsupported", "hits": []},
    ]}


def test_placeholder_found_and_replaced_from_an_alternate(db, jev_says_filler_when_short):
    clock = Clock()
    scraper = MultiScraper({PRIMARY: entries("p", range(1, 21), placeholder=12),
                            ALT: entries("a", range(1, 21), decorate=True)},
                           search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)

    # Ingest audited the new chapters: ch12 is a suspect placeholder.
    f, = db.list_gap_findings(book, statuses=("open",), kinds=("tiny",))
    assert f["chapter_number"] == 12 and f["detail"]["verdict"] == "suspect"
    assert f["detail"]["where"] == "queued"
    assert scrape_sync.queued_placeholders(db, book) == [12]

    # The book's first audit (the worker's gap_step) searched for other
    # sites; twkan was confirmed by its TOC.
    kinds = [c[0] for c in scraper.calls]
    assert kinds.count("search") == 1
    assert scraper.calls[kinds.index("search")][1] == {"names": ["御兽从零分开始"], "author": "给我加葱",
                                                       "priority": "low"}
    assert db.get_book(book)["source_urls"] == [PRIMARY, ALT]
    src = next(s for s in db.list_book_sources(book) if s["url"] == ALT)
    assert src["match_score"] == 1.0 and src["found_via"] == "search"
    search = next(t for t in db.list_scrape_tasks(book_id=book) if t["kind"] == "search")
    assert search["result_summary"]["site_status"]["ixdzs"] == "blocked"

    # Within a day of the finding, nothing is fetched: the primary gets its chance first.
    assert db.get_gap_finding(f["id"])["status"] == "open"
    clock.advance(hours=25)
    alt_sources.plan_fetches(db, book, clock=clock)
    drain(engine)
    f = db.get_gap_finding(f["id"])
    # The primary still had the notice (rejected), then twkan's chapter passed.
    assert [r["site"] for r in f["detail"]["rejected_alts"]] == ["uukanshu.cc"]
    assert f["status"] == "ready" and f["detail"]["alt"]["site"] == "twkan.com"
    fetches = [c for c in scraper.calls if c[0] == "chapters" and c[1]["max_chapters"] == 1]
    assert [c[1]["from_url"] for c in fetches] == ["p/12.html", "a/12.html"]
    assert all(c[1]["priority"] == "low" for c in fetches)

    # Replace: still queued, so the queued text is swapped in place.
    out = alt_sources.replace_chapter(db, book, f["id"])
    assert out["action"] == "queue_updated"
    row = db.queue_row_for_chapter(book, 12)
    assert gap_check._chars(row[2]) > 900
    assert db.get_gap_finding(f["id"])["status"] == "fixed"
    assert scrape_sync.queued_placeholders(db, book) == []
    # The next audit no longer finds it.
    gap_check.store_audit(db, book)
    assert db.get_gap_finding(f["id"])["status"] in ("fixed", "resolved")


def test_same_title_other_author_stays_a_candidate(db, jev_says_filler_when_short):
    clock = Clock()
    scraper = MultiScraper({PRIMARY: entries("p", range(1, 21), placeholder=12),
                            ALT: entries("a", range(1, 21))},
                           search_result=search_hit(ALT, author_match=False))
    book, engine = setup_book(db, scraper, clock)
    src = next(s for s in db.list_book_sources(book) if s["url"] == ALT)
    assert src["status"] == "candidate" and src["match_score"] == 1.0
    assert db.get_book(book)["source_urls"] == [PRIMARY]


def test_a_different_book_is_rejected(db, jev_says_filler_when_short):
    clock = Clock()
    other = [{"title": f"第{n}章 别的书{n}", "url": f"o/{n}.html", "text": body(n)} for n in range(1, 21)]
    scraper = MultiScraper({PRIMARY: entries("p", range(1, 21)), OTHER: other},
                           search_result={"sites": [{"site": "ixdzs", "status": "ok", "hits": [
                               {"title": "御兽从零分开始", "url": OTHER, "exact": True}]}]})
    book, engine = setup_book(db, scraper, clock)
    src = next(s for s in db.list_book_sources(book) if s["url"] == OTHER)
    assert src["status"] == "rejected" and src["match_score"] == 0.0


def test_search_is_rate_limited(db):
    clock = Clock()
    scraper = MultiScraper({PRIMARY: entries("p", range(1, 6))})
    book, engine = setup_book(db, scraper, clock)
    assert [c[0] for c in scraper.calls].count("search") == 1    # the first audit's
    assert alt_sources.enqueue_search(db, book, clock=clock) is None
    clock.advance(days=8)
    assert alt_sources.enqueue_search(db, book, clock=clock)
    assert alt_sources.enqueue_search(db, book, clock=clock, force=True) is None   # one is open
    drain(engine)
    assert alt_sources.enqueue_search(db, book, clock=clock, force=True)


def test_audits_are_weekly(db):
    clock = Clock()
    scraper = MultiScraper({PRIMARY: entries("p", range(1, 6))})
    book, engine = setup_book(db, scraper, clock)
    assert engine.gap_step() is None                      # audited at ingest
    clock.advance(days=8)
    assert engine.gap_step() is not None


def test_alt_gap_finding(db, jev_says_filler_when_short):
    clock = Clock()
    primary = entries("p", [n for n in range(1, 21) if n != 15])   # the primary skips 第15章
    scraper = MultiScraper({PRIMARY: primary, ALT: entries("a", range(1, 21))},
                           search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)
    findings = gap_check.store_audit(db, book)
    gap, = [f for f in findings if f["kind"] == "alt_gap"]
    assert gap["detail"]["after"] == 14 and gap["detail"]["title"] == "第15章 清宝之15号"
    assert gap["detail"]["free"] is True         # ingest skipped 15 too: it can go in as ch15
    assert any(f["kind"] == "number_gap" and f["chapter_number"] == 15 for f in findings)


def test_replace_a_saved_chapter_requeues_it_first(db):
    book = db.create_book("Saved")
    for n in (1, 2, 3):
        db.save_chapter(book, n, f"T{n}", [NOTICE] if n == 2 else body(n).split("\n"), [f"E{n}"])
    fid = db.upsert_gap_finding(book, 2, "tiny", {"verdict": "suspect", "chars": 18, "where": "saved"})
    db.add_to_queue(book_id=book, content=["later"], title="第4章", chapter_number=4)
    with pytest.raises(alt_sources.ReplaceError):
        alt_sources.replace_chapter(db, book, fid)          # nothing attached yet
    real = alt_sources.text_lines(body(2))
    db.update_gap_finding(fid, status="ready", detail={"alt": {"site": "twkan.com", "lines": real}})
    with pytest.raises(alt_sources.ReplaceError):
        alt_sources.replace_chapter(db, book, fid, translating=True)
    out = alt_sources.replace_chapter(db, book, fid)
    assert out["action"] == "requeued"
    first = db.list_queue(book_id=book)[0]
    assert first["chapter_number"] == 2                      # ahead of ch4
    assert db.chapter_source(book, 2)[1] == db.queue_row_for_chapter(book, 2)[2]


def test_findings_keep_dismissals_and_reuse_jev(db, monkeypatch):
    book = db.create_book("Audit")
    for n in range(1, 6):
        db.save_chapter(book, n, f"T{n}", [NOTICE] if n == 3 else body(n).split("\n"), [f"E{n}"])
    calls = []
    import chapter_triage
    monkeypatch.setattr(chapter_triage, "enabled", lambda: True)
    monkeypatch.setattr(chapter_triage, "classify_chapter",
                        lambda t, l: calls.append(t) or {"choice": "filler", "confidence": 0.99})
    gap_check.store_audit(db, book)
    gap_check.store_audit(db, book)
    assert len(calls) == 1                                   # the second audit reused the verdict
    f, = db.list_gap_findings(book, kinds=("tiny",))
    db.update_gap_finding(f["id"], status="dismissed")
    gap_check.store_audit(db, book)
    assert db.get_gap_finding(f["id"])["status"] == "dismissed"


def test_an_error_page_is_reread_from_the_primary_at_once(db, jev_says_filler_when_short):
    clock = Clock()
    es = entries("p", range(1, 21))
    es[11]["text"] = "正文获取失败，请稍后重试"
    scraper = MultiScraper({PRIMARY: es})
    book, engine = setup_book(db, scraper, clock)
    f, = db.list_gap_findings(book, kinds=("tiny",))
    assert f["detail"]["verdict"] == "fetch_error"
    # The ingest audit re-read it from the primary at once (still the error
    # page here), without waiting gap_recheck_hours; next comes a search.
    assert [r["site"] for r in f["detail"]["rejected_alts"]] == ["uukanshu.cc"]
    assert [c[1]["from_url"] for c in scraper.calls if c[0] == "chapters" and c[1]["max_chapters"] == 1] \
        == ["p/12.html"]
    # Once retried by hand (detail.tried cleared), a working site fills it in.
    db.update_gap_finding(f["id"], detail={**f["detail"], "tried": [], "rejected_alts": []})
    es[11]["text"] = body(12)
    alt_sources.plan_fetches(db, book, clock=clock)
    drain(engine)
    f = db.get_gap_finding(f["id"])
    assert f["status"] == "ready" and f["detail"]["alt"]["site"] == "uukanshu.cc"


def test_primary_entry_for_side_stories_and_misaligned_maps():
    toc = [{"title": "第196章 甲"}, {"title": "番外 大面包"}, {"title": "第197章 乙"}]
    rev = {196: 0, 198: 2}                          # we numbered the 番外 ch197
    assert alt_sources.primary_entry_for(toc, rev, 197, {}) == 1
    assert alt_sources.primary_entry_for(toc, rev, 196, {}) == 0
    # No number map at all: the stored heading decides, if it's unique.
    assert alt_sources.primary_entry_for(toc, None, 480, {"heading": "你这废物，看到你的脸就让我厌恶！"}) is None
    toc.append({"title": "第480章 你這廢物，看到你的臉就讓我厭惡！"})
    assert alt_sources.primary_entry_for(toc, None, 480, {"heading": "你这废物，看到你的脸就让我厌恶！"}) == 3


def test_tidy_lines_drops_site_wrapping():
    lines = ["上門", "", "聽到這個問題。", "", "林霜的身體微微一僵。", "", ">"]
    assert alt_sources.tidy_lines(lines, "第101章 上門") == ["聽到這個問題。", "", "林霜的身體微微一僵。"]
    # A first line that merely starts like the title is story text.
    assert alt_sources.tidy_lines(["上門拜訪的人很多。", "", "x"], "第101章 上門")[0] == "上門拜訪的人很多。"
    # A closing "……" paragraph is story text, not markup.
    assert alt_sources.tidy_lines(["「維克多，好久不見。」", "", "……", "", "<"], "第211章 實驗室的方向") \
        == ["「維克多，好久不見。」", "", "……"]


def test_duplicate_found_and_replaced_from_an_alternate(db, jev_says_filler_when_short):
    """Book 136's ch1160: the primary served ch1159's text again under the
    next title. The audit flags the later chapter, auto-translate waits, the
    primary re-read (the same copy) is rejected, and the alternate's real
    chapter is offered for Replace."""
    clock = Clock()
    es = entries("p", range(1, 21))
    es[11]["text"] = es[10]["text"]                      # ch12 = ch11 again
    scraper = MultiScraper({PRIMARY: es, ALT: entries("a", range(1, 21))},
                           search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)

    f, = db.list_gap_findings(book, kinds=("duplicate",))
    assert f["chapter_number"] == 12 and f["detail"]["of"] == 11
    assert f["detail"]["where"] == "queued" and f["detail"]["similarity"] == 1.0
    assert not db.list_gap_findings(book, kinds=("tiny",))     # full length: not a placeholder
    drain(engine)
    f = db.get_gap_finding(f["id"])
    # The primary was re-read at once and gave the copy again; twkan had the chapter.
    assert [r["site"] for r in f["detail"]["rejected_alts"]] == ["uukanshu.cc"]
    assert "neighbouring" in f["detail"]["rejected_alts"][0]["reason"]
    assert f["status"] == "ready" and f["detail"]["alt"]["site"] == "twkan.com"
    assert scrape_sync.queued_placeholders(db, book) == [12]  # auto-translate still waits

    assert alt_sources.replace_chapter(db, book, f["id"])["action"] == "queue_updated"
    assert scrape_sync.queued_placeholders(db, book) == []
    gap_check.store_audit(db, book)
    assert not db.list_gap_findings(book, statuses=("open", "ready"), kinds=("duplicate",))


def test_a_duplicate_two_back_rejects_that_text_again(db):
    book = db.create_book("Dup")
    for n in (1, 2, 3, 4):
        db.save_chapter(book, n, f"T{n}", body(1 if n == 3 else n).split("\n"), [f"E{n}"])
    data = gap_check.load_book(db, book)
    f, = gap_check.detect_duplicates(db, data)
    assert (f["chapter_number"], f["detail"]["of"]) == (3, 1)
    lines = alt_sources.text_lines(body(1))
    # ch3 itself holds the copy, so a fetch that returns it again is refused.
    ok, why = alt_sources.check_replacement(db, book, 3, lines, 1000, min_chars=300, min_ratio=0.0,
                                            tiny_threshold=0)
    assert not ok and "neighbouring" in why
    ok, _ = alt_sources.check_replacement(db, book, 3, alt_sources.text_lines(body(3)), 1000,
                                          min_chars=300, min_ratio=0.0, tiny_threshold=0)
    assert ok


FLAGGED = "[SOURCE MISMATCH: NEEDS REVIEW] The supplied text is not this novel."


def test_translator_warning_alerts_once_and_clears(db, monkeypatch):
    import nu_alerts
    sent = []
    monkeypatch.setattr(nu_alerts, "send_email", lambda _db, subject, text: sent.append(subject))
    monkeypatch.setattr(nu_alerts, "send_ntfy", lambda *a, **k: None)
    book = db.create_book("Mixed Up")
    note = lambda n, s: gap_check.note_translated(db, book, n, f"T{n}", s)
    finding = lambda: db.list_gap_findings(book, kinds=("source_mismatch",))[0]

    assert note(4, "An ordinary summary.") is None and not db.list_gap_findings(book)
    assert note(5, FLAGGED)
    assert finding()["status"] == "open" and len(sent) == 1 and "ch5" in sent[0]
    assert db.count_gap_attention() == 1
    assert note(5, FLAGGED) is None and len(sent) == 1          # already reported
    note(5, "The real chapter.")
    assert finding()["status"] == "resolved"
    assert note(5, FLAGGED) and len(sent) == 2                  # wrong again: worth another alert
    db.update_gap_finding(finding()["id"], status="dismissed")
    assert note(5, FLAGGED) is None and finding()["status"] == "dismissed" and len(sent) == 2


def test_audit_finds_the_warning_and_closes_it_when_retranslated(db):
    book = db.create_book("Mixed Up")
    for n in (1, 2, 3):
        db.save_chapter(book, n, f"T{n}", body(n).split("\n"), [f"E{n}"], summary=FLAGGED if n == 2 else "Fine.")
    gap_check.store_audit(db, book, classify=False)
    f, = db.list_gap_findings(book, kinds=("source_mismatch",))
    assert f["chapter_number"] == 2 and f["status"] == "open"
    assert "flagged it" in alt_sources._replace_reason(f, "twkan.com")
    db.save_chapter(book, 2, "T2", body(2).split("\n"), ["E2"], summary="Fine now.")
    gap_check.store_audit(db, book, classify=False)
    assert db.get_gap_finding(f["id"])["status"] == "resolved"


def test_the_first_of_many_copies_is_never_offered_for_removal(db):
    f = {"chapter_number": 1, "detail": {"of": 2}}
    toc = [{"title": t} for t in ("第1章 懸念編織", "第2章 懸念編織", "第3章 開始行動")]
    book = db.create_book("Repeat")
    for n, e in enumerate(toc, 1):
        db.add_to_queue(book_id=book, content=body(n).split("\n"), title=e["title"], chapter_number=n)
    assert alt_sources.triage_duplicate(db, book, f, (toc, None, None)).get("action") != "remove"


def test_replace_reason_names_the_copied_chapter():
    dup = {"kind": "duplicate", "detail": {"of": 1159}}
    assert "a copy of chapter 1159" in alt_sources._replace_reason(dup, "twkan.com")
    assert "error page" in alt_sources._replace_reason({"kind": "tiny", "detail": {}}, "twkan.com")


def test_primary_entry_for_short_titles_and_site_numbers():
    toc = [{"title": "第1592章 小财神", "number": 1592}, {"title": "第1593章 大財神", "number": 1593},
           {"title": "第1594章 香火", "number": 1594}]
    # No number map: a 3-character title counts once the number agrees.
    assert alt_sources.primary_entry_for(toc, None, 1593, {"heading": "第1593章 大财神"}) == 1
    # A saved chapter with only its English title: the entry the site numbers n.
    assert alt_sources.primary_entry_for(toc, None, 1594, {"title": "Incense"}) == 2
    # A heading numbered differently from our chapter isn't guessed at.
    assert alt_sources.primary_entry_for(toc, None, 1594, {"heading": "第7章 别的"}) is None
    # Numbering that restarts per volume: two entries numbered 5, no guess.
    vols = [{"title": "第5章 甲", "number": 5}, {"title": "第5章 乙", "number": 5}]
    assert alt_sources.primary_entry_for(vols, None, 5, {"title": "Five"}) is None


def test_primary_entry_for_skips_a_book_title_prefix_and_outranks_the_map():
    toc = [{"title": f"第{n}章 标题{n}号", "number": n} for n in range(570, 580)]
    rev = {n: n - 570 + 3 for n in range(567, 577)}      # a map three off, as on book 177
    d = {"heading": "满门反派疯批，唯有师妹逗比 第574章 标题574号"}
    assert toc[alt_sources.primary_entry_for(toc, rev, 574, d)]["number"] == 574


def test_title_mismatch():
    tm = alt_sources.title_mismatch
    assert tm("满门反派疯批，唯有师妹逗比 第574章 她到底是脑残", "滿門反派瘋批，唯有師妹逗比 第577章 禽獸啊")
    assert tm("第574章 她到底是脑残", "第574章 她到底是腦殘（二合一）") is None   # script and tags fold
    assert tm("请假一天", "第12章 清宝之12号") is None                       # a notice heading
    assert tm(None, "第12章 清宝") is None and tm("Coming Clean", "第189章 坦白") is None


# -- duplicates: which side is the copy ------------------------------------------

def posted_twice(site):
    """第6章 posted twice: 第6章 and 第7章 share a title and the text; the
    story goes on at 第8章 (book 199's 第336/337章 懸念編織)."""
    es = entries(site, range(1, 21))
    es[6]["title"] = es[5]["title"].replace("第6章", "第7章")
    es[6]["text"] = es[5]["text"]
    return es


def test_a_chapter_posted_twice_is_removed_not_fetched(db, jev_says_filler_when_short):
    import gap_repair
    clock = Clock()
    scraper = MultiScraper({PRIMARY: posted_twice("p"), ALT: posted_twice("a")}, search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)
    drain(engine)
    f, = db.list_gap_findings(book, kinds=("duplicate",))
    assert (f["chapter_number"], f["detail"]["of"]) == (7, 6)
    t = f["detail"]["triage"]
    assert t["by"] == "titles_same" and t["action"] == "remove"
    assert sorted(t["checked"]) == ["twkan.com", "uukanshu.cc"]
    assert f["status"] == "ready" and f["detail"]["resolution"] == "remove"
    # Replace all leaves it alone; its own click removes it.
    assert alt_sources.replace_ready(db, book)["results"] == []
    assert alt_sources.replace_chapter(db, book, f["id"]) == {"action": "removed", "where": "queued"}
    assert db.queue_row_for_chapter(book, 7) is None
    hole, = db.list_gap_findings(book, kinds=("number_gap",))
    assert hole["chapter_number"] == 7 and hole["status"] == "dismissed"
    gap_check.store_audit(db, book)
    assert db.get_gap_finding(hole["id"])["status"] == "dismissed"
    # The sources' repeated entry isn't offered back as a missing chapter.
    r, = gap_repair.analyze_ranges(db, book)
    assert (r["first"], r["kind"], r["best"]) == (7, "hole", None)


def test_a_repeat_with_another_chapter_in_its_place_elsewhere(db, jev_says_filler_when_short):
    """The primary repeats 第6章's title and text as 第7章; twkan lists the
    real 第7章 there under its own title."""
    clock = Clock()
    alt = entries("a", range(1, 21))
    alt[6]["title"] = "第7章 真正的第七章"
    scraper = MultiScraper({PRIMARY: posted_twice("p"), ALT: alt}, search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)
    drain(engine)
    f, = db.list_gap_findings(book, kinds=("duplicate",))
    t = f["detail"]["triage"]
    assert t["by"] == "titles_same" and t["action"] == "fetch" and t["site"] == "twkan.com"
    assert t["entry"]["title"] == "第7章 真正的第七章"
    assert f["status"] == "ready" and f["detail"]["alt"]["url"] == "a/7.html"
    assert alt_sources.replace_chapter(db, book, f["id"])["action"] == "queue_updated"
    assert any("第7章的第0段" in l for l in db.queue_row_for_chapter(book, 7)[2])


def test_when_the_later_chapter_is_right_the_earlier_one_is_replaced(db, jev_says_filler_when_short):
    """Different titles, and the primary served 第7章's text under 第6章 as
    well. Re-reading the primary proves nothing (it made the copy); twkan's
    第7章 is that same text, so ch6 is the copy and twkan's 第6章 replaces it."""
    clock = Clock()
    es = entries("p", range(1, 21))
    es[5]["text"] = es[6]["text"]
    scraper = MultiScraper({PRIMARY: es, ALT: entries("a", range(1, 21))}, search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)
    drain(engine)
    f, = db.list_gap_findings(book, kinds=("duplicate",))
    d = f["detail"]
    assert (f["chapter_number"], d["of"], d["triage"]["by"]) == (7, 6, "titles_differ")
    assert d["target"] == 6 and d["tried_for_n"]
    assert f["status"] == "ready" and d["alt"]["url"] == "a/6.html"
    assert alt_sources.replace_chapter(db, book, f["id"])["action"] == "queue_updated"
    assert any("第6章的第0段" in l for l in db.queue_row_for_chapter(book, 6)[2])
    assert any("第7章的第0段" in l for l in db.queue_row_for_chapter(book, 7)[2])     # untouched
    gap_check.store_audit(db, book)
    assert not db.list_gap_findings(book, statuses=("open", "ready"), kinds=("duplicate",))


def test_title_mismatch_accepts_a_title_the_toc_cut_short():
    assert alt_sources.title_mismatch("356.第355章 ，狗咬了你一口，你也要咬狗一",
                                      "356.第355章 ，狗咬了你一口，你也要咬狗一口？") is None
    assert alt_sources.title_mismatch("第355章 狗咬", "第355章 狗咬人了") is not None   # too short to trust


def test_title_owner_reads_the_title_words_in_the_text():
    text = ["一切就如同眾生天生大神所說的一樣，仙人們的鬥法並未持續太久。", "他們獻給古神的祭品還在。"]
    owner, hits = alt_sources.title_owner("第1046章 有效期矩陣成型，法旨", "第1045章 獻上忠誠，古神？", text)
    assert owner == "of" and hits == {"n": [], "of": ["古神"]}
    assert alt_sources.title_owner("第2章 法旨降临", "第1章 古神", ["法旨到了"])[0] == "n"
    assert alt_sources.title_owner("第2章 法旨", "第1章 古神", ["古神的法旨"])[0] is None     # both: undecided
    assert alt_sources.title_owner("第2章 他的一个", "第1章 古神", ["他的一个朋友"])[0] is None  # particles only


def test_title_words_name_the_copy_and_point_the_fetch_at_it(db, jev_says_filler_when_short):
    """Different titles; the shared text names ch6's title words only, so ch7
    (the later one) is the copy — and a site with the copy under both titles
    gives no flip."""
    clock = Clock()
    def site(prefix):
        es = entries(prefix, range(1, 21))
        es[5]["title"] = "第6章 古神降临"
        es[6]["title"] = "第7章 法旨成型"
        es[5]["text"] = es[5]["text"] + "\n古神降临了。"
        es[6]["text"] = es[5]["text"]
        return es
    scraper = MultiScraper({PRIMARY: site("p"), ALT: site("a")}, search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)
    drain(engine)
    f, = db.list_gap_findings(book, kinds=("duplicate",))
    d = f["detail"]
    assert d["triage"]["owner"] == "of" and not d.get("target")
    assert f["status"] == "open"                    # every site has the copy: nothing to replace with yet
    assert {r["site"] for r in d["rejected_alts"]} == {"uukanshu.cc", "twkan.com"}


def test_a_site_with_the_copy_under_both_titles_undoes_the_flip(db, jev_says_filler_when_short):
    clock = Clock()
    p = entries("p", range(1, 21))
    p[5]["text"] = p[6]["text"]                     # the primary: ch6 holds 7's text
    a = entries("a", range(1, 21))
    a[5]["text"] = a[6]["text"]                     # and so does the alternate, under both titles
    scraper = MultiScraper({PRIMARY: p, ALT: a}, search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)
    drain(engine)
    f, = db.list_gap_findings(book, kinds=("duplicate",))
    d = f["detail"]
    assert d["triage"]["owner"] is None
    assert not d.get("target") and d["copy_on_both"] == ["twkan.com"]
    assert f["status"] == "open"


def test_the_primary_is_reread_daily_until_the_site_fixes_the_copy(db, jev_says_filler_when_short):
    """Every site has the copy; twkan-style, the primary fixes it a day later.
    The hourly recheck pass re-reads it once a day for a month, no more."""
    clock = Clock()
    def site(prefix):
        es = entries(prefix, range(1, 21))
        es[6]["text"] = es[5]["text"]
        return es
    scraper = MultiScraper({PRIMARY: site("p"), ALT: site("a")}, search_result=search_hit(ALT))
    book, engine = setup_book(db, scraper, clock)
    drain(engine)
    f, = db.list_gap_findings(book, kinds=("duplicate",))
    assert f["status"] == "open"
    reads = lambda: sum(1 for c in scraper.calls if c[0] == "chapters" and c[1]["from_url"] == "p/7.html")
    before = reads()
    clock.advance(hours=2)
    assert engine.recheck_step() is None and reads() == before        # not a day yet
    # The site fixes its 第7章.
    scraper.books[PRIMARY][6]["text"] = body(7)
    clock.advance(hours=23)
    assert engine.recheck_step()["rechecks"]
    drain(engine)
    f = db.get_gap_finding(f["id"])
    assert reads() == before + 1
    assert f["status"] == "ready" and f["detail"]["alt"]["site"] == "uukanshu.cc"


def test_the_daily_reread_stops_after_a_month(db):
    import datetime as dt
    book = db.create_book("Old")
    for n in (1, 2, 3):
        db.save_chapter(book, n, f"T{n}", body(1 if n == 2 else n).split("\n"), [f"E{n}"])
    db.update_book(book, source_urls=[PRIMARY])
    db.update_book_scrape(book, linked=1, cursor_url="p/3.html", cursor_number=3,
                          last_toc={"chapters": [{"title": f"第{n}章 清宝之{n}号", "url": f"p/{n}.html"}
                                                 for n in (1, 2, 3)]})
    fid = db.upsert_gap_finding(book, 2, "duplicate", {"of": 1, "where": "saved", "chars": 900})
    primary = db.list_book_sources(book)[0]
    old = (dt.datetime.now() - dt.timedelta(days=2)).isoformat(timespec="seconds")
    db.update_gap_finding(fid, detail={"of": 1, "where": "saved", "chars": 900, "tried": [primary["id"]],
                                       "rejected_alts": [{"source_id": primary["id"], "fetched_at": old,
                                                          "reason": "matches a neighbouring chapter we already hold"}]})
    clock = Clock()
    assert [t for t in alt_sources.plan_fetches(db, book, clock=clock)]         # 2 days since: due
    for t in db.list_scrape_tasks(book_id=book, statuses=("queued",)):
        db.update_scrape_task(t["id"], status="cancelled")
    clock.advance(days=31)
    planned = alt_sources.plan_fetches(db, book, clock=clock)
    assert not [t for t in planned if db.get_scrape_task(t)["kind"] == "alt_chapters"]
