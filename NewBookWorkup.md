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
| 205 | My Simulated Path to Immortality (2026 retranslation of B10) | none (imported from B10's source) | Partial workup 2026-12-14: notes rewritten in house form (simulator panel layouts, settled terminology fixing B10's drift: 玄黄 = Xuanhuang, 洞天 = grotto-heaven, 传法者 = Dao Transmitter, 新法 = New Method, 万仙 = Myriad Immortals), 15 categories (奇物 → `wonders`; abilities → `techniques`; equipment → `artifacts`; added `worlds`, `currencies and measurements`), markdown_notifications on, 21 queue titles stripped of 月票/合章 markers. No research/cover/blurb/tags (copied from B10). Swap ids with 10 when done. |

Other open items: book 14's (identical) and book 78's (near-identical) frozen
scan prompts await the user's answer. Uncommitted: `trad_simp.py`,
`tests/test_trad_simp.py`, `modules/twkan.py`, `tests/test_twkan_ad_stripper.py`.
The admin service needs `restart_t9.py` to load the two-pass converter and the
new ad-stripper default.
