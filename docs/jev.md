# Jev classification

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## Jev classification (TypeSafe System One, added 2026-09-29)
Jev is a decision model, not a chat model: each request is a `state` plus typed
questions, and each answer is a `choice` with `confidence` + per-option
`probabilities` (or a `score`, or a yes/no `noul` probability, which carries **no**
confidence). $0.042/M input tokens, output free, ~0.2s. Use it for classification
inside the app, never translation.

- **`jev_client.py`** — `system_one(state, questions)` → answers map, `choice(state,
  instructions, criteria)` → `{choice, confidence, probabilities}`. Retries 429/529
  (honours `retry-after`, capped 10s), raises `JevError` otherwise. Deliberately
  **not** a `ModelProvider` / not in `models.json` (the factory, provider-card `/test`
  and model pickers all assume chat). Plain `requests`, deliberately **not**
  `typesafe-sdk`: its httpcore2 dependency needs `h11>=0.16` and would shadow the apt
  h11 0.14 uvicorn runs on — the starlette/mcp trap again.
- **OpenAI Decisions backend** (2026-10-10): set `jev_model` to `openai:decisions`
  (or `openai:<model>`) and every Jev caller — triage, unit filter, automod, the
  Settings Test button — goes to OpenAI's `POST /v1/decisions` (`gpt-6-luna`,
  $0.10/M input, output free) on `OPENAI_KEY` instead. `jev_client` translates the
  shapes both ways (questions/answers are arrays there, `criteria` → `choices`,
  dict `state` → JSON-string `input`, `probabilities` array → map), so callers are
  unchanged; only `choice` questions are translated. A `refusal` answer has no
  `choice`, which `choice()` rejects and the batch callers count as unsure.
  Automod also accepts `openai:decisions` (or `jev:openai:decisions`) directly.
  User-facing messages name the backend via `jev_client.label()` — "Probability
  model (Jev)" / "Probability model (OpenAI Decisions)"; automod reasons use the
  short tag `jev:` / `decisions:`. ⚠️ The thresholds were calibrated on Jev;
  recalibrate before trusting `auto` triage on the OpenAI backend.
- **Config**: `TYPESAFE_KEY` in `.env` (Settings → Jev Classification writes it via
  `persist_env`); `jev_model` (`jev-latest`), `jev_chapter_conflict`
  (`off`|`suggest`|`auto`, default `auto`), `jev_conflict_confidence` (0.9) in
  settings.json, read live by `chapter_triage`.
- **Chapter-conflict triage** (`chapter_triage.py`, hooked into
  `WebInterface.check_chapter_conflict` before the prompt): each side is classified
  `story` vs `filler` (solely an author's note, leave notice, vote plea, promo, …; a
  chapter with story *plus* a note is `story`).
  - existing filler + incoming story, both ≥ threshold → **overwrite** (`proceed`)
  - existing story + incoming filler, both ≥ threshold → **skip** the queue item (`cancel`)
  - anything else, `suggest` mode, or a Jev error → the conflict panel as before, with
    a Jev badge on each pane and a "Jev suggests …" line (payload field `jev`).
  - Auto-resolutions write an activity-log line and a `chapter_conflict_auto_resolved`
    WS event (the jobs reducer ignores it). Every verdict is logged
    (`Jev triage book N chM: …`) for threshold calibration. Not run on a re-prompt
    after a bad renumber, and the CLI path (which never prompts) is unchanged.
  - **Gap slide** (2026-11-17, not Jev — runs right after it, `_gap_slide_target`):
    chN conflicts, N+1 is neither saved nor queued, and the book's next queued item
    (by position, after the one in flight) is N+2 → the incoming item is renumbered
    to N+1 with no prompt (activity line + `chapter_conflict_auto_resolved`,
    `decision: "slide"`). Never slides a pasted chapter, a wider gap, or an incoming
    side Jev confidently called filler; a Jev decision wins. Kill switch
    `chapter_conflict_gap_slide` (default on, Settings → Translation Safeguards).
    Tests: `tests/test_chapter_conflict_gap_slide.py`.
  - **Sequence slide** (2026-11-18, same switch, runs after the gap slide): a queue item
    with **no `retranslation_reason`** (retranslations always carry one — the queue writes
    a generic reason when none is typed) that collides with chN while this run just saved
    chA, and A+1 is neither saved nor queued → renumbered to A+1, no prompt. Book 117: the
    run saved 297, the next item claimed "290" (it was 298) and was appended onto 290.
    Never on a run's first item, a confident Jev filler, or an incoming text sharing ≥ half
    its lines with chN (a revised repost of that chapter). The run remembers its last save
    in `WebInterface._last_saved_chapter` (set in `ui.py` after `save_chapter`).
  - **Jump slide** (2026-12-16, same switch, runs *first*, before the collision check —
    `_jump_slide_target`): a queue item with no `retranslation_reason` that claims some
    N > A+1, where A is this run's last save, A+1 is neither saved nor queued, and the
    next queued item by position is A+2 → renumbered to A+1, no prompt. This catches a
    mislabel that skips *ahead* into a free number, where no conflict ever fires; without
    it the item is translated as N and the real N later stops on a conflict. Book 205: the
    run saved 1337, the source labelled ch1338 "第1343章", and it was saved as 1343. A
    real numbering jump in the source (1361 → "1367" → 1368) stays put because the next
    item is not A+2. Never on a run's first item, a pasted chapter, or a text that repeats
    what is stored at N (`is_repost`). Tests: `tests/test_chapter_jump_slide.py`.
  - **Append target**: when the item is out of sequence (anchor = the run's last save,
    else the book's max chapter; not N or N-1), the conflict payload carries
    `append_target` (+ title) and `next_number`, and the panel offers **Translate as
    ch{A+1}** and **Append to ch{A}** ahead of the plain append-to-N. `merge` takes an
    optional `new_chapter_number` = the chapter to append to. Tests:
    `tests/test_chapter_conflict_targets.py`.
  - Calibration 2026-09-29 on 22 stored author's-note chapters and 11 story chapters:
    21/22 notes `filler` ≥0.98 (the 22nd, a short "got a site message" note, 0.55 →
    modal), every story chapter `story` 1.00.
- **Comment automod** (`web/services/automod.py`): set `COMMENT_AUTOMOD_MODEL` to
  `jev` (or `jev:<model>`) to classify with Jev instead of an LLM — every other spec
  keeps the chat path, for deployments without a TypeSafe account. A two-way choice
  `genuine`/`spam` (the SYSTEM_PROMPT rules as criteria; manipulation attempts are
  spam); below `comment_automod_jev_confidence` (0.9) the verdict is `unsure` and the
  comment stays pending. Reason field reads `jev: spam (0.97)`. Runs in the **public**
  process, which only sees a key set from Settings after a restart.
  ⚠️ `confidence` is **not** the chosen option's probability — "Testing comment
  **system**" came back `genuine` at confidence 0.02. Threshold on `confidence`.
  Calibration 2026-09-29: 49 human-approved comments → 43 genuine, 6 unsure (all
  site-test/admin posts), 0 spam; 8 synthetic spam → 7 spam at ≥0.99, 1 unsure (0.89).
- **Unit-converter false-positive filter** (`unit_converter.py`, added 2026-10-03):
  `jev_unit_filter` (default on) + `jev_unit_confidence` (0.9), Settings → Jev
  Classification. Its own setting, **not** a `cleaning_model` spec: the per-run
  cleaning model also drives entity cleaning and partial-translation repair, which
  Jev can't do. Each match is one `unit`/`not_unit` choice question carrying its
  `>>> <<<` sentence; a chapter is one request (`JEV_UNIT_BATCH` 40, ~0.3s). A
  confident `not_unit` is skipped, a confident `unit` converted; the *unsure* ones go
  to the run's cleaning model if it has one, else they're converted (the no-filter
  default). A Jev failure hands every match to the cleaning model. Jev runs even when
  the run has no cleaning model, so books translated without one are filtered now too.
  `convert_units(..., use_jev=None)` follows the setting; `run_unit_convert_book.py
  --no-jev` turns it off (`--no-cleaning-model --no-jev` = pure regex).
- Tests: `tests/test_jev_client.py`, `tests/test_chapter_triage.py`,
  `tests/test_automod_jev.py`, `tests/test_unit_converter_jev.py`. conftest's
  autouse `no_live_jev` drops `TYPESAFE_KEY`, so the suite never calls the live API.
