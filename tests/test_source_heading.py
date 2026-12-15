import pytest

import scrape_sync
from source_heading import (drop_leading_headings, is_source_heading,
                            split_source_heading, translation_has_heading)


@pytest.mark.parametrize("line", [
    "# 第284章 化雨决",
    "# 733.第716章 震惊",
    "#  第126章万象台 (1/2) ",
    "#第101章：時間系資源生產線",
    "　　第436章 既然都来了，那就一起喝杯茶吧",
    "第九百七十章 誰是豬誰是虎",
    "# 87明 上",                 # a Markdown heading is a heading whatever it says
    "제5화",
    "Глава 27. Неожиданный отпуск",
    "第三节 入门",
])
def test_headings(line):
    assert is_source_heading(line)


@pytest.mark.parametrize("line", [
    "武安侯府的大厨，是有一回晏贤兄过府来赴宴时自带的",           # 一回 inside prose
    "Глава города Турхор поспешно вернулся в свои владения",     # "head of the city"
    "第1797章 欣欣向榮【葉羽凝視馮林波許久，沉聲說道】",          # heading fused with text
    "第二卷终于写完了。",                                          # author's note, 卷
    "第三节课开始了。",                                            # third class period
    "南海西道防城，一场春雨刚刚过去。",
    "",
])
def test_not_headings(line):
    assert not is_source_heading(line)


def test_translation_heading_detection():
    assert translation_has_heading(["Chapter 65 - the train", "", "text"])
    assert translation_has_heading(["", "Chapter Sixty-Five"])
    assert translation_has_heading(["# The Seal", ""])
    assert translation_has_heading(["The Seal", "", "text"], title="The Seal")
    assert not translation_has_heading(["The sun was sinking.", "", "More."], title="The Seal")
    assert not translation_has_heading(["| Ding! Promoted to Level 2 Supervisor |"])


def test_split_strips_heading_and_blank():
    src = ["# 第284章 化雨决", "", "第一段。", "", "第二段。"]
    assert split_source_heading(src, ["Para one.", "", "Para two."]) == (
        ["第一段。", "", "第二段。"], "# 第284章 化雨决")


def test_split_strips_a_repeated_heading():
    src = ["# 179.第176章 你们不但不救我", "", "第176章 你们不但不救我 ", "", "正文。"]
    assert split_source_heading(src, ["Text."]) == (["正文。"], "# 179.第176章 你们不但不救我")


def test_split_keeps_heading_when_translation_has_one():
    src = ["# 第65章 列车", "", "正文。"]
    assert split_source_heading(src, ["Chapter 65 - The Train", "", "Text."]) == (src, None)


def test_split_needs_blank_second_line_and_some_text():
    assert split_source_heading(["# 第1章 甲", "正文。", "更多。"], ["Text."])[1] is None
    assert split_source_heading(["# 第1章 甲", "", ""], ["Text."])[1] is None
    assert split_source_heading(["# 第1章 甲", "", "正文。"], [])[1] is None


def test_drop_leading_headings():
    assert drop_leading_headings(["# 第1章 甲", "", "正文。"]) == ["正文。"]
    assert drop_leading_headings(["正文。", "# 第1章 甲"]) == ["正文。", "# 第1章 甲"]


# -- database integration ---------------------------------------------------

@pytest.fixture
def book(db):
    return db.create_book("Heading Book")


def _stored(db, book, n):
    with db._conn(dict_rows=True) as conn:
        cur = conn.cursor()
        cur.execute("SELECT source_heading FROM chapters WHERE book_id = ? AND chapter_number = ?",
                    (book, n))
        heading = cur.fetchone()["source_heading"]
    return db.get_chapter(book_id=book, chapter_number=n)["untranslated"], heading


def test_save_chapter_moves_heading_to_column(db, book):
    db.save_chapter(book, 3, "Ch3", ["# 第3章 乙", "", "正文。"], ["Text."])
    assert _stored(db, book, 3) == (["正文。"], "# 第3章 乙")
    # The scraper's backfill dedup still sees the heading.
    assert scrape_sync.held_title_keys(db, book, 3) == {"乙"}


def test_save_chapter_keeps_heading_the_translation_mirrors(db, book):
    db.save_chapter(book, 3, "Ch3", ["# 第3章 乙", "", "正文。"], ["Chapter 3 - B", "", "Text."])
    assert _stored(db, book, 3) == (["# 第3章 乙", "", "正文。"], None)


def test_resave_without_heading_keeps_the_column(db, book):
    db.save_chapter(book, 3, "Ch3", ["# 第3章 乙", "", "正文。"], ["Text."])
    db.save_chapter(book, 3, "Ch3", ["正文。"], ["Edited text."])   # e.g. an editor save
    assert _stored(db, book, 3) == (["正文。"], "# 第3章 乙")


def test_requeue_of_stored_source_gets_its_heading_back(db, book):
    db.save_chapter(book, 3, "Ch3", ["# 第3章 乙", "", "正文。", "", "更多。"], ["Text."])
    source = db.get_chapter(book_id=book, chapter_number=3)["untranslated"]
    db.add_to_queue(book_id=book, content=source + ["", "追加。"], title="Ch3",
                    chapter_number=3, retranslation_reason="redo")
    assert db.queue_row_for_chapter(book, 3)[2][:3] == ["# 第3章 乙", "", "正文。"]


def test_queue_of_other_text_is_left_alone(db, book):
    db.save_chapter(book, 3, "Ch3", ["# 第3章 乙", "", "正文。"], ["Text."])
    db.add_to_queue(book_id=book, content=["别的内容。"], title="x", chapter_number=3)
    assert db.queue_row_for_chapter(book, 3)[2] == ["别的内容。"]


# -- chapter conflict check -------------------------------------------------

STRIPPED = {"title": "Ch 290", "untranslated": ["第一段。", "", "第二段。"],
            "content": ["Para one.", "", "Para two."], "summary": "s"}


@pytest.fixture
def conflict_settings(monkeypatch):
    import settings_store
    state = {"chapter_conflict_gap_slide": False, "jev_chapter_conflict": "off"}
    monkeypatch.setattr(settings_store, "get", lambda k, d=None: state.get(k, d))


def test_requeued_copy_with_heading_is_the_same_source(conflict_settings):
    from test_chapter_conflict_targets import make_ui
    ui = make_ui({290: STRIPPED}, [{"decision": "cancel"}])
    assert ui.check_chapter_conflict(["# 第290章 甲", "", "第一段。", "", "第二段。"]) is True
    assert ui.job_manager.pending_chapter_conflict is None


def test_merge_skips_the_incoming_heading(conflict_settings):
    from test_chapter_conflict_targets import make_ui
    ui = make_ui({290: STRIPPED}, [{"decision": "merge"}])
    text = ["# 第290章 甲", "", "第一段。", "", "第二段。", "", "新的一段。"]
    assert ui.check_chapter_conflict(text) is True
    assert [l for l in text if l.strip()] == ["新的一段。"]


@pytest.mark.parametrize("src", [
    ["# 第412章 三花聚顶，终成金仙！", "", "第412章 三花聚顶，终成金仙！", "", "第412章 三花聚顶，终成金仙！", "", "正文。"],
    ["#  第708章 打造‘寅虎’！ (1/2)", "", "第708章 打造‘寅虎’！", "", "正文。"],
    ["# 第323章 实力恐怖的迈特凯（52k）", "", "第323章 实力恐怖的迈特凯（5.2k）   ", "", "正文。"],
    ["# 第二百八十四章 站著", "", "第285章 站著  ", "", "正文。"],
    ["# 第8章 取魂命册", "", "第8章 取魂命册  ", "", "第八章   ", "", "正文。"],
    ["# Title: 第187章 它咋又回来了", "", "# Chapter: 187", "", "# Source: /x/book.epub", "", "正文。"],
])
def test_split_removes_every_copy(src):
    assert split_source_heading(src, ["Text."]) == (["正文。"], src[0].strip())


def test_split_keeps_a_different_heading_below():
    src = ["# 第3章 甲", "", "第一节 入门", "", "正文。"]
    assert split_source_heading(src, ["Text."]) == (["第一节 入门", "", "正文。"], "# 第3章 甲")


def test_split_unfuses_a_copy_glued_to_the_first_sentence():
    src = ["#  第1680章 你是个什么东西 (1/2)", "", "第1680章 你是个什么东西半个时辰后。", "", "更多。"]
    assert split_source_heading(src, ["Text."]) == (["半个时辰后。", "", "更多。"], src[0].strip())


def test_split_metadata_block():
    src = ["# Title: 第225章 厉兵秣马", "", "# Book ID: 1", "", "正文。"]
    assert split_source_heading(src, ["Text."])[0] == ["正文。"]


@pytest.mark.parametrize("line", [
    "第两百二十三章、陈旭将数据流伪装封包成qq消息的样子，然后顺着对方的qq的窗户就摸了进去。",
    "第349章在锁定了进攻目标后，宇智波光就抬起手掌，往身下的东海云龙脑袋上轻轻一拍：",
])
def test_heading_glued_to_a_sentence_is_not_a_heading(line):
    assert not is_source_heading(line)


def test_resave_never_strips_a_second_time(db, book):
    db.save_chapter(book, 3, "Ch3", ["# 第3章 乙", "", "# 番外 一", "", "正文。"], ["Text."])
    assert _stored(db, book, 3) == (["# 番外 一", "", "正文。"], "# 第3章 乙")
    db.save_chapter(book, 3, "Ch3", ["# 番外 一", "", "正文。"], ["Edited."])
    assert _stored(db, book, 3) == (["# 番外 一", "", "正文。"], "# 第3章 乙")
    # ...but the re-attached heading of a requeued copy still comes off.
    db.save_chapter(book, 3, "Ch3", ["# 第3章 乙", "", "# 番外 一", "", "正文。"], ["Again."])
    assert _stored(db, book, 3) == (["# 番外 一", "", "正文。"], "# 第3章 乙")


def test_copy_glued_to_prose_keeps_the_prose():
    src = ["#  第14章 刘老头不一般", "", "第14章 刘老头不一般这个世界上绝对没有无目的的陷害", "", "更多。"]
    assert split_source_heading(src, ["Text."]) == (
        ["这个世界上绝对没有无目的的陷害", "", "更多。"], "#  第14章 刘老头不一般")


def test_untitled_heading_does_not_swallow_the_next_line():
    src = ["# 第8章", "", "第8章他走了进来，坐下。", "", "更多。"]
    assert split_source_heading(src, ["Text."])[0][0] != "更多。"


def test_copy_whose_title_ends_in_a_full_stop_is_still_a_copy():
    src = ["# 第199章 他是个小孩子，跟萧墨一样。", "", "第199章 他是个小孩子，跟萧墨一样。   ", "", "几年后。"]
    assert split_source_heading(src, ["Text."])[0] == ["几年后。"]


def test_unhashed_first_line_glued_to_prose_is_kept():
    src = ["第1768章 你都沒有這樣追過我隨後，葉羽得知，這位邱團哲的本體是一條蚯蚓。", "", "更多。"]
    assert split_source_heading(src, ["Text."]) == (src, None)


@pytest.mark.parametrize("src", [
    ["# 第667章 妖屬（下）（七里香小指白銀盟加更", "", "第667章 妖屬（下）（七里香小指白銀盟加更1620）  ", "", "正文。"],
    ["# 第526章 金焰（补更）", "", "第526章 金焰（补更１）  ", "", "正文。"],
    ["# 第245章 “龙之咒印”", "", "第245章 “龙之咒印Ⅰ”   ", "", "正文。"],
    ["# 第676章", "", "第676章   ", "", "第六百七十六章海潮   ", "", "正文。"],
])
def test_longer_copies_of_a_truncated_heading(src):
    assert split_source_heading(src, ["Text."])[0] == ["正文。"]


def test_mirrored_heading_keeps_repeated_dialogue(db, book):
    heading = "# 第1章 朕这一生如履薄冰"
    dialogue = ["“陛下.”   ", "", "“陛下.”   "]
    src = [heading, "", heading[2:] + "   ", ""] + dialogue
    tr = ["Chapter 1: All My Life, I Have Walked on Thin Ice", "", "Your Majesty...", "", "Your Majesty..."]
    db.save_chapter(book, 1, "Thin Ice", src, tr)
    cleaned = [heading, ""] + dialogue
    assert _stored(db, book, 1) == (cleaned, None)
    assert split_source_heading(cleaned, tr) == (cleaned, None)


def test_mirrored_multiple_copies():
    src = ["# 3.第3章 甲 (1/2)", "", "第3章 甲", "", "第3章 甲", "", "正文。"]
    assert split_source_heading(src, ["Chapter 3", "", "Text."]) == ([src[0], "", "正文。"], None)


@pytest.mark.parametrize("line", ["第4章 甲", "第3章 乙", "第3章 甲半个时辰后。", "第一节 入门"])
def test_mirrored_distinct_heading_or_prose(line):
    src = ["# 第3章 甲", "", line, "", "正文。"]
    assert split_source_heading(src, ["Chapter 3", "", "Text."]) == (src, None)


def test_mirrored_no_body_or_double_translation():
    src = ["# 第3章 甲", "", "第3章 甲", ""]
    assert split_source_heading(src, ["Chapter 3", "", "Text."]) == (src, None)
    src.append("正文。")
    assert split_source_heading(src, ["Chapter 3", "", "Chapter 3", "", "Text."]) == (src, None)


def test_duplicates_only_sweep_and_undo(db, book, tmp_path):
    from strip_source_headings import sweep, undo
    import json

    src = ["# 第3章 甲", "", "第3章 甲", "", "正文。"]
    for n, tr in enumerate([["Chapter 3", "", "Text."], ["Text."]], 1):
        db.save_chapter(book, n, "Title", ["正文。"], tr)
        with db._conn() as conn:
            conn.cursor().execute("UPDATE chapters SET untranslated_content = ? "
                                  "WHERE book_id = ? AND chapter_number = ?", (json.dumps(src), book, n))
    path = str(tmp_path / "undo.jsonl")
    sweep(db, [book], True, path, duplicates_only=True)
    assert _stored(db, book, 1) == ([src[0], "", "正文。"], None)
    assert _stored(db, book, 2) == (src, None)
    undo(db, path, True)
    assert _stored(db, book, 1) == (src, None)
