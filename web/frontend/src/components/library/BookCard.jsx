import { Link } from 'react-router-dom'
import { Star } from 'lucide-react'
import { MarsIcon, VenusIcon } from '../ProtagonistBadge'
import { getSpecialTag, hasEditorsChoice } from '../../utils/specialTags'
import { tagsWithLanguage, isNewlyAdded } from '../../lib/libraryFilter'
import { relativeTime } from '../../lib/relativeTime'
import BookCover, { CoverProgress } from './BookCover'
import { statusChipClass } from './theme'

// Shared text metrics, so every card in a row has the same height: a two-line
// title block, then one-line author and meta rows.
export const CARD_TITLE = 'mt-2 font-serif font-medium text-sm leading-snug line-clamp-2 min-h-[2.75em]'

// The gilded bookmark that marks an editor's pick: the only badge on a cover.
export function EditorsMark() {
  return (
    <span title="Editor's choice" aria-label="Editor's choice"
      className="absolute top-0 left-2 z-10 w-5 h-6 flex items-center justify-center rounded-b-sm bg-gradient-to-b from-amber-300 to-amber-500 text-amber-950 shadow">
      <Star size={11} fill="currentColor" strokeWidth={0} />
    </span>
  )
}

// One book in the grid or on a shelf: the cover (art only, plus the editor's
// mark, a progress hairline and a desktop hover pane with the blurb), then
// three text rows: title, "New · author", "♂ Ch. N · 3h ago" (the chapter
// part links to the latest chapter).
export default function BookCard({ book, t, themeName, now = Date.now() }) {
  const tags = tagsWithLanguage(book)
  const editorsChoice = hasEditorsChoice(tags)
  const isNew = isNewlyAdded(book.created_date, now)
  const protagonist = getSpecialTag(tags)
  const total = book.total_source_chapters > 0 ? book.total_source_chapters : null
  const pct = total ? Math.min(100, Math.round((book.chapter_count / total) * 100)) : null
  const status = book.status && book.status !== 'ongoing' ? book.status : null
  const when = relativeTime(book.last_chapter_date, now)

  return (
    <div className="group min-w-0">
      <Link to={`/library/book/${book.id}`} className="block">
        <BookCover book={book} t={t} themeName={themeName}>
          {editorsChoice && <EditorsMark />}
          {/* Desktop hover/keyboard-focus pane: blurb only. Pointer-hover media query avoids stuck overlays on touch tablets. */}
          {book.description && (
            <div className="pointer-events-none absolute inset-0 hidden [@media(hover:hover)]:flex flex-col justify-end p-2.5 bg-gradient-to-t from-black/90 via-black/55 to-black/0 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 transition-opacity duration-200">
              <p className="text-[11px] leading-snug text-white/95 line-clamp-6">{book.description}</p>
            </div>
          )}
          <CoverProgress pct={pct} title={total ? `${book.chapter_count} of ${total} chapters translated (${pct}%)` : undefined} />
        </BookCover>
        <h3 className={`${CARD_TITLE} ${t.title} ${t.titleHover} transition-colors`}>
          {book.title}
        </h3>
        <p className={`mt-0.5 text-xs leading-4 ${t.author} flex items-baseline gap-1.5 min-w-0 min-h-[1rem]`}>
          {isNew && <span className={`shrink-0 text-[10px] font-semibold uppercase tracking-wide ${t.newText}`}>New</span>}
          <span className="truncate">{book.author}</span>
        </p>
      </Link>
      {/* Own link, outside the card's <Link> (anchors can't nest). */}
      <p className={`mt-0.5 text-xs leading-4 ${t.chapters} flex items-center gap-1.5 min-w-0 tabular-nums`}>
        {protagonist && (
          // Drawn icons, not the ♀/♂ characters: iOS takes those from its symbol
          // font, whose baseline sits below the text row.
          <span title={protagonist.raw} aria-label={protagonist.raw} role="img"
            className={`shrink-0 inline-flex ${protagonist.color === 'pink' ? t.femaleGlyph : t.maleGlyph}`}>
            {protagonist.color === 'pink' ? <VenusIcon size={11} /> : <MarsIcon size={11} />}
          </span>
        )}
        {book.latest_chapter != null ? (
          <Link
            to={`/library/read/${book.id}/${book.latest_chapter}`}
            title={`Latest: Chapter ${book.latest_chapter}${book.latest_chapter_title ? `: ${book.latest_chapter_title}` : ''}`}
            className="hover:text-indigo-500 transition-colors truncate"
          >
            Ch. {book.latest_chapter}{when && !status && <> · {when}</>}
          </Link>
        ) : (
          <span>{book.chapter_count} ch.</span>
        )}
        {status && (
          <span className={`shrink-0 px-1.5 rounded text-[10px] leading-4 font-medium ${statusChipClass(status, themeName)}`}>
            {status === 'ongoing-trial' ? 'trial' : status}
          </span>
        )}
      </p>
    </div>
  )
}
