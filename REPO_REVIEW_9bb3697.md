# T9 repository review

**Baseline** — Tracked working tree at `9bb3697`, including the local edit to `NewBookWorkup.md`. I inventoried 684 files and focused on paths where source material, human edits, or publication decisions can be lost. This is a system review with targeted code inspection and tests. I did not inspect every utility line by line.

## The decision I would make

Keep Python, SQLite, FastAPI, React, the public/admin split, and the existing provider integrations. Put the next engineering effort into **who can change a chapter, which version they saw, and what happens if they stop halfway**.

The repository already solves hard problems well. It isolates glossary snapshots per book, reconstructs notes at a chapter boundary, checks Markdown round trips, and accounts for partial scraper results. These are valuable behaviors to preserve. The biggest problems I found arise when individually reasonable modules disagree. A review prompt uses an empty answer for approval, the cancel endpoint sends one to unblock the worker, and the save path publishes the chapter.

I would fix cancellation, accidental overwrite and lost edits before running another large unattended batch. If there is time for only one larger change, make every chapter mutation conditional on its revision and record its previous state. That helps translation, editing, bulk corrections, automation and recovery at once.

## Verification

| Check | Result |
| --- | --- |
| Python 3.12.3, serial pytest, before frontend build | 2,483 passed, 24 skipped, 12 failed |
| Same suite after production frontend build | **2,513 passed, 5 skipped, 1 failed** |
| Frontend production build on Node 22.24 | Passed. Vite warned about large chunks, including WriteEditor at 593 kB minified |
| Vitest | **346 passed, 1 skipped** across 27 files |
| ESLint | 19 errors, 34 warnings |
| Targeted checks I added in the disposable copy | 18 Python and 2 React/jsdom tests reproduced current behavior. These checks assert the failures described below, so green means reproduced |
| Packaging | Built a wheel offline without dependencies. The declared CLI entry module is missing |
| Static checks | Parsed 273 first-party Python files and checked common database call sites against repository methods |

I copied tracked files into an isolated directory, reused installed dependencies, and ran `python3 -m pytest -o addopts='' -q --tb=short` to avoid auto-parallelizing on the host. The build is a real prerequisite for many HTTP tests because `web/app_factory.py:735–743` conditionally mounts the reader. I used temporary SQLite databases, fakes for model and network calls, and a mounted editor with a delayed save. I did not run a graphical browser, use deva, access the live database, post releases, or exercise real providers, MySQL, object storage or the live CDN. The suite used the installed packages, so a clean dependency install remains a separate check.

## Fix first

“Reproduced” means I observed the behavior in an isolated check. “By inspection” identifies a path I traced but did not exercise end to end.

### 1. Cancelling a translation can publish it or delete its input — reproduced

**Files** — `web/api/translation.py:509–524`, `web/services/job_manager.py:473–507,556–577`, `web/services/web_interface.py:212–220,683–685,843`, `ui.py:310–322,478–482,772–830`.

* Cancel while the worker waits for single-pass entity review. The handler calls `skip_review()`, which accepts the model's choices. The worker continues beyond its last cancellation check. My test ended with a live chapter and an empty queue.
* Cancel the job while it waits on a source conflict. The handler sends the same decision as the panel's explicit “skip this item”. The worker deletes the queue row. In my test the existing chapter survived and the incoming source disappeared.

**Fix** — Give job cancellation its own outcome. Raise `TranslationCancelled` after every prompt wake-up and before committing. The queue worker already releases a claim for that exception at `web/api/queue_api.py:1068–1077`. Preserve explicit Skip and Approve. Do not mark a worker idle until it acknowledges the stop. Test cancellation both during prompt delivery and after the worker starts waiting.

### 2. A single card's Cancel can stop every book — reproduced

**Files** — `web/frontend/src/components/jobs/JobCard.jsx:35–41`, `web/frontend/src/services/api.js:65`, `web/api/translation.py:538–558`, `web/services/start_queue.py:169–178`, `db/translation_requests_repo.py:45–53`.

Select “No book / Default” and start a paste alongside another book. The card passes a null book ID, which the server interprets as cancel all. With two active jobs and one waiting text request, both jobs were cancelled and the waiting request was deleted. A waiting paste can contain the only retained copy of the user's input.

**Fix** — Target the existing `job_id` for every card action. Give cancel-all a separate explicit operation. Treat removing a waiting paste as its own action. Resolve the default book before reserving the slot. Currently the registry uses `None` while `ui.py:265–285` later selects a real book. By inspection, this also misroutes conflicts when the panel replies with the real book ID (`web/services/web_interface.py:642–646`, `PromptHost.jsx:101–102`, `web/api/translation.py:49–50`).

### 3. The model can choose an occupied chapter and silently overwrite it — reproduced

**Files** — `web/frontend/src/pages/Dashboard.jsx:143–146`, `ui.py:303–310,751–781`, `translation_engine.py:2529–2537`, `db/chapters_repo.py:96–115`.

I saved chapter 1, queued different source without a number, and returned 1 from a fake model. The conflict check was skipped and the old prose was replaced. An invalid or absent model number also falls back to 1. Existing publish state survives, so even “save as draft” can overwrite live prose. The CLI's base conflict handler also always proceeds for numbered inputs (`ui.py:234–245`).

**Fix** — Treat inferred numbers as proposals. Require a free slot or a decision tied to an existing chapter ID and revision. Make creation insert-only and return a conflict on a uniqueness violation. Check the target again at commit, since translation can take minutes. Use the same rule for original chapter creation at `web/api/books.py:847–874`, which currently checks then calls an upsert. Never treat a failed lookup as permission to overwrite.

### 4. Slow saves erase newer recovery drafts — reproduced in React

**Files** — `web/frontend/src/pages/ChapterEditor.jsx:296–314,497–519,683–686,790–793`. Compare `WriteEditor.jsx:315–336`.

I typed “sent”, clicked Save, typed “newer” while the request was pending, and waited for the draft timer. The draft contained “newer”. Once the first response arrived, the textarea still showed “newer”, Save was disabled, and the draft had been deleted. The server received only “sent”. Navigation can now lose the new text without warning.

**Fix** — Capture chapter ID, title and edit generation when sending. Only clear dirty state and the draft when they still match. Serialize shortcut and button saves. Share the protected save behavior with WriteEditor. Both editors also compare a browser epoch against a naive server timestamp for draft recovery. Store the draft's base revision and offer a diff when it diverges.

### 5. Bulk replace and undo can both erase subsequent work — reproduced

**Files** — `db/chapters_repo.py:839–884,903–930`, `web/api/books.py:879–921`, `web/frontend/src/pages/ChapterEditor.jsx:535–560,570–610`.

1. Load “old” in the editor. Replace “old” with “new” via a different client. Replace does not advance `translation_date`. My stale PUT using the previous timestamp returned 200.
2. Undo the original replace. The snapshot restores whole rows by ID without checking what has happened since. My later edit disappeared.
3. Run a book-wide replace that matches only the open chapter. My React test verified there was no server replace request, yet Undo called the book-wide undo endpoint. It can consume an older, unrelated operation. The open chapter's title is also absent from local undo, and the restored body stays unsaved.

**Fix** — Give each applied operation an ID and record before/after revision IDs for each chapter. Apply a single server-side plan including the open chapter and title. Undo only that operation, conditionally, reporting any diverged chapters. As an immediate patch, call server undo only when the corresponding response said `can_undo`, and refuse to restore a row whose post-replace content has changed.

### 6. Failed persistence can still look like success — reproduced with injected failures

**Files** — `translator.py:41`, `db/manager.py:38–42`, `ui.py:620–710,783–830`, `scrape_worker.py:55–58`, `db/queue_repo.py:293–297`, `scrape_sync.py:1304–1348`.

* With a non-strict database manager, a failed chapter save can return `None`. The UI discards pending footnotes, displays results and removes the queue item anyway. I injected that return and observed the removal. The web manager normally raises on write errors, while the CLI uses the non-strict default.
* The scraper also uses that default. I made one enqueue return `None`. Ingest reported zero additions but advanced the book cursor to the failed URL. Ordinary catch-up will start beyond that source.
* By inspection, the single-pass glossary write commits before the chapter, catches any exception, and closes only on success. An error partway through can hold a write transaction open while subsequent writes try to proceed. A later chapter failure can also leave new glossary facts without the chapter.

**Fix** — Reject unsuccessful return values immediately and make the relevant exceptions reach the worker. Save the chapter, accepted glossary changes and queue acknowledgement in a short transaction. Record scraper receipts alongside queue inserts, advance only over accounted-for entries, and retry missing entries without duplicating earlier successes. Key receipts by source entry identity, since chapter numbers and even page URLs can repeat.

### 7. NovelUpdates can submit an automatic release after posting was turned off — reproduced with fake transport

**Files** — `nu_sync.py:420–433,806–842,878–886,969–977,992–1035`, `db/nu_repo.py:317–321`.

I planned an automatic chapter 1 release, changed the book to off and raised its start chapter to 2. The next lane step still submitted `c1` to the fake transport. Planning checks mode, baseline, visibility and holds. Dispatch rechecks publication and series target but misses those other conditions. The global kill switch is separate.

**Fix** — Persist whether the request was manual, automatic or dry-run. Revalidate each automatic chapter immediately before marking it posting, including batch retries. Skip ineligible entries with a reason. Preserve the deliberate manual first-release exception at `nu_sync.py:633–648`.

## Other bugs and reliability gaps

### Queue ownership

| Finding | Evidence and change |
| --- | --- |
| A live claim expires under its worker | **Reproduced.** I aged a live local claim past six hours. The dead-worker sweep correctly left it alone, then the age sweep made the same row claimable again. Every manager initialization runs both sweeps, even while review may wait indefinitely. See `db/core.py:119–130`, `db/queue_repo.py:509–574`. Exempt known live owners immediately. Add renewable leases and require the current claim token on complete or release. |
| CLI failures strand rows | **Reproduced the recovery gap.** `cli.py:476–477` uses the literal owner `cli`. The dead-worker sweep ignores owners without a PID, and `translator.py:99–105` rethrows without releasing. Use the default identity and release in a failure path. Test exceptions and Ctrl+C. |
| Two workers can translate one book out of order | **Reproduced at the database boundary.** Two workers claimed chapters 1 and 2 for the same book before either finished. `web/services/job_manager.py:681–701` coordinates one process. `db/queue_repo.py:390–445` protects individual rows. A concurrent CLI and web run can miss each other's glossary updates. Reserve one book per worker in the database. Keep cross-book concurrency. |
| Empty input stays in processing | **Reproduced.** An empty POST to `/api/queue/add` with a valid book returned 200. The claimed item was still processing after the UI returned. See `web/api/queue_api.py:220–249,1045–1062`, `ui.py:255–260`. Reject blank and post-transform empty content. Mark existing empty rows failed with a visible reason so auto-processing cannot spin. |
| A failed insert-and-shift can still move the current item | **By inspection.** `db/queue_repo.py:115–142` returns −1 or false on errors. `web/services/web_interface.py:796–820` catches exceptions only and ignores the second result. Shift and move in one transaction, check the affected row and update memory only after commit. |

### Editorial correctness

* **Missing first lines, reproduced.** With two ordinary source lines and no heading, the mounted editor showed only the second. `ChapterEditor.jsx:226–229` removes every hash-prefixed line, then slices off the first remaining line. Storage already splits headings in `db/chapters_repo.py:54–70`. Line selection and retranslation then operate on shifted text. Separately, `web/api/public.py:512–529` dropped the opening sentence “Chapter 3 was missing from the manuscript.” The same loose test is in `web/seo_html.py:122–125`. Preserve body lines. Use explicit heading metadata or a single conservative parser with fixtures for prose, real headings, Markdown subheads and bilingual alignment.
* **Empty chapter selection changes the whole book, reproduced.** An API replace with `chapter_numbers=[]` changed both chapters in a two-chapter book. `db/chapters_repo.py:808–824` tests truthiness. Distinguish an omitted filter from an empty selection as `get_chapters_bulk` does at line 332. Reject or no-op on the empty selection. The MCP tool already guards this at `mcp_server/tools/prose.py:118–120`.
* **Regex replacements differ by chapter, reproduced.** Replacing `White (Fox)` with `$1` in “The White Fox” yields “The Fox” in JavaScript and literal “The $1” in Python. `hooks/useSearch.js:247–275` handles the open chapter and `db/chapters_repo.py:757–767` handles the rest. Use one replacement engine for preview and apply. Make replacement syntax visible and reject invalid expressions explicitly.
* **Unicode can shift literal replacements, reproduced.** Replacing “Fox” with “Cat” in “İ Fox” produced “İ FCat”. The lowercase form gains a combining character, so its indices cannot address the original string. See `db/chapters_repo.py:769–783` and `hooks/useSearch.js:254–268`. Match escaped literals on the original text and use a callback for literal replacements. Test dotted I, combining marks and emoji before matches.
* **The confirmation can undercount or omit changes, by inspection.** Search caps returned matches at 200 per chapter and 2,000 total, and does not match titles (`db/chapters_repo.py:616–620,687–740`). The UI counts the clipped examples and selects chapters from those results, then also replaces titles (`hooks/useSearch.js:101–107,156–164`, `ChapterEditor.jsx:564–603`). A title-only hit elsewhere is missed. A frequent match can change many more lines than confirmed. Return exact non-overlapping prose and title totals separately from sample lines. Disable Apply when the preview is stale or loading.
* **Reusing a chapter number inherits the deleted chapter's history, reproduced.** Add a revision, delete chapter 1, then create a different chapter 1. The old revision is listed for the new chapter and passes the restore identity check. See `db/chapters_repo.py:984–1004`, `db/revisions_repo.py:47–68`, `web/api/revisions.py:22–25,41–58`. Retain archived history under the original chapter ID. Audit comments, reports, posting state and other number-based records for the same lifecycle decision before migrating them.

### Provider, reader and distribution

* **Provider negotiation can loop indefinitely, reproduced with a fake client.** In `providers/openai_provider.py:124–142` an older SDK can reject `max_completion_tokens`, then a backend can reject `max_tokens` and demand the first spelling. I stopped the fake at call five. Requests one, three and five were identical. Track attempted parameter sets and raise a compatibility error after each viable spelling has been tried once.
* **Per-call output limits are ignored.** `web/services/automod.py:194–202` requests 120 tokens. The fake OpenAI client received 8,192 with that request. See `providers/openai_provider.py:82–100`. Claude and Gemini similarly use provider configuration at `providers/claude_provider.py:169–173` and `providers/gemini_provider.py:293–294`. Make an omitted limit explicit and bound an explicit request by the configured ceiling. Test outgoing parameters across adapters.
* **Cached navigation can skip new chapters, by inspection.** HTML embeds actual previous and next published numbers (`web/app_factory.py:888–919`). Targeted purging assumes the predecessor is always N−1 and never purges the successor (`db/cdn_repo.py:43–56`, `web/services/cdn_purge.py:125–138`). If 1 and 5 are live and scheduled chapter 3 goes live, neither neighbor gets a chapter tag purge. Purge the true adjacent live chapters. For large changes, purge the book tag.
* **The wheel's console script cannot import its target, reproduced.** `pyproject.toml` declares `translator:main` but the built wheel lacked `translator.py`, `cli.py`, `config.py` and `translation_engine.py`. Its dependencies still name `google-generativeai` while `providers/gemini_provider.py:12–13` imports `google.genai`. Decide whether to support wheel installs. If yes, package the application and its runtime data explicitly and test the installed CLI outside the checkout. Otherwise remove the misleading distribution entry point and document source and Docker as supported installations.

## Small improvements worth doing alongside the fixes

1. **Restore a dependable baseline.** I verified that adding `DROP INDEX IF EXISTS idx_chapters_book_num_pub_title` before `tests/test_publishing.py:283` makes the failing migration test pass in isolation. Migration 42 created that index (`db/migrations.py:1295–1305`). This is a fixture failure. For long-term coverage, start from an actual earlier schema so a new index cannot break historical setup.
2. **Make one clean-checkout check command.** Install declared test dependencies, run `npm ci`, build the frontend, run Vitest, lint and pytest. Add it to pull requests alongside the existing image publishing workflow. `INSTALL.md:154–155` omits pytest-xdist even though `pyproject.toml` requires its flags. The docs and package metadata also disagree on minimum Python. Remove stale test counts from the install guide. Most lint errors are unescaped JSX text, plus missing Node globals in the fuzz test. Review hook dependency warnings individually.
3. **Use existing bulk reads.** The admin batch route at `web/api/books.py:822–828` opens a chapter lookup per requested number. Use `get_chapters_bulk` with source included and preserve the caller's order. For translated-only reader search, avoid fetching and decoding the source column (`db/chapters_repo.py:646–684`). Measure peak memory and latency on a large book before adding a new index.
4. **Make control failures visible.** `Dashboard.jsx:206–212` and `Queue.jsx:134–142` swallow Cancel and Stop errors. Keep the current job visible, show the error, and refresh state. A server acknowledgment should name the run affected.
5. **Unify storage and HTTP shapes at the edges.** Use narrow typed results for chapter summaries, full chapters, queue claims and provider completion. Separate absent, failed and empty results in write paths first. For example, `db/chapters_repo.py:292–294` turns a read error into “missing”, and `web/services/web_interface.py:576–586` proceeds on either. Migrate one caller group at a time.

## Larger features I would prioritize

| Order | Feature | First useful version and acceptance check |
| --- | --- | --- |
| 1 | **A reversible change history for each book** | Extend the existing revision panel to cover translation, replace, MCP, imports, auto-fixes and maintenance scripts. Show affected chapters, changed titles, glossary edits and orphaned footnotes before apply. A user can undo yesterday's rename across 500 chapters, keep today's edits and see a short list of conflicts. |
| 2 | **A recovery inbox for interrupted work** | Persist the source receipt, attempt, approved review, validated chunks and next step. Show exactly why the run stopped and offer retry, resume or discard. Kill a worker after chunk 3 or after saving and verify that recovery neither pays again for validated chunks nor writes a duplicate. |
| 3 | **A continuity and publication review** | Compare original source order, saved chapters and public order. Flag missing entries, implausible length changes, repeated passages, dropped illustrations, unanchored footnotes, changed names and potential untranslated spans. Link each warning to the relevant lines and record intentional exceptions. Support a per-book policy to hold high-risk chapters as drafts while clean chapters keep the existing workflow. |
| 4 | **Glossary impact preview** | On a rename or alias addition, show affected source passages, other entities with overlapping names, translated mentions, notes and footnotes. Refresh the affected chapter-term index automatically. Test that an added alias appears in an older chapter without exposing later notes. |
| 5 | **A translation comparison workbench** | Keep a small, curated set of representative passages by language and difficulty. Compare prompt, model or module changes on identical inputs and chapter-scoped glossary history. Track editorial corrections per 1,000 words, missing paragraphs, name consistency, retries, latency and cost. Start with recorded outputs in CI and make paid comparisons opt-in. |
| 6 | **Release history and reconciliation** | Show which revision is live on the reader, in the latest ebook, on WordPress and in the release queue. Distinguish waiting, stale, blocked and uncertain delivery. After an ambiguous external timeout, reconcile before resending. Include a scheduled-release preview with actual neighbor links and the server time zone. |

For readers, I would add portable bookmarks and reading progress anchored to chapter identity plus a nearby paragraph. The current local progress map uses chapter number and scroll ratio (`Reader.jsx:392–405`). An export/import file would preserve anonymous reading, and stable anchors would survive renumbering, formatting changes and most small edits.

## How I would build T9 from scratch

I would use **one modular application with several process entry points**. An admin API, public reader and worker can deploy independently from the same package and use the same database. The CLI and MCP server would call the same application operations as the web layer. Keep the single-host SQLite deployment while it meets measured write latency and recovery needs. If the frozen MySQL fallback is still required, run its compatibility tests. If that rollback window closes, retire the translation layer in `db_backend.py` before adding another database.

### Model the things that actually change

| Data | Rule |
| --- | --- |
| Source entry and source revision | Preserve the original source, ordered position, source locator, normalized text, transform versions and content hash. Multiple source entries may map to one chapter. Re-importing the same entry is safe. |
| Chapter | Keep the existing immutable row ID. Keep integer chapter numbers and unique numbering within each book. Use numbers for ordering and routes. Foreign keys for revisions and other attached records follow the ID. Preserve deliberate chapter-number boundaries for story chronology. |
| Chapter revision | Store title, prose, source version, summary, provenance, parent and edit operation. An editor save advances a working revision. A separate published revision can stay live while a replacement is reviewed. Preserve automatic publication for books configured that way. |
| Translation run, attempt and prompt | A run has a stable ID, book reservation, input revision, model and prompt fingerprint. Each human question has a unique ID and can be answered once. Reject an answer from a stale tab. |
| Glossary and footnotes | Keep time-aware note history and explicit editorial ownership. Store footnote anchors and bodies once. Render markers from those records and derive search and reader indexes from canonical prose. Preserve the existing Markdown round-trip tests. |
| Publication and downstream jobs | Store a versioned event in the same database transaction as the state change. Workers retry cache invalidation, indexing, artifact builds and delivery with a deduplication key and visible status. |

### Make one chapter commit the core operation

1. Claim a book and queue item briefly in SQLite. Record the expected chapter revision, or an explicit expectation that the target is empty.
2. Run providers and transforms outside the write transaction. Validate ordered source coverage, required markers, entity proposals and prompt responses. Save validated work for recovery. A two-pass run can use a staged glossary overlay for its second pass.
3. On commit, check the claim token, cancellation state and expected revision. Insert a new chapter or conditionally advance the current one. Apply accepted glossary changes, record history, acknowledge the queue item and enqueue downstream work together. Roll back on any mismatch. Offer the result as a candidate when editorial work intervened.
4. Notify the UI after commit. Treat the database as authoritative after reload, and WebSockets as a way to receive updates quickly. Version external artifacts by published revision. Before delivery, check eligibility again. For an external service without idempotency support, preserve unknown outcomes for reconciliation.

No model request, user prompt, ebook conversion or network call should hold an SQLite write transaction. The existing background processes and persistent purge queue give useful starting points for this design.

### A migration path that keeps the system usable

* **First patch series** — Lock in regression tests for cancel, inferred collisions, save failure, delayed saves, bulk undo and release eligibility. Fix each at its current call site. Restore CI. Require a separate explicit action to discard source.
* **Second series** — Introduce an integer content revision alongside existing dates. Route editor save, replace and undo through one transactional operation. Then migrate retranslation, auto-fix, MCP and scripts. Record the caller and affected IDs so any remaining direct writer is easy to find.
* **Third series** — Add durable run IDs, ownership checks and per-book reservations. Move the translation use case out of `UserInterface.run_translation`. Retain the public API through adapters. Test process death, duplicate responses, out-of-order delivery and cancellation at each transition.
* **Fourth series** — Backfill chapter IDs on attached records. Report ambiguous historical rows for review. Introduce working and published revision pointers initialized to today's visible state. Compare old and new reader payloads, feeds and ebook contents on fixtures before switching reads.
* **Then** — Build the recovery and editorial features on the shared history. Split large files along these responsibilities as code moves. File length alone is a poor reason to reorganize a working translation pipeline.

I would measure progress by how often source or edits require manual recovery, whether each published chapter can be traced to its inputs, and how reliably a stopped run can resume. Those tests will remain useful even as providers and prompts change.
