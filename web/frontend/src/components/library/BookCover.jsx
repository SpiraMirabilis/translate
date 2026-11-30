import { useEffect, useState } from 'react'
import { BookOpen } from 'lucide-react'
import { bustUrl } from '../../services/cacheBust'
import { placeholderStyle } from './theme'

// The 2:3 cover block shared by every card. Children are overlaid (badges,
// hover panes); `ring` gilds an editor's-choice pick.
export default function BookCover({ book, t, themeName, ring = false, className = '', imgClassName = 'group-hover:scale-105 transition-transform duration-300', children }) {
  const [imgFailed, setImgFailed] = useState(false)
  const src = book?.cover_image
    ? bustUrl(book.cover_medium_url || `/api/public/books/${book.id}/cover/medium`)
    : ''

  useEffect(() => { setImgFailed(false) }, [book?.id, src])

  return (
    <div className={`aspect-[2/3] rounded-lg overflow-hidden ${t.cardBg} shadow-md group-hover:shadow-xl transition-shadow duration-300 relative ${ring ? 'ring-2 ring-amber-400 ring-offset-2 ring-offset-transparent shadow-amber-500/30' : ''} ${className}`}>
      {src && !imgFailed ? (
        <img
          src={src}
          alt={book.title}
          loading="lazy"
          onError={() => setImgFailed(true)}
          className={`w-full h-full object-cover ${imgClassName}`}
        />
      ) : (
        <div className="w-full h-full flex flex-col items-center justify-center p-4" style={placeholderStyle(book?.id, themeName)}>
          <BookOpen size={32} className={`${t.placeholderIcon || 'text-white/70'} mb-3`} />
          <span className={`text-sm font-medium ${t.placeholderText || 'text-white/90'} text-center leading-tight line-clamp-4`}>
            {book?.title}
          </span>
        </div>
      )}
      {children}
    </div>
  )
}
