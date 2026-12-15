# Managing a large library

## Finding a term

Open **Entities** to see a directory with the size of each glossary. Type a title or ID, press Enter to open the first match, or return to one of the recent books. Choose **Global** for shared terms. **Search all books** waits for a query before loading matches. The Book column names the owner, includes the ID and opens that glossary with the current search intact.

The server pages results in groups of 50. Search includes source, translation and notes. An origin filter accepts a chapter, a range such as `5-15`, or a comparison such as `>=20`. Select-all applies to the current page. JSON export includes every match in the selected book or global glossary. Keep the URL to return to the same search and page.

Use the sparkle button beside a translation to ask the advice model for alternatives. **Submit** gives three suggestions by default. You can also describe what should change or ask for a different number. For example, “Give me five English equivalents for this rank and keep the surname.”

The model sees the current note, including unsaved edits. You can take a translation alone, take it with a revised note, or accept a separate note suggestion for the current translation. Review the fields before saving. Saving a changed book translation opens the usual chapter propagation choices.

With **Research tools** enabled, supported CLI providers can consult the book’s read-only MCP tools through the later of the entity’s origin and last recorded chapter. Live translation reviews use the current chapter and the run’s advice model. Global entries and requests without a known chapter use the supplied context alone.

In a book's entity editor, **Preview glossary impact** scans the stored chapters and shows matching passages, potentially overlapping names, notes and footnotes. Type a source alias and preview it before adding it. Alias changes take effect immediately, even if you later cancel the editor. The term keeps one identity and the chapter index is refreshed for that term. The historical reader still uses the note available at that chapter.

## Book studio

Recovery and Continuity open across the whole library. Select a book for history, comparisons and releases.

### History

Each grouped operation shows chapter, glossary and footnote counts. Review it before restoring. If someone changed one of the fields an operation would restore, that row is skipped and listed as a conflict. Other fields keep their current values. Review publication changes and footnote warnings carefully. Restoring makes a new history entry.

SQLite migration 45 starts recording book-scoped inserts and edits when installed. It does not reconstruct past activity. A normal chapter save groups its transactional glossary changes with the chapter. Book-wide replacement and glossary substitution each group their own writes. Separate operations such as accepting a glossary edit and then propagating it have separate entries. Updates outside a named operation appear individually, including direct maintenance and MCP writes. Newly created records are retained. Deletions, chapter renumbering, global terms and alias changes are outside this undo mechanism. The editor's existing revision panel remains available.

### Recovery

The web translator records source lines, settings, attempt, stage, review choices and completed chunks. Only interrupted attempts appear. On this single-host installation the inbox checks whether the owning worker process is still alive.

- **Resume** reuses matching approved work. A chunk must still match the source, prompt, mode and model. An interrupted provider call with no valid saved response can be billed again.
- **Retry** starts a fresh attempt and can incur the full cost again.
- **Discard** removes the saved receipt. A queued chapter remains in the queue. Discarding a direct paste removes the recovery copy of its source.

A successful save retires the receipt in the same database transaction. Restoring an interrupted queue item processes that item only. Recovery does not automatically restart a batch or roll back glossary edits already committed during a two-pass review.

### Continuity

With **All books** selected, Continuity checks the ten most recently translated or edited chapters, including drafts. **Older** and **Newer** page through the library in groups of ten. Click a chapter number to edit it or a book title to filter by that book. Exceptions apply only to the book containing the flag.

Select a book to check the saved and published sequences and the latest scraped table of contents when available. Source ordering depends on recognizable chapter numbers. Review scans 40 chapters at a time. It flags unusual paragraph counts, missing illustrations and footnote anchors, repeated passages, possible untranslated text and inconsistent character names. A warning links into the chapter editor. Record a reason to mark it intentional. Content changes can invalidate exceptions.

**Hold high-risk translations and imports as drafts** is off by default for each book. Enabling it can withdraw an already public chapter when a replacement fails a high-risk check. Inspect the warning and publish manually when satisfied. These are heuristics. A clean result does not establish that the translation is correct.

### Compare

Freeze source lines, a reference, prompt and relevant glossary entries for a passage. The glossary uses origin chapters and available note history through the previous chapter. Group examples by language and difficulty. Enter a variant label and paste recorded output to compare without sending anything to a model. A live comparison requires a model and explicit confirmation. The provider receives the passage, prompt and frozen glossary.

Scores estimate word edits per 1,000 reference words, line deficit and exact matches for expected names. They cannot judge literary quality. Record costs, retries and latency when available. Missing provider measurements stay unknown. To compare module changes, record the output from each configuration against the same input.

**Chapter trials** (`web/services/chapter_comparison.py`) translate one stored or queued chapter with several models from a glossary and notes frozen at chapter n−1, without research tools, then have each judge (`claudecode:fable`, `codex:gpt-6.3-astra`) grade each translation blind. A judge receives what the translator's prompt carried: the glossary selected by `entities_inside_text` (`exact` and `similar`, plus `referenced` for prior entries the candidate re-proposed or updated), the book-specific notes and the recent chapter summaries. An MCP-capable judge also gets the read-only research tools when the book's Research tools module is on. The tools are scoped to chapter **n−1**, not n, because the server lets a session read its own boundary chapter. For a stored chapter, that is the existing translation plus entries first recorded there.

### Releases

Review the reader publication time and neighbors, the stamped EPUB manifest, the last saved WordPress hash and the NovelUpdates release state. The preview uses server local time. For a scheduled chapter it accounts for other chapters that will be public by that time. Recent events show local state changes and ebook builds. Hashes describe the evidence T9 saved. A manual change on a remote site or an old cached edge response can differ. EPUBs built before migration have unknown content until rebuilt.

After an ambiguous NovelUpdates submission, check the remote site. **Verified live** records confirmation. **Verified missing** schedules a forced resend. Resolve every uncertain chapter of a batch. A timeout alone is insufficient evidence to repost.

## Reader activity and backups

**Reader Stats** opens with aggregate counts, an activity chart, the last stored event and a searchable ranking. Select a book to see chapter counts. Open IP activity for per-address chapter ranges and downloads. Network enrichment runs on demand and can contact a third-party service. The chart displays local browser time. The server stores activity timestamps in UTC.

A public reader sends a separate POST after three continuous visible seconds on a rendered chapter. Prefetches, rapid skips, identified crawlers and admin preview reads do not count. Cached reads can count. Repeated reads of the same chapter are suppressed for 30 minutes in the reader tab and by address in each server worker. A shared IP can represent many people and one person may use several IPs. Blocked requests and abrupt worker exits can lose events. Buffered writes normally flush every five seconds. Book detail visits affect only the lifetime book counter.

Readers can open **Bookmarks** to save a position or export all progress and bookmarks as JSON. Files include short paragraph excerpts and stay on the device. Import merges bookmarks and replaces progress for books in the file. Use backups with the same library. Chapter IDs survive renumbering. A nearby paragraph anchors the position across many formatting changes, with scroll ratio as fallback.

## Installation and storage

Build the web client and run `./scripts/check` in a development checkout. The new studio requires SQLite. Before upgrading a live installation, take a consistent database backup, check available disk space and coordinate the admin, reader and worker versions. The application applies migration 45 at initialization. History includes before and after text, and recovery and comparison data can include unpublished material. Protect backups accordingly. History and comparison data have no automatic retention limit. Monitor database growth, especially for large imports and frequent autosaves. No build, test or CI command deploys this change.
