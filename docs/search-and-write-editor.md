# Search & replace and the Write editor

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## Finding books in the admin catalog

`/books` requests 20 summaries at a time from `GET /api/books/catalog`. The server
searches the whole catalog by ID (including `#123`), title, source title, NovelUpdates
title, author or tag. Filters and the current page stay in the browser tab. The scope
counts describe the whole collection, while the result count reflects all filters.

Open a title to see its chapters at `/books/{id}`. The page fetches the selected
book and its chapter list, then renders 50 chapters at a time. Selections carry
across pages. **Select all** includes every chapter in that book.
**Search chapters** or Ctrl+F starts a text search with this book selected.

The edit form loads `GET /api/books/{id}` before it initializes. Catalog summaries
omit editable fields such as notes and descriptions. Book pickers continue to use
`GET /api/books/minimal` for IDs and titles.

## Search & Replace
- **Chapter-level**: Instant client-side search with match highlighting in both source and translated panes
- **Book-wide**: API-powered search across all chapters with cross-chapter navigation
- **Scopes**: Search translated text, source text, or both
- **Regex support**: Toggle regex mode for pattern-based search
- **Replace**: Single match or Replace All (translated text only — source is read-only)
- **Chapter titles are included.** `replace_in_chapters(..., include_titles=True)` rewrites `chapters.title` as well as `translated_content`, because the title is a separate column that terminology sweeps used to miss (book 69 kept "Pictographic Fist" in the ch74 title and "Cotton-Cloth Town" in the ch142 title long after the prose was fixed). Pass `include_titles=False` for prose only; the API request accepts the same field. The result dict reports `title_replacements` separately, and a chapter whose *title alone* matches still counts as affected.
- ⚠️ Plain (non-regex) matching is **case-insensitive**, so `"Terracotta warrior"` also matches the lowercase form and any plural containing it. Regex mode is case-insensitive too (`re.IGNORECASE`); where casing carries meaning, wrap the pattern as `(?-i:...)` or do a case-sensitive pass of your own.
- **Undo**: Book-wide Replace All stores a snapshot of content *and* title; one-level undo per book (in-memory, class-level `DatabaseManager._replace_undo` dict)
- **Global search modal**: Available from the Books page (`Ctrl+F`), searches across chapters and navigates into the Chapter Editor with search pre-loaded
- **API endpoints**: `POST /api/books/{id}/search`, `POST /api/books/{id}/replace`, `POST /api/books/{id}/undo-replace`
- **Frontend**: `useSearch` hook (`web/frontend/src/hooks/useSearch.js`), `SearchBar` component, `GlobalSearchModal` component

## Original works & the Write editor
The system also hosts **original fiction** written directly in the browser, alongside translations:
- **`books.is_original`** flag (migration 10) — set on the book create/edit form ("Original work" checkbox). Original books skip genre presets, store `source_language='en'`, and have empty `untranslated_content`.
- **WriteEditor** (`web/frontend/src/pages/WriteEditor.jsx`, route `/books/:id/chapters/:n/write`) — TipTap v3 WYSIWYG editor. The Edit button routes by `is_original`; `/edit` deep links redirect to `/write` for original books, so `/edit` stays the universal entry. **Translation books can opt in too** (secondary pen icon on the Books chapter row, or the URL directly) — their default stays the split-pane ChapterEditor, and the write editor shows a Languages icon linking back to `/edit`.
- **Storage stays Markdown line arrays** — `web/frontend/src/lib/writeMarkdown.js` converts lines ⇄ TipTap JSON. Parsing reuses chapterMarkdown's markdown-it instance (`parseMarkdownTokens`); serialization is hand-rolled with minimal escaping. **Every save runs `roundTrip()`** (serialize → reparse → canonical compare) and blocks on mismatch, so the editor can never silently rewrite content. Reader/EPUB/WordPress are untouched.
- **Tables are supported** in two storage forms. *Simple* tables (every cell = one paragraph, no breaks) stay GFM pipe tables — serializer reproduces both corpus styles byte-for-byte (`| --- |` padded for unaligned, `|:---|` compact for left-aligned chatgroup). *Rich* tables (XenForo-parity: multi-line cells, lists, blockquotes, multiple paragraphs) use whole-line sentinel markers with explicit terminators: `⟦TABLE⟧ ⟦TR⟧ ⟦TH:align⟧…⟦/TH⟧ ⟦TD⟧…⟦/TD⟧ ⟦/TR⟧ ⟦/TABLE⟧`, cell interiors = ordinary markdown lines. The serializer picks the form per table (`isSimpleCell` in writeMarkdown.js); grammar lives in chapterMarkdown.js (`parseTableRun`/`renderTable`) and is mirrored in output_formatter.py (`_parse_table_run`/`_render_table_html`, used by Reader parity, EPUB, HTML export, and WordPress via `render_lines_html`). bbcode.js maps sentinel tables 1:1 onto `[TABLE][TR][TD]` with block content in cells. In the editor, **Enter inside a cell inserts a hard break** (CellEnter extension; Enter in a list-in-cell still splits the item). Still blocked by the round-trip guard: merged cells, header cells outside row 0, headings/code/hr/nested tables/illustrations inside cells, literal `⟦…⟧` marker text. Malformed sentinel runs downgrade to literal text and open the editor read-only (`table:malformed`). Toolbar: insert-table + row/col controls when inside a table.
- **Empty-chapter creation**: `POST /api/books/{id}/chapters` `{title?, chapter_number?}` (defaults to max+1) — the "New Chapter" button on original books.
- **Server autosave**: 30s idle / 90s max while dirty; optimistic lock via `expected_translation_date` (409 on mismatch → conflict banner with reload/overwrite).
- **Revision snapshots**: `chapter_revisions` table (JSON line-array content, `kind` manual/auto, pruned to newest 50 manual + 20 auto per chapter; `db/revisions_repo.py`). Explicit save (Ctrl+S) records a `manual` revision; autosaves coalesce to one `auto` per 10 min. Endpoints under `/api/books/{id}/chapters/{n}/revisions` (`web/api/revisions.py`); restore snapshots current content first. History slide-over in the editor toolbar.
- **Writing features**: live word count, session counter, daily goal (localStorage), focus/typewriter mode (Ctrl+Shift+F, Esc exits), Reader-parity preview toggle, illustrations rendered inline as atom nodes (⟦IMG:id⟧ markers).
- **Underline & text color** (XenForo parity — no markdown form): inline `⟦⟧` sentinels in storage — `⟦U⟧…⟦/U⟧` and `⟦COLOR:#rrggbb⟧…⟦/COLOR⟧` (lowercase 6-digit hex canonical). Balanced pairs are swapped for `<u>`/`<span style="color:…">` AFTER sanitization (the ⟦FN⟧ pattern) by `replaceInlineSentinels` in chapterMarkdown.js / `_apply_inline_sentinels` in output_formatter.py; unmatched/misnested/invalid markers stay literal (and block saves via `sentinel:literal`). Markers inside code spans stay literal; a pair may span a whole code span; pairs never cross block boundaries. bbcode.js maps them to `[U]`/`[COLOR=#hex]`. Editor: StarterKit Underline (Ctrl+U) + TextStyle/Color (`@tiptap/extension-text-style`), color picker in MarkButtons; `FlexibleCode` overrides TipTap Code's `excludes:"_"` so code spans keep coexisting marks. Bare URLs containing marker brackets are rejected by `md.validateLink` (styled-but-unlinked) — linkify would otherwise swallow `⟦/U⟧` into the href.
