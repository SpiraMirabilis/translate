"""Run helper writes only against the suite's disposable database."""

import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

HELPERS = Path(__file__).resolve().parents[1] / ".claude/skills/new-novel"
sys.path.insert(0, str(HELPERS))
import workup
import queue_repair as repair
import queue_audit as audit
import apply_notes
import check_tags
import cover_upload
import source_tools
from queue_clean import clean


@pytest.fixture
def w(db, tmp_path):
    bid = db.create_book("Test Book", author="Writer (作者)", source_language="zh")
    db.set_book_source_title(bid, "原题")
    return workup.Workup(SimpleNamespace(book_id=bid), db, tmp_path)


def add(w, n, lines=None):
    return w.db.add_to_queue(
        w.id, lines or [str(n)], title=f"第{n}章 内容", chapter_number=n
    )


def test_identity_and_writes(w):
    args = SimpleNamespace(book_id=w.id, apply=True)
    with pytest.raises(SystemExit, match="--init"):
        workup.Workup(args, w.db, w.path.parents[1])
    workup.dump(w.manifest, w.record())
    workup.Workup(args, w.db, w.path.parents[1])
    w.db.update_book(w.id, author="Other")
    with pytest.raises(SystemExit, match="identity"):
        workup.Workup(args, w.db, w.path.parents[1])


def test_notes(w):
    names = "characters places items texts events spells abilities tools food titles".split()
    header = "BOOK-SPECIFIC NOTES:\nTitle: Test Book (原题)\nAuthor: Writer (作者)\nENTITY CATEGORIES:\n"
    text = (
        header
        + "\n".join(f"- **{n}:** Description" for n in names)
        + "\n**Lastly:** Include recurring terms."
    )
    cats = apply_notes.parse_notes(text, w.book)
    assert [c["name"] for c in cats] == names
    assert [c["attributes"] for c in cats if c["attributes"]] == [["gender"]]
    for bad in ("Other Book", "Other Title"):
        with pytest.raises(SystemExit):
            apply_notes.parse_notes(text.replace("Test Book", bad), w.book)
    with pytest.raises(SystemExit):
        apply_notes.parse_notes(text.replace("texts", "book_titles"), w.book)
    w.db.set_book_prompt_template(w.id, "Custom prefix\nBOOK-SPECIFIC NOTES:\nOld")
    with pytest.raises(SystemExit):
        apply_notes.prompt(w, text)
    assert apply_notes.prompt(w, text, replace=True).startswith(
        "Custom prefix\n" + text
    )


def test_tag_validation():
    genres, tags, _, errors = check_tags.validate(
        "Male Protagonist, xianxia, male protagonist"
    )
    assert genres == ["xianxia"] and tags == ["male protagonist"] and not errors
    assert len(check_tags.validate("fictional test tag 123")[-1]) == 2


def test_cover(tmp_path):
    def encode(fmt, size):
        buf = BytesIO()
        Image.new("RGB", size).save(buf, fmt)
        return buf.getvalue()

    data = encode("JPEG", (800, 1200))
    assert cover_upload.inspect(data) == ("JPEG", (800, 1200))
    (tmp_path / "covers").mkdir()
    (tmp_path / "covers/1.jpg").write_bytes(data)
    for name, box in cover_upload.SIZES.items():
        (tmp_path / f"covers/1_{name}.webp").write_bytes(encode("WEBP", box))
    cover_upload.verify(tmp_path, 1, data, "covers/1.jpg")
    with pytest.raises(SystemExit):
        cover_upload.verify(tmp_path, 1, b"changed", "covers/1.jpg")


def test_audit():
    entries = [
        dict(number=n, title=f"第{n}章 内容", url=url)
        for n, url in [(1, "z"), (3, "a")]
    ]
    task = dict(id=1, kind="chapters", result_summary={"added_urls": ["a", "z"]})
    rows = [
        dict(
            number=e["number"], title=e["title"], lines=["【事件】x6942", "第9章 合并"]
        )
        for e in entries
    ]
    r = audit.analyze(rows, entries, [task])
    assert r["batch_order"] and r["batch_count"] == 2 and r["gap_ranges"] == [[2, 2]]
    assert (
        len(r["duplicate_text"]) == 1
        and len(r["embedded"]) == 2
        and not r.get("possible_ads")
    )
    indexes, unknown, ambiguous = audit.provenance(entries + [entries[0]], [task])
    assert indexes == [2] and not unknown and ambiguous == ["z"]
    assert source_tools.differences(entries, entries, True) == []


@pytest.mark.parametrize(
    "suffix,removed",
    [
        ("【第三更，求月票】", True),
        ("（二合一）", True),
        ("（大结局）", False),
        ("（一）", False),
        ("【任务】", False),
    ],
)
def test_tidy(suffix, removed):
    assert audit.tidy("标题" + suffix) == ("标题" if removed else "标题" + suffix)


def test_clean():
    args = SimpleNamespace(
        strip_prefix=True, trailing_junk=False, replace=[("伱", "你")]
    )
    lines = ["第1章 开始伱", "【邮件】x69"]
    assert clean(lines, "第1章 开始", args) == ["你", "【邮件】x69"]
    assert lines[0].startswith("第")


def test_renumber_and_guard(w):
    add(w, 1)
    add(w, 1)
    _, rows = audit.snapshot(w)
    plan = repair.prepare(rows, [], [], sequential=True)
    assert [r["number"] for r in plan] == [1, 2]
    assert rows[1]["number"] == 1
    repair.write(w, rows, plan, [])
    assert audit.snapshot(w)[1] == plan
    with pytest.raises(RuntimeError, match="Stale"):
        repair.write(w, rows, plan, [])
    for override in ({"status": "processing"}, {"retranslation": "redo"}):
        with pytest.raises(SystemExit):
            repair.prepare([{**rows[0], **override}], [], [])
    with pytest.raises(SystemExit):
        repair.prepare(rows, [1, 3], [], sequential=True)


def test_split_and_preserve_other_books(w):
    qid = add(w, 1, ["one", "第2章 标题", "two"])
    other = w.db.create_book("Unrelated")
    external = w.db.add_to_queue(other, ["other"], chapter_number=1)
    add(w, 3)
    _, rows = audit.snapshot(w)
    op = dict(
        op="split",
        id=qid,
        heading="第2章 标题",
        number=2,
        title="第2章 标题",
        url="https://twkan.com/txt/1/2",
    )
    result = repair.prepare(rows, [], [op])
    repair.write(w, rows, result, [])
    after = audit.snapshot(w)[1]
    assert [r["number"] for r in after] == [1, 2, 3]
    assert [r["lines"] for r in after] == [["one"], ["two"], ["3"]]
    assert (
        rows[0]["position"]
        < w.db.list_queue(other)[0]["position"]
        < rows[1]["position"]
    )
    assert w.db.get_queue_item_book_id(external) == other
    with pytest.raises(SystemExit):
        repair.prepare(after, [], [op])


def test_rollback(w):
    qid = add(w, 1)
    add(w, 2)
    _, rows = audit.snapshot(w)
    result = repair.prepare(rows, [], [dict(op="drop", id=qid, title="第1章 内容")])
    result[0]["metadata"] = {"unexpected": True}
    with pytest.raises(RuntimeError, match="verification"):
        repair.write(w, rows, result, [])
    assert audit.snapshot(w)[1] == rows


def test_save_and_apply_cli(w, monkeypatch):
    import save_marketing

    w.path.mkdir(parents=True)
    (w.path / "blurb.txt").write_text("A paragraph.\n\nAnother paragraph.\n")
    (w.path / "tags.txt").write_text("system, fantasy, male protagonist")
    notes = "BOOK-SPECIFIC NOTES:\nTitle: Test Book (原题)\nAuthor: Writer (作者)\nENTITY CATEGORIES:\n"
    names = "characters places items texts events spells abilities tools food titles".split()
    notes += (
        "\n".join(f"- **{n}:** Things" for n in names)
        + "\n**Lastly:** Include recurring terms."
    )
    (w.path / f"b{w.id}_notes.txt").write_text(notes)
    w.db.update_book(w.id, modules={"twkan": True})
    for mod, extra in [
        (save_marketing, []),
        (apply_notes, ["--genre", "chinese_general", "--notifications", "on"]),
    ]:
        monkeypatch.setattr(mod, "Workup", lambda args: w)
        cmd = [mod.__name__, str(w.id), *extra]
        monkeypatch.setattr(sys, "argv", cmd)
        mod.main()
        if mod == save_marketing:
            assert not w.refresh()["description"]
        else:
            assert not w.db.get_book_prompt_template(w.id)
        for _ in range(2):
            monkeypatch.setattr(sys, "argv", cmd + ["--apply"])
            mod.main()
    b = w.refresh()
    assert b["description"] == "A paragraph.\n\nAnother paragraph."
    assert b["tags"] == ["fantasy", "system", "male protagonist"]
    assert b["modules"] == {"twkan": True, "markdown_notifications": True}
    assert w.db.get_book_prompt_template(w.id).endswith(notes + "\n")


def test_bounded_resume():
    from translation_control import resume_options

    old = dict(
        book_id=42,
        chapter_number=11,
        auto_process=True,
        auto_remaining=2,
        run_options={"model": "abc"},
    )
    rows = [(12, "queued", None), (13, "queued", None)]
    assert resume_options(42, old, rows) == dict(
        book_id=42, model="abc", queue=False, max_chapters=2
    )
    for invalid in (rows[::-1], rows[:1], [(12, "processing", None), rows[1]]):
        with pytest.raises(SystemExit):
            resume_options(42, old, invalid)


def test_offline_receipt(w):
    import compare_raw
    from scrape_sync import _receipt

    url = "https://twkan.com/txt/1/2"
    task = dict(
        id=3,
        kind="chapters",
        status="done",
        result_summary=dict(
            added_urls=[url], added=[1], receipts=[_receipt(url, ["text"])]
        ),
    )
    path = w.path / "export-3.json"
    workup.dump(path, [dict(text="text", sourceUrls=[url])])
    assert list(compare_raw.exports(w, [task], True))[0]["text"] == "text"
    workup.dump(path, [dict(text="modified", sourceUrls=[url])])
    with pytest.raises(SystemExit, match="Receipt mismatch"):
        list(compare_raw.exports(w, [task], True))


def test_preview_then_changed_queue(w, monkeypatch):
    add(w, 1)
    add(w, 1)
    monkeypatch.setattr(repair, "Workup", lambda args: w)
    args = ["queue_repair", str(w.id), "--sequential"]
    monkeypatch.setattr(sys, "argv", args)
    repair.main()
    preview = workup.load(w.path / "repair-preview.json")
    assert [r["number"] for r in audit.snapshot(w)[1]] == [1, 1]
    add(w, 3)
    monkeypatch.setattr(
        sys, "argv", args + ["--apply", "--reviewed", preview["digest"]]
    )
    with pytest.raises(SystemExit, match="Plan changed"):
        repair.main()


def test_rename_replace_move_and_insert(w):
    qid = add(w, 2, ["body"])
    other = add(w, 1)
    _, rows = audit.snapshot(w)
    ops = [
        dict(op="move", id=other, position=1),
        dict(op="line", id=qid, index=0, old="body", new="story"),
        dict(
            op="insert",
            id=qid,
            number=3,
            title="第3章 终",
            url="https://twkan.com/txt/1/3",
            lines=["end"],
        ),
    ]
    result = repair.prepare(rows, [], ops)
    repair.write(w, rows, result, [])
    assert [r["lines"] for r in audit.snapshot(w)[1]] == [["1"], ["story"], ["end"]]


def test_title_lookup(w):
    from find_book import matches

    assert list(matches(w.db, ["原題"], []))[0][0] == w.id
    assert not list(matches(w.db, ["Other"], []))


def test_upload_and_no_duplicate_post(w, monkeypatch):
    import t9_client
    import contextlib

    root = w.path.parents[1]
    w.path.mkdir(parents=True)
    (root / "covers").mkdir(exist_ok=True)
    monkeypatch.setattr(cover_upload, "ROOT", root)
    monkeypatch.setattr(cover_upload, "Workup", lambda args: w)
    Image.new("RGB", (100, 150)).save(w.path / "alt.png")
    posts = []

    class Response:
        def raise_for_status(self):
            return self

        def json(self):
            return w.refresh()

    class API:
        def get(self, url):
            assert url == f"/api/books/{w.id}"
            return Response()

        def post(self, url, files):
            posts.append(url)
            rel = f"covers/{w.id}.png"
            (root / rel).write_bytes(files["file"][1])
            for kind, box in cover_upload.SIZES.items():
                Image.new("RGB", box).save(root / f"covers/{w.id}_{kind}.webp")
            w.db.update_book(w.id, cover_image=rel)
            return Response()

    monkeypatch.setattr(
        t9_client, "client", lambda **kwargs: contextlib.nullcontext(API())
    )
    args = ["cover_upload", str(w.id), "alt.png"]
    monkeypatch.setattr(sys, "argv", args)
    cover_upload.main()
    assert not posts
    monkeypatch.setattr(sys, "argv", args + ["--apply"])
    cover_upload.main()
    w.book = w.refresh()
    cover_upload.main()
    Image.new("RGB", (100, 160)).save(w.path / "alt.png")
    with pytest.raises(SystemExit, match="--replace"):
        cover_upload.main()
    assert posts == [f"/api/books/{w.id}/cover"]


def test_range(w):
    qid = add(w, 1)
    _, rows = audit.snapshot(w)
    chapters = [
        dict(
            number=n,
            title=f"第{n}章 题",
            url=f"https://twkan.com/txt/1/{n}",
            lines=[str(n)],
        )
        for n in (2, 3)
    ]
    after = repair.prepare(rows, [], [dict(op="range", id=qid, chapters=chapters)])
    repair.write(w, rows, after, [])
    assert [r["number"] for r in audit.snapshot(w)[1]] == [1, 2, 3]


def test_pending_post_preview_only(w, monkeypatch):
    import scrape_review

    item = dict(
        id="abc",
        title="Notice",
        url="https://twkan.com/txt/1/2",
        status="pending",
        text="test",
    )
    w.db.set_unplaced(w.id, [item])
    monkeypatch.setattr(scrape_review, "Workup", lambda args: w)
    monkeypatch.setattr(sys, "argv", ["scrape_review", str(w.id), "discard", "abc"])
    scrape_review.main()
    assert w.db.get_unplaced(w.id) == [item]


def test_legacy_tag_reports():
    from save_marketing import tag_text

    saved = 'genres (1): action\nset_book_tags list: ["action","male protagonist"]'
    assert tag_text(saved) == "action, male protagonist"
    with pytest.raises(SystemExit):
        tag_text("UNKNOWN: invalid\n" + saved)


def test_preview_of_active_prefix_is_never_applicable(w, monkeypatch):
    first = add(w, 1)
    add(w, 3)
    with w.db._conn() as conn:
        conn.cursor().execute(
            "UPDATE queue SET status='processing' WHERE id=?", (first,)
        )
    monkeypatch.setattr(repair, "Workup", lambda args: w)
    args = ["queue_repair", str(w.id), "--sequential"]
    monkeypatch.setattr(sys, "argv", args)
    repair.main()
    preview = workup.load(w.path / "repair-preview.json")
    assert preview["digest"] is None
    assert len(preview["edits"]) == 1
    monkeypatch.setattr(sys, "argv", args + ["--apply"])
    with pytest.raises(SystemExit, match="Processing row"):
        repair.main()
    assert [r["number"] for r in audit.snapshot(w)[1]] == [1, 3]
