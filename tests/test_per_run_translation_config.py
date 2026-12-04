"""Each translation run owns its config, engine and WebInterface.

Per-request model overrides used to be written onto the one shared
TranslationConfig and undone in a `finally`. That is non-reentrant: a second
run would swap the first's model mid-chapter — and `max_chars`, hence the
chunking, is re-derived from it — then restore the value the *first* run saw
on entry. Cloning per job removes the race instead of sequencing around it.
"""
import pytest


@pytest.fixture
def make_wi(web_app):
    """The per-run WebInterface factory the start endpoints use."""
    import web.api.translation as translation_api

    return translation_api._make_web_interface


@pytest.fixture
def job():
    from web.services.job_manager import Job, JobHub

    return Job(JobHub())


def test_overrides_do_not_touch_the_process_default(make_wi, job, web_app):
    import web.api.translation as translation_api

    base = translation_api._entity_manager.config
    before = (base.translation_model, base.advice_model)

    make_wi(job, translation_model="claude:override", advice_model="oai:override")

    assert (base.translation_model, base.advice_model) == before


def test_two_runs_get_independent_configs(make_wi, job):
    a = make_wi(job, translation_model="claude:book-a")
    b = make_wi(job, translation_model="oai:book-b")

    assert a.translator.config is not b.translator.config
    assert a.translator.config.translation_model == "claude:book-a"
    assert b.translator.config.translation_model == "oai:book-b"

    # The engine reads config.translation_model repeatedly (per chunk), so the
    # isolation has to survive the other run being configured afterwards.
    assert a.translator.config.translation_model == "claude:book-a"


def test_each_run_gets_its_own_engine_and_interface(make_wi, job):
    a, b = make_wi(job), make_wi(job)

    assert a is not b
    assert a.translator is not b.translator
    # ui.py stashes one-shot per-item state on the interface (_merge_prefix,
    # _cleaned_translations); sharing one instance would leak it across runs.
    a._merge_prefix = {"title": "A"}
    assert getattr(b, "_merge_prefix", None) is None


def test_omitted_overrides_inherit_the_current_default(make_wi, job):
    import web.api.translation as translation_api

    base = translation_api._entity_manager.config
    wi = make_wi(job)

    assert wi.translator.config.translation_model == base.translation_model
    assert wi.translator.config.advice_model == base.advice_model


def test_job_is_bound_to_the_interface(make_wi, job):
    wi = make_wi(job)
    assert wi.job_manager is job
    # Callbacks must be bound to THIS job, not a process-wide singleton.
    # (Bound methods are rebuilt per attribute access, so compare __self__.)
    assert wi.should_cancel.__self__ is job
    assert wi.progress_callback.__self__ is job


def test_run_translation_passes_override_model_to_translated_ingest(db, monkeypatch):
    """apply_translated_ingest auto-rules (e.g. partial_repair for DeepSeek)
    must see the per-run translator.config override, not entity_manager.config."""
    import copy
    import ui
    from tests.conftest import FakeLogger
    from ui import UserInterface

    book_id = db.create_book("Override Ingest", "Author")
    db.config.translation_model = "codex:gpt-6.2-sol"
    run_cfg = copy.copy(db.config)
    run_cfg.translation_model = "deepseek:deepseek-chat"

    captured = {}

    def fake_translated_ingest(book, content, config, logger, **kwargs):
        captured["config"] = config
        captured["model"] = kwargs.get("model")
        return content

    monkeypatch.setattr(ui, "apply_translated_ingest", fake_translated_ingest)

    class _Translator:
        config = run_cfg
        potential_duplicates = None

        def translate_chapter(self, *args, **kwargs):
            return {
                "totally_new_entities": {},
                "end_object": {
                    "title": "Chapter 1",
                    "chapter": 1,
                    "summary": "Summary",
                    "content": ["Translated line."],
                    "entities": {},
                },
                "new_entities": {},
                "old_entities": {},
                "real_old_entities": {},
                "current_chapter": 1,
                "total_char_count": 4,
            }

    class _DummyUI(UserInterface):
        def __init__(self):
            super().__init__(_Translator(), db, FakeLogger())
            self.book_id = book_id
            self.chapter_number = 1
            self._items = [["原文一行。"]]

        def get_input(self):
            return self._items.pop(0) if self._items else []

        def display_results(self, results, book_info=None):
            pass

        def review_entities(self, entities, untranslated_text, phase="post", note_updates=None):
            return {}

    _DummyUI().run_translation()

    assert captured["config"] is run_cfg
    assert captured["model"] == "deepseek:deepseek-chat"
    assert db.get_chapter(book_id, 1)["model"] == "deepseek:deepseek-chat"
