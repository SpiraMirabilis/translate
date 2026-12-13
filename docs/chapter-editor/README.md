# Chapter editor

The admin translation workspace lives at `/books/:bookId/chapters/:chapterNum/edit`. See the implemented [desktop view](desktop.png) and [phone view](phone.png) with sample data.

- **Compare** keeps the source and English aligned. Select a source line number to focus its English line. Drag the divider or use the arrow keys to resize. Double-click the divider to reset it. On narrow screens the source appears above its translation.
- **Linked** switches to independent scrolling. Use this when paragraph breaks differ. On phones, open **Display settings** and clear **Align lines and scroll together**. Matching line numbers alone cannot guarantee that passages correspond.
- **Translation** hides the source. **Preview** renders the Markdown while preserving the underlying editing session. Find temporarily reveals the relevant text.
- **Review** opens proofreading, glossary, dictionary and retranslation actions. A whole-line suggestion shows the English target before you apply it. Partial selections support copying. Pronoun repair checks saved content and shows proposed changes. Applying either suggestion edits the draft. Undo and Save work as usual.
- **Review → Break down source line** opens a [word-by-word dictionary](word-breakdown.png) with a [stacked layout on phones](word-breakdown-phone.png). Select a word to jump to its readings and definitions. The editor preserves glossary terms and uses dictionary matches and browser word boundaries to split the rest. For an ambiguous split, select the exact phrase in the source pane and choose Dictionary.
- **Save** writes to the server. Ctrl+S or ⌘S also saves a title still being edited. **Draft on this device** indicates a successful local recovery write. If another editor has saved a different version, choose **Compare versions** before saving again.
- The chapter number opens navigation and renumbering. The publication status opens site scheduling and any configured WordPress controls.

## Original design review

The notes below describe the baseline and the initial proposal. The implementation keeps CodeMirror mounted under Preview, uses a dedicated repair preview endpoint and retains a compact navigation rail.

[Open the interactive study](index.html) locally in a browser. Choose **Show current editor** for the [desktop](1280.png) or [phone](390.png) baseline. The study uses nine sample pairs. Save is simulated, Preview shows a reading layout, and menus describe proposed actions. It does not call the application.

## Recommendation

Keep the continuous CodeMirror document, synchronized wrapping, draft recovery, version checks and book-wide replacement safeguards. Redesign the surrounding workspace. The recurring task is moving from a source phrase to the corresponding English passage, checking wording, and getting back to the same spot. Give that loop most of the screen.

### What I observed

I built a temporary copy of the frontend and used Playwright with Chrome on deva. Mocked API responses supplied a short title, a model name, one entity, 144 lines of repeated bilingual sample prose and no WordPress configuration. The admin sidebar was expanded on desktop. These are measurements for that fixture. The disconnected indicator reflects the isolated environment.

| Viewport | Current toolbar height | First text row starts | Proposed first row starts |
| --- | ---: | ---: | ---: |
| 1440 × 900 | 111 px | 159 px | — |
| 1280 × 720 | 155 px | 203 px | 138 px |
| 390 × 844 | 211 px | 307 px | 94 px at 390 × 720 |

At 1280 the metadata overlaps the Markdown buttons and Save drops to a second row. At 390 the English scroller has 257 px of height before opening a software keyboard. The study reclaims vertical space and spends some of it on larger text and paragraph spacing. Compare legibility with the number of visible pairs in a long proofreading session.

I typed at the end, toggled Preview twice, then pressed Ctrl+Z in the editor. The scroll position went from 4,991 px to zero. The typed suffix was still present when I checked the end after Undo. The text survived the round trip, but the undo history did not.

## Delivery order

### 1. Protect the editing session

* In [ChapterEditor](../../web/frontend/src/pages/ChapterEditor.jsx), Preview conditionally replaces [TranslationEditor](../../web/frontend/src/components/editor/TranslationEditor.jsx). Keep the view mounted, suspend hidden alignment measurements, restore focus and the top visible line with its pixel offset, then request a measurement. Open Preview near that passage. Hide formatting controls there. Test selection, Undo, Redo and scroll after a round trip near the end of a long chapter.
* Pronoun repair currently writes on the server before the callback asks whether to discard dirty edits. Require a successful save of the current version before starting. Prevent a late response from replacing a newer edit or another chapter. A subsequent API change could return a proposed diff for review before committing. Test failed saves and edits during the request.
* Make Save available across the editor route, including title editing. Commit the current title input before serializing. The current save shortcut lives on the translation host and the label always shows ⌘S. Respect modal ownership and show the platform shortcut. Distinguish **Unsaved**, **Draft on this device**, **Saving**, **Saved** and **Conflict**. Only claim local recovery after a successful storage write. Offer a copy of local text before reloading on conflict.
* Tab and Shift+Tab currently both insert spaces. Restore a keyboard exit, give the editor an accessible name, and make line actions visible on keyboard focus. Test the full path from title to text to Save without a mouse.

### 2. Reorganize the desktop workspace

* Use an editor-specific compact admin layout with a way back to full navigation. Preserve the global sidebar preference. Reserve a stable header for book, previous/next, chapter title, save state and Save. Truncate the book first. Keep publication destinations explicit inside Publish. Move model, counts and current line into a quiet status bar. Keep errors in a dedicated region.
* Use Compare, Translation and Preview as mutually exclusive modes. Remember the last editing mode. Default to Translation if there is no source. Place Find and Review beside the modes. Keep common Markdown commands on selection and all commands in a keyboard-accessible menu. Keep book-wide replacement scope unmistakable.
* Start at 42% source and 58% English, then remember the user's adjustment. Use proportional 16 px prose with a CJK-capable fallback, adjustable size, and optional monospace. Highlight both halves of the active pair. Reserve solid emphasis for search matches and quieter underlines for glossary entries. Verify wrapped rows after resizing, switching fonts and hiding the source.
* Exercise the real layout at 768, 1024, 1280 and 1440 px with long titles, WordPress enabled, search open, restore banners and save errors. Require visible Save and no overlap or horizontal page scroll. Do this before spending time on advanced review tools.

### 3. Make bilingual review direct

* Click a source line number to focus its translation. Preserve drag selection, dictionary double-click and entity clicks. Keep a visible action for the active line on touch. Search should reveal hidden source hits and return to the prior mode on close. The current source search rendering in [HighlightedChineseLine](../../web/frontend/src/components/editor/HighlightedChineseLine.jsx) drops entity actions across the matching line. Compose both kinds of marks.
* [RetranslateModal](../../web/frontend/src/components/editor/RetranslateModal.jsx) currently sends the result to a temporary annotation. Present current and suggested wording together. Offer Copy, Dismiss and an explicit undoable Apply for a confirmed target. Never infer a whole-line replacement from a partial source selection.
* Synchronized heights solve wrapping. Pairing still uses array positions. Inserting a hard return on one side shifts every later correspondence. Warn on count differences, offer independent scrolling, and confirm the actual target text before applying a suggestion. Equal counts alone cannot prove a match. Defer stored paragraph mappings until real examples establish how often splits and merges occur.
* On phones, prototype paired blocks with the source immediately above its translation and a translation-only mode. The HTML study uses separate editable paragraphs for demonstration. Production must retain continuous selection, paste and undo. Test CodeMirror block widgets with the real mobile keyboard and IME before committing to this layout. A lower-cost first release can show the active source passage above a continuous translation editor.

## Original study verification boundary

Chrome checks covered the baseline dimensions, Preview and Undo reproduction, and the study's layout, source-to-translation focus, typing, mode switching and screenshot toggle at 1280, 768 and 390 px widths. Other findings are from code inspection. No live repair, publication, database writes or physical-device testing were performed. Keep the existing [editor tests](../../web/frontend/src/pages/ChapterEditor.test.jsx) for slow saves, drafts, book replacement and wrapping, and add browser tests for geometry and editing continuity.
