"""Jump slide in WebInterface.check_chapter_conflict.

The run saved 1337, the incoming queue item claims "1343" (the source
mislabelled ch1338), 1338 is neither saved nor queued, and the next queued item
is 1339: the incoming item is 1338 and is renumbered there before translation,
whether or not anything is stored at 1343 (book 205, 2026-12-15).
"""
import pytest

import settings_store
from test_chapter_conflict_gap_slide import make_ui as _make_ui, q

STORED_1343 = {"title": "第1343章", "untranslated": ["仙舟貪天功", "救命之恩"],
               "content": ["Old."], "summary": ""}
INCOMING = ["殘界長城。", "李凡禦使木劍虛影。"]


def make_ui(stored, queue, decisions=(), current=1343, current_pos=10,
            last_saved=1337, reason=None):
    ui = _make_ui(stored, queue, decisions, current=current, current_pos=current_pos)
    ui._last_saved_chapter = last_saved
    if reason:
        ui._current_queue_item["retranslation_reason"] = reason
    return ui


@pytest.fixture(autouse=True)
def slide_on(monkeypatch):
    state = {"chapter_conflict_gap_slide": True, "jev_chapter_conflict": "off"}
    monkeypatch.setattr(settings_store, "get", lambda k, d=None: state.get(k, d))
    return state


def test_jump_into_free_number_slides_back():
    ui = make_ui({}, [q(2, 1339, 11), q(3, 1343, 12)])
    assert ui.check_chapter_conflict(INCOMING) is True
    assert ui.chapter_number == 1338
    assert ui._current_queue_item["chapter_number"] == 1338
    assert ui.entity_manager.renumbered == [(1, 1338)]
    assert ui.job_manager.pending_chapter_conflict is None
    msg = ui.job_manager.prompts[0]
    assert msg["decision"] == "slide" and msg["new_chapter_number"] == 1338
    activity = ui.job_manager.activity[0]["message"]
    assert "claimed 1343" in activity and "slid into 1338" in activity


def test_jump_onto_a_stored_chapter_slides_without_a_prompt():
    ui = make_ui({1343: STORED_1343}, [q(2, 1339, 11)])
    assert ui.check_chapter_conflict(INCOMING) is True
    assert ui.chapter_number == 1338
    assert ui.job_manager.pending_chapter_conflict is None
    assert "already exists" in ui.job_manager.activity[0]["message"]


def test_repost_of_the_stored_chapter_is_not_slid():
    # Same text as what is stored at 1343: that chapter again, not 1338.
    ui = make_ui({1343: STORED_1343}, [q(2, 1339, 11)])
    assert ui.check_chapter_conflict(list(STORED_1343["untranslated"])) is True
    assert ui.chapter_number == 1343
    assert ui.entity_manager.renumbered == []


@pytest.mark.parametrize("kwargs, stored, queue", [
    ({}, {}, [q(2, 1340, 11)]),                              # follower isn't A+2
    ({}, {}, []),                                            # nothing follows
    ({}, {}, [q(2, 1339, 5)]),                               # 1339 sits *before* it
    ({}, {1338: STORED_1343}, [q(2, 1339, 11)]),             # 1338 already saved
    ({}, {}, [q(2, 1339, 11), q(3, 1338, 12)]),              # 1338 queued later
    ({"current": 1338}, {}, [q(2, 1339, 11)]),               # in sequence
    ({"current": 1337}, {}, [q(2, 1339, 11)]),               # not a jump ahead
    ({"last_saved": None}, {}, [q(2, 1339, 11)]),            # run's first item
    ({"reason": "fix names"}, {}, [q(2, 1339, 11)]),         # retranslation
])
def test_no_slide(kwargs, stored, queue):
    ui = make_ui(stored, queue, **kwargs)
    number = ui.chapter_number
    assert ui.check_chapter_conflict(INCOMING) is True
    assert ui.chapter_number == number
    assert ui.entity_manager.renumbered == []


def test_real_source_jump_stays_put():
    # The source itself skips 1362-1366: 1361 saved, "1367", then 1368.
    ui = make_ui({}, [q(2, 1368, 11)], current=1367, last_saved=1361)
    assert ui.check_chapter_conflict(INCOMING) is True
    assert ui.chapter_number == 1367


def test_switch_off(slide_on):
    slide_on["chapter_conflict_gap_slide"] = False
    ui = make_ui({}, [q(2, 1339, 11)])
    assert ui.check_chapter_conflict(INCOMING) is True
    assert ui.chapter_number == 1343
    assert ui.entity_manager.renumbered == []


def test_pasted_chapter_never_slides():
    ui = make_ui({}, [q(2, 1339, 11)])
    ui._current_queue_item = None
    assert ui.check_chapter_conflict(INCOMING) is True
    assert ui.chapter_number == 1343
