import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { FileSearch, Loader2 } from 'lucide-react'
import { api } from '../services/api'
import { useSite } from '../App'
import { relativeTime } from '../lib/relativeTime'
import GapsModal from '../components/books/GapsModal'
import { FindingRow, KIND_LABEL, ReplaceAllButton } from '../components/books/GapsPanel'

// Every book's gap-checker findings on one page (Scraping → Gaps): missing
// numbers, placeholder chapters, duplicates, chapters only another source
// lists. The per-book view is still under Sources in each book's row.

const STATUS_FILTERS = [
  { key: 'open,ready', label: 'Needs a look' },
  { key: 'ready', label: 'Text found' },
  { key: 'open', label: 'Still looking' },
  { key: 'fixed,dismissed,resolved', label: 'Closed' },
]

export default function Gaps() {
  const { site_name } = useSite()
  const queryClient = useQueryClient()
  const [statuses, setStatuses] = useState('open,ready')
  const [kind, setKind] = useState('')
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const [openBook, setOpenBook] = useState(null)

  useEffect(() => { document.title = `Gaps | ${site_name}` }, [site_name])

  const { data, isPending } = useQuery({
    queryKey: ['all-gaps', statuses],
    queryFn: () => api.getAllGaps({ statuses }),
    refetchInterval: 30000,
  })

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['all-gaps'] })
    queryClient.invalidateQueries({ queryKey: ['gaps-count'] })
    queryClient.invalidateQueries({ queryKey: ['scrape-count'] })
  }

  const run = async (label, fn) => {
    setBusy(label); setError(null)
    try {
      return await fn()
    } catch (e) {
      setError(e.detail || e.message)
    } finally {
      setBusy(null)
      refresh()
    }
  }

  const books = data?.books || []
  const kindCounts = useMemo(() => {
    const out = {}
    for (const b of books) for (const f of b.findings) out[f.kind] = (out[f.kind] || 0) + 1
    return out
  }, [books])
  const shown = books
    .map(b => ({ ...b, findings: kind ? b.findings.filter(f => f.kind === kind) : b.findings }))
    .filter(b => b.findings.length > 0)
  const total = shown.reduce((n, b) => n + b.findings.length, 0)
  const readyTotal = shown.reduce((n, b) => n + b.findings.filter(f => f.status === 'ready').length, 0)

  return (
    <div className="p-6 max-w-6xl mx-auto space-y-5">
      <div className="flex items-center gap-3 flex-wrap">
        <FileSearch size={24} className="text-indigo-400" />
        <h1 className="text-2xl font-bold text-slate-100">Gaps</h1>
        {data && !data.enabled && (
          <span className="px-2 py-0.5 rounded text-xs bg-amber-500/20 text-amber-300"
                title="Settings → Scraping → Gap checker">automatic audits off</span>
        )}
        <span className="text-xs text-slate-500 ml-auto">
          Missing, placeholder and duplicate chapters the gap checker found. Nothing is replaced until you click Replace.
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs">
        {STATUS_FILTERS.map(s => (
          <button key={s.key} onClick={() => setStatuses(s.key)}
                  className={`px-2.5 py-1 rounded-full border ${statuses === s.key
                    ? 'border-indigo-500 bg-indigo-500/20 text-indigo-200'
                    : 'border-slate-700 text-slate-400 hover:text-slate-200'}`}>
            {s.label}
          </button>
        ))}
        <span className="w-px h-4 bg-slate-700 mx-1" />
        <button onClick={() => setKind('')}
                className={`px-2.5 py-1 rounded-full border ${!kind
                  ? 'border-indigo-500 bg-indigo-500/20 text-indigo-200'
                  : 'border-slate-700 text-slate-400 hover:text-slate-200'}`}>
          All kinds
        </button>
        {Object.entries(kindCounts).sort((a, b) => b[1] - a[1]).map(([k, n]) => (
          <button key={k} onClick={() => setKind(k === kind ? '' : k)}
                  className={`px-2.5 py-1 rounded-full border ${kind === k
                    ? 'border-indigo-500 bg-indigo-500/20 text-indigo-200'
                    : 'border-slate-700 text-slate-400 hover:text-slate-200'}`}>
            {KIND_LABEL[k] || k} <span className="text-slate-500">{n}</span>
          </button>
        ))}
      </div>

      {error && <div className="text-sm text-rose-300">{error}</div>}

      {isPending ? (
        <div className="flex justify-center py-10"><Loader2 size={20} className="animate-spin text-indigo-400" /></div>
      ) : shown.length === 0 ? (
        <p className="text-sm text-slate-500">Nothing here.</p>
      ) : (
        <>
          <p className="text-xs text-slate-500">
            {total} finding{total === 1 ? '' : 's'} in {shown.length} book{shown.length === 1 ? '' : 's'}
            {readyTotal > 0 && <> · <span className="text-emerald-300">{readyTotal} with the real text found</span></>}
          </p>
          {shown.map(b => {
            const ready = b.findings.filter(f => f.status === 'ready' && f.kind !== 'alt_gap' && f.detail?.resolution !== 'remove').length
            return (
              <div key={b.book_id} className="card p-4 space-y-2">
                <div className="flex items-center gap-2 flex-wrap">
                  <button className="text-sm font-semibold text-slate-100 hover:text-indigo-300 text-left"
                          title="Open this book's gaps and the ways to fill them" onClick={() => setOpenBook(b)}>
                    {b.title || `Book ${b.book_id}`}
                  </button>
                  <span className="text-xs text-slate-500">#{b.book_id}</span>
                  {b.translating && (
                    <span className="px-1.5 py-0.5 rounded text-[11px] bg-indigo-500/20 text-indigo-300">translating</span>
                  )}
                  <span className="text-[11px] text-slate-500">
                    {b.audited_at ? `audited ${relativeTime(b.audited_at)}` : 'not audited by the worker'}
                  </span>
                  <span className="flex-1" />
                  <button className="btn btn-secondary text-xs" onClick={() => setOpenBook(b)}
                          title="Missing ranges and which source can fill them, placeholders, duplicates, sources">
                    Fix gaps…
                  </button>
                  {ready > 1 && (
                    <ReplaceAllButton bookId={b.book_id} count={ready} busy={busy === `all-${b.book_id}` ? 'replace-all' : busy}
                                      translating={b.translating}
                                      onRun={fn => run(`all-${b.book_id}`, fn)} />
                  )}
                </div>
                {b.findings.map(f => (
                  <FindingRow key={f.id} f={f} busy={busy} translating={b.translating}
                              act={action => run(`f-${f.id}`, () => api.actOnGap(b.book_id, f.id, action))} />
                ))}
              </div>
            )
          })}
        </>
      )}

      {openBook != null && (
        <GapsModal bookId={openBook.book_id} title={openBook.title}
                   onClose={() => { setOpenBook(null); refresh() }} />
      )}
    </div>
  )
}
