import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, Download, Loader2, RefreshCw, X } from 'lucide-react'
import { api } from '../../services/api'
import { relativeTime } from '../../lib/relativeTime'
import { FindingRow, ReplaceAllButton, SourcesSection } from './GapsPanel'

/**
 * One book's gaps and duplicates, and the ways to fix them (gap_repair.py,
 * alt_sources.py). Opened from the Gaps page and from the Source window.
 *
 *  1. Missing chapters: runs of numbers we hold neither saved nor queued.
 *     Each source with a table of contents is asked what lies between our
 *     neighbours. A source listing exactly as many chapters as there are
 *     free numbers, numbered one by one, can fill the run ("Fill from …").
 *     When every source has one chapter more because our chapters just
 *     before the run sit one number ahead (a note took a number), the
 *     shift that makes it fit is offered; it changes those chapters' URLs,
 *     so it's always a separate click. A run no source has a chapter for is
 *     a skipped number, nothing to fetch.
 *  2. Placeholders and duplicates: Replace once the real text is found.
 *  3. Chapters only another source lists: fetch, then add at their number.
 *  4. Sources.
 */
export default function GapsModal({ bookId, title, onClose }) {
  const queryClient = useQueryClient()
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [showClosed, setShowClosed] = useState(false)

  const gaps = useQuery({ queryKey: ['book-gaps', bookId], queryFn: () => api.getBookGaps(bookId) })
  const ranges = useQuery({
    queryKey: ['gap-ranges', bookId],
    queryFn: () => api.getGapRanges(bookId),
    // While a fill runs, its chapters land in the queue a chunk at a time.
    refetchInterval: q => ((q.state.data?.fills || []).length ? 5000 : false),
  })

  const run = async (label, fn, done) => {
    setBusy(label); setError(null); setNotice(null)
    try {
      const out = await fn()
      if (done) setNotice(done(out))
      for (const key of [['book-gaps', bookId], ['gap-ranges', bookId], ['book-scrape', bookId],
        ['scrape-count'], ['all-gaps'], ['gaps-count']]) queryClient.invalidateQueries({ queryKey: key })
      return out
    } catch (e) {
      setError(e.detail || e.message)
    } finally {
      setBusy(null)
    }
  }

  const data = gaps.data
  const findings = data?.findings || []
  const rangeList = ranges.data?.ranges || []
  const fills = ranges.data?.fills || []
  const translating = data?.translating || ranges.data?.translating
  const dismissedGap = n => findings.some(f => f.kind === 'number_gap' && f.status === 'dismissed'
    && (f.detail?.first ?? f.chapter_number) === n)
  const liveRanges = rangeList.filter(r => !dismissedGap(r.first))
  const rangeOf = n => rangeList.find(r => n >= r.first && n <= r.last)

  const live = f => f.status === 'open' || f.status === 'ready'
  const repairs = findings.filter(f => live(f) && ['tiny', 'duplicate', 'source_mismatch', 'toc_cursor_missing'].includes(f.kind))
  const altGaps = findings.filter(f => live(f) && f.kind === 'alt_gap')
  const readyCount = findings.filter(f => f.status === 'ready' && f.kind !== 'alt_gap'
    && f.detail?.resolution !== 'remove').length
  const closed = findings.filter(f => !live(f) && f.status !== 'info')
  const actOn = f => action => run(`f-${f.id}`, () => api.actOnGap(bookId, f.id, action),
    out => out?.status === 'queued' ? 'Fetch queued — the text shows here once it has been checked.' : null)

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="card w-full max-w-3xl max-w-[95vw] max-h-[92vh] flex flex-col shadow-2xl">
        <div className="flex items-center gap-3 px-5 py-3 border-b border-slate-700 shrink-0">
          <div className="min-w-0 flex-1">
            <h2 className="font-semibold text-slate-200 truncate">Gaps{(title || data?.title) ? ` — ${title || data.title}` : ''}</h2>
            <p className="text-[11px] text-slate-500">
              #{bookId} · {data?.audited_at ? `audited ${relativeTime(data.audited_at)}` : 'never audited'}
              {data && !data.enabled && ' · automatic audits off (Settings → Scraping → Gap checker)'}
              {translating && ' · translating now'}
            </p>
          </div>
          <button className="btn btn-secondary text-xs inline-flex items-center gap-1.5" disabled={!!busy}
                  title="Look for missing, placeholder and duplicate chapters now"
                  onClick={() => run('audit', () => api.runGapAudit(bookId))}>
            {busy === 'audit' ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />} Audit now
          </button>
          <button className="btn-ghost p-1 text-slate-400 hover:text-slate-200" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </div>

        <div className="overflow-y-auto p-5 space-y-5">
          {error && <div className="text-xs text-rose-300 bg-rose-500/10 rounded p-2">{error}</div>}
          {notice && <div className="text-xs text-emerald-300 bg-emerald-500/10 rounded p-2">{notice}</div>}

          {/* 1. Missing chapters */}
          <section className="space-y-2">
            <h3 className="text-sm font-semibold text-slate-200">Missing chapters</h3>
            {fills.map(fl => (
              <div key={fl.task_id} className="text-xs text-sky-300 flex items-center gap-1.5">
                <Loader2 size={12} className="animate-spin" />
                Fetching ch {fl.first}–{fl.last} from {fl.site} ({fl.status}) — they join the queue a chunk at a time.
              </div>
            ))}
            {ranges.isPending && <Loader2 size={16} className="animate-spin text-indigo-400" />}
            {ranges.isError && <p className="text-xs text-rose-300">Could not read the sources’ tables of contents.</p>}
            {ranges.data && liveRanges.length === 0 && (
              <p className="text-xs text-slate-500">None: every number up to the last chapter is saved or queued.</p>
            )}
            {liveRanges.map(r => (
              <RangeCard key={`${r.first}-${r.last}`} r={r} busy={busy} filling={fills.length > 0}
                         closer={r.closed_by_shift ? rangeList.find(x => x.first === r.closed_by_shift)?.shift : null}
                         gapFinding={findings.find(f => f.kind === 'number_gap' && live(f)
                           && (f.detail?.first ?? f.chapter_number) === r.first)}
                         onFill={opt => run(`fill-${r.first}`, () => api.fillGapRange(bookId, r.first, r.last, opt.source_id),
                           () => `Fetching ch ${r.first}–${r.last} from ${opt.site}.`)}
                         onShift={s => {
                           if (!window.confirm(`Renumber ch ${s.first}–${s.last} to ch ${s.first - 1}–${s.last - 1}?\n\n`
                             + 'Their reader URLs change (old links to those numbers will show the neighbouring chapter).')) return
                           run(`shift-${r.first}`, () => api.shiftGapRun(bookId, s.first, s.last),
                             out => `Moved ch ${s.first}–${s.last} down to ch ${out.into}–${s.last - 1}.`)
                         }}
                         onDismiss={f => run(`f-${f.id}`, () => api.actOnGap(bookId, f.id, 'dismiss'))} />
            ))}
          </section>

          {/* 2. Placeholders and duplicates */}
          <section className="space-y-2">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold text-slate-200 flex-1">Placeholders &amp; duplicates</h3>
              {readyCount > 1 && (
                <ReplaceAllButton bookId={bookId} count={readyCount} busy={busy} translating={translating}
                                  onRun={fn => run('replace-all', fn)} />
              )}
            </div>
            {gaps.isPending && <Loader2 size={16} className="animate-spin text-indigo-400" />}
            {data && repairs.length === 0 && <p className="text-xs text-slate-500">None found.</p>}
            {repairs.map(f => <FindingRow key={f.id} f={f} busy={busy} translating={translating} act={actOn(f)} />)}
          </section>

          {/* 3. Only on another source */}
          {altGaps.length > 0 && (
            <section className="space-y-2">
              <h3 className="text-sm font-semibold text-slate-200">Only on another source</h3>
              <p className="text-[11px] text-slate-500">
                Chapters another site lists that the primary doesn’t. Often only a retitled chapter we already
                hold: a fetched one that matches a neighbour is closed by itself.
              </p>
              {altGaps.map(f => {
                const inRange = rangeOf(f.chapter_number)
                return (
                  <FindingRow key={f.id} f={f} busy={busy} translating={translating} act={actOn(f)}
                              note={inRange && inRange.last > inRange.first
                                ? `Part of the missing ch ${inRange.first}–${inRange.last} above.` : null} />
                )
              })}
            </section>
          )}

          {closed.length > 0 && (
            <section className="space-y-2">
              <button className="text-xs text-slate-500 hover:text-slate-300" onClick={() => setShowClosed(v => !v)}>
                {showClosed ? 'Hide' : 'Show'} {closed.length} fixed or dismissed
              </button>
              {showClosed && closed.map(f => <FindingRow key={f.id} f={f} busy={busy} act={actOn(f)} />)}
            </section>
          )}

          {/* 4. Sources */}
          {data && (
            <section className="border-t border-slate-800 pt-4">
              <SourcesSection bookId={bookId} data={data} sourceTitle={data.source_title} busy={busy} run={run} />
            </section>
          )}
        </div>
      </div>
    </div>
  )
}

export function rangeHeadline(r) {
  const span = r.first === r.last ? `ch ${r.first}` : `ch ${r.first}–${r.last}`
  if (r.kind === 'hole') return `${span} · skipped number${r.free > 1 ? 's' : ''}`
  return `${span} · ${r.free} missing`
}

export function RangeCard({ r, busy, filling, closer, gapFinding, onFill, onShift, onDismiss }) {
  const fitting = r.options.filter(o => o.fits)
  const others = r.options.filter(o => !o.fits)
  const s = r.shift
  return (
    <div className="bg-slate-900/60 rounded p-3 space-y-2 text-xs">
      <div className="flex items-baseline gap-2 flex-wrap">
        <span className="text-slate-200 font-medium flex-1">{rangeHeadline(r)}</span>
        {(busy === `fill-${r.first}` || busy === `shift-${r.first}`) && <Loader2 size={12} className="animate-spin text-indigo-400" />}
        {gapFinding && r.kind === 'hole' && (
          <button className="btn btn-secondary text-xs" disabled={!!busy} onClick={() => onDismiss(gapFinding)}
                  title="Accept the skipped number">Dismiss</button>
        )}
      </div>

      {r.kind === 'hole' && (
        <p className="text-slate-400">
          {closer
            ? `Shifting ch ${closer.first}–${closer.last} down (offered below) moves ch ${closer.first} into this number.`
            : r.notes
              ? 'Every source has only an author’s note here (请假条 or similar): nothing to fetch.'
              : 'No source has a chapter between our neighbours: our numbering just skips here.'}
        </p>
      )}

      {s && (
        <div className="border border-amber-600/40 bg-amber-500/5 rounded p-2 space-y-1.5">
          <p className="text-amber-200">
            Every source lists one chapter more than there are free numbers. Our ch {s.first}–{s.last} hold the
            source’s chapters one number lower (a note probably took ch {s.into}), so the run is one short.
            Moving them down a number makes the chapters fit.
          </p>
          <button className="btn btn-secondary text-xs inline-flex items-center gap-1.5" disabled={!!busy}
                  onClick={() => onShift(s)}>
            <ArrowDown size={12} /> Shift ch {s.first}–{s.last} → ch {s.into}–{s.last - 1}
          </button>
        </div>
      )}

      {r.kind !== 'hole' && (
        <div className="space-y-1">
          {fitting.map(o => (
            <div key={o.source_id} className="flex items-center gap-2 flex-wrap">
              <span className="text-emerald-300">✓ {o.site}{o.primary ? ' (primary)' : ''}</span>
              <span className="text-slate-400 flex-1 min-w-0 truncate" title={`${o.first_title} … ${o.last_title}`}>
                {o.count} chapter{o.count === 1 ? '' : 's'}: {o.first_title}{o.count > 1 ? ` … ${o.last_title}` : ''}
              </span>
              <button className="btn btn-primary text-xs inline-flex items-center gap-1" disabled={!!busy || filling}
                      title={filling ? 'A fill for this book is already running'
                        : `Fetch these ${o.count} and queue them as ch ${r.first}–${r.last}`}
                      onClick={() => onFill(o)}>
                <Download size={11} /> Fill from {o.site}
              </button>
            </div>
          ))}
          {fitting.length === 0 && !s && (
            <p className="text-slate-400">No source lists exactly these chapters, so nothing can fill them safely.</p>
          )}
          {others.map(o => (
            <div key={o.source_id} className="text-slate-500">
              ✗ {o.site}{o.primary ? ' (primary)' : ''}: {o.problem}
              {o.note_count > 0 && ` · notes: ${o.notes.join(', ')}${o.note_count > o.notes.length ? '…' : ''}`}
            </div>
          ))}
          {r.options.length === 0 && <p className="text-slate-500">No source with a table of contents to compare.</p>}
        </div>
      )}
    </div>
  )
}
