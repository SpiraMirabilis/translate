"""backfill_original_urls.py: everything but the live research call and the
scraper (both stubbed)."""
import json
from types import SimpleNamespace

import pytest

import backfill_original_urls as bo
import scrape_sync


@pytest.fixture(autouse=True)
def no_scrape_settings(monkeypatch):
    monkeypatch.setattr(scrape_sync, "setting", lambda k: {"scrape_enabled": False}.get(k))


def args(tmp_path, **kw):
    base = dict(cache_dir=str(tmp_path), refetch=False, no_verify=False, model="m", max_searches=2,
                batch=20, render_wait=0)
    base.update(kw)
    return SimpleNamespace(**base)


BOOK = {"id": 7, "title": "Beast Taming", "source_title": "御兽从零分开始", "author": "Pen (笔名)",
        "source_language": "zh", "source_urls": ["https://twkan.com/book/1.html"]}


def test_last_json_takes_the_final_object():
    text = 'I looked at {"url": "x"} first.\nFinal:\n{"url": "https://www.qidian.com/book/1/", "confidence": "high"}'
    assert bo._last_json(text)["url"] == "https://www.qidian.com/book/1/"
    with pytest.raises(ValueError):
        bo._last_json("no json here")


def test_compact_folds_traditional_and_punctuation():
    assert bo.compact(BOOK, "御獸·從零分開始！") == bo.compact(BOOK, "御兽从零分开始")
    ru = {"source_language": "ru"}
    assert bo.compact(ru, "Гранд-адмирал. Идентификация") == "грандадмиралидентификация"


def test_pen_name():
    assert bo.pen_name({"author": "Coastal Ink (临海墨)"}) == "临海墨"
    assert bo.pen_name({"author": "Илья Модус"}) == "Илья Модус"
    assert bo.pen_name({"author": "Struggling with Names"}) is None


def _row(url):
    r = bo.base_row(BOOK)
    r["url"] = url
    return r


QIDIAN_PAGE = "<html><title>御獸從零分開始(笔名)_起点中文网</title><body>作者：笔名</body></html>"


def test_finish_verified_when_title_and_author_are_on_the_page():
    row = bo.finish(BOOK, _row("https://www.qidian.com/book/1/"), QIDIAN_PAGE)
    assert row["status"] == "verified" and row["apply"] is True and row["flags"] == []


def test_finish_check_when_the_author_is_missing():
    row = bo.finish(BOOK, _row("https://www.qidian.com/book/1/"), "<title>御兽从零分开始</title>")
    assert row["status"] == "check" and row["apply"] is False
    assert "author not found on the page" in row["flags"]


def test_finish_check_when_the_fetch_failed():
    row = bo.finish(BOOK, _row("https://fanqienovel.com/page/1"), RuntimeError("blocked"))
    assert row["status"] == "check" and any("fetch failed" in f for f in row["flags"])


def test_precheck(tmp_path):
    a = args(tmp_path)
    src = _row("twkan.com/book/1.html")
    assert bo.precheck(a, BOOK, src) == "is_source" and src["apply"] is False
    assert bo.precheck(a, BOOK, _row(None)) == "none"
    assert bo.precheck(a, BOOK, _row("https://www.qidian.com/book/1/")) is None      # needs a fetch
    assert bo.precheck(args(tmp_path, no_verify=True), BOOK, _row("https://x.com/1")) == "check"


class FakeScraper:
    """Pages by (url, wait_ms); records every job submitted."""

    def __init__(self, pages):
        self.pages, self.submitted, self.jobs = pages, [], {}

    def submit_page(self, url, wait_ms=0):
        jid = f"j{len(self.submitted)}"
        self.submitted.append((url, wait_ms))
        self.jobs[jid] = (url, wait_ms)
        return {"id": jid, "status": "queued"}

    def status(self, jid):
        return {"id": jid, "status": "done"}

    def page_html(self, jid):
        return self.pages[self.jobs[jid]], None


def test_verify_rows_queues_a_batch_at_once_and_retries_js_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(bo.time, "sleep", lambda s: None)
    other = dict(BOOK, id=8, source_title="천재 흑마법사", author="Noran Coffee (노란커피)", source_language="ko")
    qd, mp = "https://www.qidian.com/book/1/", "https://novel.munpia.com/270892"
    sc = FakeScraper({(qd, 0): QIDIAN_PAGE,
                      (mp, 0): "<title>작품 상세</title> 검색 결과가 없습니다",
                      (mp, 6000): "<title>천재 흑마법사</title> 노란커피"})
    pairs = [(BOOK, _row(qd)), (other, dict(bo.base_row(other), url=mp))]
    bo.verify_rows(sc, args(tmp_path, batch=20, render_wait=6000), pairs)
    assert sc.submitted == [(qd, 0), (mp, 0), (mp, 6000)]       # both queued together, then one retry
    assert [r["status"] for _b, r in pairs] == ["verified", "verified"]

    sc2 = FakeScraper({})
    bo.verify_rows(sc2, args(tmp_path, batch=20, render_wait=6000), [(BOOK, _row(qd))])
    assert sc2.submitted == []                                   # cached


def test_apply_writes_only_approved_rows(db, tmp_path):
    a = db.create_book("A")
    b = db.create_book("B")
    c = db.create_book("C")
    db.update_book(c, source_urls=["https://author.today/work/1"])
    rows = [
        {"book_id": a, "url": "https://www.qidian.com/book/1/", "apply": True, "status": "verified"},
        {"book_id": b, "url": "https://fanqienovel.com/page/2", "apply": False, "status": "check"},
        {"book_id": c, "url": "https://author.today/work/1", "apply": True, "status": "check"},
    ]
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"proposals": rows}))
    bo.cmd_apply(db, str(path))
    assert db.get_book(book_id=a)["original_url"] == "https://www.qidian.com/book/1/"
    assert db.get_book(book_id=b)["original_url"] is None
    assert db.get_book(book_id=c)["original_url"] is None        # refused: it is a source

    rows[0]["url"] = "https://www.qidian.com/book/9/"
    path.write_text(json.dumps({"proposals": rows}))
    bo.cmd_apply(db, str(path))                                   # no --overwrite: kept
    assert db.get_book(book_id=a)["original_url"] == "https://www.qidian.com/book/1/"
    bo.cmd_apply(db, str(path), overwrite=True)
    assert db.get_book(book_id=a)["original_url"] == "https://www.qidian.com/book/9/"


def test_apply_replaces_a_rechecked_book_without_overwrite(db, tmp_path):
    a = db.create_book("A")
    db.update_book(a, original_url="https://book.qq.com/book-detail/1")
    rows = [{"book_id": a, "url": "https://www.qidian.com/book/1/", "apply": True,
             "status": "verified", "recheck": True}]
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"proposals": rows}))
    bo.cmd_apply(db, str(path))
    assert db.get_book(book_id=a)["original_url"] == "https://www.qidian.com/book/1/"


def test_parse_spec():
    assert bo.parse_spec("claudecode:sonnet") == ("claudecode", "sonnet")
    assert bo.parse_spec("codex:gpt-6.1-sol") == ("codex", "gpt-6.1-sol")
    assert bo.parse_spec("claude-sonnet-5-5") == ("anthropic", "claude-sonnet-5-5")


def test_make_provider_refuses_a_provider_without_web_search():
    with pytest.raises(SystemExit, match="can't search the web"):
        bo.make_provider("agy:gemini-4-neon")
    provider, model = bo.make_provider("claudecode:sonnet")
    assert provider.supports_web_search and model == "sonnet"


class FakeProvider:
    supports_web_search = True

    def __init__(self, text, usage):
        self.text, self.usage, self.calls = text, usage, []

    def chat_completion(self, messages, model, **kw):
        self.calls.append(kw)
        return {"choices": [{"message": {"content": self.text}, "finish_reason": "stop"}],
                "usage": self.usage, "searches": ["q1"], "model": model}

    def get_response_content(self, resp):
        return resp["choices"][0]["message"]["content"]


def test_ask_model_passes_web_search_and_normalizes_usage():
    p = FakeProvider('Found it.\n{"url": "https://www.qidian.com/book/1/", "confidence": "high"}',
                     {"prompt_tokens": 1000, "cached_tokens": 400, "completion_tokens": 50, "web_searches": 3})
    ans = bo.ask_model(p, "gpt-x", "prompt", max_searches=6)
    assert p.calls[0]["web_search"] == 6
    assert ans["url"] == "https://www.qidian.com/book/1/" and ans["searches"] == ["q1"]
    assert ans["usage"] == {"input_tokens": 600, "cache_read_input_tokens": 400,
                            "output_tokens": 50, "web_searches": 3}


def test_research_cache_is_per_model(tmp_path):
    a = args(tmp_path, model="claudecode:sonnet")
    b = args(tmp_path, model="anthropic:claude-sonnet-5-5")
    assert bo.research_dir(a) != bo.research_dir(b)


def test_pen_name_handles_the_reversed_order_and_english_forms():
    assert bo.pen_name({"author": "牛油果 (Avocado)"}) == "牛油果"
    assert bo.pen_name({"author": "Ink Without Trace (墨墨无痕)"}) == "墨墨无痕"
    book = {"author": "Clef (克莱夫)", "source_language": "zh", "source_title": "基金会"}
    assert bo.pen_names(book) == ["克莱夫", "Clef"]
    assert bo.check_page(book, bo.pen_names(book), "<title>基金会_Clef小说_飞卢小说网</title>")[:2] == (True, True)
