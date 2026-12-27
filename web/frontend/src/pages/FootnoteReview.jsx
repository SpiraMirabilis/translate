import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ExternalLink, Search, X } from 'lucide-react'
import { api } from '../services/api'
import { useLocalStorage } from '../hooks/useLocalStorage'
import { useSite } from '../App'
import FootnoteEdit from './FootnoteEdit'

const active = r => r.footnote_status === 'active'
const linked = r => active(r) || r.footnote_status === 'orphaned'
const repair = r => r.status === 'accepted' && !active(r)
const queues = {
  review: ['To review', r => ['pending', 'applied'].includes(r.status) && !active(r)],
  applied: ['Auto-placed', r => r.status === 'applied' && active(r)],
  repair: ['Needs placement', repair],
  accepted: ['Kept', r => r.status === 'accepted'],
  rejected: ['Rejected', r => r.status === 'rejected'],
  flagged: ['Flagged', r => r.dup || r.already || ['missing', 'orphaned'].includes(r.footnote_status)],
  all: ['All', () => true],
}
const labels = { applied: 'Unreviewed', pending: 'Pending', accepted: 'Kept', rejected: 'Rejected' }

export default function FootnoteReview() {
  const { bookId } = useParams()
  return <Review key={bookId} bookId={bookId} />
}

function Review({ bookId }) {
  const { site_name } = useSite()
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('')
  const [selected, setSelected] = useState(new Set())
  const [editing, setEditing] = useState(null)
  const [pageSize, setPageSize] = useLocalStorage('footnotes.pageSize', 40)
  const [showAll, setShowAll] = useLocalStorage('footnotes.showAll', false)
  const [sizeInput, setSizeInput] = useState(String(pageSize))
  const [limit, setLimit] = useState(pageSize)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [issues, setIssues] = useState(new Map())
  const queryKey = ['footnote-candidates', bookId]
  const { data, isPending, error } = useQuery({
    queryKey, queryFn: () => api.listFootnoteCandidates(bookId),
  })
  const { data: book } = useQuery({
    queryKey: ['book', bookId], queryFn: () => api.getBook(bookId),
  })
  const title = book?.title || `Book ${bookId}`
  useEffect(() => {
    document.title = `Footnotes — ${title} | ${site_name}`
    return () => { document.title = site_name }
  }, [title, site_name])

  const rows = data?.candidates || []
  const queue = Object.hasOwn(queues, params.get('queue')) ? params.get('queue') : 'review'
  const counts = useMemo(() => Object.entries(queues).map(([key, [label, matches]]) =>
    [key, label, (data?.candidates || []).filter(matches).length]), [data])
  const matches = useMemo(() => {
    const q = search.trim().toLowerCase()
    return (data?.candidates || []).filter(r => {
      if (!queues[queue][1](r)) return false
      if (filter === 'first' && r.dup) return false
      if (filter === 'placed' && !active(r)) return false
      if (filter === 'unplaced' && active(r)) return false
      if (filter === 'issues' && !issues.has(r.id)) return false
      if (/^#?\d+$/.test(q)) return r.chapter_number === Number(q.replace('#', ''))
      return !q || [r.term_zh, r.term_en, r.body, r.sentence, r.chapter_title]
        .some(v => v?.toLowerCase().includes(q))
    })
  }, [data, queue, filter, search, issues])
  const shown = showAll ? matches : matches.slice(0, limit)
  function resize(size, all) {
    setPageSize(size)
    setShowAll(all)
    setLimit(size)
    if (!all && selected.size) {
      setSelected(new Set(matches.slice(0, size).filter(r => selected.has(r.id)).map(r => r.id)))
    }
  }
  const chosen = matches.filter(r => selected.has(r.id))
  const locked = busy || editing !== null
  function resetFilters(next) {
    setSelected(new Set())
    setLimit(pageSize)
    if (next) {
      setSearch('')
      setFilter('')
      setParams({ queue: next }, { replace: true })
    }
  }
  function toggle(list) {
    const next = new Set(selected)
    const remove = list.every(r => next.has(r.id))
    list.forEach(r => remove ? next.delete(r.id) : next.add(r.id))
    setSelected(next)
  }

  async function run(list, status, draft) {
    const ids = list.map(r => r.id)
    const placed = list.filter(linked)
    if (status === 'rejected' && placed.length && !window.confirm(
      `Reject ${list.length} and remove ${placed.length} linked footnote(s) from chapter(s) ${[...new Set(placed.map(r => r.chapter_number))].join(', ')}?`)) return
    setBusy(true)
    setMessage('')
    try {
      const response = draft
        ? await api.updateFootnoteCandidate(ids[0], draft)
        : await api.batchFootnoteCandidates(bookId, ids, status)
      const results = response.results || []
      const failed = results.filter(r => ['skipped', 'error'].includes(r.outcome))
      const next = new Map(issues)
      ids.forEach(id => next.delete(id))
      failed.forEach(r => next.set(r.id, r.reason))
      setIssues(next)
      const summary = []
      if (draft) summary.push('Edits saved')
      if (status === 'accepted') summary.push(`${response.updated ?? results.filter(r => r.kept).length} kept`)
      if (results.length) {
        summary.push(`${results.filter(r => r.outcome === 'placed').length} placed`)
        const existing = results.filter(r => r.outcome === 'existing').length
        if (existing) summary.push(`${existing} already in chapter`)
        if (failed.length) summary.push(`${failed.length} ${failed.length === 1 ? 'needs' : 'need'} attention`)
      } else if (!draft) summary.push(`${response.updated} ${status === 'pending' ? 'unmarked' : 'rejected'}`)
      if (results.length && results.length < ids.length) summary.push('Selection changed. Review the refreshed list.')
      setMessage(summary.join(' · '))
      setEditing(null)
      setSelected(prev => {
        const remaining = new Set(prev)
        ids.forEach(id => remaining.delete(id))
        return remaining
      })
    } catch (e) {
      setMessage(e.message)
    } finally {
      await Promise.all([
        client.invalidateQueries({ queryKey }),
        client.invalidateQueries({ queryKey: ['footnote-candidate-books'] }),
        client.invalidateQueries({ queryKey: ['footnote-context'] }),
        client.invalidateQueries({ predicate: ({ queryKey: k }) => k[1] === 'chapter' && String(k[2]) === bookId }),
      ])
      setBusy(false)
    }
  }

  return (
    <div className="desk-page [overflow-wrap:anywhere]">
      <Link className="inline-flex gap-2 items-center text-sm text-indigo-300 mb-3" to="/footnotes"><ArrowLeft size={15} /> Footnotes</Link>
      <h1 className="desk-title">{title}</h1>
      <p className="text-sm mt-2 text-slate-400">{rows.length} total records · {data?.scan?.chapters_scanned ?? 0} chapters scanned</p>
      <div className="flex gap-2 flex-wrap my-4">
        {counts.map(([key, label, count]) =>
          <button key={key} className="desk-pill" aria-pressed={queue === key} disabled={locked}
                  onClick={() => resetFilters(key)}>{label} <b>{count}</b></button>)}
      </div>
      <div className="flex flex-wrap gap-2 mb-3">
        <label className="desk-find flex-1">
          <Search size={16} /><input type="search" disabled={locked} placeholder="Search text or chapter number"
            value={search} onChange={e => { resetFilters(); setSearch(e.target.value) }} />
        </label>
        <select className="desk-pill" aria-label="Filter suggestions" disabled={locked} value={filter}
                onChange={e => { resetFilters(); setFilter(e.target.value) }}>
          <option value="">All matches</option>
          <option value="placed">In chapter</option>
          <option value="unplaced">Not in chapter</option>
          <option value="first">First mentions only</option>
          {(issues.size > 0 || filter === 'issues') && <option value="issues">Placement issues</option>}
        </select>
        <div className="flex items-center gap-3 text-sm text-slate-300">
          <label className="flex items-center gap-2">Per page
            <input className="input w-24 disabled:opacity-50" type="number" inputMode="numeric"
                   min="1" step="1" disabled={locked || showAll} value={sizeInput}
                   onChange={e => {
                     const size = e.target.valueAsNumber
                     setSizeInput(e.target.value)
                     if (Number.isSafeInteger(size) && size > 0) resize(size, false)
                   }}
                   onBlur={() => setSizeInput(String(pageSize))}
                   onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} />
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={showAll} disabled={locked}
                   onChange={e => resize(pageSize, e.target.checked)} />
            Show all
          </label>
        </div>
      </div>
      <p className="text-xs text-slate-400 mb-2">Keep tries to place each note and keeps it even if placement fails. Place selected keeps only successful new placements.</p>
      <div className="sticky top-12 md:top-0 bg-[#0c1423] z-10 py-2 space-y-2">
        {shown.length > 0 && <div className="flex items-center gap-2 flex-wrap text-sm">
          <label className="flex gap-2 items-center text-slate-300 mr-auto">
            <input type="checkbox" disabled={locked} checked={shown.every(r => selected.has(r.id))}
                   onChange={() => toggle(shown)} />
            {chosen.length ? `${chosen.length} selected` : `Select ${shown.length} shown`}
          </label>
          {chosen.length > 0 && <>
            {chosen.length < matches.length && matches.length > shown.length &&
              <button className="btn-ghost" disabled={locked} onClick={() => toggle(matches)}>Select all {matches.length} matches</button>}
            <button className="btn-primary" disabled={locked} onClick={() => run(chosen, 'accepted')}>Keep & place</button>
            <button className="btn-secondary" disabled={locked || !chosen.some(r => !linked(r) && r.status !== 'rejected')}
                    onClick={() => run(chosen, 'place')}>Place selected</button>
            <button className="btn-ghost text-rose-300" disabled={locked} onClick={() => run(chosen, 'rejected')}>Reject</button>
            <button className="btn-ghost" disabled={locked} onClick={() => run(chosen, 'pending')}>Unmark</button>
            <button className="btn-ghost" disabled={locked} onClick={() => setSelected(new Set())}>Clear</button>
          </>}
          <span className="text-xs text-slate-400">{matches.length} {matches.length === 1 ? 'match' : 'matches'}</span>
        </div>}
        {(message || busy) && <div role="status" className="card px-3 py-2 flex flex-wrap gap-2 items-center text-sm">
          {busy ? 'Updating…' : message}
          {!!issues.size && <button className="text-amber-300 underline" disabled={locked}
            onClick={() => { resetFilters('all'); setFilter('issues') }}>View issues ({issues.size})</button>}
          <button className="ml-auto" aria-label="Dismiss" onClick={() => setMessage('')}><X size={16} /></button>
        </div>}
      </div>
      {isPending ? <div className="desk-empty">Loading suggestions…</div> : error ? <div role="alert">{error.message}</div>
        : !shown.length && <div className="desk-empty">No suggestions in this view.
          <button className="btn-ghost ml-2" onClick={() => resetFilters('all')}>Clear filters</button>
        </div>}
      {shown.map((r, i) => (
        <section key={r.id} className="mb-2">
          {r.chapter_number !== shown[i - 1]?.chapter_number &&
            <h2 className="mt-5 mb-2 text-sm font-medium text-slate-400">Chapter {r.chapter_number}
              {r.chapter_title && r.chapter_title !== `Chapter ${r.chapter_number}` && ` · ${r.chapter_title}`}</h2>}
          <article className={`card p-4 ${selected.has(r.id) ? 'ring-1 ring-indigo-400' : ''}`}>
            <div className="flex items-center flex-wrap gap-2">
              <label className="flex items-center gap-3 cursor-pointer">
                <input type="checkbox" checked={selected.has(r.id)} disabled={locked} onChange={() => toggle([r])} />
                <strong className="font-semibold">{r.term_en || 'No English anchor'}</strong>
                <span className="text-slate-400">{r.term_zh}</span>
              </label>
              <span className="badge badge-slate">{labels[r.status]}</span>
              {active(r) ? <span className="badge badge-emerald">In chapter</span>
                : <span className="badge badge-amber">{r.footnote_status === 'orphaned' ? 'Anchor lost' : r.footnote_status === 'missing' ? 'Note deleted' : 'Unplaced'}</span>}
              {r.dup && <span className="text-xs text-amber-300">First seen in Ch. {r.first_chapter}</span>}
              {r.already && <span className="text-xs text-amber-300">Anchor or note already in Ch. {r.covered_chapter}</span>}
              <Link target="_blank" rel="noreferrer" className="ml-auto inline-flex items-center gap-1 text-xs text-indigo-300"
                to={`/books/${bookId}/chapters/${r.chapter_number}/edit?search=${encodeURIComponent(r.term_en || '')}&searchScope=translated`}>
                Open chapter <ExternalLink size={13} />
              </Link>
            </div>
            {r.sentence && <p className="mt-2 text-sm text-slate-400 border-l-2 border-slate-600 pl-3">{r.sentence}</p>}
            {issues.has(r.id) && <p className="mt-2 text-sm text-amber-300">{issues.get(r.id)}</p>}
            {editing === r.id ?
              <FootnoteEdit row={r} busy={busy} save={draft => run([r], draft.status, draft)} cancel={() => setEditing(null)} />
              : <div className="mt-2 flex items-start flex-wrap gap-3">
                <p className="text-sm leading-relaxed text-slate-200 flex-1 basis-80 whitespace-pre-wrap">{r.body}</p>
                <div className="flex flex-wrap gap-1">
                  {r.status !== 'accepted' && <button className="btn-primary" disabled={locked}
                    onClick={() => run([r], 'accepted')}>{active(r) ? 'Keep' : 'Keep & place'}</button>}
                  {!linked(r) && r.status !== 'rejected' && <button className="btn-secondary" disabled={locked}
                    onClick={() => run([r], 'place')}>{repair(r) ? 'Retry placement' : 'Place'}</button>}
                  <button className="btn-ghost" disabled={locked} onClick={() => setEditing(r.id)}>Edit</button>
                  {r.status !== 'rejected' && <button className="btn-ghost text-rose-300" disabled={locked}
                    onClick={() => run([r], 'rejected')}>Reject</button>}
                  {['rejected', 'accepted'].includes(r.status) && <button className="btn-ghost" disabled={locked}
                    onClick={() => run([r], 'pending')}>Unmark</button>}
                </div>
              </div>}
          </article>
        </section>
      ))}
      {shown.length < matches.length && <button className="btn-secondary mt-4 w-full" onClick={() => setLimit(limit + pageSize)}>
        Show more · {matches.length - shown.length} remaining
      </button>}
    </div>
  )
}
