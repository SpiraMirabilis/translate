"""The engine closes a provider stream it abandons, before retrying or letting a
cancellation propagate. A CLI provider's stream owns a running process (codex,
claude, agy); left open, it keeps running beside its replacement."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from db.entities_repo import EntitiesRepo
from providers.base import OverloadedError, SessionLimitError, StreamingResponse
from translation_engine import TranslationCancelled, TranslationEngine


class _Proc:
    """Stands in for the subprocess a CLI provider's generator owns."""
    def __init__(self):
        self.reaped = False


def _cli_stream(proc, n):
    """Shaped like ClaudeCodeProvider's: the generator reaps its process in a
    `finally`, which only runs when the stream is closed or exhausted."""
    try:
        for _ in range(n):
            yield SimpleNamespace(text="x" * 50, done=False)
    finally:
        proc.reaped = True


class _Provider:
    provider_name = "Fake CLI"
    supports_mcp_tools = False

    def __init__(self):
        self.procs = []

    def chat_completion(self, **kwargs):
        proc = _Proc()
        self.procs.append(proc)
        # The shared wrapper, exactly as claude_code_provider returns it.
        return StreamingResponse(_cli_stream(proc, 200))

    def get_streaming_content(self, chunk):
        return chunk.text

    def is_stream_complete(self, chunk):
        return chunk.done


def _engine(provider):
    cfg = MagicMock()
    cfg.translation_model = "fake:model"
    cfg.get_client.return_value = (provider, "model")
    cfg.get_max_chars.return_value = 100000
    cfg.repetition_guard = False
    db = MagicMock()
    db.get_book.return_value = {"id": 1, "source_language": "zh", "title": "T"}
    db.get_book_prompt_template.return_value = None
    db.get_entities_snapshot.return_value = {}
    db.get_book_categories.return_value = ["characters"]
    db.get_book_gendered_categories.return_value = ["characters"]
    db.get_token_ratio.return_value = 1.0
    eng = TranslationEngine(cfg, MagicMock(), db)
    eng.generate_system_prompt = lambda *a, **k: "SYSTEM"
    eng.apply_historic_notes = lambda *a, **k: False
    eng._inline_footnote_section = lambda *a, **k: ""
    eng._mcp_tools_kwargs = lambda *a, **k: {}
    return eng


def test_cancelled_stream_is_closed():
    provider = _Provider()
    eng = _engine(provider)
    calls = {"n": 0}

    def should_cancel():
        calls["n"] += 1
        return calls["n"] > 3  # passes the pre-chunk checks, trips mid-stream

    with pytest.raises(TranslationCancelled):
        eng.translate_chapter(["你好"] * 3, book_id=1, chapter_number=1, stream=True,
                              should_cancel=should_cancel)
    assert provider.procs, "the fake provider was never called"
    assert all(p.reaped for p in provider.procs), "abandoned stream left its process running"


class _RetryProvider(_Provider):
    """Records, at each new call, whether every earlier stream was reaped."""
    def __init__(self):
        super().__init__()
        self.prior_reaped_at_call = []

    def chat_completion(self, **kwargs):
        self.prior_reaped_at_call.append(all(p.reaped for p in self.procs))
        return super().chat_completion(**kwargs)


def test_retry_starts_only_after_the_abandoned_stream_is_closed():
    """The repetition guard breaks out of a stream mid-way and retries. The old
    stream must be closed before the retry's call, not whenever it is
    garbage-collected."""
    provider = _RetryProvider()
    eng = _engine(provider)
    eng.config.repetition_guard = True
    eng._detect_repetition = lambda text: True
    with pytest.raises(Exception):
        eng.translate_chapter(["你好"] * 3, book_id=1, chapter_number=1, stream=True)
    assert len(provider.prior_reaped_at_call) >= 2, "the guard never retried"
    assert all(provider.prior_reaped_at_call), "a retry started while the previous CLI was still running"


def test_classified_provider_failure_is_not_treated_as_a_limit():
    """A provider that already classified its failure (agy: "weekly limit …
    resets in 30 seconds" is a throttle it reported as such, or a plain
    failure) must not be re-sniffed into a queue-parking session limit."""
    from providers.base import ClassifiedProviderError

    class _Failing(_Provider):
        def chat_completion(self, **kwargs):
            raise ClassifiedProviderError("agy CLI failed: You've hit your weekly limit · resets 10:40pm (UTC)")

    eng = _engine(_Failing())

    def parked(*a, **k):
        raise AssertionError("parked the queue on a classified failure")
    eng._sleep_for_session_limit = parked
    eng._sleep_for_overload = parked
    import translation_engine as te
    orig_sleep = te.time.sleep
    te.time.sleep = lambda s: None
    try:
        with pytest.raises(Exception) as exc:
            eng.translate_chapter(["你好"] * 3, book_id=1, chapter_number=1, stream=True)
    finally:
        te.time.sleep = orig_sleep
    assert "parked the queue" not in str(exc.value)


@pytest.mark.parametrize("error, sleeper", [
    (OverloadedError("overloaded"), "_sleep_for_overload"),
    (SessionLimitError("session limit"), "_sleep_for_session_limit"),
    (RuntimeError("API Error: 529 Overloaded"), "_sleep_for_overload"),
    (RuntimeError("You've hit your weekly limit"), "_sleep_for_session_limit"),
])
def test_stream_is_closed_before_waiting_on_a_limit(error, sleeper):
    class LimitedStream:
        closed = False

        def __iter__(self):
            raise error

        def close(self):
            self.closed = True

    stream = LimitedStream()
    provider = _Provider()
    provider.chat_completion = lambda **kwargs: stream
    eng = _engine(provider)

    def wait(*args, **kwargs):
        assert stream.closed
        raise TranslationCancelled()

    setattr(eng, sleeper, wait)
    with pytest.raises(TranslationCancelled):
        eng.translate_chapter(["你好"] * 3, book_id=1, chapter_number=1, stream=True)


def test_unparseable_account_limit_uses_long_pause():
    eng = _engine(_Provider())
    waits = []
    eng._interruptible_sleep = lambda seconds, should_cancel: waits.append(seconds)
    eng._sleep_for_session_limit(SessionLimitError("daily quota exceeded", kind="account"))
    assert waits == [30 * 60]


def test_misplaced_footnotes_and_note_updates_do_not_break_glossary_processing():
    eng = _engine(_Provider())
    existing_update = {"note": "The confirmed rank", "reason": "Named in the chapter"}
    footnote = {"term_zh": "長河關", "term_en": "Long River Pass"}
    reply = {
        "content": ["He struck."],
        "entities": {
            "characters": {"林舟": {"translation": "Lin Zhou"}},
            "footnote_candidates": [footnote],
            "note_updates": {"林舟": {"note": "Old rank"}, "葉寧": {"note": "New rank"}},
            "places": [],
        },
        "note_updates": {"林舟": existing_update},
    }

    eng.normalize_reply_metadata(reply)

    assert reply["content"] == ["He struck."]
    assert reply["footnote_candidates"] == [footnote]
    assert reply["note_updates"] == {"林舟": existing_update, "葉寧": {"note": "New rank"}}
    assert EntitiesRepo.find_new_entities(None, {}, reply["entities"]) == {
        "characters": {"林舟": {"translation": "Lin Zhou"}},
    }


def test_normalize_reply_metadata_edge_cases():
    eng = _engine(_Provider())

    with pytest.raises(ValueError, match="JSON object"):
        eng.normalize_reply_metadata(["not", "a", "dict"])

    # Explicit JSON null for optional top-level fields is cleaned silently.
    eng.logger.warning.reset_mock()
    reply_nulls = {
        "content": ["Line."],
        "entities": None,
        "note_updates": None,
        "footnote_candidates": None,
    }
    eng.normalize_reply_metadata(reply_nulls)
    assert reply_nulls == {"content": ["Line."], "entities": {}}
    eng.logger.warning.assert_not_called()

    # Malformed non-null top-level fields warn and are dropped (and nested valid
    # ones still recover); non-dict entities resets to {}.
    eng.logger.warning.reset_mock()
    reply_bad_top = {
        "entities": [],
        "note_updates": ["bad"],
        "footnote_candidates": {"not": "a list"},
    }
    eng.normalize_reply_metadata(reply_bad_top)
    assert reply_bad_top == {"entities": {}}
    assert eng.logger.warning.call_count == 3

    # Top-level and nested footnote_candidates concatenate in top + nested order,
    # malformed glossary entries are pruned, and emptied bogus categories are dropped
    # while genuinely empty categories are kept.
    f1 = {"term_zh": "刍狗", "term_en": "straw dogs"}
    f2 = {"term_zh": "长河关", "term_en": "Long River Pass"}
    reply_mixed = {
        "entities": {
            "characters": {
                "林舟": {"translation": "Lin Zhou"},
                "坏项1": "not a dict",
                "坏项2": {"translation": "   "},
                "坏项3": {"translation": 123},
            },
            "places": {},
            "misplaced_block": {"foo": "bar"},
            "footnote_candidates": [f2],
        },
        "footnote_candidates": [f1],
    }
    eng.normalize_reply_metadata(reply_mixed)
    assert reply_mixed["footnote_candidates"] == [f1, f2]
    assert reply_mixed["entities"] == {
        "characters": {"林舟": {"translation": "Lin Zhou"}},
        "places": {},
    }


class _JsonReplyProvider(_Provider):
    """Returns a fixed JSON reply for both non-streaming and streaming calls."""

    def __init__(self, payload):
        super().__init__()
        self._text = json.dumps(payload, ensure_ascii=False)

    def chat_completion(self, **kwargs):
        if kwargs.get("stream"):
            return StreamingResponse(iter([SimpleNamespace(text=self._text, done=True)]))
        return {"content": self._text}

    def get_response_content(self, response):
        return response["content"]

    def validate_json_response(self, content):
        return json.loads(content)


def _wire_real_entity_helpers(eng, existing):
    eng.config.entity_note_updates = True
    eng.entity_manager.get_entities_snapshot.return_value = existing
    eng.entity_manager.find_new_entities.side_effect = (
        lambda old, new: EntitiesRepo.find_new_entities(None, old, new)
    )
    eng.entity_manager.combine_json_entities.side_effect = (
        lambda old, new: EntitiesRepo.combine_json_entities(None, old, new)
    )
    eng._inline_footnote_section = lambda *a, **k: "FOOTNOTE CANDIDATES:"


@pytest.mark.parametrize("stream", [False, True])
def test_translate_chapter_recovers_misplaced_metadata(stream):
    existing = {"characters": {"陈元": {"translation": "Chen Yuan", "note": "Outer disciple."}}}
    payload = {
        "title": "Chapter 5",
        "chapter": 5,
        "summary": "A clash.",
        "content": ["Chen Yuan watched the straw dogs."],
        "entities": {
            "characters": {
                "林舟": {"translation": "Lin Zhou"},
                "坏项": "not a dict",
            },
            "places": [],
            "note_updates": {
                "陈元": {"note": "Inner disciple.", "reason": "promoted"},
            },
            "footnote_candidates": [
                {
                    "term_zh": "刍狗",
                    "term_en": "straw dogs",
                    "body": "From the Daodejing.",
                    "sentence": "陈元看着刍狗。",
                }
            ],
        },
    }
    eng = _engine(_JsonReplyProvider(payload))
    _wire_real_entity_helpers(eng, existing)

    res = eng.translate_chapter(["陈元看着刍狗。"], book_id=1, chapter_number=5, stream=stream)

    assert res["end_object"]["content"] == ["Chen Yuan watched the straw dogs."]
    assert set(res["totally_new_entities"]["characters"]) == {"林舟"}
    assert [u["untranslated"] for u in res["note_updates"]] == ["陈元"]
    assert res["note_updates"][0]["new_note"] == "Inner disciple."
    assert [c["term_zh"] for c in res["footnote_candidates"]] == ["刍狗"]


def test_extract_entities_recovers_misplaced_metadata():
    existing = {"characters": {"陈元": {"translation": "Chen Yuan", "note": "Outer disciple."}}}
    payload = {
        "entities": {
            "characters": {
                "林舟": {"translation": "Lin Zhou"},
                "坏项": {"translation": ""},
            },
            "places": [],
            "note_updates": {
                "陈元": {"note": "Inner disciple.", "reason": "promoted"},
            },
            "footnote_candidates": [
                {
                    "term_zh": "刍狗",
                    "term_en": "straw dogs",
                    "body": "From the Daodejing.",
                    "sentence": "陈元看着刍狗。",
                }
            ],
        },
    }
    eng = _engine(_JsonReplyProvider(payload))
    _wire_real_entity_helpers(eng, existing)

    new_entities, note_updates, footnotes = eng.extract_entities(
        ["陈元看着刍狗。"], book_id=1, chapter_number=5, return_note_updates=True
    )

    assert set(new_entities["characters"]) == {"林舟"}
    assert new_entities["characters"]["林舟"]["last_chapter"] == 5
    assert [u["untranslated"] for u in note_updates] == ["陈元"]
    assert note_updates[0]["new_note"] == "Inner disciple."
    assert [c["term_zh"] for c in footnotes] == ["刍狗"]
