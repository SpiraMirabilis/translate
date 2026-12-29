import ModelField from '../components/ModelField'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArchiveRestore, History, ListChecks, Columns2, GitCompare, Send, RefreshCw } from 'lucide-react'
import { api } from '../services/api'
import BookPicker from '../components/BookPicker'
import ChapterTrials from '../components/ChapterTrials'

const tabs = {
  inbox: ['Recovery', ArchiveRestore],
  history: ['History', History],
  review: ['Continuity', ListChecks],
  trials: ['Compare chapters', Columns2],
  cases: ['Compare passages', GitCompare],
  releases: ['Releases', Send],
}

function Chapter({ book, n, line }) {
  if (!n) return null
  return (
    <Link
      className="text-indigo-300 hover:underline"
      to={'/books/' + book + '/chapters/' + n + '/edit' + (line ? '?line=' + line : '')}
    >
      Ch. {n}
      {line ? ' · line ' + line : ''}
    </Link>
  )
}

function Recovery({ data, act }) {
  return (
    <>
      <p className="text-sm text-slate-400">
        Resume reuses validated chunks when the model, source and prompt still match. Retry starts fresh. Both can
        call your provider.
      </p>
      {!data.length && <p className="desk-empty">No interrupted translations.</p>}
      {data.map((item) => (
        <section key={item.id} className="card p-5 space-y-2">
          <h3>
            {item.title} · {item.chapter_number || 'Unnumbered'} · Attempt {item.attempt}
          </h3>
          <p>
            {item.stage} · {item.lines} lines · {item.chunks} saved chunks ·{' '}
            {item.updated.slice(0, 16).replace('T', ' ')}
          </p>
          <p className="text-orange-300">{item.error || 'The worker stopped before committing the chapter.'}</p>
          <div className="flex flex-wrap gap-2">
            {['resume', 'retry', 'discard'].map((action) => (
              <button
                key={action}
                className={'capitalize ' + (action === 'resume' ? 'btn-primary' : 'btn-secondary')}
                onClick={() => {
                  const msg =
                    action === 'discard'
                      ? item.queue_id
                        ? 'Discard saved progress? The queue item will remain.'
                        : 'Discard this paste and its saved work permanently?'
                      : action === 'retry'
                        ? 'Start over and pay for new model calls?'
                        : 'Resume with provider calls for any remaining work?'
                  if (window.confirm(msg)) act('inbox/' + item.id + '/' + action)
                }}
              >
                {action}
              </button>
            ))}
          </div>
        </section>
      ))}
    </>
  )
}

function Journal({ data, act, book, navigate, cursor }) {
  const [detail, setDetail] = useState(null)
  return (
    <>
      <p className="text-sm text-slate-400">
        Review updates before restoring them. New records stay in place. Conflicting edits are skipped.
      </p>
      {cursor > 0 && (
        <button className="btn-secondary" onClick={() => navigate(0)}>
          Most recent
        </button>
      )}
      {!data.length && <p className="desk-empty">No recorded changes on this page.</p>}
      {data.map((item) => (
        <div key={item.token} className="card px-4 py-3">
          <div className="flex flex-wrap gap-4 items-center">
            <time className="text-xs text-slate-400">{item.at.slice(0, 19).replace('T', ' ')}</time>
            <strong className="font-medium break-all">{item.label}</strong>
            <span className="text-slate-400 text-xs">
              {item.chapters} chapters · {item.terms} terms · {item.footnotes} footnotes
            </span>
            <button
              className="btn-secondary ml-auto"
              onClick={async () => {
                if (detail?.token === item.token) return setDetail(null)
                const view = await act(book + '/history/' + item.token + '/preview', {}, false)
                if (view) setDetail({ ...view, token: item.token })
              }}
            >
              {detail?.token === item.token ? 'Close' : 'Review'}
            </button>
          </div>
          {detail?.token === item.token && (
            <div className="mt-4 border-t border-slate-700 pt-3 space-y-2">
              {detail.conflicts.length > 0 && (
                <p className="text-orange-300">
                  Conflicts · {detail.conflicts.map((c) => c.chapter || c.kind + ' ' + c.id).join(', ')}
                </p>
              )}
              <div className="max-h-72 overflow-y-auto space-y-2">
                {detail.changes.map((c) => (
                  <div key={c.kind + c.id}>
                    <Chapter book={book} n={c.chapter} /> {c.kind} #{c.id} · {c.fields.join(', ')}
                    <span className="text-slate-400">
                      {' '}
                      {c.creation ? 'New · ' : ''}
                      {c.after}
                      {c.before && c.after !== c.before ? ' → ' + c.before : ''}
                    </span>
                    {c.publication && (
                      <p className="text-orange-300">
                        Publication {c.publication.map((s) => s || 'Draft').join(' → ')}
                      </p>
                    )}
                    {!!c.orphan_risk?.length && (
                      <p className="text-orange-300">Check anchors · {c.orphan_risk.join(', ')}</p>
                    )}
                  </div>
                ))}
              </div>
              {detail.changes.some((c) => !c.creation) && (
                <button
                  className="btn-primary"
                  onClick={async () => {
                    if (!window.confirm('Restore unchanged rows, including any publication changes shown?')) return
                    const out = await act(book + '/history/' + item.token + '/restore')
                    if (out) setDetail({ ...out, changes: [], token: item.token })
                  }}
                >
                  Restore unchanged rows
                </button>
              )}
            </div>
          )}
        </div>
      ))}
      {data.length === 40 && (
        <button className="btn-secondary" onClick={() => navigate(data.at(-1).first_id)}>
          Older changes
        </button>
      )}
    </>
  )
}

function Warning({ warning: w, book, act }) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <span className={w.high ? 'text-orange-300' : 'text-sky-300'}>{w.kind}</span>
      <Chapter book={book} n={w.chapter} line={w.line} />
      <span className="break-words min-w-0">{w.message}</span>
      {w.reason && <em>{w.reason}</em>}
      <button
        className="btn-secondary ml-auto"
        onClick={() => {
          const reason = w.reason ? '' : window.prompt('Why is this intentional?')
          if (w.reason || reason?.trim()) act(book + '/exceptions', { fingerprint: w.fingerprint, reason })
        }}
      >
        {w.reason ? 'Reopen' : 'Mark intentional'}
      </button>
    </div>
  )
}

function Continuity({ data, act, book, navigate }) {
  const [show, setShow] = useState(false)
  const visible = (w) => show || !w.reason
  const entries = book ? data.warnings.filter(visible) : []
  const header = (
    <div className="flex flex-wrap items-center gap-4">
      <b>{book
        ? `${data.source} source entries · ${data.saved} saved · ${data.public} published`
        : 'Recent translations · newest first'}</b>
      <label className="ml-auto">
        <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} /> Show exceptions
      </label>
    </div>
  )
  if (!book) return (
    <>
      {header}
      {!data.chapters.length && <p className="desk-empty">No translated chapters on this page.</p>}
      {data.chapters.map((ch) => {
        const flags = ch.warnings.filter(visible)
        return (
          <section key={ch.book_id + '-' + ch.chapter} className="card p-4 space-y-3">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <button className="font-medium hover:underline text-left"
                title="Filter by this book" onClick={() => navigate(0, 'review', ch.book_id)}>
                {ch.book_title} <span className="text-slate-400">#{ch.book_id}</span>
              </button>
              <Chapter book={ch.book_id} n={ch.chapter} />
              <span className="text-slate-400">{ch.title}</span>
              <time className="ml-auto text-xs text-slate-400" dateTime={ch.translation_date}>
                {ch.translation_date.slice(0, 16).replace('T', ' ')}
              </time>
            </div>
            {!flags.length && <p className="text-xs text-slate-400">No outstanding flags</p>}
            {flags.map((w, i) => <Warning key={i} warning={w} book={ch.book_id} act={act} />)}
          </section>
        )
      })}
    </>
  )
  return (
    <>
      {header}
      <label className="card block p-4">
        <input
          type="checkbox"
          checked={data.hold}
          onChange={(e) => act(book + '/policy', { hold: e.target.checked })}
        />{' '}
        Hold high-risk translations and imports as drafts
        <p className="text-xs text-slate-400 mt-1">
          Also unpublishes a live chapter when its replacement fails a high-risk check. Review flagged lines before
          publishing manually.
        </p>
      </label>
      {!entries.length && <p className="desk-empty">No outstanding warnings in this section.</p>}
      {entries.map((w, i) => (
        <div key={i} className="card p-4">
          <Warning warning={w} book={book} act={act} />
        </div>
      ))}
    </>
  )
}

function Releases({ data, act, book }) {
  return (
    <>
      <p className="text-slate-400">
        Server time {data.now} · {data.zone}. Neighbors reflect publication time. Revision IDs are content hashes.
      </p>
      {data.hold && <p className="text-orange-300">{data.hold}</p>}
      <details className="card p-4">
        <summary className="cursor-pointer">Recent release history · {data.events.length} events</summary>
        <div className="mt-3 max-h-64 overflow-y-auto">
          {data.events.map((e, i) => (
            <div className="flex items-center gap-3 py-2 flex-wrap text-xs" key={i}>
              <time className="text-slate-400">{e.at.slice(0, 19).replace('T', ' ')}</time>
              <strong>{e.channel === 'epub' ? 'EPUB build' : e.channel}</strong>
              <Chapter book={book} n={e.chapter_number} />
              <span className="break-all">
                {e.channel === 'Reader' && e.status !== 'draft' ? 'Publish at ' + e.status : e.status}
              </span>
              {e.revision && <code className="text-slate-400">{e.revision.slice(0, 19)}</code>}
            </div>
          ))}
        </div>
      </details>
      {data.rows.map((r) => (
        <div key={r.chapter} className="card p-4 space-y-3">
          <div className="flex flex-wrap gap-3">
            <Chapter book={book} n={r.chapter} />
            <strong>{r.title}</strong>
            <span className="ml-auto text-slate-400">{r.published_at?.replace('T', ' ').slice(0, 19)}</span>
          </div>
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            {['reader', 'epub', 'wordpress', 'release'].map((k, i) => (
              <div key={k}>
                <div className="desk-label">{['Reader', 'EPUB', 'WordPress', 'NovelUpdates'][i]}</div>
                <span
                  className={
                    ['uncertain', 'stale', 'blocked'].includes(r[k]) ? 'text-orange-300' : 'text-slate-200'
                  }
                >
                  {r[k]}
                </span>
                <code className="ml-2 text-xs text-slate-400">
                  {[r.revision, r.epub_hash, r.wp_hash, r.submitted][i]?.slice(0, 10)}
                </code>
              </div>
            ))}
            <div className="ml-auto">
              <span className="desk-label">Neighbors</span>
              <br />
              <Chapter book={book} n={r.previous} /> · <Chapter book={book} n={r.next} />
            </div>
          </div>
          {r.error && <p className="text-orange-300">{r.error}</p>}
          {r.release === 'uncertain' && (
            <div className="flex gap-2 flex-wrap">
              {['sent', 'resend'].map((a) => (
                <button
                  className="btn-secondary"
                  key={a}
                  onClick={() => {
                    if (
                      window.confirm(
                        a === 'sent'
                          ? 'Confirm you verified this chapter is live on NovelUpdates.'
                          : 'Confirm you checked NovelUpdates and this release is missing. Queue a forced resend?',
                      )
                    )
                      act(book + '/reconcile/' + r.chapter + '/' + a)
                  }}
                >
                  {a === 'sent' ? 'Verified live' : 'Verified missing · resend'}
                </button>
              ))}
            </div>
          )}
        </div>
      ))}
      {!data.rows.length && <p className="desk-empty">No saved chapters.</p>}
    </>
  )
}

function Compare({ data, act, book }) {
  const [selection, setSelection] = useState(null)
  const providers = useQuery({ queryKey: ['providers'], queryFn: () => api.listProviders() })
  const [chosen, setChosen] = useState(null)
  const sample = data.find((c) => c.id === chosen) || data[0]
  const model = selection && selection.id === sample?.id ? selection.model : ''
  return (
    <>
      <details className="card p-4" open={!data.length || undefined}>
        <summary className="cursor-pointer">Create a comparison passage</summary>
        <form
          className="space-y-3 mt-4"
          onSubmit={async (e) => {
            e.preventDefault()
            const form = e.currentTarget
            const id = await act(book + '/cases', Object.fromEntries(new FormData(form)))
            if (id) {
              setChosen(id)
              form.reset()
            }
          }}
        >
          <div className="flex gap-3 flex-wrap">
            {['chapter', 'line', 'lines'].map((k) => (
              <label key={k} className="capitalize w-32">
                {k}
                <input
                  type="number"
                  className="input"
                  min={1}
                  required
                  name={k}
                  defaultValue={k === 'lines' ? 5 : 1}
                />
              </label>
            ))}
            <label>
              Difficulty
              <input className="input" name="difficulty" defaultValue="standard" />
            </label>
          </div>
          <textarea
            name="reference"
            placeholder="Optional editorial reference. Defaults to saved translation."
            className="input"
          />
          <button className="btn-primary">Freeze source, reference and prior notes</button>
        </form>
      </details>
      {sample && (
        <>
          <select className="input" value={sample.id} onChange={(e) => setChosen(Number(e.target.value))}>
            {data.map((c) => (
              <option key={c.id} value={c.id}>
                #{c.id} · Ch. {c.chapter_number} · {c.language} · {c.difficulty} · {c.source.slice(0, 55)}
              </option>
            ))}
          </select>
          <div className="grid md:grid-cols-2 gap-4">
            <div className="card p-4 whitespace-pre-wrap">
              <div className="desk-label">Source</div>
              {sample.source}
            </div>
            <div className="card p-4 whitespace-pre-wrap">
              <div className="desk-label">Reference</div>
              {sample.reference}
            </div>
          </div>
          <details>
            <summary>Frozen glossary · {sample.glossary.length}</summary>
            {sample.glossary.map((t, i) => (
              <div key={i}>
                {t.source} → {t.translation} · {t.note}
              </div>
            ))}
          </details>
          <form
            key={sample.id}
            onReset={() => setSelection(null)}
            className="card p-4 space-y-3"
            onSubmit={async (e) => {
              e.preventDefault()
              const form = e.currentTarget
              const body = Object.fromEntries(new FormData(form))
              for (const key of ['cost', 'seconds', 'retries']) if (!body[key]) delete body[key]
              if (body.model) {
                if (
                  !window.confirm(
                    'Send this passage and frozen glossary to ' + body.model + '? Provider charges may apply.',
                  )
                )
                  return
                body.approve_charge = true
              }
              if (await act(book + '/cases/' + sample.id, body)) form.reset()
            }}
          >
            <input
              name="variant"
              required
              className="input"
              placeholder="Variant name, model or module settings"
            />
            <textarea name="prompt" className="input" defaultValue={sample.prompt} />
            <textarea
              name="output"
              className="input"
              placeholder="Paste recorded output for an offline comparison"
            />
            <div className="flex flex-wrap gap-2">
              {['cost', 'seconds', 'retries'].map((k) => (
                <input
                  className="input !w-28"
                  key={k}
                  name={k}
                  placeholder={k}
                  type="number"
                  min={0}
                  step={k === 'retries' ? 1 : 'any'}
                />
              ))}
            </div>
            <details>
              <summary>Optional paid model call</summary>
              <ModelField label="Passage" providers={providers.data?.providers} value={model}
                onChange={v => setSelection({ id: sample.id, model: v })}
                className="input" placeholder="provider:model · leave recorded output blank" />
              <input type="hidden" name="model" value={model} />
            </details>
            <button className="btn-primary">Compare variant</button>
          </form>
          <p className="text-xs text-slate-400">
            Estimated word edits per 1,000 reference words, line deficit and exact glossary matches. Unreported
            provider metrics are shown as —.
          </p>
          <div className="grid md:grid-cols-2 gap-4">
            {sample.runs.map(({ id, variant, metrics: m, output, prompt }) => (
              <section key={id} className="card p-4 space-y-3">
                <h3 className="font-semibold">
                  {variant} · {m.model || 'recorded'}
                </h3>
                <p className="text-indigo-300">
                  {m.corrections} edits · {m.missing} missing · {m.consistent}/{m.names} terms
                </p>
                <p>
                  {m.seconds ?? '—'} s · {m.retries ?? '—'} retries · cost {m.cost ?? '—'}
                </p>
                <p className="whitespace-pre-wrap">{output}</p>
                <details>
                  <summary>Prompt</summary>
                  {prompt}
                </details>
              </section>
            ))}
          </div>
        </>
      )}
    </>
  )
}

export default function Studio() {
  const [params, setParams] = useSearchParams()
  const book = Number(params.get('book')) || null
  const tab = Object.hasOwn(tabs, params.get('tab')) ? params.get('tab') : book ? 'history' : 'inbox'
  const cursor = Number(params.get('cursor')) || 0
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const qc = useQueryClient()
  const books = useQuery({ queryKey: ['books', 'minimal'], queryFn: () => api.listBooksMinimal() })
  const recent = tab === 'review' && !book
  const enabled = !!book || tab === 'inbox' || recent
  const path =
    tab === 'inbox'
      ? 'inbox' + (book ? '?book=' + book : '')
      : (recent ? 'review' : book + '/' + tab) + (cursor ? (tab === 'history' ? '?before=' : '?offset=') + cursor : '')
  const query = useQuery({
    queryKey: ['studio', path],
    queryFn: () => api.studio(path),
    refetchInterval: (q) =>
      tab === 'trials' && q.state.data?.history.some((item) => item.status === 'running') ? 10000 : false,
    enabled,
  })
  const navigate = (pos = 0, t = tab, b = book) => {
    setMessage('')
    setParams({ tab: t, ...(b ? { book: String(b) } : {}), ...(pos ? { cursor: String(pos) } : {}) })
  }
  async function act(url, data = {}, refresh = true) {
    setBusy(true)
    setMessage('')
    try {
      const res = await api.studio(url, data)
      if (refresh) {
        setMessage(res.status === 'started' ? 'Translation started. Follow progress in Queue.' : 'Saved.')
        for (const key of ['studio', 'entities', 'chapters']) qc.invalidateQueries({ queryKey: [key] })
      }
      return res
    } catch (e) {
      setMessage(e.message)
    } finally {
      setBusy(false)
    }
  }
  const Page = { inbox: Recovery, history: Journal, review: Continuity, trials: ChapterTrials, cases: Compare, releases: Releases }[tab]
  const step = recent ? 10 : tab === 'review' ? 40 : 50
  const error = query.error || books.error
  return (
    <div className="desk-page">
      <div className="desk-label">Library / Editorial tools</div>
      <div className="flex justify-between items-center flex-wrap gap-4 mt-2 mb-6">
        <h1 className="desk-title">Book studio</h1>
        <BookPicker
          className="w-full sm:w-80"
          books={books.data?.books || []}
          value={book}
          onChange={(id) => navigate(0, tab, id)}
          extraOptions={[{ value: '', label: tab === 'inbox' ? 'All interrupted work' : 'All books' }]}
        />
      </div>
      <div className="flex flex-wrap items-center gap-2 mb-5">
        {Object.entries(tabs).map(([key, [title, Icon]]) => (
          <button key={key} className="desk-pill" aria-pressed={key === tab} onClick={() => navigate(0, key)}>
            <Icon size={16} />
            {title}
          </button>
        ))}
        <button
          className="desk-pill ml-auto"
          aria-label="Refresh"
          disabled={!enabled}
          onClick={() => query.refetch()}
        >
          <RefreshCw size={15} />
        </button>
      </div>
      {(message || error) && (
        <p role="status" className="mb-3 text-orange-200">
          {message || error.message}
        </p>
      )}
      <fieldset disabled={busy} className="space-y-4 min-w-0 text-sm">
        {!enabled ? (
          <p className="desk-empty">Select a book above to open this view.</p>
        ) : query.isPending ? (
          <p>Loading…</p>
        ) : (
          query.data && <Page key={path} data={query.data} {...{ act, book, navigate, cursor }} />
        )}
        {(tab === 'review' || tab === 'releases') && query.data && (
          <div className="flex items-center gap-3">
            <button
              className="btn-secondary"
              disabled={!cursor}
              onClick={() => navigate(Math.max(0, cursor - step))}
            >
              {recent ? 'Newer' : 'Previous'}
            </button>
            <span>Page {Math.floor(cursor / step) + 1}</span>
            <button
              className="btn-secondary"
              disabled={tab === 'review' ? query.data.next == null : cursor + step >= query.data.total}
              onClick={() => navigate(cursor + step)}
            >
              {recent ? 'Older' : 'Next'}
            </button>
          </div>
        )}
      </fieldset>
    </div>
  )
}
