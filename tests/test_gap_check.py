"""gap_check.py detectors — pure functions only; nothing here touches the DB
or Jev. Fixtures model the cases the detectors were tuned on: book 136's
第1106章 (a leave notice under the real chapter's title), its 第50章 上架感言
(a numbered note every source carries), scrape error pages saved as text
(B151/B157), reposted TOC entries and a stale book_scrape.cursor_number (B106)."""

import pytest

import gap_check as g


def toc(titles):
    return [{"position": i + 1, "title": t, "url": f"https://src.example/{i + 1}.html"}
            for i, t in enumerate(titles)]


# -- number gaps --------------------------------------------------------------

def test_number_gaps_runs():
    assert g.number_gaps([1, 2, 3, 7, 9, 10]) == [(4, 6), (8, 8)]
    assert g.number_gaps([]) == []
    assert g.number_gaps([1, 2, 3]) == []


def test_number_gaps_counts_from_one():
    assert g.number_gaps([3, 4]) == [(1, 2)]


# -- tiny verdicts ------------------------------------------------------------

def test_notice_title_matches_both_languages():
    assert g.notice_title("第50章 上架感言")
    assert g.notice_title(None, "", "A Few Words on Going VIP")
    assert g.notice_title("# 第45章 聊一聊新书，求一求追读")
    assert not g.notice_title("第1106章 清寶的目標（二合一）", "Qingbao's Goal (Two-in-One)")


def test_placeholder_under_a_story_title_is_suspect():
    # B136 ch1106 before the fix: summary says so, Jev says filler.
    rec = {"notice_title": False, "summary_notice": True,
           "jev": {"choice": "filler", "confidence": 1.0}}
    assert g.tiny_verdict(rec) == "suspect"
    assert g.NOTICE_SUMMARY.search(
        "This isn't a story chapter. It's the author's leave notice: they're taking the day off")


def test_numbered_note_is_expected():
    assert g.tiny_verdict({"notice_title": True, "summary_notice": True}) == "expected"


def test_fetch_error_beats_everything():
    assert g.tiny_verdict({"fetch_error": True, "notice_title": True}) == "fetch_error"


@pytest.mark.parametrize("text", [
    "1047901460*906789781\n用户1547173720今日共享章节访问已达上限*1000",
    "正文获取失败，请稍后重试",
    "代理失败，请稍后重试",
    "　　请求频繁，请稍后再试",
    "出于版权保护，本章暂不支持网页阅读",
])
def test_fetch_error_pages(text):
    assert g.FETCH_ERROR.search(text)


def test_story_prose_is_not_a_fetch_error():
    assert not g.FETCH_ERROR.search("清宝想起自家御兽师在赛前说的话，当即身上泛起粉色的光芒。")


def test_short_story_and_unknown():
    assert g.tiny_verdict({"jev": {"choice": "story", "confidence": 1.0}}) == "short"
    assert g.tiny_verdict({"jev": None}) == "unknown"


def test_tiny_threshold_is_relative():
    thr, med = g.tiny_threshold([2500, 2600, 2400, 18], 300, 0.3)
    assert med == pytest.approx(2450)
    assert thr == pytest.approx(735)


# -- TOC alignment ------------------------------------------------------------

def test_longest_chain_drops_a_stray_match():
    pairs = [(1, 0), (2, 1), (3, 500), (4, 3), (5, 4)]
    assert g.longest_chain(pairs) == [(1, 0), (2, 1), (4, 3), (5, 4)]


def keys_for(entries, numbers):
    from scrape_sync import title_key
    return {n: title_key(entries[n - 1]["title"]) for n in numbers}


def test_toc_gap_found_between_placed_chapters():
    titles = [f"第{i}章 標題{i}" for i in range(1, 11)]
    entries = toc(titles)
    have = set(range(1, 11)) - {6}          # we never got 第6章
    # our chapters 7..10 hold 第7..10章, i.e. they are one behind the source
    ours = {n: k for n, k in keys_for(entries, range(1, 11)).items() if n != 6}
    gaps = g.toc_gaps(entries, 9, 10, have, ours)
    assert len(gaps) == 1
    assert gaps[0]["from"] == 5 and gaps[0]["to"] == 7 and gaps[0]["missing"] == 1
    assert gaps[0]["titles"] == ["第6章 標題6"]


def test_reposts_and_numbered_notices_do_not_count():
    titles = ["第1章 一", "第2章 二", "第2章 二", "第3章 请假条", "第3章 三", "第4章 四"]
    entries = toc(titles)
    from scrape_sync import title_key
    ours = {n: title_key(t) for n, t in {1: "第1章 一", 4: "第4章 四"}.items()}
    assert g.toc_gaps(entries, 5, 4, {1, 2, 3, 4}, ours) == []


def test_unnumbered_leave_notes_do_not_count():
    titles = ["第1104章 對手", "第1105章 清寶VS水汽懶", "請假一天", "第1106章 清寶的目標", "第1107章 結束，出發"]
    entries = toc(titles)
    from scrape_sync import title_key
    ours = {1104: title_key(titles[0]), 1107: title_key(titles[4])}
    assert g.toc_gaps(entries, 4, 1107, {1104, 1105, 1106, 1107}, ours) == []


def test_stale_cursor_number_drops_out():
    # B106: cursor_number 29 recorded at TOC entry 731 of a long book.
    titles = [f"第{i}章 題{i}" for i in range(1, 41)]
    entries = toc(titles)
    ours = keys_for(entries, range(1, 41))
    have = set(range(1, 41))
    assert g.toc_gaps(entries, 39, 3, have, ours) == []


def test_no_cursor_no_toc_findings():
    assert g.toc_gaps(toc(["第1章 一"]), None, None, {1}, {}) == []


# -- duplicates -------------------------------------------------------------------

def _prose(n):
    # Varied text, like real chapters (which share a few percent of 8-character runs).
    import random
    rnd = random.Random(n)
    chars = "清宝飞过山乔桑看着它说话天空大海风雨雷电火水木金土日月星辰云雾花草树"
    return "".join(rnd.choice(chars) for _ in range(2000))


def test_similarity_separates_copies_from_neighbours():
    a, b = _prose(1159), _prose(1160)
    assert g.similarity(a, a) == 1.0
    assert g.similarity(a, b) < 0.5                         # same book, different chapter
    with_ad = a[:500] + "請記住本站域名：台灣小說網，www.twkan.com" + a[500:]
    assert g.similarity(a, with_ad) >= g.DUP_SIMILARITY     # a copy with an ad line is still a copy


def _story(n):
    # Real prose is full of 的/了/是, which is where the samples are taken.
    import random
    rnd = random.Random(n)
    chars = "清宝飞过山乔桑看着它说话天空大海风雨雷电火水木金土日月星辰云雾花草树的了是一不的了"
    return "".join(rnd.choice(chars) for _ in range(2000))


def _dups(texts, queued=()):
    rec = lambda n: {"n": n, "title": f"T{n}", "heading": None, "where": "queued" if n in queued else "saved"}
    data = {"book_id": 1, "saved": {n: rec(n) for n in texts if n not in queued},
            "queued": {n: rec(n) for n in queued}}
    found = g.detect_duplicates(None, data, min_chars=300, sources={n: [t] for n, t in texts.items()})
    return {f["chapter_number"]: f["detail"] for f in found}


def test_duplicates_are_found_anywhere_in_the_book():
    texts = {n: _story(n) for n in range(1, 60)}
    assert _dups(texts) == {}
    texts[50] = texts[7][:800] + "請記住本站域名" + texts[7][800:]     # 43 chapters back, with an ad line
    texts[31] = texts[27]                                             # book 89: four chapters off
    d = _dups(texts, queued=(50,))
    assert {n: x["of"] for n, x in d.items()} == {50: 7, 31: 27}
    assert d[50]["where"] == "queued" and d[31]["where"] == "saved"


def test_garbled_copy_is_still_a_duplicate():
    a = _story(1)
    garbled = "".join("囧" if i % 45 == 0 else c for i, c in enumerate(a))
    assert 0.6 < g.similarity(a, garbled) < 0.9
    assert _dups({1: a, 2: _story(2), 6: garbled})[6]["of"] == 1


def test_the_nearest_neighbour_is_named_first():
    a = _story(1)
    d = _dups({1: a, 9: _story(9), 10: a, 11: a})
    assert d[10]["of"] == 1 and d[11]["of"] == 10
    assert 1 not in d                                    # three: ch1 may well be the real one


def test_one_text_under_many_chapters_flags_the_first_too():
    stub = _story(573)                                   # book 177: another novel's ending
    texts = {n: _story(n) for n in range(570, 612)}
    for n in (573, 574, 597, 610):
        texts[n] = stub
    d = _dups(texts)
    assert sorted(d) == [573, 574, 597, 610]
    assert d[573]["shared_by"] == [574, 597, 610] and d[573]["of"] == 574


# -- the translator's own warning ----------------------------------------------------

@pytest.mark.parametrize("summary", [
    "[SOURCE MISMATCH: NEEDS REVIEW] The supplied text is not this novel. It appears to be another ending.",
    "[Source text appears to belong to a different novel and does not continue chapter 1256; check the scrape.] Z",
    "[Source issue: the text supplied for this chapter duplicates chapter 1592 and never reaches its title.] W",
    "The source text of this chapter is scrambled: paragraphs are out of order.",
    'The source text for this chapter held only a proxy error message ("代理失败"), not the chapter itself.',
    "The source text for this side story is only a copyright notice saying the chapter can't be read on the web.",
])
def test_source_flag_reads_the_models_wordings(summary):
    assert g.source_flag(summary)


@pytest.mark.parametrize("summary", [
    None, "",
    "[FLAGGED FOR HUMAN REVIEW: the source sexualizes a character. Those passages were neutralized.] Ruri invites",
    "[Flag for human review: suggestive remarks were toned down.] Lin reads another novel.",
    "Rosen finds that the mismatch Chen Zhuo flagged has no source.",
    "The source of the spring is blocked, so Li Fan digs a different channel.",
    "Chikage may use the diary's last charge to copy another novel.",
])
def test_source_flag_ignores_other_notes_and_the_story(summary):
    assert g.source_flag(summary) is None


def test_mismatch_waits_while_the_chapter_is_queued_again():
    r = {"title": "T", "heading": None, "summary": "[SOURCE MISMATCH] The supplied text is not this novel."}
    data = {"book_id": 1, "saved": {5: r, 6: r}, "queued": {6: {}}}
    assert [f["chapter_number"] for f in g.detect_source_mismatch(data)] == [5]


def test_dup_norm_drops_heading_and_whitespace():
    assert g._dup_norm(["第12章 清宝", "  一段 正文 ", "二段"]) == "一段正文二段"
    assert g._dup_norm(["一段", "二段"]) == "一段二段"
