---
name: new-novel
description: "Use when Michael names a Chinese/Korean web novel to add to the boondollars.com pipeline (a title or a source link), or pastes 'For #NNN:' with BOOK-SPECIFIC NOTES. Covers research, title and pen name, creating the book with scraping, reading the first chapters, the cover prompt, blurb and NU tags, the book-specific notes and categories, and the queue checks."
---

# New novel: from a title to a book ready to translate

The whole workup runs here. Upload the selected cover automatically after artwork approval.

`NewBookWorkup.md` (repo root) is the reference for the database side: the helper
snippets, trad→simp and the 乾/著 traps, queue checks, house form for the notes,
apply code, the report, and the per-book status table. Read it in full before
step 4. This file says *what happens in what order*; that one says *how*.

Helpers live next to this file (run from `/home/mdm/t9`):

| Script | Does |
|---|---|
| `book_page.py URL` | Source page through the scraper: og:novel title, author, status, category, blurb |
| `create_book.py … [--apply]` | Creates the book like the admin form: private, genre preset, trad flag, source URL, scrape mode `queue`, forced TOC check. Dry run first. |
| `wait_for_chapters.py BID [--min 50]` | Run in the background; exits when the first chunk is queued (or on a hold/failure) |
| `wait_for_chapters.py BID --until-idle --hours 10` | Same, but waits for the **whole** download: exits once the book has no open scrape task (step 9) |
| `check_tags.py "a, b, …"` | Validates tags against NU + `tag_vocab.json`, folds aliases, prints the list to store |

Use the [shared helper guide](README.md) for the remaining steps. Start with
`book_state.py BID --init` after matching the book. Reuse `queue_audit.py`, `skim.py`,
`save_marketing.py`, `apply_notes.py` and `verify_book.py` instead of writing scripts in
each book directory. Use `cover_upload.py` for approved artwork (step 5).
Preview queue changes with `queue_repair.py` and wait for approval of moves and drops.

## Entry points

- **A novel is named** (Chinese title, often Traditional, and/or a source link): start at step 1.
- **`For #NNN:` with a notes block**: the book already exists. Do NewBookWorkup.md §1–9
  (steps 4 and 7 here). **First check that book NNN's title and original title match
  the notes.** On 2026-12-06 "#170" was a typo for 190, and 170 was a live book with
  its own notes. On a mismatch, find the right book (search `source_title` and `title`),
  say which you used, and never write to the mismatched one.
- **A step on its own** ("just the blurb", "redo the cover prompt"): do that step.
  The user may reorder, skip, or shelve a novel after research; follow their lead.

## Working style

Lead with the answer; be concise; always mark one option as recommended, with a
one-clause reason. The user is an experienced developer and genre reader, so don't
explain web-novel basics. Each step's deliverable is approved before moving on,
except where this file says to proceed (creating the book after the title is chosen,
starting the scrape).

## Original publication and scraper sources

For full workups and existing-book metadata checks, identify the publisher's canonical novel page (e.g. `https://www.qidian.com/book/<id>/` or `https://fanqienovel.com/page/<id>`). Use the user's link, indexed search results or catalog references. Verify the original title, author and protagonist, remove tracking parameters and check `books.original_url` for an existing match with `scrape_sync.url_key`. If uncertain, leave it unset and report the gap. Preserve an existing verified link.

- `books.original_url` is the reader-facing Book Detail link. Supply it once with `--original-url`. For an existing book use `d.update_book(BID, original_url=url)` alone. Never scrape the publisher, pass its URL to `book_page.py`, or include it in `source_url`, `source_urls`, `book_sources`, TOC or gap checks.
- Use `--source-url` only for verified mirrors, primary first. If given only a publisher page, look for a matching mirror. For manual import without a mirror, omit `--source-url` and use `--mode off`. Skip scraper waits in that case.
- Verify the original and all mirrors separately in the dry run and with `get_book` after saving. Report the publisher link and scraper sources separately.

## 1. Research

- `WebSearch` with `mode: "extended"`; retry with Simplified characters if given Traditional.
- If there's a mirror link on a supported site (`logs/scraper_sites.json`), run
  `book_page.py URL` in the background. It goes in at priority 1000, ahead of every
  queued job, so it waits only for the job already running (one chunk at most), and
  it returns author, status and blurb straight from the page.
  twkan blocks web fetching; this goes through the scraper instead.
- **Already ours?** Search `books` for the original title (both scripts) and the URL.
  If found, say so and stop.
- Identify the author, platform (Qidian, Fanqie, QQ Reading/Chuangshi, Faloo, Jinjiang…),
  status, length (characters + chapters), last update, source tags, blurb and protagonist.
  Skim chapter lists for the arc.
- **Disambiguate**: system/simulator titles are often shared by several books. Match
  author/protagonist to the link and say which you matched.
- **Licensed English edition** or adaptations: verify before asserting. An abandoned
  partial fan translation is not a license. Flag it; the user decides.
- Red flags: very long (2,000+ ch), stalled, heavy third-party IP, crude content, minors
  in sexual/romantic framings. Unsupported source site = no scraping (say so).

Deliver: header with the Chinese title; author, platform, status/length, tags; a
**paraphrased** synopsis (never paste long blurb text); flags; **5 English title
options** and **3 pen-name options**, each with a recommendation.

- Titles: keep genre anchors ("1836:", "Tokyo:") and the original's hook/joke; offer at
  least one trademark-free option when the original names an IP; flag loaded English
  equivalents (天父 = "Heavenly Father" reads Christian vs "Sky Father").
- Pen names: translate the meaning naturally and briefly (小颗栗子 → Little Chestnut;
  顺序 → In Order); drop filler like 是个; for crude pen names explain the joke briefly
  and offer toned-down versions plus pinyin.

## 2. The user chooses

Use exactly what they chose, including punctuation and articles. The author field is
`English Pen Name (中文笔名)`.

## 3. Create the book and start the scrape

Proceed without asking once the title and pen name are chosen.

1. **Traditional or Simplified?** twkan, jpxs123, ixdzs.tw and novel543 serve Traditional.
   ixdzs8.com served Simplified. Anything else: look at the page text from step 1.
2. Run `create_book.py --title … --author … --source-title … --original-url … --source-url … --trad yes|no`
   (repeat `--source-url` for other sites carrying the book: the first is the primary,
   the rest are alternates the gap checker takes missing or placeholder chapters from),
   read the dry run (it flags title/URL/original-title collisions and unsupported
   sites), then add `--apply`. The book is **private**. Scrape mode is `queue`, which
   never translates, and the whole book downloads in 50-chapter chunks.
   - Korean/Japanese/Russian: `--genre korean_web_novel` etc. (ids in `genres.json`).
   - No supported source: the script creates the book without scraping; say how
     chapters will get in (EPUB/upload) and continue with step 4 once they're queued.
3. Start `wait_for_chapters.py BID` with `run_in_background` and tell the user the
   chapters are on their way (usually 5–15 minutes, longer if the lane is busy). Don't
   poll; the notification arrives when the chunk is in. A
   `POST /toc: HTTP 400: unsupported url` means the URL shape is wrong
   (NewBookWorkup.md §2).

## 4. First chapters

When the waiter exits (READY; on HOLD/FAILED, investigate per NewBookWorkup.md §2):

1. **Queue checks** (NewBookWorkup.md §3–4): conversion actually happened (count
   Traditional marker characters), order and gaps, merged chapters, misnumbering
   against the stored TOC (`book_scrape.last_toc`; for gaps/duplicates see
   `QueueNumberingRepair.md`), watermarks, title markers. Fix what's there. Map the
   TOC's numbering slips now (heading number vs position); the rows are renumbered
   in step 9, once the whole book is in.
2. **Read chapters 1–4 in full** from the queue (`content` is a JSON line array); confirm
   it's the researched book. Then skim the rest of the chunk with the name/term
   counting in NewBookWorkup.md §5.
3. Extract the protagonist's name, age, appearance and situation; the key cast with
   genders (他/她); setting; the system/cheat and its **exact panel formats**; tone; terms.
4. **Always check ages** of the protagonist and love interests. Ages drive the cover and
   the content-handling section. Kobold-style cases count too: an age stated in species
   terms ("a teen of a 20-year life span") is still a stated age; record it as written.
5. Note what the cover needs: the protagonist's look, age, clothing and gear as the text
   gives them, companions, the setting, the system UI if any.
6. Flag content concerns briefly (minors in sexual/romantic/body-focused contexts,
   sexual violence, slurs/ethnic generalizations, crude humor, gore) and say how the
   notes will handle them.
7. Preview what the notes will cover, then go on to the cover prompt.

## 5. Cover art prompt

Built from what chapters 1–4 showed (step 4), not from the blurb alone: the
protagonist's real age, look and gear, the actual setting and companions. One fenced
code block with the full prompt plus 1–2 lines of advice (e.g. which element
to cut first if crowded). Structure:

1. `Portrait book cover, 2:3 aspect ratio,` + art style + palette
2. Central figure: an **original** character: age, look, clothing, pose, expression
3. Supporting elements (companions, items, system UI with "no readable text")
4. Background/setting
5. Mood line
6. Typography: top = English title (caps); beneath = Chinese title in Simplified; bottom center = `Pen Name (中文笔名)`
7. Exclusions: "Original characters only…; No other text, no logos, no watermarks."

Rules:
- Never depict copyrighted characters, logos or iconic designs; for fanfic evoke the
  atmosphere only and spell out specific exclusions (Naruto: forehead protectors,
  village symbols, Kage hats, clan crests, Sharingan/Byakugan, cloud cloaks, tailed
  beasts; Cyberpunk: Samurai jacket, Arasaka/Militech logos, Night City landmarks;
  Warhammer: Space Marines, power armor, aquila; Marvel/DC: costumes, emblems,
  arc-reactor chest glow; Zelda: Link, Triforce, Master Sword, Hyrule).
- No likeness of real people.
- Minors: wholesome, fully clothed, never posed romantically or suggestively.
- Chinese/seal characters inside the art often render badly; say they can be dropped.
- ChatGPT image gen is better at creative interpretation; Grok at literal prompt-following
  and sometimes text. Mention only if relevant.

For a full workup, show the generated or supplied image and wait for approval of
the artwork and step 4 findings before the blurb. Save the selected image under
`logs/b<N>/` with a versioned filename. Approval of the actual artwork authorizes
automatic upload of that version unless the user opts out. Prompt approval alone
does not. Preview `python3 .claude/skills/new-novel/cover_upload.py BID cover-vN.png`
with the actual filename, then repeat with `--apply` without asking again. Use
`--replace` only for an approved replacement of the existing cover.

## 6. Blurb, genres and tags

**Blurb:** 5–9 short, evocative back-cover paragraphs ending on a hook, then a "**Short
version:**" of 1–2 sentences. Paraphrase only. No sexual content involving minors; keep
crude elements implied. Show it in chat with the bold title and `*by Pen Name*` on top.

**Genres/tags:** only NU names (`logs/nu_vocabulary.json`, cached locally; no fetch
needed) or the house tags in `tag_vocab.json`.
- Genres from NU's genre list; genres are not tags ("Harem", "School Life", "Martial Arts"
  never go in the tag list).
- ~20 tags (±4); always `male protagonist` or `female protagonist`.
- Known traps: Poverty → `poor protagonist`; Fame → `famous protagonist`; Fake Romance →
  `pretend lovers`; Video Games → `gamers`; Regression/Store System/Lord don't exist.
- Useful real tags: `chat rooms`, `unlimited flow`, `world hopping`, `previous life talent`,
  `cautious protagonist`, `multiple timelines`, `precognition`, `lost civilizations`,
  `non-humanoid protagonist`, `reincarnated as a monster`, `based on a video game`,
  `crossover`, `fanfiction`, `livestreaming`.
- Mark spoiler tags so the user can drop them.
- Run `check_tags.py` on the list before showing it; fix anything UNKNOWN.

On approval, store them:
```python
d.update_book(BID, description=blurb_paragraphs)  # paragraphs only: no title, byline or short version
d.set_book_tags(BID, tags)                         # the lowercase list check_tags.py printed, genres first
```

## 7. Book-specific notes and categories

Write the notes to `logs/b<N>/b<N>_notes.txt`, in house form (NewBookWorkup.md §6), and
apply them with the code in §7 (genre prompt + notes, categories with gender on
`characters` only, verify with `book_notes`). Re-apply after every edit. In chat, give a
3–6 bullet summary of the key calls instead of the file; the user can read the file or
the admin prompt view.

Structure (the pipeline expects the header, the ENTITY CATEGORIES section, and the
Lastly line):

```
BOOK-SPECIFIC NOTES:
Title: English Title (中文书名)
Author: Pen Name (中文笔名)

## General Setting, Premise, and Narrative Tone
## Protagonist / Main Characters
## Content Handling            (when needed)
## System / Cheat format       (exact layouts in fenced blocks)
## World terms                 (Chinese → **English** glossaries)
## Borrowed works / canon names policy   (when relevant)
## Formatting (and Source Artifacts)

ENTITY CATEGORIES:

- **category name:** what goes in it.

**Lastly:** Include an entity if it is likely to recur, or if its exact identity, rank, or significance matters. **Err on the side of inclusion,** especially for [book-specific examples].
```

What goes in:
- **Tone:** genre, premise, setting, status, the comic/dramatic engine; how to render
  slang, classical phrasing, author asides. Profanity at equivalent force, not sanitized.
  Don't merge short dramatic one-line paragraphs. Chapter-title pattern if the book has one.
- **Characters:** pinyin names (Hepburn surname-first for Japanese settings; official
  English canon names for fanfic) with Chinese in parentheses; age, role, personality,
  **pronouns from the text**, forms of address; first chapter; name collisions (Michel vs
  Michael); name splits the author never reconciled ("render as written, don't merge").
- **Content handling:**
  - Minors: state their ages. Romance stays at the source's innocence level, never
    heightened; physical descriptions of minors brief and neutral; crude euphemisms at the
    source's level. Any sexual content involving someone under 18: don't render the
    sexual detail; translate the non-sexual content and flag the chapter for human
    review. For multi-life/simulation books, go by the age stated in the text.
  - Sexual violence/harassment: accurate and plain, neither softened nor sensationalized.
  - Slurs/ethnic generalizations: faithful as voice; don't soften, don't amplify.
  - Violence/gore/torture: as written.
  - Harem with canon characters: adults only; never describe canon love interests as
    childlike in romantic/sexual contexts.
- **System panels:** exact layouts in fenced blocks with English labels; preserve 【】 and
  line breaks; preserve odd orderings (don't "fix" White < Blue < Green < Purple < Gold);
  specify tense/person for logs.
- **Markdown module:** if the book features a system, or the chapters you read lean
  heavily on bracketed notifications (【…】 / [...] panels, prompts, quest and reward
  lines), enable the `markdown_notifications` module for the book so those blocks
  render as tables. It is off unless switched on per book:
  `d.update_book(BID, modules={**(d.get_book(BID).get('modules') or {}), 'markdown_notifications': True})`
  (or book Actions → Modules in the admin UI). Do it now, before anything is
  translated. A book with only the odd bracketed aside doesn't need it. Say in the
  summary whether you turned it on.
- **Historical novels: no footnote cap.** If the book is set in a real historical
  period, with real dynasties, courts, offices and people (palace/court dramas,
  alt-history, transmigration into a real reign; e.g. #93 *Wanli*, #201 *My Father Is
  Yongzheng*), lift the per-chapter auto-apply cap on the `footnote_scan` module.
  The default places at most 4 per chapter and leaves the rest pending, and these
  books want far more: B201's first chapter needed nearly every candidate placed.
  0 means "place none", so "uncapped" is a large number. Do it now, before anything is
  translated, and carry the module's other settings over (a write replaces the whole
  set):
  ```python
  from config import TranslationConfig; from db import DatabaseManager; from logger import Logger
  from modules import apply_module_settings_change
  import footnote_scan_core as f
  c = TranslationConfig(); lg = Logger(c); d = DatabaseManager(c, lg)
  s = dict(d.get_module_settings(BID, f.SCAN_MODULE_ID) or {})
  s[f.AUTO_APPLY_MAX_SETTING] = 1000
  apply_module_settings_change(d, d.get_book(book_id=BID), f.SCAN_MODULE_ID, s, c, lg)
  print(f.auto_apply_settings(d, BID))   # (True, 1000)
  ```
  (or book Actions → Modules → Footnote scan → "Auto-apply: max footnotes per
  chapter"). When curating these books later, don't hold them to the 0–4 per chapter
  density guideline either. Say in the summary that you lifted the cap.
- **Glossaries:** `Chinese → **English**` with brief glosses. Fanfic: official English canon
  names are mandatory (map back from the Chinese localization; mark uncertain ones
  "verify"). Parody names stay in-world; never swap in real companies. Real people,
  places and works use their standard English names. Mark footnote candidates (memes,
  real incidents, cultural references). Single-character terms go in the notes, not the
  entity DB.
- **Borrowed works ("copy future works" novels):** public-domain works: align with the
  original English where the Chinese tracks it, adjusted for the author's changes;
  follow the Chinese where it departs. Copyrighted works: translate the Chinese fresh;
  never reproduce or approximate published English. Unsure: translate fresh. In-world
  they are the protagonist's works.
- **Formatting:** the source-script line from NewBookWorkup.md §6 ("served in Traditional
  Chinese and converted to Simplified before translation", or the Simplified variant);
  bracket conventions (「」『』【】《》“”); scene breaks; chat formats; remove captions
  for missing images, pinyin glosses like 冗（rong）余, front-matter headers like
  【完结+番外】, duplicate blurbs and author leave notices; keep genuine Author's Notes as
  a marked end-of-chapter block; unit/currency conversions (1万 = 10,000; 两 → taels).
  Always include "Preserve all numbers exactly" and "The rolling entity glossary is
  authoritative. Do not silently resolve inconsistencies" (except explicitly noted typos).
  **No ad-stripping instructions**: the pipeline strips ads. The one exception is the
  single "drop any site banner that slips through; never translate it" line that
  NewBookWorkup.md §6 adds for twkan books and books where markers were found.
- **Entity categories:** tailored to the book; lowercase names with spaces, never
  snake_case. **At least 10 categories.** Base (8): characters, titles and ranks, places, organizations, items,
  currencies and measurements, events, texts. `texts` always reads: "All named media and
  creative works … Preserve official titles and established translations, and apply the
  pipeline's formatting conventions for named media." Add book-specific ones (system
  terms, realms, talents, cyberware, chat-group members, worlds, species, simulation
  runs…). One home per overlapping item, with a pointer sentence in the other category.
  Put continuity rules here when the premise demands it (simulated deaths aren't real
  deaths; tag events by run).

## 8. Finish

1. Re-read the book (`get_book`): title, author, original title, original_url, source_urls, trad flag, description,
   tags. Tell the user about anything that reverted (a Books-form save from a stale page
   reverts fields; it happened to 177 and 188).
2. Verify the approved cover's book identity, `cover_image`, original bytes and all WebP sizes. Report any unresolved failure.
3. **Public only on the user's word**: `d.update_book(BID, is_public=True)`. A private
   book never shows in the Library, and the NU lane holds it (`not_public`).
4. Add the book's row to the status table in NewBookWorkup.md.
5. Report (NewBookWorkup.md §9). Translation is the user's to start: the scrape mode stays
   `queue` until they switch it to `auto` in the Source modal or start a run.

## 9. Whole download and numbering repair (standard, every book)

The first chunk is enough for the workup, but numbering problems in the TOC only
bite when their chunks land. So once step 8 is reported:

1. **Start the watcher**: `wait_for_chapters.py BID --until-idle --hours 10` with
   `run_in_background`, and tell the user it's running. It exits 0 when the book has
   had no open scrape task for two polls, 1 on a hold or failed task, 2 on timeout.
   It ignores the row count on purpose: repeated heading numbers can leave the queue
   short of the TOC count. Don't poll; the notification arrives. (The session runs
   in tmux, so a long wait survives a dropped connection.)
2. **When it exits, investigate** (`QueueNumberingRepair.md` is the procedure):
   - Compare every queued row to `book_scrape.last_toc` **by source URL**: the TOC
     order is the true sequence, and a row's number should be its TOC position (plus
     `number_offset`). List each row whose number differs, each collision (two rows
     on one number), each missing position, and any TOC entry with no row.
   - Read the text where a heading repeats: two different chapters under one number
     (renumber), a revised repost or draft of the same chapter (drop the earlier
     copy, as with 188's 未命名草稿), or an author's note (Jev should have skipped it).
   - Re-run the step 4 queue checks on the new chunks (conversion, 乾/著, merged
     chapters, watermarks, title markers).
3. **Show the user the renumber plan** (rows → new numbers, drops), then apply it with
   a script modelled on `logs/b188/b188_renumber.py` (two-phase position renumber;
   positions are globally UNIQUE; never touch `processing` rows). Verify: numbers
   1..N complete, no duplicates, positions in chapter order.
4. Update the book's row in NewBookWorkup.md's status table (pending → done) and
   report: rows renumbered/dropped, final range, anything left for later chunks.

If the user starts translating before the download finishes, renumber before the
run reaches the first slipped chapter, and never renumber a row that is saved or
processing without asking.

## Standing rules

- If the user states something legally inaccurate (e.g. fanfic as a "permitted
  derivative work"), correct it briefly and respectfully, then proceed with their
  decision. No lecturing, no refusing.
- IP-heavy books: caution concentrates on the cover (originals only) and optionally the title.
- Never invent tags; `check_tags.py` is the gate.
- Don't commit; restarts of the admin service are the user's (`restart_t9.py`).

## Per-novel checklist

- [ ] Correct book matched (and, for `For #NNN:`, the right book id); flags noted
- [ ] 5 titles + 3 pen names with recommendations; the user's choice recorded exactly
- [ ] Book created private, trad flag right, scrape `queue`, first chunk in
- [ ] Queue checked (conversion, order, merges, numbering, watermarks, title markers)
- [ ] Chapters 1–4 read; ages checked; flags raised
- [ ] Cover prompt from the chapters: original characters, exclusions, Chinese title, `Pen Name (中文)`
- [ ] Blurb + short version; description and tags stored
- [ ] Notes applied (header → sections → ENTITY CATEGORIES → Lastly); categories set
- [ ] System or heavy bracket notifications → `markdown_notifications` module enabled
- [ ] Historical novel (real period, court, offices, people) → `footnote_scan` auto-apply cap lifted (`auto_apply_max` 1000)
- [ ] Metadata re-read; cover uploaded; public on the user's word; status row added
- [ ] Whole download watched (`--until-idle`); queue compared to the TOC by URL; renumber plan approved and applied; status row updated
