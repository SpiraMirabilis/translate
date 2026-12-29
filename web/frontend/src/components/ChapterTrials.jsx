import { baseModel, EffortSelect } from './ModelField'
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../services/api'

function Scores({ reviews }) {
  const valid = Object.values(reviews || {}).filter((grade) => !grade.error)
  if (!valid.length) return null
  const mean = (key) => valid.reduce((sum, grade) => sum + grade[key], 0) / valid.length
  return (
    <p className="font-medium text-indigo-300">
      Translation {mean('translation')}/100 · Entities {mean('entities')}/100
      {valid.length > 1 && ' (panel mean)'}
    </p>
  )
}

function EntityFields({ fields, previous }) {
  return Object.entries(fields || {}).filter(([key]) => key !== 'last_chapter').map(([key, value]) => (
    <p key={key} className="mt-1">
      <span className="capitalize text-slate-400">{key.replaceAll('_', ' ')} </span>
      {previous && Object.hasOwn(previous, key) && (
        <span className="text-slate-400">{previous[key] || 'Unset'} → </span>
      )}
      {typeof value === 'string' ? value : JSON.stringify(value)}
    </p>
  ))
}

function Proposals({ candidate }) {
  const additions = Object.entries(candidate.entities)
  const edits = Object.entries(candidate.note_updates)
  return (
    <>
      <h4 className="font-medium">Proposed entities</h4>
      {!additions.length && <p>None</p>}
      {additions.map(([category, entries]) => Object.entries(entries).map(([name, fields]) => (
        <section key={category + name} className="border-t border-white/10 pt-2">
          <strong>{name}</strong> · {category}
          <EntityFields fields={fields} />
        </section>
      )))}
      <h4 className="font-medium">Note and gender edits</h4>
      {!edits.length && <p>None</p>}
      {edits.map(([name, fields]) => {
        const before = candidate.previous?.[name]
        return (
          <section key={name} className="border-t border-white/10 pt-2">
            <strong>{name}</strong> {before?.translation}
            <EntityFields fields={fields} previous={before} />
          </section>
        )
      })}
    </>
  )
}

function Results({ run }) {
  const [view, setView] = useState('Reviews')
  return (
    <section className="space-y-3">
      <p role="status" className="text-orange-200">{run.error || run.progress || run.status}</p>
      <div className="flex flex-wrap gap-2">
        {['Reviews', 'Translations', 'Entity proposals'].map((name) => (
          <button key={name} className="desk-pill" aria-pressed={view === name} onClick={() => setView(name)}>
            {name}
          </button>
        ))}
      </div>
      <div className="overflow-auto max-h-[75vh]">
        <div className="grid gap-3 grid-flow-col auto-cols-[minmax(20rem,1fr)]">
          {view === 'Translations' && (
            <article className="card p-4 min-w-0">
              <h3 className="font-semibold mb-3">Source · {run.title}</h3>
              <p className="whitespace-pre-wrap leading-7 break-words">{run.source.join('\n')}</p>
            </article>
          )}
          {run.models.map((spec) => {
            const candidate = run.translations[spec]
            const panel = run.reviews[spec]
            return (
              <article key={spec} className="card min-w-0 p-4 space-y-3 break-words">
                <h3 className="font-semibold">{spec}</h3>
                <Scores reviews={panel} />
                {!candidate || candidate.error ? (
                  <p>{candidate?.error || (run.status === 'running' ? 'Pending…' : 'No translation')}</p>
                ) : view === 'Reviews' ? run.reviewers.map((reviewer) => {
                  const grade = panel?.[reviewer]
                  return (
                    <section key={reviewer} className="border-t border-white/10 pt-3 space-y-2">
                      <h4 className="font-medium">{reviewer}</h4>
                      {!grade || grade.error ? (
                        <p>{grade?.error || (run.status === 'running' ? 'Pending…' : 'No review')}</p>
                      ) : (
                        <>
                          <strong>Translation · {grade.translation}/100</strong>
                          <p className="whitespace-pre-wrap">{grade.translation_feedback}</p>
                          <strong>Entities · {grade.entities}/100</strong>
                          <p className="whitespace-pre-wrap">{grade.entity_feedback}</p>
                        </>
                      )}
                    </section>
                  )
                }) : view === 'Translations' ? (
                  <>
                    <h4>{String(candidate.title || '')}</h4>
                    <p className="whitespace-pre-wrap leading-7">{candidate.content.join('\n')}</p>
                  </>
                ) : (
                  <Proposals candidate={candidate} />
                )}
              </article>
            )
          })}
        </div>
      </div>
    </section>
  )
}

export default function ChapterTrials({ book, data, act }) {
  const qc = useQueryClient()
  const [kind, setKind] = useState(data.queue.length ? 'queue' : 'chapter')
  const providers = useQuery({ queryKey: ['providers'], queryFn: () => api.listProviders() })
  const [models, setModels] = useState(['', ''])
  const [panel, setPanel] = useState([data.reviewers[0]])
  const [chosen, setChosen] = useState('')
  const path = book + '/trials'
  const id = chosen || data.history[0]?.id
  const result = useQuery({
    queryKey: ['studio', path, id],
    enabled: !!id,
    queryFn: async () => {
      const run = await api.studio(path + '/' + id)
      if (run.status !== 'running' && data.history.some((item) => item.id === id && item.status === 'running')) {
        qc.invalidateQueries({ queryKey: ['studio', path], exact: true })
      }
      return run
    },
    refetchInterval: (query) => query.state.data?.status === 'running' ? 3000 : false,
  })
  const active = result.data?.status === 'running' || data.history.some((item) => item.status === 'running')
  async function submit(event) {
    event.preventDefault()
    const source = new FormData(event.currentTarget).get('source')
    const request = {
      source_type: kind, source_id: Number(source), models, reviewers: panel, approve_charge: true,
    }
    const started = await act(path, request, false)
    if (started) {
      setChosen(started.id)
      qc.invalidateQueries({ queryKey: ['studio', path], exact: true })
    }
  }
  return (
    <>
      <form className="card p-4 space-y-4" onSubmit={submit}>
        <div className="flex flex-wrap gap-3">
          <label>Source
            <select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="queue">Queue ({data.queue.length})</option>
              <option value="chapter">Saved chapters ({data.chapter.length})</option>
            </select>
          </label>
          <label className="flex-1 min-w-48">Chapter
            <select key={kind} className="input w-full" name="source" required>
              {!data[kind].length && <option value="">No chapters available</option>}
              {data[kind].map((item) => (
                <option value={item.id} key={item.id}>{item.chapter ?? 'Unnumbered'} · {item.title}</option>
              ))}
            </select>
          </label>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {models.map((model, i) => (
            <div key={i}>
              <label>Translator {i + 1}
                <select className="input w-full" required value={baseModel(model)}
                  onChange={(e) => setModels(models.map((m, j) => i === j ? e.target.value : m))}>
                  <option value="">Choose a model</option>
                  {data.models.map((m) => <option key={m}>{m}</option>)}
                </select>
              </label>
              <EffortSelect providers={providers.data?.providers} value={model} label={'Translator ' + (i + 1)}
                onChange={v => setModels(models.map((m, j) => i === j ? v : m))} />
            </div>
          ))}
        </div>
        <div className="flex gap-2">
          {models.length < 8 && <button type="button" className="btn-secondary" onClick={() => setModels([...models, ''])}>Add translator</button>}
          {models.length > 2 && <button type="button" className="btn-secondary" onClick={() => setModels(models.slice(0, -1))}>Remove last</button>}
        </div>
        <fieldset className="flex flex-wrap gap-4">
          <legend className="mb-2">Reviewers · choose one or both</legend>
          {data.reviewers.map((r) => (
            <div key={r}>
              <label className="flex gap-2 items-center">
                <input type="checkbox" checked={panel.some(v => baseModel(v) === r)}
                  onChange={(e) => setPanel(e.target.checked ? [...panel, r] : panel.filter(v => baseModel(v) !== r))} />
                {r}
              </label>
              <EffortSelect providers={providers.data?.providers} value={panel.find(v => baseModel(v) === r) || ''}
                label={r} onChange={v => setPanel(panel.map(m => baseModel(m) === r ? v : m))} />
            </div>
          ))}
        </fieldset>
        <p>Runs {models.length} translations and up to {models.length * panel.length} independent reviews.
          Chapters, entities and the queue stay unchanged. Long chapters and retries can require extra calls.</p>
        {models.every(Boolean) && new Set(models).size !== models.length && (
          <p>Choose a different model or effort for each translator.</p>
        )}
        <button className="btn-primary" disabled={new Set(models).size !== models.length || active || !panel.length || !data[kind].length}>
          {active ? 'Comparison running…' : 'Approve paid calls and compare'}
        </button>
      </form>
      {!!data.history.length && (
        <label className="block">Recent comparisons
          <select className="input w-full" value={id} onChange={(e) => setChosen(e.target.value)}>
            {data.history.map((item) => (
              <option key={item.id} value={item.id}>
                {new Date(item.created_at).toLocaleString()} · {item.chapter_number ?? 'Unnumbered'} · {item.title} · {item.status}
              </option>
            ))}
          </select>
        </label>
      )}
      {result.error && <p role="alert">{result.error.message}</p>}
      {result.data && <Results key={id} run={result.data} />}
    </>
  )
}
