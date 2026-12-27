import { useState } from 'react'
import { AlertTriangle, Check, Download, ExternalLink, Loader2, Search, X } from 'lucide-react'
import { api } from '../../services/api'
import { relativeTime } from '../../lib/relativeTime'

// Pieces of the Gaps window (GapsModal.jsx) and the Gaps page: the gap
// checker's findings (gap_check.py / alt_sources.py) — placeholder chapters
// (an author's leave notice or a site's error page saved as the chapter),
// chapters whose source is a copy of an earlier one, chapters only another
// source lists — and the book's sources. Nothing is replaced on its own: a
// finding whose real text turned up elsewhere shows "Replace".

export const KIND_LABEL = {
  tiny: 'Placeholder?',
  duplicate: 'Duplicate',
  source_mismatch: 'Wrong text?',
  number_gap: 'Missing numbers',
  toc_gap: 'Not held',
  alt_gap: 'Only on another source',
  toc_cursor_missing: 'Cursor not in TOC',
}

const VERDICT_LABEL = {
  fetch_error: 'error page',
  suspect: 'author’s note?',
  unknown: 'unclassified',
  expected: 'notice title',
  short: 'short chapter',
}

const STATUS_CHIP = {
  open: 'bg-amber-500/20 text-amber-300',
  ready: 'bg-emerald-500/20 text-emerald-300',
  fixed: 'bg-slate-500/20 text-slate-400',
  dismissed: 'bg-slate-500/20 text-slate-500',
}

// What the titles (and then the other sources) say about a duplicate.
export function duplicateTriage(f) {
  const d = f.detail || {}
  const t = d.triage
  if (!t) return null
  const name = s => (s || '').replace(/^\d+\./, '')
  if (t.by === 'titles_same' && t.action === 'remove')
    return `Both are “${name(t.title)}” and no source (${(t.checked || []).join(', ')}) lists another chapter`
      + ' between them: the chapter was posted twice and nothing is missing. Remove the repeat.'
  if (t.by === 'titles_same' && t.action === 'fetch')
    return `Both are “${name(t.title)}”, but ${t.site} lists “${name(t.entry?.title)}” in the repeat’s place.`
  if (t.by === 'titles_same')
    return `Both are “${name(t.title)}” (posted twice); no source could be placed around it yet.`
  if (t.by === 'titles_differ')
    return d.target
      ? `Titles differ (“${name(t.of_title)}” / “${name(t.title)}”) and another source confirmed ch ${f.chapter_number}’s`
        + ` text, so ch ${d.of} is the copy; looking for ch ${d.of}’s own text.`
      : `Titles differ (“${name(t.of_title)}” / “${name(t.title)}”): another source decides which one is the copy.`
  return 'No source titles to compare: another source decides.'
}

export function findingSummary(f) {
  const d = f.detail || {}
  switch (f.kind) {
    case 'number_gap':
      return d.last !== d.first ? `ch ${d.first}–${d.last} (${d.count} missing)` : `ch ${d.first}`
    case 'toc_gap':
      return `between ch ${d.from} and ch ${d.to} the source lists ${d.toc_entries}, we hold ${d.held}`
    case 'alt_gap':
      return `after ch ${d.after}: ${d.site} lists “${d.title}”${d.free ? '' : ' — needs renumbering'}`
    case 'toc_cursor_missing':
      return 'the scrape cursor is no longer in the source TOC'
    case 'duplicate':
      if (d.shared_by) return `ch ${f.chapter_number} shares one text with ch ${d.shared_by.join(', ')}: probably none of theirs`
      if (d.target) return `ch ${d.of} and ch ${f.chapter_number} hold the same text — ch ${d.of} is the copy`
      return `ch ${f.chapter_number} holds ch ${d.of}’s text (${Math.round((d.similarity ?? 1) * 100)}% alike)`
        + ` (${d.where === 'queued' ? 'queued' : 'translated'})`
    case 'source_mismatch':
      return `ch ${f.chapter_number}: the translator says the source text is wrong`
    case 'tiny':
      return `ch ${f.chapter_number}: ${(d.chars ?? 0).toLocaleString()} chars, ${VERDICT_LABEL[d.verdict] || d.verdict}`
        + ` (${d.where === 'queued' ? 'queued' : 'translated'})`
    default:
      return `ch ${f.chapter_number}`
  }
}

// The book's sources: the confirmed alternates, candidates a title search
// found (Confirm / Reject / Re-check), Find other sources, and add by URL.
export function SourcesSection({ bookId, data, sourceTitle, busy, run }) {
  const [addUrl, setAddUrl] = useState('')
  const sources = data.sources || []
  const alternates = sources.filter(s => !s.primary)
  const search = data.search
  const searching = search && ['queued', 'running', 'blocked'].includes(search.status)
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs text-slate-400 flex-1">
          Other sources
          {search && (
            <span className="text-slate-500">
              {' · last search '}{searching ? 'waiting for the scraper' : relativeTime(search.finished_at || search.created_at)}
              {search.result_summary?.site_status && ` (${Object.entries(search.result_summary.site_status)
                .filter(([, v]) => v !== 'ok' && v !== 'unsupported').map(([k, v]) => `${k} ${v}`).join(', ') || 'all sites answered'})`}
            </span>
          )}
        </span>
        <button className="btn btn-secondary text-xs inline-flex items-center gap-1.5"
                disabled={!!busy || searching || !sourceTitle}
                title={sourceTitle ? `Search every supported site for “${sourceTitle}”` : 'Set the original title in Edit Book first'}
                onClick={() => run('search', () => api.searchSources(bookId))}>
          <Search size={12} /> Find other sources
        </button>
      </div>
      {alternates.length === 0 && <p className="text-xs text-slate-500">None yet.</p>}
      {alternates.map(s => (
        <div key={s.id} className="flex items-center gap-2 text-xs flex-wrap">
          <span className={`px-1.5 py-0.5 rounded ${s.status === 'confirmed' ? 'bg-emerald-500/20 text-emerald-300'
            : s.status === 'candidate' ? 'bg-amber-500/20 text-amber-300' : 'bg-slate-500/20 text-slate-500'}`}>
            {s.status}
          </span>
          <a href={s.url} target="_blank" rel="noreferrer" title={s.url}
             className="text-slate-300 hover:text-indigo-300 inline-flex items-center gap-1">
            {s.site} <ExternalLink size={10} />
          </a>
          {s.match_score != null && (
            <span className="text-slate-500" title="Share of sampled titles that line up, in order, with the primary's TOC">
              {Math.round(s.match_score * 100)}% of titles match
            </span>
          )}
          {s.detail?.author_match === false && <span className="text-rose-300">different author</span>}
          <span className="flex-1" />
          {s.status !== 'confirmed' && (
            <button className="btn-ghost text-xs text-emerald-300 inline-flex items-center gap-1" disabled={!!busy}
                    title="Use it as an alternate source" onClick={() => run(`s-${s.id}`, () => api.actOnSource(bookId, s.id, 'confirm'))}>
              <Check size={12} /> Confirm
            </button>
          )}
          {s.status !== 'rejected' && (
            <button className="btn-ghost text-xs text-slate-400 inline-flex items-center gap-1" disabled={!!busy}
                    title="Not this book" onClick={() => run(`s-${s.id}`, () => api.actOnSource(bookId, s.id, 'reject'))}>
              <X size={12} /> Reject
            </button>
          )}
          {s.status !== 'rejected' && (
            <button className="btn-ghost text-xs text-slate-400" disabled={!!busy}
                    title="Read its TOC again and re-score it" onClick={() => run(`s-${s.id}`, () => api.actOnSource(bookId, s.id, 'recheck'))}>
              Re-check
            </button>
          )}
        </div>
      ))}
      <form className="flex gap-2" onSubmit={e => {
        e.preventDefault()
        const url = addUrl.trim()
        if (url) run('add', () => api.addSource(bookId, url)).then(out => { if (out) setAddUrl('') })
      }}>
        <input className="input text-xs flex-1" placeholder="Add a source by its book URL" value={addUrl}
               onChange={e => setAddUrl(e.target.value)} />
        <button className="btn btn-secondary text-xs" disabled={!!busy || !addUrl.trim()}>Add</button>
      </form>
    </div>
  )
}

export function FindingRow({ f, busy, act, translating, note }) {
  const d = f.detail || {}
  const alt = d.alt
  const live = f.status === 'open' || f.status === 'ready'
  const mine = busy === `f-${f.id}`
  return (
    <div className="bg-slate-900/60 rounded p-2.5 space-y-1.5 text-xs">
      <div className="flex items-baseline gap-2 flex-wrap">
        <span className={`px-1.5 py-0.5 rounded ${STATUS_CHIP[f.status] || STATUS_CHIP.open}`}>
          {f.status === 'ready' ? 'text found' : f.status}
        </span>
        <span className="text-slate-200 font-medium">{KIND_LABEL[f.kind] || f.kind}</span>
        <span className="text-slate-400 flex-1 min-w-0">{findingSummary(f)}</span>
      </div>
      {(f.kind === 'tiny' || f.kind === 'duplicate') && d.preview && (
        <div className="text-slate-500 whitespace-pre-wrap line-clamp-2">{d.preview}</div>
      )}
      {f.kind === 'source_mismatch' && d.flag && (
        <div className="text-slate-500 line-clamp-3">{d.flag}</div>
      )}
      {d.where === 'queued' && live
        && (f.kind === 'duplicate' || (f.kind === 'tiny' && ['fetch_error', 'suspect'].includes(d.verdict))) && (
        <div className="text-amber-300/80 flex items-center gap-1">
          <AlertTriangle size={11} /> Auto-translate waits until this is replaced or dismissed.
        </div>
      )}
      {alt && (
        <div className="border-l-2 border-emerald-700/60 pl-2 space-y-0.5">
          <div className="text-emerald-300">
            {alt.site}: “{alt.title}”, {(alt.chars ?? 0).toLocaleString()} chars
            {alt.url && <a href={alt.url} target="_blank" rel="noreferrer" className="ml-1 text-slate-400 hover:text-indigo-300 inline-flex"><ExternalLink size={10} /></a>}
          </div>
          {(alt.preview || []).map((l, i) => <div key={i} className="text-slate-400 line-clamp-1">{l}</div>)}
        </div>
      )}
      {note && <div className="text-slate-500">{note}</div>}
      {f.kind === 'duplicate' && live && duplicateTriage(f) && (
        <div className="text-slate-400">{duplicateTriage(f)}</div>
      )}
      {f.kind === 'alt_gap' && live && !d.free && !note && (
        <div className="text-slate-500">
          Its number is taken here, so adding it means renumbering what follows (QueueNumberingRepair.md).
        </div>
      )}
      {(d.rejected_alts || []).length > 0 && !alt && (
        <div className="text-slate-500">
          Tried: {d.rejected_alts.map(r => `${r.site} (${r.reason})`).join('; ')}
        </div>
      )}
      <div className="flex gap-2 justify-end">
        {mine && <Loader2 size={12} className="animate-spin text-indigo-400 self-center" />}
        {f.kind === 'alt_gap' && f.status === 'open' && d.free && !note && (
          <button className="btn btn-secondary text-xs inline-flex items-center gap-1" disabled={!!busy}
                  title={`Fetch “${d.title}” from ${d.site} and check it before it can be added`}
                  onClick={() => act('fetch')}>
            <Download size={11} /> Fetch from {d.site}
          </button>
        )}
        {f.status === 'ready' && f.kind === 'alt_gap' && (
          <button className="btn btn-primary text-xs" disabled={!!busy}
                  title={`Queue this text as ch ${f.chapter_number}`} onClick={() => act('replace')}>
            Add as ch {f.chapter_number}
          </button>
        )}
        {f.status === 'ready' && d.resolution === 'remove' && (
          <button className="btn btn-primary text-xs" disabled={!!busy || (translating && d.where !== 'queued')}
                  title={translating && d.where !== 'queued' ? 'The book is translating; wait for it to finish'
                    : `Delete ch ${f.chapter_number}; its number becomes a skipped number`}
                  onClick={() => {
                    if (window.confirm(`Remove ch ${f.chapter_number}, the repeat of ch ${d.of}?`
                      + (d.where === 'queued' ? '' : '\n\nThe translated chapter is deleted and its number left empty.')))
                      act('replace')
                  }}>
            Remove the repeat (ch {f.chapter_number})
          </button>
        )}
        {f.status === 'ready' && f.kind !== 'alt_gap' && d.resolution !== 'remove' && (
          <button className="btn btn-primary text-xs" disabled={!!busy || (translating && d.where !== 'queued')}
                  title={translating && d.where !== 'queued' ? 'The book is translating; wait for it to finish'
                    : d.where === 'queued' ? 'Swap the queued text for this one'
                      : 'Re-queue the chapter with this text and retranslate it'}
                  onClick={() => act('replace')}>
            {d.target ? `Replace ch ${d.target} from ${alt?.site}` : `Replace from ${alt?.site}`}
          </button>
        )}
        {live && <button className="btn btn-secondary text-xs" disabled={!!busy} onClick={() => act('dismiss')}>Dismiss</button>}
        {f.status === 'dismissed' && <button className="btn btn-secondary text-xs" disabled={!!busy} onClick={() => act('reopen')}>Reopen</button>}
      </div>
    </div>
  )
}

// Replace every ready finding of a book at once: queued chapters get their
// text swapped, saved ones are re-queued and retranslated in one job.
export function ReplaceAllButton({ bookId, count, busy, translating, onRun }) {
  return (
    <button className="btn btn-primary text-xs inline-flex items-center gap-1.5" disabled={!!busy}
            title={translating ? 'The book is translating: only queued chapters are swapped now'
              : 'Swap queued chapters and retranslate saved ones in a single job'}
            onClick={() => onRun(() => api.replaceAllGaps(bookId))}>
      {busy === 'replace-all' ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
      Replace all {count} found
    </button>
  )
}
