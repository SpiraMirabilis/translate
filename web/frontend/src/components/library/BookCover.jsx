import { useEffect, useState } from 'react'
import { BookOpen } from 'lucide-react'
import { bustUrl } from '../../services/cacheBust'
import { placeholderStyle } from './theme'

// The 2:3 cover block shared by every card. The cover is the artwork: children
// overlaid on it (a corner mark, the progress hairline, hover panes) should
// stay small. Inside a `group` it lifts slightly on hover.
export default function BookCover({
  book, t, themeName, className = '', imgClassName = '', lift = true,
  priority = false, size = 'medium', children,
}) {
  const [imgFailed, setImgFailed] = useState(false)
  const preferredUrl = size === 'thumb'
    ? (book?.cover_thumb_url || book?.cover_medium_url || `/api/public/books/${book?.id}/cover/thumb`)
    : size === 'high'
      ? (book?.cover_high_url || book?.cover_medium_url || `/api/public/books/${book?.id}/cover/high`)
      : (book?.cover_medium_url || `/api/public/books/${book?.id}/cover/medium`)
  const src = book?.cover_image ? bustUrl(preferredUrl) : ''

  useEffect(() => { setImgFailed(false) }, [book?.id, src])

  return (
    <div className={`aspect-[2/3] rounded-md overflow-hidden ${t.cardBg} ${t.coverRing || ''} shadow-md relative ${lift ? 'group-hover:shadow-xl motion-safe:group-hover:-translate-y-0.5 transition-[transform,box-shadow] duration-200' : ''} ${className}`}>
      {src && !imgFailed ? (
        <img
          src={src}
          alt={book.title}
          loading={priority ? 'eager' : 'lazy'}
          fetchPriority={priority ? 'high' : undefined}
          decoding="async"
          onError={() => setImgFailed(true)}
          className={`w-full h-full object-cover ${imgClassName}`}
        />
      ) : (
        <div className="w-full h-full flex flex-col items-center justify-center p-4" style={placeholderStyle(book?.id, themeName)}>
          <BookOpen size={28} className={`${t.placeholderIcon || 'text-white/70'} mb-3`} />
          <span className={`font-serif text-sm font-medium ${t.placeholderText || 'text-white/90'} text-center leading-snug line-clamp-4`}>
            {book?.title}
          </span>
        </div>
      )}
      {children}
    </div>
  )
}

// A hairline along the cover's bottom edge. Drawn inside the cover so cards
// with and without one have the same height.
export function CoverProgress({ pct, title }) {
  if (pct == null) return null
  return (
    <div className="absolute inset-x-0 bottom-0 h-[3px] bg-black/45" title={title}>
      <div className="h-full bg-indigo-400" style={{ width: `${pct}%` }} />
    </div>
  )
}
