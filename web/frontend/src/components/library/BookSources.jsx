// "Source: Chinese ▾" on the book page: a quiet toggle in the meta line that
// opens a small panel with where the novel was first published and the
// sites we translate it from (the public payload's original_url / sources).
import { ChevronDown, ExternalLink } from 'lucide-react'

export const SOURCES_PANEL_ID = 'book-sources'

let displayNames = null
/** 'zh' -> 'Chinese'; an unknown or unsupported code comes back as is. */
export function languageName(code) {
  if (!code) return ''
  try {
    displayNames ||= new Intl.DisplayNames(['en'], { type: 'language' })
    const name = displayNames.of(code)
    return name && name !== code ? name : code
  } catch {
    return code
  }
}

export function hasSources(book) {
  return Boolean(book?.original_url) || (book?.sources?.length ?? 0) > 0
}

/** The meta-line item. Plain text when the book lists no sources. */
export function SourceToggle({ book, open, onToggle, t }) {
  const label = book.source_language ? `Source: ${languageName(book.source_language)}` : 'Sources'
  if (!hasSources(book)) {
    return book.source_language ? <span>{label}</span> : null
  }
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      aria-controls={SOURCES_PANEL_ID}
      className={`inline-flex items-center gap-0.5 underline decoration-dotted underline-offset-[3px] ${t.hoverTextPrimary} transition-colors`}
    >
      {label}
      <ChevronDown size={13} aria-hidden="true" className={`transition-transform ${open ? 'rotate-180' : ''}`} />
    </button>
  )
}

function SourceLink({ url, site, t }) {
  return (
    <a
      href={url}
      target="_blank"
      rel="nofollow noopener noreferrer"
      className={`inline-flex items-center gap-1 ${t.link} transition-colors break-all`}
    >
      {site || url}
      <ExternalLink size={11} aria-hidden="true" className="shrink-0" />
    </a>
  )
}

/** The panel under the meta line; render it only while open. */
export function SourcesPanel({ book, t }) {
  const sources = book.sources || []
  return (
    <div
      id={SOURCES_PANEL_ID}
      className={`mt-2 w-full max-w-md mx-auto sm:mx-0 rounded-lg border ${t.panelBorder} ${t.panelSurface} px-3 py-2 text-sm text-left`}
    >
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        {book.original_url && (
          <>
            <dt className={t.meta}>Original</dt>
            <dd><SourceLink url={book.original_url} site={book.original_site} t={t} /></dd>
          </>
        )}
        {sources.length > 0 && (
          <>
            <dt className={t.meta}>Source text</dt>
            <dd className="flex flex-wrap gap-x-3 gap-y-0.5">
              {sources.map(s => <SourceLink key={s.url} url={s.url} site={s.site} t={t} />)}
            </dd>
          </>
        )}
      </dl>
    </div>
  )
}
