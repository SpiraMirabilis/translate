# Translation pipeline: queue, entity notes/gender, response contract, inline footnote scan, concurrency, preprocessing, safeguards

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## Queue Processing
- Batch processing of multiple files/chapters
- Resume functionality for interrupted translations
- Metadata preservation for book/chapter association
- **Per-chapter instructions** (`queue.chapter_instructions`, migration 37, added
  2026-11-19): free text attached to one queued chapter from the Queue page (notebook
  icon on the row → inline editor with presets; `PUT /api/queue/{id}/instructions`,
  blank clears, ≤4000 chars). `generate_system_prompt(chapter_instructions=…)` appends
  it **last**, after the RETRANSLATION NOTE, as `INSTRUCTIONS FOR THIS CHAPTER` — it
  overrides the general guidelines but never the response format. Reaches every chunk
  and both two-pass passes, on the web runner (`queue_api._setup_job`) and CLI
  `--resume`. The point is a chapter models refuse: it is released back to the queue on
  failure with its instructions intact, the editor adds e.g. "leave that passage in the
  original language", and re-runs it. Editable while processing (applies next attempt).
  Deliberately **not** `retranslation_reason`: a row carrying one is treated as a
  retranslation, which turns off sequence inference and the conflict sequence and jump slides.
  Tests: `tests/test_queue_chapter_instructions.py`.
- **Chapter number of an item queued without one** (2026-11-18) = its place in the run
  it was queued in, never max + 1 (a rescrape of an earlier stretch must continue
  *that* stretch). Batch importers (EPUB, FB2, directory, batch upload): an
  unparseable title/filename takes the previous chapter's number + 1
  (`queue_sequence.next_in_sequence`); only a batch's first item falls back to its
  position (`start_chapter` for batch upload).
  **A parsed number is questioned too** (`queue_sequence.resequence_batch`, same four
  importers, run in reading order before any sort and before the on_conflict check):
  in 50, 51, "40", 53 the "40" is queued as 52 when it has neighbours on both sides
  leaving exactly that one slot, the slot is free (book and batch), "40" collides
  with a saved/queued chapter or another batch item, it isn't a retranslation, and
  its text is not a repost of what it collides with (`is_repost` — ≥ half the lines
  shared, the same predicate the translation-time sequence slide uses; unreadable
  existing text = no renumber). The row's metadata keeps `renumbered_from`, and one
  activity line lists the moves. ⚠️ Never applied to the scraper — it queues the
  source's own numbers on purpose and its backfill dedup is keyed on them.
  Single items (`add_to_queue`, e.g. paste/single upload): previous item of the same book + 1 if it was queued within
  `QUEUE_SEQUENCE_WINDOW_SECONDS` (10, `db/queue_repo.py`) and neither side carries a
  `retranslation_reason`; otherwise NULL, settled at save time (the model's
  `chapter`, else 1, and the pre-translation conflict check is skipped for NULL).
  Tests: `tests/test_queue_sequence_number.py`.

## Entity notes and gender (model-updatable, versioned)
An entity's `note` is standing guidance injected into every prompt that mentions the entity (`entities_inside_text` attaches it). The model may **write a note on any new entity** — as many per chapter as it judges useful — and may **update a note on an entity it already knows** whenever a fact in it has moved on: an age after a time skip, a cultivation realm after a breakthrough, a rank/sect/office after a promotion or defection, a shifted allegiance. A stale note is worse than none, because every later chapter is translated against it.

The **same channel corrects an entity's `gender`** (2026-09-15), for the categories the book tracks gender on. It is mostly for mistakes: source-language pronouns are frequently absent, so an early chapter's guess can be wrong, nothing in the prose shows it the way a wrong name would, and every later chapter is translated against it.

- **Channel**: a top-level `note_updates` object in the response JSON, a sibling of `entities`, keyed by the untranslated entity text: `{"陈元": {"note": "complete replacement", "gender": "female", "reason": "why"}}`. Both fields are optional and independent — an entry may carry either or both; one carrying neither is dropped. Kept separate from `entities[...]["note"]`/`["gender"]` because the model re-emits known entities routinely; the precedence rule still stands (now in `ui.py::_write_entity_note` / `_write_entity_gender` rather than a SQL COALESCE), so a value volunteered on the entity channel can never clobber a recorded one — it may only fill a blank.
- **Rules are injected from code**, not the prompt corpus — `generate_system_prompt` appends the ENTITY NOTES section and `_build_response_template` adds the `note_updates` example. Per-book templates are frozen copies, so a prompt-file-only feature would reach only books created afterwards. `providers/gemini_provider.py::_create_response_schema` carries the channel too (structured output would otherwise make it unusable).
- **Guards** (`TranslationEngine.validate_note_updates`): the key must already be an entity of this book (the channel cannot create entities), no-ops and empty notes are dropped, notes cap at 500 chars, at most **5 updates per chapter** (`NOTE_UPDATE_MAX_PER_CHAPTER`, counted per *entity*, not per field; sized for a time-skip chapter that ages several characters at once; new-entity notes are uncapped), and a note losing >50% of its length is flagged `shrink` for the audit UI. A **gender** is additionally dropped unless its category is in the book's `gendered_categories` and its value is one of `male`/`female`/`neutral`; the note half of the same entry still applies when the gender half is refused. None of this blocks a bad rewrite — versioning does.
- **Two application paths**: with entity review on, updates ride the `entity_review_needed` handshake as their own section (old note vs proposed, editable, with a gender picker on entries that propose one, reject per row; an edited note or a changed gender is attributed to `human`). Clearing the picker declines the gender half and keeps the note. With `no_review`, validated updates apply immediately and are audited afterwards. Skip Review applies none.
- **Everything is versioned**: `entity_note_revisions` (migration 18) stores previous_note/new_note/author(`model`|`human`|`script`)/chapter/reason/shrink; `entity_gender_revisions` (migration 20) is its twin for gender, minus `shrink`. Endpoints: `GET /api/entities/note-revisions?book_id=&entity_id=`, `POST /api/entities/note-revisions/{id}/revert` (the revert is itself recorded), and the same two under `gender-revisions`. UI: one "Recent note & gender changes" panel on the Entities page, both feeds merged on one timeline.
- ⚠️ **`db/entities_repo.py::set_entity_gender` is the only sanctioned write to a gender that already exists.** `add_entity` (on a row that already exists), `update_entity` and `update_entity_by_id` divert a `gender` argument to it (`gender_author`/`gender_chapter`/`gender_reason`), and `ui.py::_write_entity_gender` handles the entities-channel writes during translation. An entity's *first* gender, written inline by the INSERT that creates the row, records no revision — the feed is for changes somebody might want to disagree with. `tests/test_entity_gender_updates.py` guards ui.py against a direct `gender = ?` UPDATE.
- **Gender is deliberately NOT point-in-time.** There is no `genders_as_of` and no rewind on retranslation: the current gender is the only truth. A character who genuinely changes gender in the story (book 85's ch59 transformation) is handled by correcting the record and recording what they were before, and why, **in the note** — which *is* chapter-versioned and does rewind.
- ⚠️ **`db/entities_repo.py::set_entity_note` is the only sanctioned note write** and nothing may bypass it, or the history stops being reconstructable. `add_entity`, `update_entity` and `update_entity_by_id` divert a `note` argument to it (with `note_author`/`note_chapter`/`note_reason`), `ui.py::_write_entity_note` handles the entities-channel writes during translation (creation included — that used to be a raw INSERT with the note inline), and `substitute_in_entity_notes` records as `script`. Never add a `note = ?` UPDATE anywhere else; `tests/test_entity_note_precedence.py` guards ui.py against exactly that.
- **Creation is a revision too** (`previous_note IS NULL`), which is what makes point-in-time reconstruction possible: `notes_as_of(book_id, chapter, entity_ids=None)` → `{entity_id: note_or_None}`, the glossary as it read at the **end** of that chapter. It rewinds to the `previous_note` of the earliest revision made after that chapter; revisions with no chapter (hand edits, script sweeps) belong to the present and are not rewound; `entities.origin_chapter` acts as a floor so an entity that didn't exist yet reports no note. Legacy caveat: notes written before migration 18 have no creation row, so their earliest recorded state is the first revision's `previous_note` (book 90's pre-ch243 note history is genuinely unrecoverable).
- **Retranslation gets the notes of its own time**: `TranslationEngine.apply_historic_notes` rewinds the run's entity snapshot to `notes_as_of(book_id, chapter)` before the prompt is built, so retranslating ch34 doesn't feed it ch300 facts. Gated by one indexed check (`has_note_revisions_after`), so a new head chapter is a no-op. Entity *translations* are never rewound — renderings must stay consistent book-wide. A run whose notes were rewound also has its `note_updates` **suppressed**: its view of the notes is stale, so an update from it would regress the live note and would land out of chapter order in the history the rewind depends on.
- **`get_entities.py` reads the glossary at a point in time**: `--origin-chapter 1-20` shows notes as they read at ch20 (`--as-of-chapter N` to set it explicitly, `--current-notes` to opt out), and the chapter filter matches entities whose *note changed* in the range as well as those introduced in it — tagged `note updated chN` in the output, `--origin-only` for the old behaviour. Without this, reviewing ch240-260 missed every long-lived entity whose guidance moved during it.
- **Kill switch**: `entity_note_updates` in settings.json (default on, Settings → Entity Notes) — one switch for both halves of the channel.
- Two-pass books do this in pass 1 (`extract_entities(..., return_note_updates=True)`), applied before pass 2 builds its prompt so pass 2 sees the corrected note.

## The response contract is code-owned (`prompt_contract.py`)
The JSON shape the translation model must return is **not** in the prompt corpus. It is assembled by `prompt_contract.response_contract_section()` and appended by `generate_system_prompt` as a `RESPONSE FORMAT:` section, exactly the way ENTITY NOTES is — and for the same reason: `books.prompt_template` is a **frozen copy** taken at book creation, so anything stated only in prompt text runs stale forever. When `note_updates` shipped, 44 of the 67 stored prompts never learned about it.

- **Code-owned**: the `++++ Response Template` block, "Output must be valid JSON…", the entity-key rule, the `"exact"`/`"similar"` explanation, the per-entity field list, and the entity-`note` bullets. **Stays editable**: CRITICAL RULES, TRANSLATION GUIDELINES, `{{ENTITY_CATEGORIES}}`, what-counts-as-an-entity, and BOOK-SPECIFIC NOTES.
- ⚠️ **`last_chapter` is stamped in code, never requested** (2026-09-17). The contract used to require it on every entity ("always set to the current chapter number") and the glossary block restated it on every entry it showed — a field the model could only copy back from what it had been told, billed both ways, and wrong whenever it echoed the worked example's number instead. It is now written from the chapter the run settled on (`translate_chapter` after its chunk loop, `extract_entities` for two-pass, `ui.py` before the entity save, `import_translation`), and a value a model volunteers anyway is overwritten. Dropping it from the PRE-TRANSLATED ENTITIES block took ~11-19% off that block (measured: books 90/98/79). Never re-add it to the prompt — `tests/test_last_chapter_stamping.py` guards both halves.
- **`strip_legacy_contract(prompt)`** removes the pre-extraction wording at assembly time, on every prompt, idempotently — so a book restored from an old backup or hand-edited back still assembles correctly. It **never touches anything below the BOOK-SPECIFIC NOTES header**; two books repeat contract wording inside their notes and `legacy_in_notes()` reports them rather than editing a human's text.
- **`backfill_prompt_contract.py --all [--dry-run]`** cleaned all 67 stored prompts (2026-08-23). Re-runnable; reports any book whose wording didn't match a *core* pattern (`CORE_PATTERN_NAMES`) — the optional ones are absent from most books by design.
- **The section is mode-aware**: `translate_only` drops every entity rule, `entity_only` drops the prose fields, and Gemini gets the prose without the `++++` example (its `responseSchema` supersedes it). Gender is rendered from the book's own `gendered_categories`, not the corpus's hardcoded "For characters only".
- ⚠️ **Entity categories moved to `genres.json`** (`genre_categories(genre, prompt_text=None)`). They used to be reverse-engineered from the `++++` block in the genre prompt at book creation, which stopped working once that block left the corpus. The genre list is only a **starting default** — `set_book_categories` writes it once at creation and `books.categories` governs from then on. Prompt parsing is kept as a fallback for a hand-written prompt file that still carries a template block.
- `GENRE_EXAMPLES` (keyed by `books.source_language`, not a genre column — there isn't one) holds each genre's example title/summary/content **and entity examples**; the latter matter because a book with an empty glossary would otherwise show the model `"示例characters": "Example Character"`.

## Prompt layout and the prompt cache
- `generate_system_prompt` puts everything that is the same for every chapter of a book first (template, BOOK-SPECIFIC NOTES, ENTITY NOTES, footnote rules, RESPONSE FORMAT), then `prompt_contract.DYNAMIC_SECTION_BOUNDARY` and the per-chapter part (glossary, already-footnoted list, summaries, current chapter, chunk and retranslation notes, chapter instructions). The static part was 64% of input in December 2026. Providers split there — see `docs/providers.md`.
- **The worked example never samples the glossary.** Every category appears in it (a category missing from the example is one the model stops filing new entities under), filled from the genre template's examples or a placeholder. It used to show the first two real entities per category, which changed the static part whenever one was edited or a category got its first entries.
- **The `"similar"` bucket is omitted when the call has working research tools** (`research_replaces_similar`, default on). `_research_replaces_similar` runs before the prompt is built and needs all of: a provider that takes MCP tools, the book's research module on, and the read-only server passing its health probe (the provider's own probe, cached 30s). It then marks the tools config (`similar_omitted`) so the RESEARCH TOOLS addendum tells the model that finding a new name's relatives is its job. Every other call keeps the bucket. The contract's prose about `"similar"` is unchanged either way, so the gate never touches the cached part.

## Footnote candidates during translation (`scan_mode`)
The footnote-candidate scanner can run **inside the translation pass** instead of as a second model call. Same rules, same anchoring filter, same review queue — only the delivery changes. Per book, via the Footnote Candidate Scanner module's **`scan_mode`** setting:
- **`translation`** (default since 2026-09-08) — the translator returns a top-level `footnote_candidates` array, a sibling of `entities`. The on-ingest worker short-circuits, so no chapter is scanned twice.
- **`ingest`** — the historical behaviour, now the opt-out: `event_new_chapter_saved` enqueues a separate scan on the module's own model (`deepseek:deepseek-v4-pro`). Pick it for a book that wants the scan on a cheaper model than its translator, or off the translation prompt entirely.

Global kill switch: **`footnote_inline_scan`** in settings.json (default on, Settings → Footnote Candidates). A book with **no `scan_mode` row** now resolves to `translation`, so the switch flipped for every such book at once when the default changed — an existing book that had explicitly saved `ingest` keeps it.

⚠️ The `model` field is deliberately **not** hidden behind `show_if` in inline mode: `BookModulesModal.handleSave` strips hidden fields, so hiding it would delete a book's chosen scan model on the switch to inline and silently fall back to the default on the way back.

- **The rules live in `prompts/footnote_scan_prompt.txt`**, next to the genre prompts — a file, not a Python literal, so revising them is an edit to prose. `footnote_scan_core.stock_scan_rules()` re-reads it on mtime change (no restart needed; the module's "Load built-in prompt" button serves the current text because `settings_schema` is a property). `SCAN_RULES` remains as the import-time snapshot. A missing/empty file raises `ScanPromptError` from the prompt builders rather than at import — a scan with no rules would come back confident junk, but a broken install must not take the module registry, and with it the web app, down.
- **The scan prompt is split the same way as the translation contract**: the file is the editable half (the module textarea's `default_text`), and `OUTPUT_STANDALONE` / `OUTPUT_INLINE` are appended from code. `SYSTEM_PROMPT = SCAN_RULES + "\n\n" + OUTPUT_STANDALONE` is byte-identical to what it always was, so `--print-prompt` and the CLI are unchanged. `scan_rules()` strips an output paragraph left in a prompt customised before the split — both the stock wording and the Markdown `# OUTPUT` form book 79 rewrote it into.
- **What the inline prompt injects is only the exclusion list.** The translator already holds the source, the glossary (PRE-TRANSLATED ENTITIES) and the book's conventions; only "ALREADY FOOTNOTED in this book" is missing. Built **once per chapter** by `inline_scan_section()` and passed to `generate_system_prompt` as `footnote_section` — that method runs again for every chunk, and the lookup is two queries.
- **Two-pass books collect in pass 1** (`extract_entities`, `mode='entity_only'`), which is unchunked and so sees the whole chapter; pass 2 is `translate_only` and carries no channel for them. `extract_entities(return_note_updates=True)` now returns a **3-tuple**.
- **Chunks concatenate, not merge** (`combine_json_chunks`) — candidates are per occurrence, not per key.
- **First-mention dedupe is enforced in code, not just asked of the model.** `persist_inline_candidates` filters three times: anchorable in this chapter's source, first mention within the chapter, and — via `prior_mention_keys()` — not a term the book already settled at an *earlier* chapter (a real footnote, or a candidate of any status, rejections included). The ALREADY FOOTNOTED prompt block only *asks*; the bulk CLI backstops it with a `dedup_candidates` sweep at the end of a run, and the inline path has no run to sweep. Reading order decides: a later chapter's find never suppresses an earlier one, and a chapter never suppresses itself on retranslation.
- **Yield falls with chapter number in some books, not all** (measured 2026-08-23): book 8 collapses to 0.00/chapter by ch800, book 35 decays late, book 90 drops to 1.38 in its tail — but book 79 stays flat near 2.4 over 900 chapters and book 15 *rises*. Settings that keep importing new real-world referents don't exhaust. **Judge a chapter's yield against its own book's local rate, never the book-wide mean.**
- **Persisted after `save_chapter`** (`ui.py::_store_footnote_candidates`), because the chapter number is only settled there — it can be model-detected. Failures are logged and swallowed.
- ⚠️ **`record_footnote_scan(..., preserve_reviewed=True)`** keeps accepted/rejected rows and replaces only pending ones, dropping an incoming duplicate of a decided term. Inline scanning re-runs on **every retranslation**, so without it a keep/reject decision would not survive one. `footnote_scan.py --force` passes it too — it had the same footgun.
- **Auto-apply (2026-10-11)**: in translation mode the candidates that survive persisting are **placed as real footnotes** right after the save (`footnote_scan_core.apply_inline_candidates`, called from `ui.py::_store_footnote_candidates`). `OUTPUT_INLINE` tells the model that `term_en` is **not a guess** here but the exact words its translation used. Placement = case-sensitive first match, skipping line 0 only when it reads as a heading (`footnotes.is_heading_line`: a Markdown `#` line, or one naming a chapter in the book's source/target language; most stored chapters have no heading line, so line 0 is usually prose and takes markers; a term also in a skipped heading is stored as `occurrence` 2), capped per chapter in reading order. Skipped (row stays `pending`): term missing from the prose, term already a footnote anchor anywhere in the book, or the same body already in the book (the `add_footnote` upsert would otherwise overwrite a hand-placed note). Placed rows get status **`applied`** and `footnote_candidates.footnote_id` (migration 24, no FK — a footnote deleted by hand reads as `missing`). Per-book module settings `auto_apply` (default on) and `auto_apply_max` (default 4), deliberately not `show_if`-hidden. Placed footnotes record `source_term` = the zh term.
  - Two-pass books collect in pass 1, which doesn't translate — `term_en` there is still a prediction, so more of their rows fall back to pending.
  - On a retranslation, an `applied`/`accepted` row whose footnote orphaned is re-anchored from the fresh candidate for the same term. It is fed the translator's **unfiltered** list, because `persist_inline_candidates` drops terms the book already footnoted (the placed one included).
  - `record_footnote_scan` never drops a row with a `footnote_id`, even without `preserve_reviewed`.
- **Curation of placed rows** goes through `footnote_scan_core.decide_candidates` / `edit_candidate` / `place_candidate` — shared by the web review (`PUT`/batch, `POST /api/footnote-candidates/{id}/place`), the MCP tools (`t9_decide_footnote_candidates`, `t9_place_footnote_candidate`) and the `--review` TUI. Keep → footnote stays; **reject → footnote deleted and the chapter re-rendered** (via `delete_footnote.rerender_side`, since `rerender_chapter_footnotes` skips a chapter with no rows left and would strand the last marker); unmark → back to `applied`, never plain `pending`; editing the body rewrites the footnote, editing the term re-anchors it (422 if the term isn't in that chapter). `applied` is filterable but never a client-settable decision. The export skips placed rows. Covered by `tests/test_footnote_auto_apply.py`.
- **Cost**: the scan rules ride along in *every chunk* of the translation prompt and are billed at the translation model's rate, in exchange for not re-sending the chapter, the glossary and the book's notes. Measured on book 90 ch200: +7.8k chars, 6.4% of that prompt. Roll out one book at a time.

## Concurrent translations (one job per book)
The web GUI runs **several books at once**. Chapters *within* a book stay
sequential — the entity glossary is built incrementally, so two chapters of one
book in flight would corrupt it — but different books share nothing.

- **`web/services/job_manager.py`** holds three objects: `JobHub` (process-wide —
  WebSocket registry, replay buffer, activity log), `Job` (one per book — status,
  the entity-review / JSON-fix / chapter-conflict handshakes, cancel flag,
  auto-process counters) and `JobRegistry` (`{book_id: Job}` plus the cap,
  modelled on `modules/task_runner.ModuleTaskRunner`). `Job` delegates every hub
  method and keeps the pre-split member names, so `web_interface.py` and `ui.py`
  are unchanged.
- **Every WS message is stamped** with `book_id`/`job_id` by `Job.send_message_sync`,
  which is how the frontend routes events. An explicit `book_id` already in the
  payload wins (`chapter_conflict_needed` names the *incoming* chapter's book).
  The replay buffer collapses terminal events per `(type, book_id)`, so one
  book's completion can't evict another's.
- **Cap**: `max_concurrent_translations` (settings.json, default 3), read live at
  job start — changing it in Settings needs no restart. Over-cap or same-book
  starts return 409. `MYSQL_POOL_SIZE=20` in `.env` covers the extra workers.
- **Per-run state**: each job builds its own `TranslationConfig` clone,
  `TranslationEngine` and `WebInterface` via `make_web_interface()` in
  `web/app_factory.py`. Per-request model overrides used to be written onto the
  shared config and undone in a `finally` — non-reentrant, and `max_chars`
  (chunking) is re-derived from the model mid-run.
- ⚠️ **Entity isolation is the load-bearing part.** `DatabaseManager.entities` is
  one cache holding one book at a time. The translation path must use
  `get_entities_snapshot(book_id)` (`db/entities_repo.py`), which returns a fresh
  dict without touching that cache; the cache remains for the admin
  Entities/Dictionary pages. Never reintroduce `entity_manager.entities` reads
  into `translation_engine.py` or `ui.py`.
- **Start queue** (`web/services/start_queue.py`, `translation_requests` table,
  migration 30, added 2026-10-28): every start (Dashboard Translate, Queue page
  Process Next / Start Auto-process / Process All, MCP `t9_resume_translation`,
  `start_auto_process.py`, the scrape worker) goes through `StartQueue.submit`. A free
  slot with nothing ahead starts it in the same call (200, as before); otherwise
  **202** `{status: "queued", request_id, position}` and it starts when a job ends.
  Order = priority, then age; the **Priority** checkbox (`priority: true`, not
  persisted in the UI) jumps the line and takes the next free slot. A waiting start for
  a busy book is passed over, not blocking. A row exists only while it waits, and a
  restart keeps it (`StartQueue.start()` in the admin lifespan, plus a 30 s recheck).
  One waiting queue run per book: a repeat updates its options in place. A starter 409
  keeps a start waiting; any other refusal (404 empty queue) drops it, logged. Per-book
  `cancel` / `stop-auto` also drop that book's waiting starts. `queue: false` restores
  start-now-or-409. Starters are the old endpoint bodies, `translation.start_now` and
  `queue_api.start_now`. `GET /api/translate/jobs` carries `pending` (no pasted text);
  `DELETE /api/translate/pending/{id}` and `PUT …/{id}/priority` edit it; the WS
  `translation_queue_changed` (never replayed) refetches it. `JobList` renders the
  waiting list. Tests: `tests/test_multibook_translation_http.py`.
- **Restart hold** (2026-12-14): `POST /api/translate/pending/hold {minutes, reason}`
  stops all dispatching — every start waits, even with slots free — until
  `DELETE /api/translate/pending/hold` or the expiry (≤ 240 min). It's a file
  (`logs/start_queue_hold.json`, so it survives the admin restart; tests redirect it in
  conftest). `restart_t9.py` holds for 15 min and refreshes it every minute while
  draining, so waiting starts aren't started mid-drain and cut off; after the restart
  it queues the stopped runs with `priority` and releases, so they get their slots
  before the starts that were already waiting. Released on every exit (timeout,
  Ctrl-C, failed resume); a crashed script's hold lapses on its own. `queue: false`
  starts bypass it. Shown as `hold` in `/api/translate/jobs`, `start_hold` in `/status`.
- **Endpoints**: `GET /api/translate/jobs` (per-book list the UI hydrates from),
  `POST /api/queue/process-all` (one worker per queued book, up to the cap).
  Control endpoints (`cancel`, `submit-review`, `skip-review`,
  `submit-json-fix`, `resolve-chapter-conflict`, `stop-auto`) take `book_id`;
  omitted means "the only job parked on this prompt" (or all, for cancel/stop).
  `GET /api/translate/status` keeps top-level `status`/`is_running`/`auto_process`
  as **aggregates** because `translation_status.py` reads them, and adds a
  per-book `jobs` map.
- `process-next` with no `book_id` picks the earliest-queued book that isn't
  already running (`get_next_queued_book_ids()`), and the auto-process loop stays
  pinned to that book.
- **Frontend**: `lib/jobs.js` (pure reducer) + `hooks/useJobs.jsx` (one shared
  context — Dashboard and Queue no longer keep separate copies),
  `components/jobs/` (one card per running book, reusing `TranslationProgress`),
  and `PromptHost` mounted in `Layout` so a book needing a decision reaches the
  user on any page. Debug prompt dumps are per book: `prompt-book<N>.tmp`.

## Source chapter headings (`source_heading.py`, added 2026-12-04)
Raws open with their own heading (`# 第284章 化雨决`, often printed two or three times),
which most translations don't reproduce, so the stored source ran 2+ lines ahead of
the translation. **`save_chapter` now moves that heading into `chapters.source_heading`**
(migration 39) when the translation has none of its own, and drops it from
`untranslated_content` together with any repeat copies and import metadata lines
(`# Book ID: 1`). The 2026-12-04 sweep (`strip_source_headings.py`, undo log in
`logs/source_headings/`) did the same for 41,413 stored chapters.
- **The heading test is strict on purpose** (`is_source_heading`): a whole line of
  ≤60 chars that is either a Markdown heading or starts with the chapter word. No
  `卷`, `节` needs a separator, and a heading fused with text (`第N章 …【…】`) is
  never deleted. It is stricter than `footnotes.is_heading_line`, which only places markers.
- **Kept when the translation mirrors it**: a first translated line mentioning
  "Chapter", a `#` line, or the chapter title. If only the source repeats that
  heading, keep the first copy and one existing blank separator. Compare the
  whole heading including its number, ignoring Markdown, TOC position, page
  suffixes and punctuation. Leave differing numbers and prose alone.
  Run `python3 strip_source_headings.py --all --duplicates-only` to preview
  just this cleanup. Add `--apply` to write changes with an undo log.
- ⚠️ **Three places depend on the column**: `add_to_queue` puts the heading back in
  front of a chapter's own stored source when it is queued again (batch requeue,
  entity auto-retranslate, scrape append), so the model still sees the title;
  `source_titles_at` (the scraper's backfill dedup) reads it; and the chapter-conflict
  check ignores leading headings both for "same source" and when locating an append's new tail.
- Tests: `tests/test_source_heading.py`.

## Traditional → Simplified Chinese preprocessing
Optional pre-translation step that converts traditional Chinese characters to simplified using OpenCC (`t2s` config, in `trad_simp.py`). Useful when a mirror serves a mainland novel in traditional glyphs (張羽 instead of 张羽), which breaks entity matching and prompt consistency.

**Do not use `tw2sp` here.** These raws are mainland novels mechanically rendered into traditional characters — the vocabulary underneath is already mainland, so there are no Taiwan phrases (軟體/螢幕/解析度) to undo, and `tw2sp`'s phrase layer corrupts correct text: 什么→什幺, 抬→擡, 核心→内核, 智慧→智能, 程序→进程, 建立→创建, and 位元婴→比特婴 (matching 位元 as the computing term "bit" across a word boundary).

`t2s` alone cannot resolve two morpheme splits, so `trad_simp.py` adds guardrails:
- **乾** as *gān* ("dry") → 干 (乾净→干净), but as the *qián* trigram it stays 乾 in simplified. OpenCC protects the phrase 乾坤 but not proper nouns, so `PROTECTED_TERMS` shields names like the dynasty 大乾.
- **著** as the aspect particle → 着 (看著→看着), but as *zhù* ("notable/author") it stays 著. `t2s` leaves every 著 alone, so the converter rewrites them and spares `ZHU_WORDS` (著名, 著作, 显著, 土著, …).

Covered by `tests/test_trad_simp.py`.

- **Global default**: `TRAD_TO_SIMP=1` env var (default `0`). Toggle in Settings page → "Convert traditional Chinese to simplified".
- **Per-book override**: `books.trad_to_simp` column is tri-state — `NULL` inherits the global default, `0` forces off, `1` forces on. Set on the book edit form.
- **Where conversion runs**: inside `database.py::save_chapter` and `database.py::add_to_queue`. The stored source is rewritten before persistence; reading is unaffected. Idempotent — already-simplified text passes through unchanged.
- **Retrofitting existing chapters**: `python3 bulk_convert_trad_to_simp.py --book-id N [--dry-run]` rewrites stored `untranslated_content` for chapters saved before the toggle was flipped on.
- **Dependency**: `OpenCC` (pip) + `libopencc1.1`/`libopencc-data` (apt). Imported lazily — never loaded unless the feature is actually triggered.

## Unit converter tables (`units.json`, language-keyed since 2026-10-05)
`units.json` is `{"common": {...}, "zh": {...}, "ja": {...}, "ko": {...}}`, picked by
`books.source_language` (the `unit_converter` module passes it; `run_unit_convert_book.py`
reads it per book). One romanisation can mean different things — Japanese ri 3.93 km,
Korean ri 393 m, Chinese li 500 m — and each language's collision-prone names stay out of
the other languages' patterns.
- `common` (tsubo, pyeong) merges into every table; the language's own entry wins a clash.
  A language with **no table (ru, en) is a no-op**; a missing language means zh. A legacy
  flat file still reads as zh.
- Korean `li` is the Chinese 500 m li (murim usage, book 36); the Korean 리 is `ri`. The
  earthly-branch clock and qualified-ke handling run only for a table carrying ke+shichen.
- **`"strict": true`** marks a unit that is also an English word (ping, sheng, dan, kin,
  ken, …): it needs a real count (no bare article/vague/fraction), takes no plural `s`, and
  is skipped before a hyphen ("two ping-pong balls"). Rejected matches never reach Jev.
  Left out entirely because the plural is an English word: bu (bus), doe (does), sun,
  hop; and currency, not measures: fen, jiao, hao, ryō, nyang.
- Scales: kg → t ≥1000, m² → ha ≥10,000, L → m³ ≥1000 and → mL <1.
- `units.json` is re-read on mtime change (a broken edit keeps the previous table and
  logs); the Settings editor validates with `parse_units` before saving.
- **Ordinals scale** on hour units ("the third shichen" → "the sixth hour"; the first is a
  span, "the first two hours"), and a trailing half is part of the count ("a shichen and a
  half" → "three hours", "three li and a half (1.75 km)"). Before 2026-12-22 the ordinal fell
  to the bare-unit path ("third hour") and the half was dropped ("two hours and a half").
- **Intervals scale** too: "every/each/per shichen" → "every two hours". Figurative uses
  ("every day, every shichen", "in every shichen") stay "every hour" (`_is_interval`).
- **"The shichen" as a span under way** scales: "before the shichen was up" → "before the two
  hours were up", "within the shichen" → "within two hours", "the rest of the shichen". A plain
  "the shichen was up / has come" stays "the hour" because it is often the appointed time
  (时辰已到), unless the same line already gave a count of one shichen (`_is_span`).
- Covered by `tests/test_unit_converter_languages.py` and `tests/test_unit_converter_ordinals.py`.

## 529 "Overloaded" retry
When a provider returns a transient 529 "Overloaded" (the Claude Code CLI prints `API Error: 529 Overloaded`; the Anthropic SDK raises with status 529), the translation engine no longer treats it as a JSON-parse failure. Instead it waits a configurable interval and retries — looping until the service recovers, **without** consuming the per-chunk retry budget (which is reserved for genuine parse/connection errors).
- **Setting**: `overload_retry_wait_seconds` (settings.json, default `300`), mirrored to env `OVERLOAD_RETRY_WAIT_SECONDS`.
- **Detection**: `providers.base.looks_overloaded()` + `OverloadedError`; providers raise `OverloadedError`, and the engine also sniffs response text / exception strings as a safety net. Applies to streaming, non-streaming, and entity-extraction calls.

## Repetition guard (off by default)
The streamed-output repetition detector (`TranslationEngine._detect_repetition`,
called from the stream loop) aborts a chunk that looks like a token-repetition
loop. It was built for a DeepSeek generation that looped on a phrase until it hit
the output cap. **It is off by default since 2026-09-17** —
`repetition_guard` in settings.json (Settings → Translation Safeguards), env
`REPETITION_GUARD`.
- ⚠️ **A false positive presents as an output-token problem and is not one.** The
  guard `break`s out of the stream mid-JSON, so the user sees a malformed
  response truncated at an arbitrary point. Because the abort is client-side it
  reproduces on **every** provider, which makes it look like a model limit. Book
  99 failed ch45/48/49/53 this way across `claude-opus-5` and `kimi-k3` — 18 of
  18 non-empty failures — because those raws close a chapter with the author's
  afterword behind a **17-dash horizontal rule** that the translator faithfully
  reproduced.
- **It can only abort, never repair.** On detection the chunk is retried with the
  same prompt; after `MAX_STREAM_RETRIES` it raises. So a true loop fails the
  chapter either way and the guard's only real benefit is cutting a runaway
  stream off early to save tokens.
- **Layout is exempt, and the bar is high.** `REPETITION_FORMAT_CHARS`
  (dashes, `…`, box drawing U+2500–U+25A0, …) is never a loop at any length;
  everything else needs `REPETITION_MIN_RUN` (40) consecutive characters. 10 was
  below ordinary prose here — accepted translations carry 30-wide ellipsis scene
  breaks and screams like `Kyaaa…ack` (30 a's) and `Bzzz…z` (20 z's), book 42
  especially. The scan is `finditer`, not `search`, so a rule early in the
  200-char tail can't mask a real loop behind it.
- **Diagnosing the next one**: `api_calls` stores every prompt and response (the last 60 days — see "API-call log retention").
  `success=0` with a **non-empty** `response_text` means the guard fired (or the
  response was empty) — not that the provider failed. Replay the stored text
  through `_detect_repetition` to confirm.
- **Sources carrying a 10+ single-char run** (the landmine set, as of
  2026-09-17): book 27 — 340 of 977 chapters, book 83 — 23, book 36 — 11,
  book 99 — 4, book 79 — 2.
- Covered by `tests/test_repetition_guard.py`.

## JSON auto-repair (on by default)
A chunk response that is not valid JSON used to park the job on the JSON Fix modal for
`json_fix_timeout_seconds` (300s) and only then retry — and a parse failure never
consumed one of the two automatic retries. `TranslationEngine._recover_unparseable_chunk`
(both the streaming and non-streaming paths) now decides first, using `json_recovery.py`:
- **Truncated stream** (a bracket or string still open at EOF, `classify()`): **never
  repaired**, retried at once, no modal. Closing the brackets would parse — and save two
  thirds of a chapter as if it were whole (the median truncated response was 63% the
  length of its successful retry). This does not depend on the switch below.
- **Complete but malformed** (an unescaped `"` inside a line is the usual cause, a stray
  `"` before `]` the next): `try_repair()` runs the vendored `json_repair`
  (`vendor/json_repair/`, MIT, 0.63.4 — no apt package exists) and accepts the result
  only if it is lossless: every word/CJK character survives (`normalize()` equality),
  the `content` line count equals the raw array's `","` separator count, no line is JSON
  residue, and every top-level key is an identifier. The text gate alone is not enough —
  json_repair answers a stray quote by turning `],"entities":{` into two more "lines",
  and an inner quote around a comma by splitting the line; every character survives both.
- Anything else retries immediately; the modal (or, on the CLI, `json_fail_debug.txt`
  and a raise) is reached only on the last attempt.
- Measured on api_calls 2026-08-01 → 09-22 (11,891 chunks, 116 unparseable = 1%):
  44 truncated, 40 repaired faithfully, 39 rejected, 0 lossy accepted. The failures were
  logged `success=1` — the api_calls row is written before the parse — so the way to
  find them is to replay `json.loads` over stored responses, not to filter on `success`.
- **Kill switch**: `json_auto_repair` (settings.json, Settings → Translation Safeguards),
  env `JSON_AUTO_REPAIR`. Log lines: `JSON repaired`, `truncated JSON`, `JSON repair
  rejected`; progress phases `json_repaired` / `json_truncated` / `json_repair_rejected`.
- Covered by `tests/test_json_recovery.py`.
