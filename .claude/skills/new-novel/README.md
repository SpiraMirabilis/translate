# Reusable novel workup tools

Run from the repository root. Every command accepts `--help`. Examples use shell variables for the helper directory and the book ID.

```sh
tools=.claude/skills/new-novel
bid=222
python3 "$tools/book_state.py" "$bid" --init
python3 "$tools/queue_audit.py" "$bid"
python3 "$tools/skim.py" "$bid" '年龄|岁|【姓名' --context 1 --limit 10
python3 "$tools/cover_upload.py" "$bid" cover-v1.png
python3 "$tools/save_marketing.py" "$bid"
python3 "$tools/apply_notes.py" "$bid" --notifications on
python3 "$tools/verify_book.py" "$bid" --cover cover-v1.png
```

These examples inspect the book and write local reports. To make an approved database or API change, repeat the relevant preview with `--apply`. Approval of the actual cover artwork authorizes automatic upload of that version unless the user opts out. Prompt approval alone does not. Replacing an existing cover, starting translation, or making a destructive repair requires authorization for that action. Keep the book private and translation off during an ordinary workup.

## Book files and identity

`workup.py` supplies shared paths, database access and identity checks. `book_state.py BID --init` records the current ID, title, source title and author in `logs/b<BID>/identity.json`. Check them against the intended book before relying on this file. A mismatch stops the command. Review any intentional metadata change before updating the file. Without a manifest, write commands accept `--expect-title 'Exact English title'`.

File arguments are relative to that book directory or absolute. Use a separate directory for each book. Keep versioned artwork and prompts. The audit, search, comparison, cleanup and preview commands refresh their named reports, so copy any snapshots you want to retain first.

| Task | Command and behavior |
|---|---|
| Check duplicates before creation | `find_book.py TITLE [VARIANT ...] --url URL` checks translated and source titles, original links, primary mirrors and confirmed alternates. Repeat `--url`. A match exits 1. Add `--search --author NAME` to search mirrors if unmatched. |
| Inspect and import | `book_page.py MIRROR`, `create_book.py --help`, `wait_for_chapters.py BID` and `wait_for_chapters.py BID --until-idle --hours 10` cover research, private creation and monitoring. Publisher links belong only in `--original-url`. |
| Inspect state | `book_state.py BID --tasks 10 --unplaced` includes full pending post text, module settings, queue states, saved count, cursor, hold and task details. |
| Inspect chapters | `queue_audit.py BID --opening 4` writes `opening-1.txt` through `opening-4.txt`, `toc.json`, `queue.json`, `snapshot.json` and `audit.json`. `skim.py BID [REGEX] --start 1 --end 50` searches the saved snapshot by one-based reading position. |
| Upload a cover | `cover_upload.py BID cover-v2.png` detects the true image type and size. Use `--replace` for an approved replacement. It checks the API and DB identity before posting and verifies original bytes and all configured local WebP derivatives. An identical local original skips the POST. |
| Validate and save marketing | Run `check_tags.py "genre, tag, …"` first. `save_marketing.py BID` reads `blurb.txt` (paragraphs only) and `tags.txt` (comma or newline separated), resolves aliases, rejects unknown, retired or missing protagonist tags and stores genres first. `short.txt` stays local. Use `--replace` to revise existing values. |
| Apply notes | `apply_notes.py BID` reads `b<BID>_notes.txt`, checks both titles, author, Simplified script and categories, and preserves the current prompt prefix. Use `--genre ID` to seed a missing template, `--notes FILE` to preview a draft, and `--replace` to revise custom notes. `--notifications on` or `off` updates only that module toggle. `--footnote-cap 1000` is the historical preset. Omitted options keep current settings. |
| Verify saved work | `verify_book.py BID --cover FILE --original-url URL --source-url MIRROR` compares the approved files and supplied links with live metadata. Repeat `--source-url` in priority order. It reports visibility, conversion, modules and footnotes. |
| Search and compare mirrors | `source_tools.py BID search [VARIANT ...] [--author NAME]` writes `search.json`. `source_tools.py BID compare MIRROR` writes `alternate.json` with title alignment differences and one-based ranges. |
| Capture a missing range | `source_tools.py BID capture MIRROR POSITION --count COUNT` checks all returned URLs against that TOC. `source_tools.py BID prepare FILE --first NUMBER --after-id QID` runs the book's source transforms and creates `range.json`. Inspect headings, inserted banners, boundaries and overlap before using this as an operations file. |
| Compare raw text | After an audit, run `compare_raw.py BID`. It checks stored batch receipts and export order, reapplies the current source transforms, ignores whitespace, and records first mismatches per chapter in `raw-diff.json`. Reuse cached exports with `--offline`. This still reads task receipts from the DB. |
| Prepare cleanup | `queue_clean.py BID --strip-prefix --replace OLD NEW` creates `cleanup.json`. Repeat literal replacements as needed. A book-specific `--rules FILE` accepts a JSON array of `[regex, replacement]` pairs applied to each line in order. `--trailing-junk` previews the TWKAN stripper. Inspect every change, especially emoji, punctuation and proper names. This leaves ingest settings alone. |

Older folders can supply `--blurb blurb-v1.txt --tags tags-v1.txt` to both marketing and verification. The tag reader also understands a JSON array or a successful earlier `check_tags.py` report. For a confirmed spelling that the Simplified converter would damage, pass `--keep-term NAME` to notes and verification. This only excludes that spelling from validation.

## Checking a download

The audit reads saved chapters by number and then queue rows by position, excluding retranslations from the combined snapshot. It reports gaps, repeated numbers, TOC slips, short and duplicate bodies, repeated titles, embedded headings, script changes and suspicious tails. Read repeated titles in context. The scraper records each batch's added URLs as a sorted set. The audit reconstructs candidate order within each batch from the TOC, then compares headings and numbers with the current offset. Only the raw comparison checks the actual export order and receipts. A newly landed batch requires a fresh audit.

`--strict` exits nonzero on unresolved coverage, ordering, conversion, scrape or structural problems. Review the advisory fields too. Interior saved chapters, hand-imported ranges, changed mirrors, reused URLs, intentionally corrected numbering and skipped posts can require manual reconciliation. A clean raw comparison checks only captured chapters. Compare coverage against the entire TOC.

## Queue repair

`queue_repair.py BID --markers` previews removal of known posting suffixes. Use `--operations FILE` for explicit changes. Use `--sequential` only after checking that the saved chapters form a continuous prefix and each remaining row represents exactly one chapter in reading order. It numbers the resulting rows after that prefix and updates Chinese headings.

Operations form a JSON array. Identify rows by queue ID from `snapshot.json`, since chapter numbers may repeat. Operations run in file order. For example, this plan changes one exact string and corrects a number.

```json
[
  {"op":"replace","id":501,"old":"边聊著作坊","new":"边聊着作坊","count":1},
  {"op":"renumber","id":502,"number":107}
]
```

| Operation | Fields in addition to `op` and `id` |
|---|---|
| `replace` | Literal `old`, `new`, expected total `count` (default 1) |
| `line` | Zero-based line `index`, exact `old` and replacement `new` |
| `rename` | Exact `old` and new `title` |
| `renumber` | Positive integer `number` |
| `move` | One-based destination `position` within this book's waiting rows |
| `drop` | Exact `title` of the verified duplicate or nonstory row |
| `insert` | New `number`, `title`, mirror chapter `url`, processed `lines` array. Inserts after the given row. |
| `range` | `chapters` array of insert payloads in source order |
| `split` | Exact standalone `heading` occurring once in the original body, new `number`, `title` and `url` |

Inspect `repair-preview.json`. Obtain approval for moves and drops before repeating the same options with `--apply --reviewed DIGEST`. The digest binds the plan to the book and current rows. A changed queue requires a new preview. The helper checks the translation API and scraper, saves a local backup, rechecks rows inside a transaction, uses temporary positions for moves, and verifies the result before commit. It refuses processing rows and retranslations. Saved chapters stay untouched. Rerun the audit afterward.

### Parked posts and cursor

Run `scrape_review.py BID discard ITEM_ID`, `queue ITEM_ID NUMBER`, or `append ITEM_ID NUMBER` with the same command prefix. Queueing places an entry at the tail. Check placement before translating. Appending requires a waiting target. Use `scrape_review.py BID cursor TOC_POSITION CHAPTER_NUMBER [--clear-warnings]` only after verifying the mapping and resolving parked posts. For approved writes put `--apply --reviewed DIGEST` **before** the subcommand. Re-linking may set the scraper's cursor verification flag.

### Translation runs

Only on explicit request, `translation_control.py BID pause --job JOB_ID` records the bounded run and requests a stop after the current chapter. Wait for idle. `translation_control.py BID resume --job JOB_ID` checks the remaining sequence and restores the saved options. Both require `--apply` to send a control request. Use the existing `translation_status.py -b BID` for inspection.

The older book folders retain their original scripts and evidence. One-off identity swaps, modifications to published chapters and site-specific interpretation still require project-specific review. See [NewBookWorkup.md](../../../NewBookWorkup.md) and [QueueNumberingRepair.md](../../../QueueNumberingRepair.md).

Run `python3 -m pytest -o addopts= -q tests/test_new_novel_helpers.py` for the isolated tests.
