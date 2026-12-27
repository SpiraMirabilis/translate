# Book-specific notes and categories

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
  print(f.auto_apply_settings(d, BID))   # verify enabled state and cap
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
