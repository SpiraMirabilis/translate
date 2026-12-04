# Repairing chapter numbering in the queue

This document is a handoff for a session that fixes queued chapters with **gaps or
duplicate numbers**, one book at a time. It describes what was done for book 188 on
2026-12-02 and how to repeat it.

## Why this happens

The scraper numbers each chapter from the `第N章` in its source title, plus the book's
`number_offset`. It never trusts the TOC position, and it queues everything the
source lists, in source order. So an author's numbering mistakes come straight
through:

- a repeated number;
- a block numbered 10 too high;
- a stray old chapter number;
- an unfinished draft left in the TOC.

The scraper records each of these as a **warning** in `book_scrape.warnings`. It
never puts the book on hold, and the numbers are meant to be settled later, by hand.

## 1. Find the books

```
python3 logs/queue_numbering/survey.py
```

This is read-only. For each book with queued rows it lists:

- duplicate numbers, queued against queued and queued against saved;
- gaps from the first queued number upward.

It leaves out retranslation rows, which share a saved chapter's number on purpose.
It counts gaps that lie wholly among saved chapters but doesn't list them, because
they're out of scope here.

On 2026-12-02 it flagged 23 books. **Not every flag is a bug**:

- **The source really skips a number.** Book 185 has no ch127.
- **A volume restarts at 第1章** (book 17).
- **A catch-up re-scraped chapters we already hold.** Book 21 has 197 duplicates
  starting at ch307, right after its last saved chapter. These are probably copies to
  remove, not rows to renumber. Compare the text before deciding.
- **An absurd maximum** points to a single bad heading, not 12,000 missing chapters.
  Book 177 tops out at 14,176.
- Books 177, 178 and 184 were already known to have misnumbered chunks.

Work one book at a time. Ask the user whenever a gap could be genuine.

## 2. Map the book (worked example: book 188)

For a scraped book, the TOC the scraper last read is stored in
`book_scrape.last_toc`, as JSON `{chapterCount, titlesKnown, chapters: [...]}`. Each
entry looks like `{position, number, title, url}`, where `number` is the parsed
`第N章`, or `None` if nothing parsed.

Line up `position` against `number` and find where they part company. Book 188's TOC
had 1,172 entries, and the author's numbering ran to 1,171 (the finale):

| TOC positions | Heading says | True number |
|---|---|---|
| 204–255 | 203–254 (第203章 repeated) | 204–255 |
| 259–291 | 269–301 | 259–291 |
| 292–295 | 301–304 | 292–295 |
| 389 | `第390章 未命名草稿` ("untitled draft") | none: an earlier copy of ch389, removed |
| 529–532 | 258–261 (stray old numbers) | 528–531 |
| everything else | correct (offset by 1 after pos 389) | heading number |

Pos 104 was titled `104章`, with no 第. The scraper parsed it as 104 anyway, and only
the title needed its 第 back. An entry that really is unnumbered is parked in
`book_scrape.unplaced` instead; place it with `scrape_sync.resolve_unplaced`.

The script is `logs/b188/b188_renumber.py`, with the saved TOC in
`logs/b188/b188_toc.json`. Copy it for each new book; only the position → true-number
rule changes. It works like this:

- It builds `fix[(heading number, title text after the heading)] = true number` from
  the TOC. It runs `trad_simp.convert_text` on the TOC title first, because the TOC
  may be Traditional while the queued titles are already Simplified.
- It matches queue rows on the same pair. The **number alone is not enough**, since a
  duplicated number is exactly the problem; the title text tells the two copies apart.
- It skips `processing` rows. It prints any draft-looking row for a manual check.
- With `--apply`, it rewrites `chapter_number` and the `第N章` in the title.

Always dry-run first. The match count must equal the TOC anomaly count (93/93 for
book 188).

**Repeats and drafts: read the text before discarding anything.** Diff the queue
rows' `content`, which is JSON line arrays. Book 188's draft differed from ch389 in
one character (暴喝/爆喝). It was the earlier copy, so it was removed with
`d.remove_from_queue(id)`. If two rows sharing a number have different text, both are
real chapters: renumber, never drop.

## 3. Verify

- Saved and queued chapters together cover 1…max, with no duplicates and no gaps
  that weren't explained in step 1.
- Queued chapter numbers rise in `position` order. **The queue runs in position
  order, not by number.** If renumbering leaves positions out of order, reorder them.
  Remember that `queue.position` is globally UNIQUE, so swap through a temporary value.
- Each title's `第N章` matches its row's number.
- Tidy the titles: book 188 had `第 791章` spacing and （加更）/（二合一） tags. Keep
  （一）/（二） part markers, and keep annotations the book notes say to render, such
  as （大结局） → "(Finale)".
- Conversion and watermarks: no queued line should change under
  `trad_simp.convert_text` when the book has `trad_to_simp` set, and there should be
  no site domains or "最新章节" lines.
- Clear the now-stale warnings with `d.update_book_scrape(book_id, warnings=None)`.
  This is the same as the Source modal's Dismiss button.

## Safety rules

- **Check first that the book isn't translating**, with `translation_status.py` or the
  `t9_translation_status` MCP tool. Never touch `processing` rows.
- **Queued rows only.** If a *saved* chapter has the wrong number, stop and ask the
  user. Saved chapters are renumbered only with
  `DatabaseManager.renumber_chapter(book_id, n, new_n)`
  (`db/chapters_repo.py:928`), never a raw UPDATE, because the chapter number is an
  identity across about 15 columns, plus NU releases, comments and URLs.
- Leave retranslation rows (`retranslation_reason` set) alone.
- Never use decimal or inserted numbers. Chapter numbers are integers.
- No backup is needed for queue-only renumbering. Do keep the script and the TOC
  snapshot under `logs/b<N>/` so the work can be re-run.
- Don't commit. `restart_t9.py` is the user's to run; this work needs no restart.

## Book 188 outcome

- 93 rows renumbered and the draft row removed.
- Ch1–1171 complete: 1–100 saved, 101–1171 queued in order.
- Six titles tidied. All rows Simplified, no watermarks, warnings cleared.
- Recorded in `NewBookWorkup.md` (the book 188 row).
