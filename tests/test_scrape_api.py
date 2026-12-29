"""Admin scraping endpoints: they only read state and queue rows for the worker."""
import json

import pytest

import scrape_sync


@pytest.fixture(autouse=True)
def pause_file(monkeypatch, tmp_path):
    monkeypatch.setattr(scrape_sync, "PAUSE_FILE", str(tmp_path / "scrape_paused.json"))


def _book_with_toc(db, n=5):
    book_id = db.create_book("Scraped")
    db.update_book(book_id, source_url="https://twkan.com/book/9.html")
    toc = {"chapterCount": n, "chapters": [
        {"position": i, "number": i, "title": f"第{i}章 x", "url": f"https://twkan.com/txt/9/{i}.html"}
        for i in range(1, n + 1)]}
    db.update_book_scrape(book_id, last_toc=toc, toc_count=n)
    return book_id


def test_book_state_proposes_link_and_links(admin_client, db):
    book_id = _book_with_toc(db)
    for n in (1, 2, 3):
        db.add_to_queue(book_id=book_id, content=["x"], title=f"第{n}章 x", chapter_number=n)
    body = admin_client.get(f"/api/books/{book_id}/scrape").json()
    assert body["have_max"] == 3 and body["proposal"]["index"] == 2
    assert body["proposal"]["method"] == "number"  # every title is "x": no unique title match
    assert body["state"]["mode"] == "off" and len(body["toc"]) == 5

    r = admin_client.post(f"/api/books/{book_id}/scrape/link", json={"index": 2, "chapter_number": 3})
    assert r.status_code == 200 and r.json()["pending"] == 2
    state = db.get_book_scrape(book_id)
    assert state["linked"] == 1 and state["cursor_number"] == 3 and state["number_offset"] == 0


def test_mode_and_run_options(admin_client, db):
    book_id = _book_with_toc(db)
    r = admin_client.put(f"/api/books/{book_id}/scrape", json={
        "mode": "auto", "auto_gap": 5,
        "run_options": {"no_review": False, "save_as_draft": True}})
    assert r.status_code == 200
    state = db.get_book_scrape(book_id)
    assert state["mode"] == "auto" and state["auto_gap"] == 5
    assert state["run_options"] == {"translation_model": None, "no_review": False, "save_as_draft": True}
    assert admin_client.put(f"/api/books/{book_id}/scrape", json={"mode": "bogus"}).status_code == 400


def test_per_book_model_override(admin_client, db):
    book_id = _book_with_toc(db)
    r = admin_client.put(f"/api/books/{book_id}/scrape", json={
        "run_options": {"translation_model": " deepseek:deepseek-chat "}})
    assert r.status_code == 200
    assert r.json()["state"]["run_options"]["translation_model"] == "deepseek:deepseek-chat"
    assert r.json()["default_model"]   # the global default is reported alongside
    r = admin_client.put(f"/api/books/{book_id}/scrape", json={
        "run_options": {"translation_model": "not a model"}})
    assert r.status_code == 400
    r = admin_client.put(f"/api/books/{book_id}/scrape", json={"run_options": {"translation_model": ""}})
    assert r.json()["state"]["run_options"]["translation_model"] is None


def test_mode_requires_source_url(admin_client, db):
    book_id = db.create_book("No URL")
    r = admin_client.put(f"/api/books/{book_id}/scrape", json={"mode": "queue"})
    assert r.status_code == 400


def test_check_backfill_cancel_retry(admin_client, db):
    book_id = _book_with_toc(db)
    r = admin_client.post(f"/api/books/{book_id}/scrape/check", json={})
    assert r.status_code == 200
    assert admin_client.post(f"/api/books/{book_id}/scrape/check", json={}).status_code == 409

    r = admin_client.post(f"/api/books/{book_id}/scrape/backfill", json={"from_index": 0})
    assert r.status_code == 200
    task = db.get_scrape_task(r.json()["task_id"])
    assert task["kind"] == "chapters" and task["from_url"].endswith("/1.html")
    assert db.get_book_scrape(book_id)["linked"] == 1  # empty book: linked before ch1

    r = admin_client.post(f"/api/scrape/tasks/{task['id']}/cancel")
    assert r.json()["status"] == "cancelled"
    r = admin_client.post(f"/api/scrape/tasks/{task['id']}/retry")
    assert r.json()["status"] == "queued"

    overview = admin_client.get("/api/scrape/overview").json()
    assert {t["id"] for t in overview["queued"]} >= {task["id"]}
    assert any(b["book_id"] == book_id for b in overview["books"])
    assert admin_client.get("/api/scrape/count").json()["count"] == 0


def test_book_state_reports_site_support(admin_client, db, tmp_path, monkeypatch):
    import scrape_sync
    monkeypatch.setattr(scrape_sync, "SITES_CACHE", str(tmp_path / "sites.json"))
    book_id = _book_with_toc(db)
    assert admin_client.get(f"/api/books/{book_id}/scrape").json()["site_supported"] is None
    scrape_sync.save_supported_sites(["69shuba.com"], "2026-10-26T00:00:00")
    assert admin_client.get(f"/api/books/{book_id}/scrape").json()["site_supported"] is False
    overview = admin_client.get("/api/scrape/overview").json()
    assert overview["supported_sites"]["sites"] == ["69shuba.com"]
    assert next(b for b in overview["books"] if b["book_id"] == book_id)["site_supported"] is False


def _signed(secret, body, t=None):
    import hashlib
    import hmac
    import time
    t = int(time.time()) if t is None else t
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"


def test_scraper_notify_logs_a_red_line_with_the_novnc_link(api_client, db, monkeypatch):
    import scrape_sync
    monkeypatch.setattr(scrape_sync, "notify_secret", lambda: "s3cret")
    book_id = _book_with_toc(db)
    task_id = db.create_scrape_task(book_id, "chapters", reason="catchup", priority=20)
    db.update_scrape_task(task_id, status="running", scraper_job_id="job-abc")
    body = json.dumps({"title": "Scraper blocked (twkan)", "message": "…", "jobId": "job-abc",
                       "site": "twkan",
                       "vncUrl": "http://100.65.58.103:6080/vnc.html?autoconnect=1"}).encode()

    # api_client carries no session cookie: the signature is the only credential.
    r = api_client.post("/api/scraper-notify", content=body,
                        headers={"content-type": "application/json",
                                 "X-Scraper-Signature": _signed("s3cret", body)})
    assert r.status_code == 200 and r.json()["book_id"] == book_id
    entry = db.get_activity_log(limit=5)[-1]
    assert entry["type"] == "scrape_blocked"
    assert entry["message"].startswith("Scrape (Scraped): blocked on a Cloudflare challenge at twkan")
    assert entry["entities"] == [{"label": "Solve it in noVNC",
                                  "href": "http://100.65.58.103:6080/vnc.html?autoconnect=1"}]
    assert db.get_scrape_task(task_id)["status"] == "blocked"


def test_scraper_notify_rejects_bad_stale_or_unsigned_posts(api_client, monkeypatch):
    import scrape_sync
    monkeypatch.setattr(scrape_sync, "notify_secret", lambda: "s3cret")
    body = b'{"jobId": "x"}'
    post = lambda headers: api_client.post("/api/scraper-notify", content=body, headers=headers)  # noqa: E731
    assert post({}).status_code == 401
    assert post({"X-Scraper-Signature": _signed("wrong", body)}).status_code == 401
    assert post({"X-Scraper-Signature": _signed("s3cret", body, t=1)}).status_code == 401   # stale
    monkeypatch.setattr(scrape_sync, "notify_secret", lambda: "")
    assert post({"X-Scraper-Signature": _signed("", body)}).status_code == 401   # no secret configured


def test_scraper_notify_falls_back_to_the_setting_then_no_link(api_client, db, monkeypatch):
    import scrape_sync
    monkeypatch.setattr(scrape_sync, "notify_secret", lambda: "s3cret")
    settings = {"scraper_vnc_url": "http://fallback:6080/vnc.html"}
    monkeypatch.setattr(scrape_sync, "setting", lambda k: settings.get(k, scrape_sync.DEFAULTS[k]))
    body = json.dumps({"jobId": "unknown-job", "site": "69shuba"}).encode()   # no vncUrl sent
    r = api_client.post("/api/scraper-notify", content=body,
                        headers={"X-Scraper-Signature": _signed("s3cret", body)})
    assert r.status_code == 200
    assert db.get_activity_log(limit=5)[-1]["entities"] == [
        {"label": "Solve it in noVNC", "href": "http://fallback:6080/vnc.html"}]
    settings["scraper_vnc_url"] = ""                       # neither: logged, no link
    r = api_client.post("/api/scraper-notify", content=body,
                        headers={"X-Scraper-Signature": _signed("s3cret", body)})
    assert r.status_code == 200 and not db.get_activity_log(limit=5)[-1]["entities"]
    body = json.dumps({"jobId": "unknown-job", "site": "69shuba"}).encode()
    r = api_client.post("/api/scraper-notify", content=body,
                        headers={"X-Scraper-Signature": _signed("s3cret", body)})
    assert r.status_code == 200
    entry = db.get_activity_log(limit=5)[-1]
    assert entry["type"] == "scrape_blocked" and not entry["entities"]


def test_resolve_unplaced_endpoint(admin_client, db):
    book_id = _book_with_toc(db)
    db.set_unplaced(book_id, [{"id": "abc", "title": "小结", "url": "u", "after": 2,
                               "status": "pending", "text": "回顾"}])
    body = admin_client.get(f"/api/books/{book_id}/scrape").json()
    assert [i["id"] for i in body["unplaced"]] == ["abc"]
    assert admin_client.get("/api/scrape/count").json()["count"] == 0     # mode off: no badge
    r = admin_client.post(f"/api/books/{book_id}/scrape/unplaced/abc", json={"action": "append"})
    assert r.status_code == 400                                          # no ch2 queued or saved
    r = admin_client.post(f"/api/books/{book_id}/scrape/unplaced/abc", json={"action": "discard"})
    assert r.status_code == 200 and r.json()["done"] == "discarded"
    body = admin_client.get(f"/api/books/{book_id}/scrape").json()
    assert body["unplaced"] == [] and body["unplaced_recent"][0]["status"] == "discard"
    assert admin_client.post(f"/api/books/{book_id}/scrape/unplaced/abc",
                             json={"action": "discard"}).status_code == 404


def test_pause_and_resume(admin_client, db):
    book_id = _book_with_toc(db)
    task_id = db.create_scrape_task(book_id, "toc", reason="manual")
    db.update_scrape_task(task_id, status="running", scraper_job_id="j1")

    second = db.create_book("Second")
    db.update_book(second, source_url="https://ixdzs.tw/read/5/")
    other = db.create_scrape_task(second, "toc")
    db.update_scrape_task(other, status="blocked", scraper_job_id="j2")
    overview = admin_client.get("/api/scrape/overview").json()
    assert [t["id"] for t in overview["lanes"]] == [task_id, other]
    assert overview["lane"] == overview["lanes"][0]

    r = admin_client.post("/api/scrape/pause")
    assert [t["status"] for t in r.json()["lanes"]] == ["suspending", "suspending"]
    assert r.status_code == 200 and r.json()["paused"]["paused_at"]
    assert db.get_scrape_task(task_id)["status"] == "suspending"
    assert admin_client.get("/api/scrape/overview").json()["paused"]
    assert admin_client.get("/api/scrape/count").json()["count"] == 1
    assert admin_client.post(f"/api/scrape/tasks/{task_id}/retry").status_code == 409

    r = admin_client.post("/api/scrape/resume")
    assert r.status_code == 200 and r.json()["paused"] is None
    assert admin_client.get("/api/scrape/overview").json()["paused"] is None
    assert admin_client.get("/api/scrape/count").json()["count"] == 0


# -- gap checker endpoints ----------------------------------------------------------

def test_gaps_replace_and_dismiss(admin_client, db, monkeypatch):
    real = scrape_sync.setting
    monkeypatch.setattr(scrape_sync, "setting", lambda k: True if k == "gap_check_enabled" else real(k))
    book_id = _book_with_toc(db)
    for n in (1, 2, 3):
        db.add_to_queue(book_id=book_id, content=["请假一天"] if n == 2 else ["正文" * 300],
                        title=f"第{n}章 x", chapter_number=n)
    real = ["真正的第二章。" * 80]
    fid = db.upsert_gap_finding(book_id, 2, "tiny", {"verdict": "suspect", "where": "queued", "chars": 4})
    other = db.upsert_gap_finding(book_id, 7, "number_gap", {"first": 7, "last": 7, "count": 1})
    db.update_gap_finding(fid, status="ready",
                          detail={"verdict": "suspect", "where": "queued", "chars": 4,
                                  "alt": {"site": "twkan.com", "lines": real, "chars": 560}})
    body = admin_client.get(f"/api/books/{book_id}/gaps").json()
    f = next(x for x in body["findings"] if x["id"] == fid)
    assert f["status"] == "ready" and "lines" not in f["detail"]["alt"]
    assert f["detail"]["alt"]["preview"] == real[:3]
    assert body["sources"][0]["primary"]

    r = admin_client.post(f"/api/books/{book_id}/gaps/{fid}", json={"action": "replace"})
    assert r.status_code == 200 and r.json()["action"] == "queue_updated"
    assert "真正的第二章" in "".join(db.queue_row_for_chapter(book_id, 2)[2])
    r = admin_client.post(f"/api/books/{book_id}/gaps/{fid}", json={"action": "replace"})
    assert r.status_code == 409                                     # already fixed
    assert admin_client.post(f"/api/books/{book_id}/gaps/{other}", json={"action": "dismiss"}).status_code == 200
    assert db.get_gap_finding(other)["status"] == "dismissed"


def test_sources_add_reject_and_search(admin_client, db):
    book_id = _book_with_toc(db)
    r = admin_client.post(f"/api/books/{book_id}/sources", json={"action": "confirm",
                                                                   "url": "https://uukanshu.cc/book/9/"})
    assert r.status_code == 200
    src = r.json()["source"]
    assert db.get_book(book_id)["source_urls"] == ["https://twkan.com/book/9.html", "https://uukanshu.cc/book/9/"]
    assert any(t["kind"] == "alt_toc" for t in db.list_scrape_tasks(book_id=book_id))
    r = admin_client.post(f"/api/books/{book_id}/sources/{src['id']}", json={"action": "reject"})
    assert r.status_code == 200
    assert db.get_book(book_id)["source_urls"] == ["https://twkan.com/book/9.html"]
    assert [s["status"] for s in db.list_book_sources(book_id)] == ["confirmed", "rejected"]
    # The search needs the original title.
    assert admin_client.post(f"/api/books/{book_id}/sources/search").status_code == 400
    db.update_book(book_id, source_title="御兽从零分开始")
    assert admin_client.post(f"/api/books/{book_id}/sources/search").status_code == 200
    assert admin_client.post(f"/api/books/{book_id}/sources/search").status_code == 409


def test_gaps_page_lists_every_book_and_replaces_all(admin_client, db, monkeypatch):
    from web.api import scrape_api
    started = []
    monkeypatch.setattr(scrape_api, "_start_retranslation",
                        lambda book_id, n: started.append((book_id, n)) or {"status": "started"})
    a = db.create_book("Alpha")
    b = db.create_book("Beta")
    for n in (1, 2, 3, 4):
        db.save_chapter(a, n, f"T{n}", [f"第{n}章正文" * 100], [f"E{n}"])
    db.add_to_queue(book_id=a, content=["第3章正文" * 100], title="第5章", chapter_number=5)
    real = {n: [f"真正的第{n}章。" * 80] for n in (2, 4, 5)}
    ids = {}
    for n, where in ((2, "saved"), (4, "saved"), (5, "queued")):
        ids[n] = db.upsert_gap_finding(a, n, "duplicate", {"of": n - 1, "where": where, "chars": 500})
        db.update_gap_finding(ids[n], status="ready", detail={"of": n - 1, "where": where, "chars": 500,
                                                              "alt": {"site": "twkan.com", "lines": real[n]}})
    db.upsert_gap_finding(b, 9, "tiny", {"verdict": "suspect", "where": "saved", "chars": 12})
    db.upsert_gap_finding(b, 3, "number_gap", {"first": 3, "last": 3, "count": 1})

    body = admin_client.get("/api/gaps").json()
    assert [x["title"] for x in body["books"]] == ["Alpha", "Beta"]        # books with text ready first
    assert body["counts"]["kind"] == {"duplicate": 3, "tiny": 1, "number_gap": 1}
    assert "lines" not in body["books"][0]["findings"][0]["detail"]["alt"]
    only = admin_client.get("/api/gaps", params={"kinds": "tiny"}).json()["books"]
    assert [(x["title"], len(x["findings"])) for x in only] == [("Beta", 1)]
    assert admin_client.get("/api/gaps/count").json()["count"] == 4       # 3 ready + 1 open placeholder

    r = admin_client.post(f"/api/books/{a}/gaps/replace-all")
    assert r.status_code == 200, r.text
    out = r.json()
    assert [(x["chapter_number"], x["action"]) for x in out["results"]] == \
        [(5, "queue_updated"), (4, "requeued"), (2, "requeued")]
    assert started == [(a, 2)]                                             # one job for both saved chapters
    assert [q["chapter_number"] for q in db.list_queue(book_id=a)][:2] == [2, 4]
    assert all(db.get_gap_finding(i)["status"] == "fixed" for i in ids.values())
    assert admin_client.post(f"/api/books/{a}/gaps/replace-all").status_code == 200   # nothing left: a no-op
