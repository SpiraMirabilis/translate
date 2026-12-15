import { ExternalLink, Star, X } from 'lucide-react'

// A book's source URLs as chips, primary first — modelled on the Tags input in
// BookFormModal. Typing or pasting text pulls every web address out of it
// (several per paste, separated by anything), duplicates are dropped by the
// same key the backend uses (scraping's url_key: host without www., path
// without a trailing slash, query; the scheme is ignored), and whatever isn't
// an address stays in the box. The first chip is the primary — the source
// scraping follows; the star on another chip makes it the primary.

// http(s)://… or a bare domain with a path ("twkan.com/book/9486.html").
const URL_RE = /(?:https?:\/\/)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#][^\s,，、;；"'<>()（）]*)?/gi

export function normalizeUrl(u) {
  const s = (u || '').trim()
  if (!s) return ''
  return /^[a-z][a-z0-9+.-]*:\/\//i.test(s) ? s : `https://${s}`
}

export function urlKey(u) {
  try {
    const p = new URL(normalizeUrl(u))
    const host = p.hostname.toLowerCase().replace(/^www\./, '')
    return host + p.pathname.replace(/\/+$/, '') + (p.search || '')
  } catch {
    return ''
  }
}

export function siteOf(u) {
  try {
    return new URL(normalizeUrl(u)).hostname.toLowerCase().replace(/^www\./, '')
  } catch {
    return u
  }
}

// {urls, rest}: every address in `text`, and the text with them removed.
export function extractUrls(text) {
  const urls = []
  const rest = (text || '').replace(URL_RE, (m) => {
    // A bare word with a dot ("e.g", "v1.2") isn't an address: require a path
    // or a scheme, or a host with a real-looking TLD and no digits-only label.
    const looksLikeUrl = /^https?:\/\//i.test(m) || /[/?#]/.test(m) || /\.[a-z]{2,}$/i.test(m)
    if (!looksLikeUrl) return m
    urls.push(normalizeUrl(m.replace(/[.,。，]+$/, '')))
    return ' '
  })
  return { urls, rest: rest.replace(/[\s,，、;；]+/g, ' ').trim() }
}

export function mergeUrls(urls, more) {
  const out = [...urls]
  const keys = new Set(out.map(urlKey))
  for (const u of more) {
    const k = urlKey(u)
    if (k && !keys.has(k)) { keys.add(k); out.push(normalizeUrl(u)) }
  }
  return out
}

export default function SourceUrlsInput({ urls, onChange, input, onInputChange, placeholder }) {
  const add = (text) => {
    const { urls: found, rest } = extractUrls(text)
    const merged = mergeUrls(urls, found)
    if (merged.length !== urls.length) onChange(merged)
    return { found, rest }
  }
  // Like the tag box: an address followed by a separator (space, comma, newline)
  // becomes a chip as you type; the address still being typed stays put.
  const onType = (value) => {
    if (!/[\s,，、;；]/.test(value)) { onInputChange(value); return }
    const lastSep = Math.max(...[' ', ',', '，', '、', ';', '；', '\n', '\t'].map(s => value.lastIndexOf(s)))
    const done = value.slice(0, lastSep + 1)
    const tail = value.slice(lastSep + 1)
    const { rest } = add(done)
    onInputChange((rest ? rest + ' ' : '') + tail)
  }
  // A single-line input drops newlines from a paste; split the raw clipboard.
  const onPaste = (e) => {
    const text = e.clipboardData?.getData('text') || ''
    if (!text) return
    e.preventDefault()
    const el = e.target
    const start = el.selectionStart ?? input.length
    const end = el.selectionEnd ?? input.length
    const { rest } = add(input.slice(0, start) + ' ' + text + ' ' + input.slice(end))
    onInputChange(rest)
  }
  const onKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      onInputChange(add(input).rest)
    } else if (e.key === 'Backspace' && !input && urls.length > 0) {
      onChange(urls.slice(0, -1))
    }
  }
  const remove = (u) => onChange(urls.filter(x => x !== u))
  const makePrimary = (u) => onChange([u, ...urls.filter(x => x !== u)])

  const leftover = input.trim() && !extractUrls(input).urls.length
  return (
    <div>
      <div className="input flex flex-wrap items-center gap-1 min-h-[2.25rem] py-1.5">
        {urls.map((u, i) => (
          <span key={urlKey(u) || u} title={u}
                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-xs max-w-full ${
                  i === 0 ? 'bg-sky-900/70 text-sky-100 ring-1 ring-sky-600/60' : 'bg-slate-700 text-slate-200'}`}>
            {i === 0
              ? <Star size={11} className="text-amber-300 fill-amber-300 shrink-0" aria-label="primary" />
              : (
                <button type="button" className="text-slate-400 hover:text-amber-300 shrink-0"
                        onClick={() => makePrimary(u)} title="Make this the primary source (scraping follows it)">
                  <Star size={11} />
                </button>
              )}
            <span className="font-medium">{siteOf(u)}</span>
            <span className="truncate text-slate-400 max-w-[14rem]">{(() => {
              try { const p = new URL(normalizeUrl(u)); return p.pathname + p.search } catch { return '' }
            })()}</span>
            <a href={normalizeUrl(u)} target="_blank" rel="noreferrer" className="text-slate-400 hover:text-sky-300 shrink-0"
               title="Open">
              <ExternalLink size={11} />
            </a>
            <button type="button" className="text-slate-400 hover:text-rose-400 shrink-0" onClick={() => remove(u)}
                    title="Remove source">
              <X size={11} />
            </button>
          </span>
        ))}
        <input
          className="flex-1 min-w-[10rem] bg-transparent outline-none text-sm text-slate-200 placeholder:text-slate-500"
          value={input}
          onChange={e => onType(e.target.value)}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          onBlur={() => { if (input.trim()) onInputChange(add(input).rest) }}
          placeholder={urls.length === 0 ? (placeholder || 'https://… (paste one or several links)') : ''}
        />
      </div>
      {leftover && (
        <p className="text-xs text-amber-400 mt-1">“{input.trim().slice(0, 60)}” isn’t a web address — it won’t be saved.</p>
      )}
    </div>
  )
}
