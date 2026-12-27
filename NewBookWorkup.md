# New-book workup

> **The whole workflow, from a novel's title to a book ready to translate, is the project skill
> `.claude/skills/new-novel/SKILL.md`** (research, titles, creating the book, cover prompt, blurb, tags,
> notes). This file stays its reference for the database side.

How a new book is set up once its row exists and the user pastes its
**BOOK-SPECIFIC NOTES**. Written 2026-11-29 from the workups of books 172–178,
so the procedure survives a lossy context compaction. Read this whole file
before starting a workup.

The user's message is usually just `For #NNN:` plus a pasted notes block
(premise, tone, characters, content handling, system format, world terms,
formatting, `ENTITY CATEGORIES:`). The job is:

1. store the notes in the book's prompt template, in house form;
2. set the book's entity categories;
3. fix the metadata (author, source title, source URL, trad→simp);
4. check the queue: script, order, merged chapters, misnumbering, watermarks;
5. read the queued text and add what the notes are missing (names, genders, terms);
6. report.

The paste is the user's own text. Keep its content; edit only what is listed
under "House form" below, plus additions backed by the source text.

---

## 0. Setup

Use the [shared new-novel commands](.claude/skills/new-novel/README.md) for recurring work.
Start with `python3 .claude/skills/new-novel/book_state.py BID --init` after matching the book.
For existing books the helpers preserve the prompt prefix and unrelated module settings.
Use the snippets below for investigation and exceptional cases.

DB helper (keep it in the scratchpad as `h.py` and `exec` it from heredocs):

```python
import sys; sys.path.insert(0,'/home/mdm/t9')
from config import TranslationConfig; from db import DatabaseManager; from logger import Logger
c=TranslationConfig(); d=DatabaseManager(c, Logger(c))
```

`DatabaseManager()` without arguments fails. Pipe output through
`grep -v "^\[DB\|^Using"` to drop the connection chatter. Use `d._conn()` +
cursor for reads (`?` placeholders are translated for MySQL). Never use raw sqlite3.

Scratch files (notes drafts, queue dumps, TOC JSON) go in the session scratchpad.

## 1. Inspect the book

```python
b=d.get_book(BID)
for k in ('title','author','source_title','source_url','source_language','trad_to_simp','is_public','status'):
    print(k, b.get(k))
print([c['name'] for c in b['categories']])
```

Then, from `_conn()`:
- `queue`: `COUNT(*), MIN/MAX(chapter_number)` for the book, plus status counts.
  `queued`/`pending` = waiting, `processing` = in flight (never edit that row).
- `chapters`: count of saved chapters. **Check this every time**: the user often
  starts translating mid-workup, and saved chapters change what is safe to do.
- `book_scrape`: `mode, cursor_url, hold_reason, warnings, unplaced_pending,
  last_toc`. `last_toc` is JSON `{chapterCount, titlesKnown, chapters:[{position,
  number, title, url}]}`. The column `toc_json` does not exist.
- `scrape_tasks` for the book, newest first: `id, kind, reason, status,
  last_error, result_summary` (anomalies, `skipped_unnumbered`, `added`).
- `python3 scrape_worker.py --status` shows the lane (one job at a time) and
  what's queued. Order is priority, then age: TOC 10 → auto catch-up 20 →
  queue catch-up 30 → backfill 40.

`prompt_template` is not in `get_book`. Read the current notes with
`footnote_scan_core.book_notes(d, BID)`.

## 2. Source URL and scraping

- A TOC task failing with `POST /toc: HTTP 400: unsupported url` means the URL
  shape is wrong. Book 176 had `https://ixdzs8.com/book/<title>` (a title/search
  page); the scraper wants `https://ixdzs8.com/read/<id>/`.
- To find the id, fetch the page through the scraper and grep the HTML for the
  book's own `/read/<id>/pN.html` links (the JSON-LD `"url"` is the reliable one):

  ```python
  import scrape_sync
  c = scrape_sync.make_client(timeout=60)
  html = c.page(url, timeout=180).decode('utf-8','replace')
  ```

  Only do this when the lane is idle; the scraper runs one job at a time.
- `d.update_book(BID, source_url=...)` triggers `on_source_url_changed`. With
  mode queue/auto it queues a forced TOC check that auto-links and queues a
  catch-up of the whole book.
- Chunks are 50 chapters. A book's first chunk can wait behind another book's
  backfill. If the user says to wait, wait; they will say when chapters arrive.
  Waiting in-session: a Python `time.sleep` poll loop inside one Bash call
  (bare `sleep` is blocked), up to ~9 minutes per call.

## 3. Traditional → Simplified

**Turn trad→simp on before any chapter is queued** whenever the source serves
Traditional: twkan, jpxs123, **ixdzs.tw**, or anything else Traditional.
ixdzs8.com served 174 and 176 in Simplified; ixdzs.tw served 177 and 178 in
Traditional. Check, don't assume: count `們這說來個為時會對過還` against
`们这说来个为时会对过还` in the queued text.

```python
from trad_simp import convert_text
d.update_book(BID, trad_to_simp=1)
d.set_book_source_title(BID, convert_text(b['source_title']))   # no modified_date bump
```

If chapters were queued before the flag was set (book 178: 650 rows), convert
them, but **check 乾/著/徵/於 first**:

1. Tally the bigrams around each character in the raw text, and see what each
   becomes after `convert_text`. Every 乾 should be gān (乾淨→干净, 乾草→干草)
   unless it is a name or the trigram (乾坤, 乾隆, 大乾, 乾国 — those must survive).
   Every 著 that survives conversion should be zhù (著名, 显著, 土著, 臭名昭著).
2. Then run `python3 bulk_convert_trad_to_simp.py --book-id N --queue-only`, or
   `--chapters-only` for saved chapters, or both by default. `--dry-run` first.
   The script skips `processing` rows.
3. A wrong 著 the converter missed can be fixed in the one row by hand. Book 177
   ch51 had 打著名门大派 (verb 打 + particle, not 著名), fixed to 打着名门:

   ```python
   L=json.loads(content); L=[x.replace('打著名门','打着名门') for x in L]
   d.set_queue_content(qid, L)
   ```

**The converter runs OpenCC twice** (`trad_simp._t2s`, 2026-11-26), because one
pass leaves 臨時徵調 → 临时徵调 and a matched neighbouring phrase can shadow
於 (數倍於單系 → 数倍於单系). The second pass never changes a 乾: it would fold
names the first pass kept (乾清宫 → 干清宫, 乾县 → 干县). A bare music-term 徵調
now folds to 征调 (requisition is the reading in every stored chapter). The
rare-glyph guard `_keep_bmp` still applies. Tests: `tests/test_trad_simp.py`.
New 乾 proper nouns go in `PROTECTED_TERMS`.

Crossover books import names from other novels that keep 乾 in Simplified (book 180: Swallowed Star's 乾巫宇宙国). Grep every 乾 bigram before converting, not only the frequent ones.

After editing `trad_simp.py`, restart `t9-scraper.service` (the worker converts
at ingest). The admin service converts in `save_chapter`/`add_to_queue` and
needs `python3 restart_t9.py`, which drains and resumes. The user runs that one;
never do a bare `systemctl restart t9.service` while anything is translating.

## 4. Queue checks

Dump the queue to a scratch file, one `#### <n> <title>` header per chapter:

```python
cur.execute("SELECT id, chapter_number, title, content FROM queue WHERE book_id=? ORDER BY position",(BID,))
out=[f"#### {n} {t}\n"+"\n".join(json.loads(c)) for _,n,t,c in rows]
```

Don't search the dump for headings without excluding the `####` title lines:
the first dump of 172 did, and raised a false "embedded heading" alarm.

**Order and gaps:** chapter numbers sorted by position equal `sorted(...)`, no
missing numbers.

**Merged chapters:** a TOC entry with a blank title gets scraped onto the end of
the previous chapter. Detect a content line (not line 0) matching
`^\s*第\s*\d+\s*章`. Fix by splitting at that line: the heading line becomes the
new row's title, strip leading and trailing blanks, then `d.add_to_queue(BID,
lines, title=..., chapter_number=N, source='scrape:<site>')` and renumber
positions. Books 172 (ch312 in 311, ch340 in 339) and 173 (ch324 in 323) had this.

**Queue positions are globally UNIQUE.** Renumber in two phases: park the
book's rows at `gmax+1000+k` (check that range is empty first), then assign the
sorted original positions in chapter order. A book still being backfilled grows
during the work (173 went 601 → 683 rows); the two-phase renumber still holds.

**Author misnumbering:** compare each TOC entry's `number` with its `position`
(and the `pN.html` URL). Where the position is the true number and the heading
slips, the scraper queues the heading's number, so the rows land wrong and
collide. Book 177: 1238 headed "1237"; 1388–1407 headed 1386–1405; 1417 headed
"14176" (would become ch14176); 1613 headed "1617". Book 178: 1081–1084 headed
1080–1083. Record these in the notes ("use the chapter number you are given")
and renumber those rows by URL when their chunks land. The translation-time gap
slide and sequence slide only fix some cases; a wrong number with a free slot
(like 14176) gets translated under that number.

**Title markers.** Qidian titles often carry word-count or format markers: `（4k）`, `（3k）`, `（二合一）`. Strip them from the queued titles directly (`re.sub(r'\s*[（(]\s*\d+(\.\d+)?\s*[kKＫ千w万]\s*[）)]\s*$', '', t)`, plus `（二合一）`) and keep a notes line as a backstop. Skip `processing` rows.

**A queue the user deleted or re-imported.** If the scrape tasks say chapters were added but the queue is empty, check the admin log (`journalctl --user -u t9.service`) for `DELETE /api/queue?book_id=N` before assuming a bug. To re-scrape everything: `scrape_sync.link_book(d, N, -1)` then `scrape_sync.enqueue_check(d, N, catchup=True)`. If the user re-imports by hand instead, cancel any catch-up still queued, and **put the cursor back on the last imported entry** (`link_book(d, N, last_index, last_chapter)`), or the next sweep queues every chapter again. Hand imports keep whatever the title separator was (`，老爷爷`); strip it.

**A broken DB start-up.** Every `DatabaseManager()` runs pending migrations. If one fails (2026-11-30: migration 038's prefix index on a `VARCHAR(64)`, error 1089), running services keep working but any restart fails. Report it at once. To keep working read-only meanwhile, patch `db.migrations.run_migrations` to a no-op **in the helper process only**; never edit someone else's migration unasked.

**Unnumbered extras:** 番外 entries at the end of a TOC are classified by Jev
when scraped. Story ones are parked in the Source modal (`unplaced`) for the
user to place. Add a 番外 → "Side Story: … (1)" / "(End)" line to the notes.

**Watermarks and injected junk.** Search the queue for site markers, then look
for repeated tails after closing punctuation, which catches markers under names
you didn't think of:

```python
m=re.search(r'[。！？」”…][^。！？」”…，、\s]{2,12}$', line)   # tally m.group(0)[1:]
```

Ignore the book's own formatting (`…@江异】` chat lines, `】` panel ends).
- ixdzs.tw injects **新笔趣阁** glued to sentence ends. It is now in the
  ad stripper's **global default** inline list (`modules/twkan.py`, both scripts).
- ixdzs.tw on book 177 also injected `仟千仦哾` / `仟仟尛哾` (an obfuscated
  千千小说) and URL fragments `.c`, `m.`. Those are in **book 177's own** module
  settings, not the defaults.
- **Never add `..` as a pattern.** The confusable skeleton folds `…` into dots,
  so it deleted real ellipses in testing (「何…人…敢…」 → 「何人敢」). Stray
  `..`/`.` tails are left for the model, which drops them, plus a notes line.
- Per-book patterns: store only the key you change, so the other list keeps
  following the defaults:

  ```python
  from modules.twkan import TwkanModule, _DEFAULT_SUBSTRING_PATTERNS
  d.set_module_settings(BID, 'twkan', {'substring_patterns': _DEFAULT_SUBSTRING_PATTERNS + "\n" + extra})
  ```

  Test every pattern through `TwkanModule().transform_source_lines([line], ctx)`
  on real lines **and** on ellipsis-heavy lines before saving.
- The stripper runs at ingest only. Clean what's already queued with
  `python3 bulk_strip_ads.py --book-id N --dry-run`, then `--apply`. Confirm the
  removed-character count equals markers × length before applying. The worker
  reads per-book settings live; a change to the module's code needs a
  `t9-scraper.service` restart.
- twkan's own banners name **台灣小說網** in plain text while the domain is in lookalike letters the confusable skeleton can't fold (Armenian `էաҟąղ.çօʍ`, Latin-extended `ƚɯƙαɳ.ƈσɱ`). Since 2026-11-30 that name is a default whole-line pattern; if a new banner variant turns up, match its plain-text part, not the domain.
- **Markers no pattern can match** (book 187): decorated runs like `♡👽 ➅➈𝐒Ħ𝔲Ⓧ.ᑕ𝓸ᗰ 🍬🍬`, `ıllıllı ❻➈รⒽ𝓤x.¢𝔬𝔪 ıllıllı`, even lookalike *ideographs* (丂 匚 乂 爪 卄) inside the domain. Turn on the per-book `strip_trailing_junk` setting (`d.set_module_settings(N, 'twkan', {'strip_trailing_junk': True})`): it drops any non-Chinese run of 4+ exotic glyphs anywhere, a 2+ glyph tail after the last Chinese text (keeping 。」), and marker-only lines. An ideograph only counts as Chinese text if a neighbour is Chinese or Chinese punctuation. Fullwidth ASCII, ASCII kaomoji `(=^_^=)` and a single ♪ are kept. Off by default: never enable it for a book whose prose ends lines in emoji. Measure first: count tails per chapter before and after, and check that every change to the CJK count is a lookalike glyph.
- Before adding a global default, search the whole corpus: saved source, queue,
  and `translated_content` for the English leak ("Biquge"). Chapter `LIKE` scans
  take over two minutes, so run them in the background.

## 5. Read the text and extend the notes

Count every name and term the notes mention, and look for frequent names they
don't:

```python
c=collections.Counter()
for m in re.finditer('(['+SURNAMES+'][一-鿿]{1,2})(?=[，。！？：「」、说道看笑问的])', text): c[m.group(1)]+=1
```

Then pull 2–4 contexts per candidate (filter on 他/她/师兄/宗 etc.) and record
for each: name in pinyin, role, faction, **gender from the text (他/她)**,
relationships, the chapter it first appears in. Also check chapter titles from
the TOC; they preview later arcs. When a claim rests on a title only (a
chapter not yet scraped), write it hedged ("ch. 57 is titled 'Kill Li Shoude!'"),
not as fact.

Things that turned up and belong in the notes:
- **Stated ages.** Book 177's notes said "treat as a minor until stated"; the
  text said Linglong is eleven (chs. 15, 87). Update the content-handling line.
- **Name splits** the author never reconciled: 178's Ivanov (伊万诺夫, chs 30–165)
  vs Ivankov (伊万科夫, ch 125+). Name both and say "render as written, don't merge".
- **One entity, two names:** 178's 熊猫哥 = 熊老二, the same panda.
- **Puns in names:** 178's 律茂透上戴 = 绿帽头上戴 ("wears a green hat"); 176's
  祖安 = 赚 said fast. Add a rendering and a footnote candidate.
- **Slurs and nicknames** the notes cover only partly. Extend the user's own
  policy (literal or transliterated, never softened, never swapped for an
  English slur): 小鬼子 → "little devils", 棒子 → *bangzi*, 毛子 → *maozi*,
  阿三 → "Asan".
- **Panel/system formats** shown in the text: full field lists, prompts, leaderboard lines.
- **New nations, places, items, creatures, mechanics**, each with a rendering.
- **Single-character terms** (e.g. 173's 炁) go in the notes, not the entity DB.
  Single-character entities are problematic in the glossary; put a
  "Single-character terms" section in the notes.

Names the user hasn't decided: give a recommendation in the notes (e.g. 二哈 →
"Erha" + footnote) and list it in the report so they can overrule it.

## 6. House form for the notes

- First line exactly `BOOK-SPECIFIC NOTES:`, then
  `Title: <English> (<Chinese>)` and `Author: <English> (<Chinese>)` lines.
- The categories block starts with a bare `ENTITY CATEGORIES:` line, and each
  category is `- **name:** description`.
- **Category names are lowercase with spaces, never snake_case**: "system terms",
  "titles and ranks", "resources and food". Acronyms are the exception.
- **Every book has a category named exactly `texts`.**
- **Gender goes on `characters` only** (and on any category of named
  individuals). Animal companions go under creatures unless the user says otherwise.
- **One home per overlapping item**, with a pointer sentence in the other
  category ("A character's leaderboard place goes in the note here; the
  leaderboard itself goes under rankings").
- **A book gets at least 10 categories** (the user's standing rule, 2026-12-06).
  If the paste's categories look sparse, add 1–3 where the text shows a need
  (176 got `classes` and `races`; 177 got `creatures`). The user once asked for
  this explicitly ("it seems a bit sparse"). Say in the report what you added.
- Convert any Traditional Chinese in the notes to Simplified (葉家 → 叶家,
  鹽巴 → 盐巴, 压缩饼乾 → 压缩饼干). Check: `convert_text(notes) == notes`.
  Drop Traditional-only examples that will never match converted text.
- Replace "The source may be/is in Traditional Chinese…" with "The source is
  served in Traditional Chinese and converted to Simplified before translation."
  For a Simplified source: "The source is served in Simplified Chinese (<site>)."
- Add a title-prefix line when scraped titles carry the book name
  (`<书名> 第1章 …`): "Drop the prefix: the chapter title is only `Chapter 1: …`."
  This was true of every ixdzs book.
- Add a watermark line for twkan books and for any book where markers were found.
- The footnote table needs an exact-match anchor in the text, so don't
  try to pre-place footnotes from the notes. "Footnote candidate" lines in the
  notes are fine; they guide the inline scanner.

## 7. Apply

```python
import re, footnote_scan_core as f
notes=open(S+'/bNNN_notes.txt').read()
names=re.findall(r'^- \*\*(.+?):\*\*', notes.split('ENTITY CATEGORIES:')[1], re.M)
genre=open('prompts/chinese_xianxia.txt').read(); i=genre.index('\nBOOK-SPECIFIC NOTES:')
d.set_book_prompt_template(BID, genre[:i+1]+notes)
d.set_book_categories(BID, [{'name':n,'attributes':['gender']} if n in {'characters'} else n for n in names])
print(len(f.book_notes(d,BID)), [c['name'] for c in d.get_book(BID)['categories']])
```

`prompts/chinese_xianxia.txt` is the genre prompt for Chinese books (all of
172–178 use it; `korean_wn.txt`, `japanese_ln.txt`, `russian_wn.txt` for the
others). The default per-book notes (the "Yao rule" xianxia boilerplate) are
replaced wholesale by the user's notes.

Re-apply after every edit to the notes file; it's idempotent.

**Re-read metadata after writing it.** Book 177's author reverted from
"Wei Xiaoxi (未小兮)" to "Wei Xiaoxi" minutes after it was set, because the
Books form was saved from a page opened before the change. Trad→simp survived.
Check `get_book` again at the end and tell the user if something reverted.

## 8. Footnote scan prompt (optional)

`footnote_scan_prompt.py -b N [--get|--effective|--stock|--diff|--set PATH|--clear|--list] [--dry-run]`.
- A "custom" prompt identical to the built-in is a frozen copy that won't follow
  edits to `prompts/footnote_scan_prompt.txt`; clear it (books 92, 93, 94, 155,
  163 were cleared). Compare in characters, not bytes: I once misreported 172's
  copy as an older built-in by comparing a character count with a byte count.
- Write a custom scan prompt only when the book needs one (172: homophone
  stand-ins for real people, footnoted on first appearance). Offer it rather
  than doing it unasked.
- Only act on books the user approved. The auto-mode classifier refused
  clearing book 14 because it was outside the approved list. Ask first.

## 9. Report

Lead with outcomes. Include:
- what was wrong and fixed (URL, trad→simp, author, merges, watermarks), with counts;
- queue state (rows, range, order, conversion checked, chars converted);
- what was added to the notes (new characters with gender, terms, rules) and any
  rendering you chose that the user may want to overrule;
- categories, with what you added and why;
- pending items (misnumbered chapters still to land, renumbering, restarts
  only the user should run, uncommitted code).

Don't commit unless asked. Restarts: `t9-scraper.service` I may restart
(resumes its job, never resubmits); the admin service is `restart_t9.py`, run by
the user.

---

## Status at the time of writing (2026-11-29)

| Book | Title | Source | Notes |
|---|---|---|---|
| 172 | Two Billion Dollars to Conquer Hong Kong Cinema | jpxs123 (trad) | Done. ch312/340 split out. Custom scan prompt (homophone stand-ins). |
| 173 | The Eastern Mage Who Walked Out of Hogwarts | jpxs123 (trad) | Done. ch324 split out. 炁 single-character section. Custom scan prompt offered, unanswered. |
| 174 | Mystery Box Survival in the Ghost Dorm | ixdzs8 (simp) | Done. trad_to_simp left NULL (conversion would turn 覆 → 复). |
| 175 | The Demon's Promotion Track | twkan (trad) | Done. |
| 176 | Global Lifespan Lottery: Only I Can Pick the Prize | ixdzs8 (simp) | Source URL fixed to `/read/555565/`. 14 categories (added classes, races). No watermarks (checked chapters, queue, translations). |
| 177 | My Whole Sect Is Unhinged Villains (Except Me, I'm the Goofball) | ixdzs.tw (trad) | Watermarks stripped (新笔趣阁 global; 仟千仦哾 etc. per-book). **Pending:** renumber 1238, 1388–1407, 1417 ("14176"), 1613 when those chunks land. Second/Third/Fourth Senior Brothers and First Senior Sister unnamed through ch100. |
| 178 | National Destiny Survival: I Know a Few Billion Skills | ixdzs.tw (trad) | 650 queued rows converted after the fact (trad_to_simp was unset). **Pending:** renumber 1081–1084 (headed 1080–1083) when they land. |
| 190 | Diary of a Kobold Wizard | twkan (trad) | User's paste said #170 (a typo; 170 is *This Definitely Isn't Cthulhu!*, untouched). trad_to_simp was NULL with 50 queued; set during chunk 2, but both chunks were already Simplified (0 lines changed by t2s), no watermarks, no embedded headings. TOC 1,126 entries, position = number throughout. Western fantasy, no system. Notes extended from chs. 1–50: Grunt/Big Dumb Grunt (哼哧/大傻哼 = the bully survivor), Old Goldtooth, the Half-Man (human wizard, half his head gone), Kaliu's diary, Holy Lord Black Claw (succeeds Gray Longneck in ch. 5), Red Horn tribe, dragonborn kobolds, Pupafolk, D&D spell names (秘法印记 = Arcane Sigil, distinct from 魔痕 arcane mark). Lug is "a kobold in his teens" of a ~20-year life span (ch. 5). 17 categories, snake_case → spaces, none added. Copies in `logs/b190/`. |
| 188 | Is Someone This Shameless Really a Cultivator? | novel543 (trad) | trad_to_simp set while chunk 1 was in flight; it landed Simplified. No watermarks; 乾元宗 survives conversion. Author re-set after a Books-form save reverted it to Traditional. **TOC misnumbering (1,172 entries, author's 1,171):** pos 104 is headed `104章` with no 第 (the scraper parsed it as 104 anyway; title given its 第); pos 204–255 headed 203–254 (repeated 第203章); pos 259–291 headed 269–301 and 292–295 headed 301–304; pos 389 `第390章 未命名草稿` was an earlier copy of ch389 (one character differs, 暴喝→爆喝), removed; pos 390–1172 = heading number, except pos 529–532 headed 258–261 (= 528–531). **Done 2026-12-02:** `logs/b188/b188_renumber.py --apply` renumbered 93 rows; 1–1171 complete, no duplicates; （加更）/（二合一） stripped from queued titles, `第 791章`/`第 942章` spacing fixed; all chunks Simplified, no watermarks. |
| 187 | Inscribing Immortality | twkan (trad) | trad_to_simp set after ch50; queue converted. `PROTECTED_TERMS` += 乾学 (a region), 乾和坤/乾与坤 (trigram positions); 配/佩 added to the 着-particle verbs (配着名贵). **New ad-stripper option `strip_trailing_junk`** (per-book, on for 187 only): its raws carry an emoji-decorated, homoglyph 69shux marker on ~2 of 3 lines. Update-count notes stripped from titles (later chunks will need it again). TOC: no ch696; a 请假条 at position 1535 is headed 第111章 (will collide; Jev should skip it). |
| 184 | Infinite Talents, Endless Generations | twkan (trad) | trad_to_simp set at ch100; queue converted. `PROTECTED_TERMS` += 李乾风/徐乾; six bare-given-name folds (乾儿, 乾风) fixed by hand in chs 13, 23–25. Plea markers (《求月票！》 etc.) stripped from 97 titles; real manual titles in 《》 kept. **Pending:** TOC repeats 573–576, 590, 624 (different chapters) and skips 84, 408–410, 613, 638 — renumber when those chunks land (TOC order is the true sequence). 邬/吴 both "Wu" — flagged to user. |
| 182 | An Evil Cultivator Has to Be Evil Enough | twkan (trad) | trad_to_simp set after the first 50 landed; queue converted. Converter fix: 彰显/凸显/突显 + 着 (not 显著). Ad stripper: new default `台灣小說網`/`台湾小说网` whole-line pattern (twkan banners with lookalike domains `էաҟąղ.çօʍ`, `ƚɯƙαɳ.ƈσɱ` were slipping through in ~40 books). No ch79 (上架感言 skipped; gap warning). Ren Rou (she) → Ren Futu (he) from ch33. |
| 181 | Heir to All Humanity | jpxs123 (trad) | All 269 queued before trad_to_simp; converted (209,644 chars). Stripped （4k）/（3k）/（二合一） from 137 queued titles. 13 categories (added `races and species`). Pandora = "it"; Yu Le's alias Jules Robespierre. |
| 180 | The Group Chat Admin Has Way Too Many Cheats! | jpxs123 (trad) | User deleted the scraped queue by accident and re-imported all 141 by hand; cursor re-linked at ch141 so the sweep won't re-queue them. Imported titles had a leading "，" (from `第1章，老爺爺`), stripped. 乾巫 (Swallowed Star's Qianwu) added to `PROTECTED_TERMS`. 14 categories (user asked for extras: added `power systems and levels`, `creatures and monsters`). Child characters: Jade Chan, Sakura Matou. |
| 191 | The Necromancer Doesn't Want to Become a Lich | twkan (trad) | Created with the skill 2026-12-06; trad_to_simp on from the start, chunks 1–2 Simplified, no watermarks, no 乾, every 著 a zhù reading. Western fantasy with a **Witcher homage** (猎魔人 = witcher, Schools, Signs, Igni); user chose the English Witcher terms. Edmond is 13 until the ch167 five-year skip (ch19 maid offer refused). Baron's surname 庞特 (ch43, once) is a slip for 庞德 → Pond. 12 categories (user rule: at least 10). TOC numbering repeats 133, 156, 212, 232×3 (no 233), 347 (each repeat a distinct chapter). **Done 2026-12-06:** whole download in (537), `logs/b191/b191_renumber.py --apply` renumbered 404 queued rows to TOC positions (matched in order, titles verified); 1–537 complete, no duplicates. Author's notes in 【】 (ch1, 119, 129) and a （）aside (ch146) covered in the notes. |
| 192 | Wizard: One Transcendent Secret a Month | twkan (trad) | Created with the skill 2026-12-07; trad_to_simp on from the start, both chunks Simplified, no watermarks, no 乾, one 著 (显著). Whole source in (65 TOC entries → 64 rows): pos 63 is the author's 上架感言, skipped by Jev; the author numbers the next 第64章, so ch63 is a genuine gap (left, like 182's ch79). Plea markers （求追读！）/（求首订！） stripped from 11 titles. MC 耶索 = **Yeso** (not 耶稣/Jesus). Dark-wizard content (slave catalogue, drug trials on slaves ch60, stitched corpses) handled as plain rendering. Potion terms are a recommendation (药剂 potion / 魔药 elixir). 13 categories (added transcendent knowledge, spells and methods, potions and materials, creatures and races, constructs). Copies in `logs/b192/`. |
| 179 | Dead-End Survival Game: I Started with a Bus | ixdzs.tw | trad_to_simp set at ch100 (TOC titles are Traditional), but the queued text was already Simplified. Clean: no watermarks, no misnumbering (561 = 561). 12 categories (added `instances`). Sister's name still pending. |
| 193 | This Dungeon Is Alive | uukanshu (trad) | Created with the skill 2026-12-08 on twkan, switched to uukanshu before anything was queued: twkan's TOC had 5 entries linking another chapter's page (ch1/96, 6/58, 25/118, 26/108, 99/117) and 5 plea/notice posts; uukanshu has neither. Both mirrors stop at 第143章 (= Qidian section B 第33章) while Qidian is ~440 chapters in continuous numbering — the mirrors lag ~300. Whole source in (138 rows), Simplified, no watermarks, no 乾, one 著 (著名). **Pending:** the author's numbering jumps 111 → 117 (nothing missing; Qidian confirms 106–111 then 风暴炎龙); `logs/b193/b193_renumber.py --apply` renumbers 117–143 → 112–138 and relinks with number_offset −5. D&D-flavoured dungeon-core LN; 14 categories. Recommended renderings: 洛奥 Luo'ao, 噗叽 puji, 爱尔兰 Erlan, 地精 gremlin, 职业者 classer. |
| 194 | Mount & Blade: From Smithing Basics to Roguery Mastery | twkan (trad) | Created with the skill 2026-12-10 (web search found nothing; located through twkan's own search page via the scraper). trad_to_simp on from the start, chunk 1 Simplified, no watermarks, no 乾, three 著 all zhù readings, no title markers. TOC 70 entries: 69 numbered (position = number) + the unnumbered 上架感言 last. System is an explicit *Bannerlord* panel (official English skill names, 天赋 = focus, 特性 = perk); the world is original (Holy Roland Empire, Nords, high elves). Western names, never pinyin: MC 马洛 = **Marlo**; panel age 19 vs narration 17, rendered as written. Recommended renderings: 莽村 Mang Village (*The Knockout* nod), 黑荆棘 Blackbriar, 红磨坊 the Red Mill, 捷影 Swiftshade, 吉普赛 Gypsy as written. 13 categories. Copies in `logs/b194/`. **Done 2026-12-10:** whole source in (69 rows, 1–69 complete, in TOC order, Simplified, no watermarks or merges); the 上架感言 was skipped as unnumbered; no renumbering needed. |
| 195 | Great Tang: The Emperor's Peerless Son-in-Law | twkan (trad) | Created with the skill 2026-12-11; trad_to_simp on from the start, chunk 1 Simplified, no watermarks, merges or title markers. `PROTECTED_TERMS` += 李承乾 (came through as 李承干; 19 queued lines repaired, one 合著 by hand); bare 承乾 still folds and is swept per chunk. Tang historical transmigration comedy, no system; genre preset `chinese_general`. **Ages: Li Siwen's body 13, Princess Changle 12 (ch. 44)**; the running jokes about her figure are rendered as a brief non-descriptive jab (user chose to continue with that policy). 李思文/李斯文 = one person. Recommended renderings: 虎彪 Tiger Whelp / 彪子 the whelp, 文哥 Brother Wen, 百骑司 the Hundred Riders Bureau, 田舍奴 peasant lout. 13 categories. Copies in `logs/b195/`. A dish named for the prince (承干肉/承干肘子/承干二字, chs. 1010–1012) restored to 承乾 by hand, 29 lines. **Done 2026-12-11:** whole source in (TOC 1,996 entries, author's top number 2008); every queued row matched its TOC entry in order by title, no two rows share text, no merges or watermarks. `logs/b195/b195_renumber.py --apply` renumbered 903 queued rows to TOC positions (off-by-one repeats at 514, 613, 647, 655, 1068, 1079; +9 to +13 drift from 1102 on; wild labels 451@751, 799@779, 1031–1032@1121–1122, 1558@1648, 1840@1728, 1697@1955); 1–1996 complete (1–30 saved), no duplicates; scraper relinked at 1996 with number_offset −12; warnings cleared. |
| 196 | Foundation: I Draft the Multiverse for Cross-Dimensional Cricket Fights | jpxs123 (trad) | Created with the skill 2026-12-11; SCP Foundation × multiverse crossover fanfic (Faloo 1460623, stalled at 253 since 2025-10; jpxs123 has 235). Genre preset `chinese_general`; trad_to_simp on from the start, all chunks Simplified, no watermarks or merges; one 乾 (但丁乾笑 → 干笑) fixed by hand. **jpxs123 cuts titles at the hyphen of `SCP-`/`MTF-`/`Site-`**: 11 queued titles restored from Faloo's chapter list (plain curl of `b.faloo.com/1460623.html`, GB18030; the other 218 titles matched exactly, which also confirms the numbering), plus ch199 (OCR-garbled) and ch233 (lost ΩK). （求订阅）stripped from 2 titles. The mirror swapped in Taiwan vocabulary (专案 = 项目 the SCP Item, 物件 = 对象, 萤幕, 讯息, 视窗, 透过): mapped in the notes. OCR noise from ch ~105 (stray letters/ASCII marks inside words, ~90 lines; 刀./入. line tails stripped from 29 lines): notes line. Official English canon + SCP wiki names; 14 categories (anomalies, universes, foundation terms, system terms…). Child characters: SCP-239 (8), Conan, Jade Chan; no romance through ch100. Copies in `logs/b196/`. **Done 2026-12-11:** whole source in (235 rows, 1–235 complete, TOC position = number, no renumbering needed). |
| 197 | At Wudang: Starting with a Top-Tier Passive | twkan (trad) | Created with the skill 2026-12-11; Qidian 1051617692, new and serialising (77 chapters on 2026-12-10). trad_to_simp on from the start, both chunks Simplified, no watermarks, merges or title markers; 乾 only in 乾坤/乾元 (kept). Composite wuxia (Heaven Sword Wudang cast + Gu Long's Yihua Palace + Cihang Jingzhai), achievement-chest system with proficiency panels; notes say wuxia, not xianxia. **MC is 江淮安 Jiang Huai'an in the text (the blurb's 方淮安 is wrong), aged 12; Yaoyue is 11–12** — childhood-crush level only, kept there. 大魏/大明 and 硕阳府/锁阳府 splits noted. Recommended renderings: 太师父 Grand-Master, 张真人 Daoist Master Zhang, 天道酬勤 Heaven Rewards the Diligent, 入门/小成/大成/圆满 Entry/Minor Mastery/Major Mastery/Perfection, 绕指柔剑 Finger-Coiling Soft Sword. 13 categories. Copies in `logs/b197/`. **Done 2026-12-11:** whole source in (77 rows, 1–77 complete, TOC position = number, no renumbering needed). |
| 198 | Chinese Showbiz: VFX from 1997 | twkan (trad) | Created with the skill 2026-12-11; Qidian 1038915094, serialising (631 chapters; twkan last updated 2026-10-16). trad_to_simp on from the start, chunk 1 Simplified, no merges or title markers, no 乾, every 著 a zhù reading. One decorated 69shux watermark (ch1) removed and `strip_trailing_junk` turned on for the book; mirror variant 伱 → 你 replaced in the queue (45; later chunks need it again, notes carry a backstop). TOC 634 entries = 631 chapters + three unnumbered 請假 at positions 468, 523, 551; heading numbers continuous. Hong Kong/mainland film-industry rebirth novel, no system panel (`markdown_notifications` off). **Real film figures under one-character stand-in names** (吴偐祖, 程龙, 韩三坪, 华钠): rendered in pinyin as written + footnote at first appearance (user approved); unaltered names take established English (Yuen Tak, John Woo). MC Jiang Heng born 1980 (17 at the first film, 20 by ch48); Li Meiqi under 18 in chs 1–6; no romance through ch50. Borrowed copyrighted films (*The Matrix*) translated fresh. Mirror uses Taiwan vocabulary (铁达尼号, 程式, 列印): mapped in the notes. 12 categories (added film roles, awards and festivals, film industry terms, technology and effects). Copies in `logs/b198/`. **Pending:** whole download + TOC comparison. |
| 199 | Gods, Ghosts, and Strange Immortals | twkan (trad) | Created with the skill 2026-12-12; Qidian 1036580029, serialising slowly (twkan 451 chapters, last updated 2025-12-04). trad_to_simp on from the start, chunk 1 Simplified, no watermarks or merges; 乾 only in 乾坤, every 著 a zhù reading. Mirror variant 伱 → 你 replaced in the queue (29; later chunks need it again, notes carry a backstop); stray `0032` stripped from ch32's title. Liaozhai-style xianxia, no system: the MC's talent 洞真 Truthsight shows 【志名/志类/阶秩/志述…】 panels with ▇▇ redactions (`markdown_notifications` on). **MC Nan Yi (南奕, in the body of 南一) is 16**; no romance through ch50. Borrowed copyrighted works (Jin Yong mash-up 《大离双龙传》, *Rickshaw Boy*) translated fresh, canon names in pinyin. Recommended renderings: 神诡 gods and ghosts, 诡灵 ghost spirit, 灵修 spirit cultivator, 黄阶/玄阶 Yellow/Profound Tier, 度厄仙门 Du'e Immortal Sect, 明尊 Lord of Light, 龙气法禁 Dragon-Qi Ward, 南石村 Stone Village, 《明报》 *Ming Bao*. 13 categories. Copies in `logs/b199/`. TOC 456 entries: unnumbered notices at positions 202, 309, 327; headings from 226 embed old volume numbering (`章廿五`, `02265`); 331–336 skip and repeat numbers. **Pending:** whole download + TOC comparison and renumber. |
| 201 | My Father Is Yongzheng, So I'm Qianlong? | jpxs123 (trad) | Created with the skill 2026-12-13; Qing transmigration (Qidian 1044150722, 岸上杨柳清), jpxs123 has the complete book: TOC 870 entries ending 大結局, heading number = position throughout. Genre preset `chinese_general`; trad_to_simp on from the start, chs. 1–300 Simplified, no watermarks or merges, every 乾 correct (乾隆/乾清/雍乾/乾嘉/徐乾学). `PROTECTED_TERMS` += 乾西二所/四所/五所/头所, 乾东五所/头所, 康雍乾, 雍乾, 康乾 (folded to 干 before; tests added; scraper restarted, admin restart pending). Update markers stripped from 8 queued titles (（第N更…）, （加更，求月票）, （二合一）); 3 more （二合一） and （道歉章） still to land. **Ch. 78 is the author's 上架通知**, numbered as a chapter by the source. No system; `markdown_notifications` off. **Ages: Hongli 10 at ch. 1, 12 at ch. 48, 15 (虚岁) at ch. 138, 18 at ch. 291**; trial-marriage consorts and children from ~ch. 170; sexual passages in chs. 181, 186 (coercive, Nian Yirou; her maid Nian Zhu is 12–13), 263: notes say don't render sexual detail under 18, flag the chapter. Renderings: 阿玛 Father / 汗阿玛 Imperial Father / 汗玛法 Imperial Grandfather, 格格 *gege* (kept, footnoted), 福晋 Consort, 老八 Old Eighth, 胤祯 Yinti / 允禵 Yunti (vs 胤禛 Yinzhen), 粘竿处 Stick-Pole Office, 铁帽子王 iron-cap prince; 钮钴禄 = 钮祜禄 Niohuru. 13 categories. Copy in `logs/b201/`. **Pending:** whole download, drop/renumber decision for ch. 78, remaining title markers. |
| 200 | High Martial: I Joined the Chat Group and Now I'm a Dimension Above | jpxs123 (trad) | Created with the skill 2026-12-13; Qidian 1050411287, serialising (jpxs123 has 251). trad_to_simp on from the start, every chunk Simplified, no watermarks, merges or title markers; 乾 only in 承乾 (kept), every 著 a zhù reading. High-martial + multi-franchise chat group (*Jujutsu Kaisen* dominant; Marvel's Loki, *Jackie Chan Adventures*, *Naruto*, *Slime*, *Chunibyo*, *Ultraman Tiga*; later *Campione!*, *Fate*, *Date A Live*); official English canon names mandatory. Two systems (Martial Heavenly Book panel + chat-group notices, pawn/lottery/PK); `markdown_notifications` on. MC Su Mu is 18, a bio-human; no romance beyond a nominal engagement (ch83); Rikka Takanashi is a canon minor (chat voice only). Recommended renderings: nine realms (Crimson Flow … Primal Crimson), 气血 qi-blood, 天赋神通 innate divine power, 书主 Book Owner, handles Emperor Material / God of Daggers / Ace Crash Pilot. 云州/云海 and 清江县/清江市 splits rendered as written. 15 categories. Copies in `logs/b200/`. **Done 2026-12-13:** whole source in (251 rows, 1–251 complete, every title matches its TOC entry, position = number, no renumbering needed). |
| 202 | Dual Cultivation Makes Me Stronger: Why Train the Hard Way? | jpxs123 (trad) | Created with the skill 2026-12-13 (a reader request); author 山水墨色图, platform unconfirmed, 322 chapters, serialising. trad_to_simp on from the start, all chunks Simplified, no watermarks or merges; 乾 only in 乾坤, every 著 a zhù reading. Comic harem xianxia with a dual-cultivation system (`markdown_notifications` on); scenes fade to black. **User's condition: every dual-cultivation partner must be of age.** Each heroine's system panel states her age: Chen Xiaoyu 18, Liu Yue 21, Qin Lieyang 23, Jin Yanzi 18, Su Wan 19, Lin Yueru 19, Gu Qingshuang 24, Jiang Luoluo 19, Shen An'an 22, Yun Shangyi 19, Qingyue 18; Sect Master Yun Ni (Nascent Soul) and the jade-coffin figure read ？？. Partners through ch322: Chen Xiaoyu, Liu Yue, Su Wan, Qin Lieyang only. Re-run the panel scan on new chapters. Recommended renderings: peaks in pinyin (Big Dipper), 天玄上人 the Exalted Tianxuan, 炉鼎 cauldron, 乙上 B-Upper, 凡人流女主 Mortal-Path Heroine. 14 categories. Copies in `logs/b202/`. **Done 2026-12-13:** whole source in (322 rows, 1–322 complete, TOC position = number, titles match the TOC, no renumbering needed); one bonus-chapter dedication stripped from ch163's title. |
| 203 | Elder Biology | twkan (trad) | Created with the skill 2026-12-13; Qidian 1051209423 (穿黄衣的阿肥), serialising (Qidian at ch. 138, twkan at heading 109). Genre preset `chinese_general`; trad_to_simp on from the start, chunk 1 Simplified, no merges or title markers, no 乾, every 著 a zhù reading. The converter left 擡 and the ad stripper left `loadAdv(10,0);` (53 + 3 fixed by hand in the queue); **both fixed in code 2026-12-13** (`trad_simp.py` 擡 → 抬; `modules/twkan.py` default substring patterns `loadAdv(??,?);` etc.; tests added; scraper restarted, admin restart pending). Sci-fi cosmic horror (Arkham, Miskatonic, Dreamlands), no stat sheet but item/dream panels with ≮≯ lines (`markdown_notifications` on). MC Yan Lang (严朗) is 21 (ch. 17); no romance through ch50. Single-character types 【兽】【异】【植】【衣】 = Beast/Aberrant/Flora/Shroud in the notes. Recommended renderings: 外循环体系 external circulation system, 死眠者 death-sleeper, 旧日证物 Old Ones relic, 殓教 Shroud Cult, 惊奇动物园 Marvel Zoo, 恩赐 boon. 金水县/金山县 split rendered as written. 13 categories. Copy in `logs/b203/`. TOC 110 entries: unnumbered 上架感言 at position 65 and an illustration post at 71 (both skipped). **Done 2026-12-13:** whole source in (108 rows, titles match the TOC in order); twkan heads 推荐信 as 第72章 where Qidian has 第七十一章 and the text is continuous, so `logs/b203/b203_renumber.py --apply` renumbered 72–109 → 71–108 and relinked with number_offset −1; 1–108 complete; plea markers stripped from 2 titles; gap warning cleared. Cover uploaded. Mirror lags Qidian by ~30 chapters. |
| 206 | I Order You to Defeat the World Single-Handedly | wfxs.tw (trad), alt biquge.tw (primary swapped 2026-12-15 when biquge firewall-blocked at ch186; same chapter ids) | Created with the skill 2026-12-15; found with the scraper's title search (`sc.search`, 2 exact hits out of 13 sites; one mirror network). Fanqie 7546052876343184446 (11SAMA), serialising at 647; **both mirrors stop at 497** (last update 2026-10-20), so 498+ needs another source. An unlicensed AI translation exists on RandomTranslator (through 645). Genre preset `chinese_xianxia`; trad_to_simp on from the start, chunk 1 Simplified, no watermarks, merges or title markers; no 乾, one 著 (著称). Interstellar high-martial + "the game is real" player story: Ji Liu (18) puppets real people in game worlds (game 1 = Lingnan 1927, chs 1–104); panels throughout (`markdown_notifications` on). Wen Xiangshan is 7–8; ch23 forced conscription of sex workers, plain rendering. Recommended renderings: 职业者 classer, 气血值 blood-qi value, 大专 college > 大学 university (inverted, footnote), 鬼神大人 Lord Spirit, 托管 Autopilot, 五禽门 Five Animals School, realms Skin Grinding → Qi Refining, proficiency Entry → Perfection. Game-boundary title markers kept as "(End of the First Game)"; edit/plea markers dropped. 14 categories. Copy in `logs/b206/`. TOC 497 entries, position = number throughout. Whole-download check 2026-12-16: rows 1–409 match the TOC (queued headings by title, saved 1–300 contiguous, no repeated text), conversion/乾 (大乾 dynasty, 乾坤)/著 clean, no watermarks; no renumber needed; （大改） stripped from queued 313–314 and （神秘数字纪念） from 404; saved 104/105/234/247 carry the game markers, 241's （改） dropped. **Pending:** 410–497 (88 ch) blocked by a wfxs Cloudflare firewall rule (task 12962 retrying); when they land, drop （養書的朋友可以開宰啦！） from 425, keep （第三游戏完）/（第四游戏开始） on 425/432. |
| 205 | My Simulated Path to Immortality (2026 retranslation of B10) | none (imported from B10's source) | Partial workup 2026-12-14: notes rewritten in house form (simulator panel layouts, settled terminology fixing B10's drift: 玄黄 = Xuanhuang, 洞天 = grotto-heaven, 传法者 = Dao Transmitter, 新法 = New Method, 万仙 = Myriad Immortals), 15 categories (奇物 → `wonders`; abilities → `techniques`; equipment → `artifacts`; added `worlds`, `currencies and measurements`), markdown_notifications on, 21 queue titles stripped of 月票/合章 markers. No research/cover/blurb/tags (copied from B10). Swap ids with 10 when done. |
| 207 | Cultivation Simulator: Need a Brain? I Can Lend You One! | twkan (trad), alt novel543 | [Fanqie original](https://fanqienovel.com/page/7591282982313282585) stored separately in `original_url`. Ongoing. Gu Fan (18) lends martial aptitude and pig feed. Keep simulated lives distinct, second-person logs, synchronized traits vs Debt Point purchases. 15 categories, `markdown_notifications` enabled. Notes and approved cover in `logs/b207/`. Cover uploaded, blurb and 5 genres + 20 tags saved. **Done 2026-12-16:** All 346 TWKAN chapters accounted for (9 translated, 337 in queue at verification). Scrape batch URLs, headings and order match the TOC. Conversion clean, no gaps, duplicates, merged chapters or renumbering. Removed （修改版） from ch250 title. |
| 208 | Across the Heavens: Starting in the World of Wuxia | ixdzs.tw (Traditional) from position 152, biquge.tw (Simplified) positions 1–151 | [Fanqie original](https://fanqienovel.com/page/7239954742909078565) complete. Biquge firewall stopped the download. Resumed on ixdzs after matching the full TOC. Cover uploaded, approved blurb, 7 genres + 20 tags saved, 15 categories. Song Xuan 20, Song Qian 18. Panel changes Pet to Mount in ch58. Markdown notifications enabled. Notes and cover in logs/b208/. **Verified 2026-12-19:** Public, translation idle. All 1,542 source URLs accounted for. 244 saved through 245 (source skips 65, both installments retained in each of 107, 158 and 205). Second 223 saved as 224. Existing b208_sequential.py repair verified, 1,295 queued at 246–1540 match TOC positions 248–1542 in order. Cursor 1540, offset +19, no pending downloads or warnings. No further renumbering. Corrected 闪烁著名为 and 上赶著作死 in the queue. Saved ch120 source has 所着 for 所著, left untouched. |
| 209 | Villain: My Little Brother Is the Chosen One | JPXS123 (Traditional), WFXS extras | **Done 2026-12-18.** [Fanqie original](https://fanqienovel.com/page/7097114126693960704) complete. Chubby Bunny (家养了只肥兔). Private, cover uploaded, blurb and 6 genres + 22 tags saved. 15 categories and Markdown notifications enabled. Twins Qin Feng and Qin Hao born three years apart, 15 and 12 by ch44. Flag sexual material involving minors for review and omit sexual detail. Notes and cover in `logs/b209/`. All 2,095 queued in order, 0 translated. JPXS123 1–2082, approved split of ch1459 from 1458 with original heading and prose preserved, corrected 吸乾元阳 → 吸干元阳 in 2012. WFXS 13 side stories appended as 2083–2095 with source URLs in metadata. Main cursor stays at 2082. Verified every URL, heading and position, conversion clean, no duplicates, gaps or watermarks. |
| 210 | Madam, Please Respect My Profession | 69shuba (Simplified), TWKAN source ch556 | [Qidian](https://www.qidian.com/book/1037934883/) complete. New Moon (尹新月yue). Cover uploaded. Approved description, 7 genres + 21 tags saved, 14 categories, Markdown notifications enabled, footnote cap 4. Notes in logs/b210/. Lu Zhan, Chu Wantang and Liuhua 16, Huarui 15 in flashback. Omit sexual detail involving minors and flag for review. **Done 2026-12-19.** Public. 33 saved unchanged, 594 queued. All 636 TOC entries accounted for. Cleaned 214 headings. Removed announcement 86 and verified duplicate at TOC 629, dismissed two leave notices. Restored TWKAN 556 as 555. Finale 623, four side stories 624–627. Verified text and URL order, 1–627 continuous, no duplicates or pending entries. Cursor at final TOC entry, number 627, offset +1, warnings cleared. |
| 211 | The Beast Within the Circle | [TWKan](https://twkan.com/book/116088.html) (Traditional) | 2026-12-19. [Qidian original](https://www.qidian.com/book/1050436454/), Black Ring (黑环). Cover uploaded, blurb, 7 genres and 20 tags verified. Chinese General, 15 categories, no notification panels, footnote auto-apply on (4). Finny Fortis = Lucien, 17 in ch68. Boundary Sight, sympathetic transformation. Files in `logs/b211/`. Public at recheck, 2 saved and 123 queued. All 125 story URLs accounted for in order, no merges, watermarks or duplicates. Fixed 领导著名为 and 对著称赞 in 67 and 104 (source 105). **Done 2026-12-19:** TWKan position 97 is the launch notice 上架！ only. Approved renumbering via `logs/b211/renumber.py --apply` moved headings and numbers 98–126 → 97–125, keeping positions and content intact. Verified 1–125 complete in order, cursor at source 126 as chapter 125, offset −1, warning cleared. Publisher count discrepancy unresolved. |
| 212 | I Quietly Became the Big Boss of the Starter Village | [TWKAN](https://twkan.com/book/69013.html) (Traditional) | [Fanqie](https://fanqienovel.com/page/6959085138101668900), Blue Robe (青衫格). Public at recheck. Cover uploaded, approved blurb, 6 genres + 20 tags, notes and 15 categories verified. Markdown notifications on, footnotes on (4). Bu Fan / Wang Lin, Dani, Xiaoman’s audible thoughts distinct from Dad Check-In System. Files in logs/b212/. Download idle, 37 saved + 953 queued. Verified 990 TWKAN URLs and titles in order, no duplicates of prose, merges or watermarks. Corrected 边聊著作坊 → 边聊着作坊 in queued 602. **Pending approval** of preview.py plan (dry run continuous 1–992). Insert WFXS 210 木雕 and TWKAN 254 旱灾 from local captures, shift second 890 一心向善？ through 950 棋道法相 to 891–951 (61 rows). No drops. Cursor at 992, offset 0. Recheck active rows before any repair. |
| 213 | God-Level Demon Lord | 69shuba (Simplified), TWKan alternate | [Qidian](https://www.qidian.com/book/1004890081/), Ram (拉姆). Public at recheck. Cover uploaded, approved blurb, 7 genres and 20 tags saved. 15 categories, Markdown notifications enabled, footnote auto-apply on (4). Notes in logs/b213/. Xia Ping 18. Keep both author announcements at 111 and 132 and preserve numbering per user. Done 2026-12-20. Verified 2,964 numbered URLs in order (183 saved including both announcements, 2,781 queued), 16 unnumbered notices skipped by scraper. Corrected 散发著 to 散发着 in queued 697. No gaps, duplicates, merges or warnings. |
| 214 | Cautious Cultivation: One Grab, Instant Decomposition | WFXS 1–284, TWKAN 285–512, Novels.com.tw 513–529 (Traditional) | [Fanqie](https://fanqienovel.com/page/7623805331092540440), Ahoge Gosling (呆毛的小鹅). Public at recheck. Cover uploaded, approved blurb, 6 genres + 20 tags, 16 categories and notes verified. Markdown notifications on, footnotes on (4). Fang Yuan 18 in ch52, normalize 苏远 slips. **Done 2026-12-20.** Approved repair via logs/b214/repair.py. 55 numbers and headings corrected (first 183 → 182, second 259 → 359, second 450 through 502 → 460–512). Three bonus markers removed. Appended 17 chapters with source URLs. Verified 529 distinct chapters in order, 156 saved unchanged and 373 queued before resuming 157–300 with prior settings. TWKAN cursor at last URL (heading 502) as 512, offset +10, warnings cleared. Watch for overlap with manually imported 513–529 when TWKAN catches up. |

| 216 | You're Cultivating All Wrong! | [Novel543](https://www.novel543.com/0517631168/) (Traditional) | [Fanqie](https://fanqienovel.com/page/7445655134052289560), Spotless (一沉不然). Created private 2026-12-20, public on recheck. First 50 continuous, 28 repeated headings removed from prose, ch3 所著/虞红裳著/国号乾/乾都 restored. Liu Lingsha 12–13, Xu Qing's master Jiang Yunxi. No system. Approved cover uploaded and verified with both derivatives. Approved blurb, 7 genres, 20 tags, notes and 14 categories verified. Markdown notifications off, footnotes on (4). 2026-12-21 download idle. 150 saved including approved placement of 123, 876 queued, 488 瀚海宗 parked. All 1,027 URLs accounted for, no duplicate prose or merges. Removed glued headings and corrected queued conversion errors at 160, 343, 370, 533, 650, 939. Saved ch3 source reconverted, English Qian correct. **Pending approval** place 488 and correct later 777/827/828 → 778/837/838 in place, keeping all text. Recheck before edits and clear warnings only after verification. Files in logs/b216/. |

| 217 | Heaven's Chosen Prodigy | [TWKAN](https://twkan.com/book/55347.html) (Traditional) | [Xiaoxiang](https://m.xxsy.net/book/25355137601198704), Imperfect Divinity (梵缺). **Done 2026-12-21.** Public at recheck. Approved cover and both derivatives, description, 6 genres, 20 tags, notes and 15 categories verified. Xie Jiuniang 11 in ch1, 12 by ch26. Time visions kept in prose, Markdown notifications off, footnotes on (4). All 506 source URLs in order, 91 saved unchanged and 415 queued at verification. Six ads removed (111 characters, two per-book patterns added), 159 伱 → 你, 属於敖家 → 属于敖家 in 298 and 由於敖续 → 由于敖续 in 434. Repeated titles 47/292, 101/328 and 102/329 are distinct chapters. No gaps, merges, duplicate prose or renumbering. Cursor 506, offset 0, no warnings. Files in logs/b217/. |

| 218 | Rules Horror: My Ability Is a Little Weird | [Novel543](https://www.novel543.com/1108629674/) (Traditional), WFXS, TWKAN, Novels.com.tw alternates | [Fanqie](https://fanqienovel.com/page/7201113723660930063), Pale Epoch (苍白纪元). Created private 2026-12-21. Approved cover v2 and derivatives, description, 6 genres, 20 tags, 15 categories and notes verified. Chinese General, Markdown notifications on, footnotes on (4). Jiang Ming adult (163, 188), student role age unstated. Home Alone, Ward Seven, Vending Machine, Sanity. Files in logs/b218/. **Done 2026-12-21.** Public on recheck. Translation stopped after 83, auto-process off. Approved logs/b218/repair.py --apply corrected the second 560 to 590 in place, removed 70 duplicated headings, fixed 榨乾学生 → 榨干学生 in 631 and tidied 78 titles including nine suffixes. Kept 356 尾声（五） as on page. Verified all 782 unique chapter texts against Novel543 exports and URLs in order, 83 saved unchanged and 699 queued. Positions unchanged, cursor 782, offset 0, warning cleared. |

| 220 | I Quietly Became a Sage, and Heaven Wants Me to Raise Horses? | [69shuba](https://www.69shuba.com/book/58953.htm) (Simplified) | [Qidian](https://www.qidian.com/book/1040307982/), Let Me Laugh (任我笑). **Done 2026-12-21.** Created private, public at recheck. Approved cover and derivatives, blurb, 6 genres, 20 tags, notes and 15 categories verified. Markdown notifications on, footnotes on (4). Gu An 15 in ch1, 16 in ch2. Lifespan sheets vs appraisal, reincarnation vs simulation. Preserve 太乾 and 鸿乾. All 1,131 numbered URLs and texts verified in order (32 saved, 1 processing, 1,098 queued). Retained launch announcement 66. Scraper skipped two unnumbered posts at TOC 194 and 1133. All 14 repeated titles have distinct prose. No gaps, merges, watermarks, duplicate chapters, warnings or renumbering. Offset 0. Files in logs/b220/. |
| 221 | Why Would You Mess with Her? Her Sanity Is Only 20! | Novel543 (Traditional), WFXS alternate | 2026-12-22. [Fanqie](https://fanqienovel.com/page/7434528484887628862) complete. Wind and Rain (不有风兼雨). Private, Chinese General, conversion on. First 50 in order, no merges or watermarks. Approved cover and derivatives, blurb, 6 genres, 19 tags, 15 categories and notes verified. Markdown notifications on, footnotes on (4). Review chs328–331 for accelerated aging. Files in logs/b221/. Download idle. All 460 distinct texts, URLs and headings verified in order. Clean conversion, no merges or watermarks. 0 saved. **Pending approval** shift second 406 through first 422 by +1 and second 422 through 458 by +2 (54 queued numbers and headings only). Keep all content and positions. Recheck before edits, set cursor 460 and offset +2, then clear warnings. |

| 222 | Supreme Fortune: A Thousand Years of Quiet Cultivation | [TWKAN](https://twkan.com/book/6619.html) (Traditional) | 2026-12-22. [Qidian](https://www.qidian.com/book/1026562582/), Let Me Laugh (任我笑). Public on recheck. Approved cover v1 and three derivatives, blurb, 7 genres, 20 tags, 15 categories and notes verified. Markdown notifications on, footnotes on (4). Han Jue 11, 16 at activation, 18 before Xing approaches. First 50 cleaned (129 lines and five posting markers), strip_trailing_junk enabled. Download idle. All 1,192 numbered URLs checked against export receipts in order, distinct prose, five repeated titles, no merges or conversion issues. All five unnumbered entries promotional. **Pending approval** dismiss four parked posts (comic announcement already skipped) and subtract one from headings 961–first 973, 1047–first 1125, 1130–first 1131 (94 numbers and headings in place). Final cursor 1192, offset 0. Active translation through 500, 89 saved and 1,103 queued at audit. After idle refresh queue_audit.py, regenerate queue_clean.py 222 --rules rules.json (309 lines at audit), preview queue_repair.py 222 --operations cleanup.json --markers --sequential (293 markers at audit), recheck and clear warnings only after approved repairs. Saved sources 53/54/69/71/83/85/88 have residual ad fragments, untouched. Files in logs/b222/. |

| 223 | The Game of the Defiled World | [TWKAN](https://twkan.com/book/116073.html) (Traditional), Novels.com.tw alternate | 2026-12-22. [Qidian](https://www.qidian.com/book/1050342614/), Everfloating Fish (不落鱼). Created private, Chinese General, conversion on. Approved cover and derivatives, description, 6 genres, 20 tags, notes and 15 categories verified. Markdown notifications on, footnotes on (4). Jiang Ming remembers age 24. Files in logs/b223/. Download idle, all 258 distinct chapters verified by URL, text and heading in order. Removed 11 title suffixes, stray b in 152, duplicate heading in first 107 and corrected 代表著作为 → 代表着作为 in source 228. No merges or watermarks. **Done 2026-12-22.** Both 107s distinct. Approved logs/b223/repair.py --apply shifted second 107 through 257 to 108–258. Verified 1–258 continuous, 92 saved unchanged, 166 queued, all positions and prose preserved. Cursor 258, offset +1, warning cleared. Resumed at 93 with original settings and remaining 408-chapter allowance. |

| 224 | Cultivation: One Trait a Century, and Simulations Count Too? | [TWKAN](https://twkan.com/book/124316.html) (Traditional) | 2026-12-22. [Qidian](https://www.qidian.com/book/1051043645/), Late Bloomer Lu (大器晚成陆慎行). Private, Chinese xianxia, conversion on. Approved cover v1 and three derivatives, blurb, 6 genres, 19 tags, notes and 15 categories verified. Markdown notifications on, footnotes on (4). Lu Cheng 100, Wang Yi 13–14 at entry, 22 at marriage. Track ages and aliases by simulation, traits synchronize immediately. Verified 114 distinct queued chapters in TOC and export order, 0 saved. Trimmed 114 titles, removed 14 repeated headings, rejoined 12 split sentences, restored 109 乾 spellings including ch16 玄乾交幽岚 (protect against reconversion), fixed ch3 and ch49. Audit title differences reflect deliberate cleanup. Some broken panel delimiters in 65–68 and 105–114 covered in notes. No gaps, merges, watermarks, warnings or renumbering. Cursor 114, offset 0. Mirror behind original. Files in logs/b224/. |

| 225 | Wait, I've Got Connections in the Survival Game! | [TWKAN](https://twkan.com/book/64787.html) (Traditional), WFXS and Novels.com.tw alternates | 2026-12-22. [Qimao](https://www.qimao.com/shuku/1655669/) complete. Mad to Death (气死我了). Created private, public on recheck, Chinese General, conversion on. Approved cover and three derivatives, blurb, 7 genres, 19 tags, notes and 15 categories verified. Markdown notifications on, footnotes on (4). Chu Yi'an 3210, You Che 2991876542, Lu Qingyuan's roles, Treasure Box, separate death rules from ch142. First 50 cleaned (14 revision labels and 闪烁著名为 → 闪烁着名为 in ch8). Files in logs/b225/. **Download verified 2026-12-22.** All 1,082 distinct texts and URLs in TOC and export order, including both side stories. Only raw difference is ch8 above. No gaps, merges, ads, renumbering or warnings. Cursor 1082, offset 0. Translation active, 314 saved, 315 processing, 767 waiting at recheck. **Pending while active** read-only preview of 11 revision suffixes and 显著他了 → 显着他了 in 823. Once idle refresh queue_audit.py and compare_raw.py, rerun logs/b225/preview.py and review queue_repair.py 225 --operations pending.json. Leave saved chapters unchanged. |

| 226 | Cultivation: I Really Didn't Mean to Be a Simp! | [Novel543](https://www.novel543.com/0220605845/) (Traditional), Novels.com.tw and WFXS alternates | 2026-12-22. [Fanqie](https://fanqienovel.com/page/7377606731896982590) renamed 修仙：我靠系统当剑神. Eunuch Rainy Morning (雨晨公公). Private, Chinese xianxia, conversion on. First 50 in order, 0 saved. Removed repeated headings from prose in 5, 31 and 39. Ye Chen 18, Lin Ke'er 20 (ch14). Approved cover v1 uploaded and verified with three WebP sizes. Approved blurb, 6 genres, 20 tags, notes and 16 categories verified. Markdown notifications on, footnotes on (4). Files in logs/b226/. First 150 in order. Pending full download audit. Check TOC position 2185 headed 2165 before repair. |

| 227 | A Dark Witch at Hogwarts | [TWKAN](https://twkan.com/book/128837.html) (Traditional) | 2026-12-23. [Qidian](https://www.qidian.com/book/1051470240/), ongoing, Reluctant Writer (平生不爱码字). Private, Chinese General, conversion on. Approved cover and three derivatives, description, 8 genres, 19 tags, notes and 16 categories verified. Markdown notifications on, footnotes on (4). Aurora Hill 11, 12 by ch48. Preserve Magical Affinity / Magical Perception variations and SpecialisNarelio. Files in logs/b227/. **Mirror verified 2026-12-23.** 64 queued, 0 saved. All URLs and export receipts in order. Skipped publication notice at 55. Cleaned five heading markers and ten repeated headings. Renumbered source 56–65 to 55–64 in place. Verified prose, positions and continuity. Cursor at final URL as 64, offset −1 applies after notice, warnings cleared. Mirror lags publisher catalog. |

| 228 | Undead Made to Order | [TWKAN](https://twkan.com/book/129000.html) (Traditional) | 2026-12-23. [Qidian](https://www.qidian.com/book/1051662497/), Big Pancake, Little Sauce (大饼小酱). Private, Chinese General, conversion on. All 94 TWKAN entries through 95 verified against export receipts in order, no text differences, merges or watermarks. 0 saved. Cover v1 uploaded and verified with three WebP sizes. Approved insertion of [64 回来了](https://www.qidian.com/chapter/1051662497/945555211/) from the requested screenshot via logs/b228/insert64.py. Verified all 2,064 characters against transcription after quote and spacing normalization. 95 queued in order, 31 positions shifted, existing chapter numbers and texts unchanged. TWKAN omits 64 so exclude the manual row when comparing its 94 entries. Cursor 95, offset 0, gap warning cleared. Roger, Emma just over ten, status panels from ch2, 许愿 slip in ch2. **Done 2026-12-23.** Approved blurb, 7 genres, 19 tags, notes and 15 categories verified. Markdown notifications on, footnote auto-apply on (4). Bonewright, Lord of the Undead, Gloammoon Tower. Files in logs/b228/. |

| 229 | Lying Low as Human Resources in a Demonic Sect | [TWKAN](https://twkan.com/book/78813.html) (Traditional) | 2026-12-23. [Qidian](https://www.qidian.com/book/1043182343/) complete. Crane by the Moonlit Pond (鹤守月满池). Created private, public at recheck. Chinese xianxia, conversion on. Approved cover and three derivatives, blurb, 6 genres, 20 tags, notes and 15 categories verified. Markdown notifications on, footnotes on (4). Removed 50 domain-free banners (900 characters) via per-book twkan whole-line rules in both scripts. Lü Yang 18, distinguish 寿元 from 年龄, coercion both lives ch2. Files in logs/b229/. **Download verified 2026-12-23.** All 1,454 distinct texts, URLs and headings in TOC and receipt order including numbered launch note 118 and 13 side stories. No gaps, merges, banner recurrences, warnings or renumbering. Cursor 1454, offset 0. Added anchor upgrades and review flags for 830 and 1443. **Cleanup complete.** Approved dismissal of cross-promotion f49cda4e6c93 at TOC 526, zero pending. Removed 133 stray lines from 129 queued chapters and 28 posting suffixes via logs/b229/approved.py. Verified all 1,454 numbers, waiting positions and text changes. Saved 233, 237, 249 and then-processing 297 all have clean English titles without edits. Finale marker preserved. Public, translation active through at least 297. |

| 230 | Has He Ascended Yet? | [TWKAN](https://twkan.com/book/90529.html) (Traditional), Novels.com.tw, STO9 and IXDZS.tw alternates | 2026-12-23. [Qidian](https://www.qidian.com/book/1042665043/) ongoing. Can't Lose (裴不了). Created private, public on recheck. Chinese xianxia, conversion on. Approved cover and three WebP sizes, blurb, 7 genres, 21 tags, notes and 15 categories verified. Markdown notifications on, footnotes on (4). Perfected Zhiguang (凪光真人), distinguish 桐光 and 妃光. **Verified 2026-12-23.** 758 distinct main chapters checked against exports. Approved cleanup through 758 including 81 ads, 1,061 Zhiguang spelling repairs, seven 於敖 conversions and OCR debris. Contextual reconstructions in 105/177 and 28 icon-damaged chapters. Approved 567 renumbers in place with all existing positions and prose preserved. Appended 11 verified side stories with source URLs at 759–769. Four unavailable extras, leave notice 請假條 remains parked. Verified 769 unique texts continuous, saved 1–77 unchanged in Chinese and English, 692 queued. TWKAN cursor URL at 758, local cursor 769 and offset +11 for next update, warnings cleared. Original automatic translation settings restored via waiting request 1291 starting at 78. Files and snapshots in logs/b230/. |

| 231 | From Martial Sect to Immortal Sect | Novels.com.tw 1–84, [TWKAN](https://twkan.com/book/90231.html) 85–903 (Traditional), STO9 and 69Shuba alternates | 2026-12-24. [Qidian](https://www.qidian.com/book/1046597676/) ongoing. Let Me Laugh (任我笑). Created private, public on recheck. Chinese xianxia, conversion on. Cover v2 and three derivatives, approved blurb, 7 genres, 20 tags, notes and 16 categories verified. Markdown notifications on, footnotes on (4). Li Qingqiu 16, Li Sijin 10. Distinguish loyalty to head and sect, copied Fates and inherited arts. Files in logs/b231/. **Download audited** through TWKAN heading 904, local 903, offset −1. Novels.com.tw returned 404 from mid-84. Restored 24 and 84 from TWKAN. Cleaned OCR and ad fragments, normalized headings, removed duplicated halves in 366 and 372 and six approved repeats of 430–432 and 455–457. Verified 903 distinct texts, ordered URLs and receipts against recorded edits, warnings cleared. 85 saved, 818 in queue including 86 processing. No saved English changes needed for reviewed fixes. Contextual repairs include 441 and 476. Chapter 600 breaks off before prompt on TWKAN, STO9 and IXDZS. Two garbled lines removed in 882. Mirror behind publisher. Cross-promotion 89bfc70fb933 at TOC 893 parked. |

| 232 | Make the Immortal Sect Great Again! | [STO9](https://sto9.com/book/14034.html) (Traditional), TWKAN alternate | 2026-12-24. [Qidian](https://www.qidian.com/book/1049107474/) ongoing. Crane by the Moonlit Pond (鹤守月满池). Chinese xianxia, conversion on. Approved red hat v2 and three derivatives, blurb, 7 genres, 20 tags, notes and 16 categories verified. Markdown notifications on, footnotes on (4). Wang Ping 20, Scripture of Great Peace, the Morgue. Created private, public on recheck. Download idle. All 508 URLs in export order, 499 numbered receipts, 8 notices and parked 0ec24d59e09b identical to 466. Early cleanup through 97 verified. **Done 2026-12-24.** Approved repair via logs/b232/repair.py. Restored STO9 257/263/264/266 and 471–473 from TWKAN, removed 465 identical to 464, dismissed parked duplicate. Kept both 201/202 pairs and side story 348. Corrected 167 numbers, 89 title suffixes, 27 banners, posting and OCR artifacts including contextual punctuation. Verified 498 distinct chapters in order, 20 saved unchanged in Chinese and English and 478 queued with positions preserved. Cursor 498, offset −2, warnings cleared. Translation resumed at 21 with original options. Files in logs/b232/. |

| 233 | One Trait a Year, and Simulated Years Count Too? | [Novel543](https://www.novel543.com/1105676030/) (Traditional) | 2026-12-24. [Fanqie](https://fanqienovel.com/page/7583949514948496409), Big Six (六大六子). Private, conversion on. WFXS moved to last alternate before ingest. Approved cover v1 and derivatives, blurb, 6 genres, 20 tags, notes, 16 categories verified. Markdown notifications on, footnotes on (4). 817/817 checked in order, cursor 817 offset 0. Novel543 816 error page, Biquge 816 verified and appended before primary 817 backfill. Standard batch audit flags manual 816, logs/b233/check.py verifies all exports with that exception. Removed 123 repeated headings from waiting rows. Saved 13 and 25 retain source headings only, ch4 《活著》 retained. No saved or processing edits. Translation active, 106 saved and 711 queue at check. |

| 235 | Text-Based Wuxia: A Midnight Tryst with the Gang Leader's Wife | [Novel543](https://www.novel543.com/1010693801/) (Traditional), five alternates | 2026-12-25. [Fanqie](https://fanqienovel.com/page/7636702239288986649), Setting Sail (我想下海). Private, Chinese General, conversion on. First 50 receipts verified, eight repeated headings removed and ch1 蝉鸣声在窗外响起。 restored from Novel543 page via logs/b235/opening_cleanup.py. Chen Xuan plays Chen Siming, age 16 in ch3 and 45, called 17 in ch29. Review ch7–9 and 31–35. Approved cover v1 uploaded and verified with three WebP sizes. Approved synopsis, 7 genres, 20 tags, notes and 17 categories verified. Markdown notifications on, footnotes on (4). Public on recheck, translation active. **Download audited** through 749 including three new chapters. Verified 749 distinct texts and ordered URLs against receipts via compare_raw.py and logs/b235/verify_text.py. Removed 151 repeated headings in total and 42 posting suffixes. Queued corrections 所著 in 193 and 乾 twice in 205 reconverted on save, English verified correct. No saved or processing edits. 242 saved, 507 in queue at audit. **Pending approval** second 703 and following 704/705 → 704–706 in place. Rerun queue_repair.py 235 --sequential for fresh preview when idle. Keep all prose and positions, verify before clearing warning. |

| 236 | Can I Still Be a Background Character After Growing Tentacles? | [TWKAN](https://twkan.com/book/130279.html) (Traditional) | 2026-12-25. [Fanqie](https://fanqienovel.com/page/7680581182005726233) complete. Little Orange Bunny (小橘兔). Created private, public on recheck. Chinese General, conversion on. Approved cover v1 and three derivatives, blurb, 7 genres, 21 tags, notes and 15 categories verified. Markdown notifications off, footnotes on (4). Xie Shen 23. **Done 2026-12-25.** All 202 translated and saved including four side stories, queue empty, ordered URLs and receipts verified by logs/b236/verify_edits.py. User authorized saved corrections. Restored 116 谢沈 spellings including post-save reversions, 过于坦然 in 5, punctuation in 177 and removed holiday greeting from 70. No unexplained differences. Conversion reruns would change 32 chapters, recheck after retranslation. English screening found no confirmed errors. Cursor 202 offset 0, no warnings or parked chapters. Routine TOC sweep 16470 queued. |

| 237 | Taboos of the Living | [WFXS](https://www.wfxs.tw/xiaoshuo/37703/) 1–50, [TWKAN](https://twkan.com/book/129721.html) 51–522, WFXS from 523 (Traditional) | 2026-12-25. [Fanqie edition](https://fanqienovel.com/page/6568661754966969358), Ninth Master of Thieves (盗门九当家). Created private, public on recheck. Chinese General, conversion on. Approved cover v1 and three derivatives, description, 7 genres, 19 tags, notes and 16 categories verified. Markdown notifications off, footnotes on (4). Zuo Shisan nine in ch1 and eighteen in ch3. Perfected Lu appears 12–13, actually 45. Files in logs/b237/. Approved align.py placed 117, 344, side story 361 and 367. Renumbered saved 346–361 to 345–360, verified unchanged IDs, titles and bilingual text. No parked entries. Cleaned 51 queued titles. Chapter 29 English clean. Verified 685 distinct saved chapters, URLs and source texts against both catalogs and exports including partial batch 16523 via final.py --raw. Zero queued. WFXS firewall blocked 686. Primary subsequently changed back to TWKAN (522, unlinked), cancelling retry 16523. Pending 686–734, no open tasks. Check 700–708 for duplicate numbering fragments when available. |

| 238 | I Became a Girl, So Why Should I Be a Femme Fatale? | [TWKAN](https://twkan.com/book/128527.html) (Traditional), Biquge alternate | 2026-12-25. [Qidian](https://www.qidian.com/book/1049589488/), Young Leaves and Wine (若叶和酒). Created private, public on recheck. Chinese General, conversion on. Approved cover v1 and three WebP sizes, blurb, 7 genres, 19 tags, notes and 16 categories verified. Markdown notifications off, footnote auto-apply on (4). Yan Zhuo 18 (31, 154), Ruyan, Xie Mi and Lu Zhixue. **Mirror verified 2026-12-25.** 159 distinct chapters in URL and receipt order, two unnumbered notices skipped. Confirmed [alternate numbering](https://www.dingdian12345.com/book/252291/). Authorized logs/b238/repair.py shifted 159–160 to 158–159, removed two repeated headings. Cursor 159, offset −1 for future additions, no warnings. Standard audit applies offset retroactively to 1–157. verify_edits.py confirmed all texts against receipt-checked snapshot, positions unchanged. Nine saved unchanged. Translation resumed at 10 with original options. Mirror behind publisher. |

| 239 | Surviving the Apocalypse One Glitch at a Time | [Novel543](https://www.novel543.com/1022662601/) (Traditional), TWKAN and Biquge alternates | 2026-12-25. [Fanqie](https://fanqienovel.com/page/7385236514088684606) complete. Aspiring Freeloader (梦想当米虫). Created private, public on recheck. Chinese General, conversion on. Shi Jinwei in her twenties (38), no central romance. Approved cover v1 and three WebP sizes, blurb, 6 genres, 20 tags, notes and 16 categories verified. Markdown notifications on, footnotes on (4). **Download audited.** logs/b239/check.py verified 528 distinct texts and ordered URLs against 11 exports and receipts. Saved source headings 67/72/84 contain first sentences, English verified intact. Ch1 introductory joke absent in export. Active translation, 87 saved and 441 in queue at audit. No saved or queue edits. **Pending approval** shift original 25 through first 525 down one (501 entries including saved), retain both side stories. Final offset 0. Refresh audit when idle, recheck saved IDs and regenerate queue_clean.py 239 --strip-prefix --replace 别著名牌 别着名牌 (53 waiting prefixes and 287/408 at audit). Preserve prose and positions. Clear warnings only after verification. |

| 240 | I Dominate the Survival Game with an Evil Ghost on My Back | [Novel543](https://www.novel543.com/0312649550/) (Traditional), TWKAN and Biquge alternates | 2026-12-25. [Fanqie](https://fanqienovel.com/page/7441599192570530878) complete. Stranger in White (陌肆白). Created private, public on recheck. Chinese General, conversion on. Approved cover v1 and three derivatives, blurb, 8 genres, 21 tags, notes and 16 categories verified. Markdown notifications off, footnotes on (4). Nan Yue 20, review 313 and 324. **Download audited.** All 735 distinct texts and URLs in order across 15 batches. 731 matched receipts with no differences, three parked texts verified, author afterword skipped at 735. Translation active, 43 saved and 688 in queue at audit. No chapter edits. **Pending approval** place 370, 399 and 728, correct second 278 to 378, 780 to 580 and first 694 to 693. Preserve both copies of repeated part labels. Check 316, 392, 588 and 708 for arc labels. Restore 132 乾庭 spellings in waiting rows and one in parked 728, fix 原著名 to 原住民 at 641. See logs/b240/check.py, checked.txt and cleanup.json. Refresh when idle, protect Wen Qianting on reconversion, verify all 734 before clearing warnings. |

| 241 | Reborn as the Grandpa in the Ring, I Just Want to Retire | [68STO](https://www.68sto.com/stoinfo/ChuanYueChengLaoYeYe_KaiQiTangPingRenSheng.html) (Traditional), TWKAN, Novels.com.tw, WFXS and Biquge alternates | 2026-12-26. [Fanqie](https://fanqienovel.com/page/7532920335184710680) ongoing. Lazy Parachute (降落伞爱摸鱼). Created private, public on recheck, Chinese xianxia, conversion on. Approved cover v1 and three derivatives, blurb, 6 genres, 21 tags, notes and 16 categories verified. Markdown notifications off, footnotes on (4). Lin Yu plays Xuanchenzi, Su Ming about ten, thirteen in ch42, fourteen in ch72 and sixteen by ch95. **Verified 2026-12-26.** All 852 distinct texts and URLs verified in order against 18 export batches after approved repairs. Renumbered 268–431 in place, cleaned 330 and 521 titles, retained both 山门静默见 installments. Restored 119 masked spans using TWKAN and context (太阴水 in 848–852), fixed 万象, conversion, punctuation and kinship, removed three embedded heading lines and one promo. Saved ch4 English corrected to Grand Art of Bamboozling. No unexplained differences. Check ch92 所著 after any reconversion. Cursor 852, offset 0, warnings clear. Translation active, 88 saved and 764 queued including 89 processing. See logs/b241/verify.py and end.py. |

| 242 | 13 Mink Street | [TWKAN](https://twkan.com/book/2765.html) (Traditional, primary), [69shuba](https://www.69shuba.com/book/51238.htm) (Simplified, ch92 and 200–967) | 2026-12-26. [Qidian](https://www.qidian.com/book/1030870265/), 纯洁滴小龙. Verified 1–967 (100 saved, 867 in queue including one processing). 966 main chapters plus A New Summons. Reconciled 974 primary entries including 81 unparsed story headings and 12 nonstory posts. Five missing chapters restored. Dis bonus empty on both mirrors carrying it. See logs/b242/source-map.json (n final, j TWKAN position or negative alternate position for gaps, i alternate position). Cursor 967, offset +4, no pending entries. Cover v1, description, 9 genres, 18 tags, notes and 14 categories verified. Footnotes on at 4, notifications off, opening reading marker filter on, broken_line off. Fixed dialogue quotes in 59 saved chapters. Created private, public at final check. |

| 243 | Global Catastrophe: I'm Really Not Crazy! | [Biquge](https://www.biquge.tw/book/12905225/) (Simplified), WFXS alternate | 2026-12-27. Keyboard Ghost (键盘鬼). Private, Chinese General, original URL unverified. Approved cover v1 uploaded and verified with three WebP sizes. Blurb, 7 genres, 20 tags, notes and 16 categories verified. Markdown notifications on, footnotes on (4). Shen Mo 24, Lin Xiaoshu 14, Xiaorou about 7–8. **Mirror verified 2026-12-27.** 104 queued, 0 saved. Three exports in receipt and TOC order with zero text differences. All headings match directly. Audit conversion flags in 84 chapters and title flags at 69/83/97 come from 沈默 → 沉默. Preserve all 1,215 name occurrences in prose. Cursor 104, offset 0, warnings clear. Later chapters unavailable on both mirrors. Files in logs/b243/. |

Other open items: book 14's (identical) and book 78's (near-identical) frozen
scan prompts await the user's answer. Uncommitted: `trad_simp.py`,
`tests/test_trad_simp.py`, `modules/twkan.py`, `tests/test_twkan_ad_stripper.py`.
The admin service needs `restart_t9.py` to load the two-pass converter and the
new ad-stripper default.
