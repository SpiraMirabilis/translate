import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { Activity, BookOpen, Download, Globe, RefreshCw, ChevronRight, Search, ArrowLeft } from 'lucide-react'
import { api } from '../services/api'

const count = (n) => n.toLocaleString()
const time = (stamp, long = true) =>
  new Date(stamp).toLocaleString([], {
    ...(long && { month: 'short', day: 'numeric' }),
    hour: '2-digit',
    minute: '2-digit',
  })
const presets = ['1h', '24h', '7d', '30d']
const sum = (items, field) => items.reduce((n, item) => n + item[field], 0)

function Timeline({ data }) {
  const [hover, setHover] = useState(null)
  const { buckets, step } = data
  const peak = Math.max(1, ...buckets.map((b) => b.views + b.downloads))
  const selected = buckets[hover] || buckets.at(-1)
  const interval = step < 3600 ? step / 60 + 'm' : step < 86400 ? step / 3600 + 'h' : step / 86400 + 'd'
  return (
    <section className="card p-5">
      <div className="flex flex-wrap justify-between items-center gap-2">
        <h2 className="font-semibold">
          Reading activity <span className="text-xs text-slate-400 font-normal ml-1">per {interval}</span>
        </h2>
        <div className="flex flex-wrap gap-3 text-xs">
          <span className="text-slate-400">{time(selected.at)}</span>
          <span className="text-indigo-300">● {count(selected.views)} reads</span>
          <span className="text-teal-300">● {count(selected.downloads)} downloads</span>
        </div>
      </div>
      <div
        className="flex items-stretch gap-1 h-36 mt-5 border-b border-slate-600 relative"
        onMouseLeave={() => setHover(null)}
      >
        {[0, 1, 2].map((i) => (
          <span
            key={i}
            className="absolute w-full border-t border-dashed border-slate-700 pointer-events-none"
            style={{ top: i * 33 + '%' }}
          />
        ))}
        {buckets.map((b, i) => (
          <button
            type="button"
            key={b.at}
            aria-label={time(b.at) + ' · ' + b.views + ' reads · ' + b.downloads + ' downloads'}
            className="flex-1 flex flex-col justify-end hover:bg-slate-700/60 relative"
            onFocus={() => setHover(i)}
            onMouseEnter={() => setHover(i)}
            onClick={() => setHover(i)}
          >
            <span
              className="w-full rounded-t-sm bg-teal-400"
              style={{ height: (100 * b.downloads) / peak + '%' }}
            />
            <span
              className="w-full bg-indigo-400"
              style={{ height: (100 * b.views) / peak + '%', borderRadius: b.downloads ? 0 : '3px 3px 0 0' }}
            />
          </button>
        ))}
        {!buckets.some((b) => b.views || b.downloads) && (
          <span className="absolute inset-0 grid place-items-center text-slate-400 text-sm">
            No activity in this window
          </span>
        )}
      </div>
      <div className="flex justify-between text-xs text-slate-400 mt-2">
        <span>{time(buckets[0].at)}</span>
        <span>{time(data.now)}</span>
      </div>
    </section>
  )
}

function Address({ ip }) {
  const [lookup, setLookup] = useState(false)
  const info = useQuery({
    queryKey: ['ip-info', ip],
    queryFn: () => api.getReaderStatsIpInfo([ip]),
    enabled: lookup,
    staleTime: Infinity,
  })
  const entry = info.data?.[ip]
  return (
    <div className="flex flex-wrap gap-3 items-center text-xs">
      <code className="break-all">{ip}</code>
      {!lookup ? (
        <button className="text-indigo-300 hover:underline" onClick={() => setLookup(true)}>
          Look up network
        </button>
      ) : info.isFetching ? (
        'Looking up…'
      ) : (
        [entry?.hostname, entry?.org, entry?.city, entry?.region, entry?.country].filter(Boolean).join(' · ') ||
        'No network details'
      )}
    </div>
  )
}

function Networks({ duration, bookId, updated }) {
  const [search, setSearch] = useState('')
  const [limit, setLimit] = useState(25)
  const query = useQuery({
    queryKey: ['reader-networks', duration, bookId, updated],
    queryFn: () => api.getReaderStats(duration, 'ip', bookId),
  })
  const rows = (query.data?.ips || []).filter((r) => r.ip.includes(search.trim()))
  return (
    <section className="card p-5">
      <div className="flex flex-wrap justify-between items-center gap-3 mb-3">
        <h2 className="font-semibold">Activity by IP</h2>
        <label className="desk-find">
          <Search size={15} />
          <input placeholder="Filter IP addresses" value={search} onChange={(e) => setSearch(e.target.value)} />
        </label>
      </div>
      <p className="text-xs text-slate-400 mb-4">
        Network lookup runs only on request and may contact an external service.
      </p>
      {query.isPending ? 'Loading…' : query.error?.message || (!rows.length && 'No matching activity.')}
      {rows.slice(0, limit).map((r) => (
        <details key={r.ip} className="border-t border-slate-700 py-3 text-sm">
          <summary className="cursor-pointer break-all">
            <span className="float-right ml-3 text-slate-400">{count(r.view_count)} events</span>
            {r.ip}
          </summary>
          <div className="p-3 space-y-3">
            <Address ip={r.ip} />
            {r.books.map((b) => (
              <div key={b.book_id}>
                <span>{b.title}</span>
                <p className="text-slate-400 text-xs">
                  {b.chapter_views} reads · {b.epub_downloads} EPUB · {b.azw3_downloads} AZW3
                </p>
                {b.chapter_ranges && <p className="text-indigo-200 text-xs mt-1">Ch. {b.chapter_ranges}</p>}
              </div>
            ))}
          </div>
        </details>
      ))}
      {rows.length > limit && (
        <button className="desk-pill" onClick={() => setLimit(limit + 25)}>
          Show more
        </button>
      )}
    </section>
  )
}

function Ranking({ books, select }) {
  const [filter, setFilter] = useState('')
  const [order, setOrder] = useState('views')
  const [limit, setLimit] = useState(20)
  const filtered = books.filter((b) => (b.title + ' #' + b.id).toLowerCase().includes(filter.trim().toLowerCase()))
  const metric = (b) => (order === 'downloads' ? b.epub + b.azw3 : b[order])
  filtered.sort((a, b) => (order === 'last' ? b.last.localeCompare(a.last) : metric(b) - metric(a)))
  const peak = Math.max(1, ...filtered.map((b) => b.views))
  return (
    <section className="card p-5">
      <div className="flex flex-wrap gap-3 items-center mb-4">
        <h2 className="font-semibold mr-auto">
          Books <span className="text-sm text-slate-400">{filtered.length}</span>
        </h2>
        <label className="desk-find">
          <Search size={15} />
          <input value={filter} placeholder="Search books" onChange={(e) => setFilter(e.target.value)} />
        </label>
        <select
          className="input !w-auto text-sm"
          aria-label="Rank by"
          value={order}
          onChange={(e) => setOrder(e.target.value)}
        >
          <option value="views">Most read</option>
          <option value="addresses">Most reader IPs</option>
          <option value="downloads">Most downloaded</option>
          <option value="last">Latest activity</option>
        </select>
      </div>
      <div className="stats-book desk-label">
        <span>Book</span>
        <span>Reads</span>
        <span>Reader IPs</span>
        <span>EPUB / AZW3</span>
        <span>Last event</span>
      </div>
      {filtered.slice(0, limit).map((b) => (
        <button className="stats-book hover:bg-slate-700/30" key={b.id} onClick={() => select(b)}>
          <div className="min-w-0 text-left">
            <div className="flex items-center gap-2">
              <span className="truncate">{b.title}</span>
              <ChevronRight size={13} className="shrink-0 text-indigo-300" />
            </div>
            <div className="h-1 bg-slate-700 rounded-full mt-2">
              <div className="h-full rounded-full bg-indigo-400" style={{ width: (100 * b.views) / peak + '%' }} />
            </div>
          </div>
          <span>
            {count(b.views)}
            <small> reads</small>
          </span>
          <span>
            {count(b.addresses)}
            <small> IPs</small>
          </span>
          <span>
            {b.epub} / {b.azw3}
            <small> EPUB / AZW3</small>
          </span>
          <span>{time(b.last)}</span>
        </button>
      ))}
      {!filtered.length && <p className="text-slate-400 text-sm mt-4">No books match this selection.</p>}
      {filtered.length > limit && (
        <button className="desk-pill mt-3" onClick={() => setLimit(limit + 20)}>
          Show more books
        </button>
      )}
    </section>
  )
}

export default function ReaderStats() {
  const [duration, setDuration] = useState('24h')
  const [custom, setCustom] = useState('')
  const [book, select] = useState(null)
  const [networks, setNetworks] = useState(false)
  const [auto, setAuto] = useState(false)
  const query = useQuery({
    queryKey: ['reader-overview', duration, book?.id],
    queryFn: () => api.readerOverview(duration, book?.id),
    refetchInterval: auto ? 60000 : false,
    retry: false,
  })
  const { data } = query
  const cards = data && [
    [BookOpen, 'Chapter reads', sum(data.books, 'views'), 'text-indigo-300'],
    [Globe, 'Reader IPs', data.addresses, 'text-sky-300'],
    [Download, 'EPUB downloads', sum(data.books, 'epub'), 'text-teal-300'],
    [Download, 'AZW3 downloads', sum(data.books, 'azw3'), 'text-amber-300'],
  ]
  return (
    <div className="desk-page space-y-5">
      <div className="flex items-center flex-wrap gap-3">
        <div className="mr-auto">
          <div className="desk-label mb-2">Community / Reader stats</div>
          {book && (
            <button className="text-indigo-300 text-sm flex gap-2 items-center mb-2" onClick={() => select(null)}>
              <ArrowLeft size={15} />
              All books
            </button>
          )}
          <h1 className="desk-title">{book?.title || 'Reader activity'}</h1>
        </div>
        <label className="text-xs text-slate-400 flex gap-2 items-center">
          <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
          Refresh every minute
        </label>
        <button className="desk-pill" aria-label="Refresh activity" onClick={() => query.refetch()}>
          <RefreshCw size={16} className={query.isFetching ? 'animate-spin' : ''} />
        </button>
      </div>
      <div className="flex gap-2 items-center flex-wrap">
        {presets.map((p) => (
          <button
            key={p}
            className="desk-pill"
            aria-pressed={p === duration}
            onClick={() => {
              setDuration(p)
              setCustom('')
            }}
          >
            {p}
          </button>
        ))}
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            setDuration(custom.trim())
          }}
        >
          <input
            required
            className="input !w-24 text-sm"
            aria-label="Custom period"
            placeholder="e.g. 3d"
            value={custom}
            onChange={(e) => setCustom(e.target.value)}
          />
          <button className="desk-pill" aria-pressed={!presets.includes(duration)}>
            Apply
          </button>
        </form>
        {data && (
          <span className="ml-auto text-xs text-slate-400 flex items-center gap-2">
            <Activity size={15} className="text-teal-300" />
            {data.latest ? 'Last saved event ' + time(data.latest) : 'No events saved yet'}
          </span>
        )}
      </div>
      {query.error && (
        <p role="alert" className="text-orange-200">
          {query.error.message}
        </p>
      )}
      {query.isPending && <div className="desk-empty">Loading activity…</div>}
      {data && (
        <>
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
            {cards.map(([Icon, label, value, tone]) => (
              <div className="card p-4" key={label}>
                <div className="flex gap-2 items-center text-xs text-slate-300">
                  <Icon size={16} className={tone} />
                  {label}
                </div>
                <strong className="block mt-2 text-2xl font-semibold">{count(value)}</strong>
              </div>
            ))}
          </div>
          <Timeline data={data} key={duration} />
          <details className="text-xs text-slate-400 leading-relaxed">
            <summary className="cursor-pointer">
              How visits are counted · times in {Intl.DateTimeFormat().resolvedOptions().timeZone}
            </summary>
            <p className="mt-2">
              Public reader navigation counts after three visible seconds, including cached chapters. Repeat visits
              from one IP to the same chapter are filtered for 30 minutes per worker. IPs can be shared or change.
              Book detail visits only affect the separate lifetime book counter. Downloads are counted separately.
              Tracking can miss offline or blocked requests. Writes normally appear within five seconds.
            </p>
          </details>
          {!book ? (
            <Ranking
              books={data.books}
              select={(b) => {
                select(b)
                setNetworks(false)
              }}
            />
          ) : (
            <section className="card p-5 space-y-3">
              <h2 className="font-semibold">Most read chapters</h2>
              {!data.top.length && <p className="text-sm text-slate-400">No chapter reads in this window.</p>}
              {data.top.map((c) => (
                <Link
                  key={c.chapter}
                  to={'/books/' + book.id + '/read/' + c.chapter}
                  className="flex text-sm items-center gap-3"
                >
                  <span className="text-indigo-300 w-20">Ch. {c.chapter}</span>
                  <span className="flex-1">
                    <span
                      className="block h-1.5 rounded bg-indigo-400"
                      style={{ width: (100 * c.views) / data.top[0].views + '%' }}
                    />
                  </span>
                  {count(c.views)} reads · {count(c.addresses)} IPs
                </Link>
              ))}
            </section>
          )}
          <button className="desk-pill" aria-expanded={networks} onClick={() => setNetworks(!networks)}>
            <Globe size={14} />
            {networks ? 'Hide' : 'Show'} IP activity
          </button>
          {networks && (
            <Networks updated={data.now} key={duration + '-' + book?.id} {...{ duration, bookId: book?.id }} />
          )}
        </>
      )}
    </div>
  )
}
