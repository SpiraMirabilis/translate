import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ChevronRight, Search } from 'lucide-react'
import { api } from '../services/api'
import { useSite } from '../App'

const queues = [
  ['review', 'To review', b => b.pending + b.applied],
  ['repair', 'Kept without placement', b => b.needs_placement],
  ['all', 'All books', () => 1],
]

export default function FootnoteCandidates() {
  const { site_name } = useSite()
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('all')
  const { data, isPending, error } = useQuery({
    queryKey: ['footnote-candidate-books'],
    queryFn: () => api.listFootnoteCandidateBooks(),
  })
  const books = (data?.books || []).filter(b =>
    `${b.book_title} ${b.book_id}`.toLowerCase().includes(search.trim().toLowerCase()))
  const visible = books.filter(queues.find(([key]) => key === filter)[2])

  useEffect(() => {
    document.title = `Footnotes | ${site_name}`
    return () => { document.title = site_name }
  }, [site_name])

  return (
    <div className="desk-page">
      <h1 className="desk-title">Footnotes</h1>
      <p className="text-sm text-slate-400 mt-2">Review suggestions, check automatic placements and fix missing anchors.</p>
      <div className="desk-filters">
        <label className="desk-find mr-auto">
          <Search size={17} /><input type="search" placeholder="Find a book by title or ID" value={search} onChange={e => setSearch(e.target.value)} />
        </label>
        {queues.map(([key, label, matches]) => (
          <button key={key} className="desk-pill" aria-pressed={filter === key} onClick={() => setFilter(key)}>
            {label} <b>{books.filter(matches).length}</b>
          </button>
        ))}
      </div>
      {isPending ? <div className="desk-empty">Loading books…</div>
        : error ? <div role="alert">{error.message}</div>
        : !visible.length ? <div className="desk-empty">{data.books.length ? 'No books match these filters.' : 'Enable the Footnote Candidate Scanner on a book to collect suggestions.'}</div>
        : <div className="card divide-y divide-slate-700/60">
          {visible.map(b => {
            const review = b.pending + b.applied
            const target = filter === 'repair' || (!review && b.needs_placement) ? 'repair' : review ? 'review' : 'all'
            return (
              <Link key={b.book_id} to={`/footnotes/${b.book_id}?queue=${target}`}
                    className="flex items-center gap-3 p-4 hover:bg-indigo-400/5">
                <div className="flex flex-1 min-w-0 flex-wrap gap-3 items-center">
                  <div className="flex-1 basis-64 min-w-0 break-words">
                    <div className="font-medium">{b.book_title || `Book ${b.book_id}`}</div>
                    <div className="text-xs text-slate-400 mt-1">#{b.book_id} · {b.chapters_scanned} chapters scanned
                      {b.last_scanned_at && <> · {b.last_scanned_at.slice(0, 10)}</>}
                    </div>
                  </div>
                  <div className="text-xs text-slate-400">
                    <div className="flex gap-2 flex-wrap mb-1">
                      <span className={review ? 'text-indigo-300 font-semibold' : ''}>{review} to review</span>
                      {!!b.needs_placement && <span className="text-amber-300">{b.needs_placement} kept without placement</span>}
                    </div>
                    {b.applied} auto-placed · {b.pending} pending · {b.accepted} kept · {b.rejected} rejected
                  </div>
                </div>
                <ChevronRight className="text-slate-400" size={16} />
              </Link>
            )
          })}
        </div>}
    </div>
  )
}
