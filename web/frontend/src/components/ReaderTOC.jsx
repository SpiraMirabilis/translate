import { useEffect, useMemo, useRef, useState } from 'react'
import { X, CheckCircle2, ArrowUpDown, Search } from 'lucide-react'
import { bustUrl } from '../services/cacheBust'
import { getPublicTheme } from './library/theme'

export default function ReaderTOC({ open, onClose, book, chapters, currentChapter, onSelect, theme, isPublic }) {
  const activeRef = useRef(null)
  const [filter, setFilter] = useState('')
  const [descending, setDescending] = useState(false)

  useEffect(() => {
    if (open && activeRef.current) {
      activeRef.current.scrollIntoView({ block: 'center', behavior: 'instant' })
    }
  }, [open, currentChapter])

  useEffect(() => {
    if (!open) setFilter('')
  }, [open])

  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const base = descending ? [...chapters].reverse() : chapters
    if (!q) return base
    return base.filter(ch =>
      String(ch.chapter).includes(q) ||
      (ch.title || '').toLowerCase().includes(q)
    )
  }, [chapters, filter, descending])

  if (!open) return null

  const t = getPublicTheme(theme)
  const currentIdx = chapters.findIndex(ch => ch.chapter === currentChapter)
  const pct = chapters.length > 0 && currentIdx >= 0
    ? Math.round(((currentIdx + 1) / chapters.length) * 100)
    : null

  const handleFilterSubmit = (e) => {
    e.preventDefault()
    const n = Number(filter.trim())
    if (Number.isFinite(n)) {
      const exact = chapters.find(ch => ch.chapter === n)
      if (exact) {
        if (exact.chapter === currentChapter) onClose()
        else onSelect(exact.chapter)
        return
      }
    }
    if (filtered.length === 1) {
      if (filtered[0].chapter === currentChapter) onClose()
      else onSelect(filtered[0].chapter)
    }
  }

  return (
    <>
      {/* Backdrop */}
      <div className="fixed inset-0 z-40 bg-black/40" onClick={onClose} />

      {/* Panel */}
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Table of contents"
        className={`fixed inset-y-0 left-0 z-50 w-80 max-w-[85vw] ${t.panelBg} border-r ${t.panelBorder} flex flex-col shadow-2xl`}
      >
        {/* Header */}
        <div className={`p-4 border-b ${t.panelBorder} flex items-start gap-3`}>
          {book?.cover_image && (
            <img
              src={bustUrl(book.cover_thumb_url || (isPublic ? `/api/public/books/${book.id}/cover/thumb` : `/api/books/${book.id}/cover/thumb`))}
              alt=""
              className="w-12 h-[68px] object-cover rounded shadow shrink-0"
            />
          )}
          <div className="flex-1 min-w-0">
            <h2 className={`font-semibold ${t.title} truncate`}>{book?.title}</h2>
            {book?.author && <p className={`text-xs ${t.subtleText} mt-0.5 truncate`}>{book.author}</p>}
            <p className={`text-xs ${t.subtleText} mt-0.5 tabular-nums`}>
              {chapters.length} chapter{chapters.length === 1 ? '' : 's'}
              {pct != null && ` · ${pct}% read`}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close table of contents"
            className={`${t.subtleText} ${t.hoverTextPrimary} p-1 rounded`}
          >
            <X size={18} />
          </button>
        </div>

        {/* Quick jump / filter + sort */}
        {chapters.length > 10 && (
          <form onSubmit={handleFilterSubmit} className={`px-3 py-2 border-b ${t.panelBorder} flex items-center gap-2`}>
            <label className={`flex-1 flex items-center gap-1.5 px-2 h-8 rounded-md border ${t.inputBg} ${t.inputBorder}`}>
              <Search size={13} className={`${t.subtleText} shrink-0`} />
              <input
                type="search"
                value={filter}
                onChange={e => setFilter(e.target.value)}
                placeholder="Filter or jump to #…"
                aria-label="Filter chapters"
                className={`flex-1 min-w-0 bg-transparent text-xs outline-none ${t.inputText}`}
              />
              {filter && (
                <button type="button" onClick={() => setFilter('')} aria-label="Clear filter" className={t.subtleText}>
                  <X size={12} />
                </button>
              )}
            </label>
            <button
              type="button"
              onClick={() => setDescending(d => !d)}
              title={descending ? 'Showing newest first — switch to oldest first' : 'Showing oldest first — switch to newest first'}
              aria-label={descending ? 'Sort oldest first' : 'Sort newest first'}
              aria-pressed={descending}
              className={`h-8 px-2 rounded-md border ${t.panelBorder} ${t.subtleText} ${t.hoverBg} flex items-center gap-1 text-xs shrink-0`}
            >
              <ArrowUpDown size={13} />
              <span>{descending ? 'New' : 'Old'}</span>
            </button>
          </form>
        )}

        {/* Chapter list */}
        <div className="flex-1 overflow-y-auto py-2">
          {filtered.length === 0 ? (
            <p className={`px-4 py-8 text-xs text-center ${t.subtleText}`}>
              No chapters match &ldquo;{filter.trim()}&rdquo;.
            </p>
          ) : filtered.map(ch => {
            const isActive = ch.chapter === currentChapter
            return (
              <button
                key={ch.chapter}
                type="button"
                ref={isActive ? activeRef : null}
                // onSelect navigates AND closes the drawer in one history op
                // (Reader.selectChapter); an extra onClose() would pop back to
                // the pre-drawer entry and undo the navigation.
                onClick={() => (isActive ? onClose() : onSelect(ch.chapter))}
                aria-current={isActive ? 'page' : undefined}
                className={`cv-auto w-full text-left px-4 py-2.5 flex items-center gap-2 transition-colors text-sm
                  ${isActive ? t.activeBg : `${t.title} ${t.hoverBg}`}`}
              >
                <span className={`min-w-[2.5rem] text-right shrink-0 text-xs font-mono tabular-nums ${isActive ? '' : t.subtleText}`}>
                  {ch.chapter}
                </span>
                <span className="flex-1 truncate">{ch.title || `Chapter ${ch.chapter}`}</span>
                {ch.is_proofread ? (
                  <CheckCircle2
                    size={14}
                    className="text-emerald-500 shrink-0"
                    title="Proofread"
                    aria-label="Proofread"
                  />
                ) : null}
              </button>
            )
          })}
        </div>
      </div>
    </>
  )
}
