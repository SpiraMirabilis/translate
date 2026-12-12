import { Link } from 'react-router-dom'
import { ArrowRight, Star } from 'lucide-react'
import { bustUrl } from '../../services/cacheBust'
import { isSpecialTag } from '../../utils/specialTags'
import BookCover from './BookCover'

// The page's one focal point: today's editor's pick, on a backdrop made from
// its own cover (blurred and darkened, so the panel reads the same in every
// theme and the text on it is always light).
export default function Spotlight({ book, chapter, t, themeName }) {
  if (!book) return null
  const backdrop = book.cover_image
    ? bustUrl(book.cover_medium_url || `/api/public/books/${book.id}/cover/medium`)
    : ''
  const tags = (book.tags || []).filter(tag => !isSpecialTag(tag)).slice(0, 4)
  const bookUrl = `/library/book/${book.id}`

  return (
    <section aria-label="Editor's choice" className="relative isolate mb-10 overflow-hidden rounded-xl bg-slate-950 shadow-lg">
      {backdrop && (
        <img src={book.cover_thumb_url ? bustUrl(book.cover_thumb_url) : backdrop} alt="" aria-hidden="true" decoding="async"
          className="absolute inset-0 -z-10 h-full w-full scale-125 object-cover opacity-90 blur-2xl" />
      )}
      <div aria-hidden="true" className="absolute inset-0 -z-10 bg-gradient-to-r from-slate-950/85 via-slate-950/60 to-slate-950/30" />
      <div className="flex items-center gap-4 p-4 sm:gap-7 sm:p-7">
        <Link to={bookUrl} className="group w-24 shrink-0 sm:w-36" tabIndex={-1} aria-hidden="true">
          <BookCover book={book} t={t} themeName={themeName} size="high" priority className="shadow-2xl ring-white/15" />
        </Link>
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-amber-300">
            <Star size={11} fill="currentColor" strokeWidth={0} /> Editor&apos;s choice
          </p>
          <h2 className="mt-1.5 font-serif text-xl font-semibold leading-[1.4] text-white sm:text-3xl line-clamp-2">
            <Link to={bookUrl} className="hover:underline decoration-white/40 underline-offset-4">{book.title}</Link>
          </h2>
          {book.author && <p className="mt-1 truncate text-sm text-white/70">{book.author}</p>}
          {book.description && (
            <p className="mt-2.5 max-w-2xl text-sm leading-relaxed text-white/85 line-clamp-2 sm:line-clamp-3">{book.description}</p>
          )}
          {tags.length > 0 && (
            <ul className="mt-3 hidden flex-wrap gap-1.5 sm:flex">
              {tags.map(tag => (
                <li key={tag} className="rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-white/80">{tag}</li>
              ))}
            </ul>
          )}
          <div className="mt-3.5 flex flex-wrap items-center gap-x-4 gap-y-2 sm:mt-4">
            <Link state={{ resumeReading: true }} to={chapter ? `/library/read/${book.id}/${chapter}` : bookUrl}
              className="inline-flex items-center gap-1.5 rounded-lg bg-white px-4 py-2 text-sm font-medium text-slate-900 transition-colors hover:bg-white/90">
              {chapter ? `Continue · Ch. ${chapter}` : 'Open book'} <ArrowRight size={15} />
            </Link>
            <span className="text-xs tabular-nums text-white/65">
              {(book.chapter_count || 0).toLocaleString()} chapters{book.status === 'completed' ? ' · completed' : ''}
            </span>
          </div>
        </div>
      </div>
    </section>
  )
}
