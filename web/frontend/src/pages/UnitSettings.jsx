import { lazy, Suspense, useEffect, useState } from 'react'
import { ArrowRight, ChevronRight, FileJson, Plus } from 'lucide-react'
import { api } from '../services/api'
import { useTransientFlag } from '../hooks/useTransientFlag'

const JsonCodeMirror = lazy(() => import('../components/JsonCodeMirror'))
const languages = { common: 'Shared', zh: 'Chinese', ja: 'Japanese', ko: 'Korean' }
const isObject = value => value && typeof value === 'object' && !Array.isArray(value)

function RuleForm({ name, entry, entries, save, cancel, saving }) {
  const [remove, setRemove] = useState(false)
  const [source, setSource] = useState(name ?? '')
  const duplicate = Object.keys(entries).some(key =>
    key !== name && key.toLowerCase() === source.trim().toLowerCase())

  function submit(event) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const rule = {
      ...entry,
      value: Number(fields.get('value')),
      unit: fields.get('unit').trim(),
      type: fields.get('type').trim(),
      action: fields.get('action'),
      numeral: fields.get('numeral'),
      strict: fields.has('strict'),
    }
    const next = { ...entries }
    if (name != null && name !== source.trim()) delete next[name]
    save({ ...next, [source.trim()]: rule })
  }

  return (
    <form onSubmit={submit}>
      <fieldset disabled={saving} className="min-w-0 space-y-4">
        <div className="grid sm:grid-cols-3 grid-cols-2 gap-4">
          <label>Source name<input autoFocus className="input" required pattern=".*\S.*" value={source} onChange={e => setSource(e.target.value)} /></label>
          <label>Multiplier<input className="input" required name="value" type="number" step="any" min="0" defaultValue={entry?.value ?? 1}
            onInput={e => e.target.setCustomValidity(e.target.valueAsNumber > 0 ? '' : 'Enter a positive number')} /></label>
          <label>Output unit<input className="input" name="unit" required pattern=".*\S.*" placeholder="kg" defaultValue={entry?.unit} /></label>
          <label>Type<input className="input" name="type" required pattern=".*\S.*" placeholder="mass" defaultValue={entry?.type} /></label>
          <label>Action<select className="input" name="action" defaultValue={entry?.action}>
            <option value="annotate">Annotate</option><option value="replace">Replace</option>
          </select></label>
          <label>Numbers<select className="input" name="numeral" defaultValue={entry?.numeral}>
            <option value="arabic">Digits</option><option value="english">English words</option>
          </select></label>
        </div>
        <label className="settings-toggle">
          <input type="checkbox" name="strict" defaultChecked={entry?.strict} />
          Strict matching
          <span>Require an explicit count for words like “ping” that also occur in English.</span>
        </label>
        {duplicate && <p role="alert" className="text-rose-300">This name already exists in this group.</p>}
        <div className="flex gap-2 flex-wrap items-center">
          {entry && <button type="button" className="text-rose-300 mr-auto" onClick={() => {
            if (!remove) return setRemove(true)
            const next = { ...entries }
            delete next[name]
            save(next)
          }}>{remove ? 'Confirm removal' : 'Remove rule'}</button>}
          <button type="button" className="btn-secondary" onClick={cancel}>Cancel</button>
          <button className="btn-primary" disabled={duplicate}>{saving ? 'Saving…' : 'Save rule'}</button>
        </div>
      </fieldset>
    </form>
  )
}

export default function UnitSettings() {
  const [data, setData] = useState(null)
  const [language, setLanguage] = useState('zh')
  const [query, setQuery] = useState('')
  const [edit, setEdit] = useState(null)
  const [raw, setRaw] = useState(null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [saved, flashSaved, clearSaved] = useTransientFlag(2000)

  useEffect(() => {
    api.getUnits().then(res => setData(JSON.parse(res.content))).catch(e => setError(e.message))
  }, [])

  function close() {
    setRaw(null)
    setEdit(null)
    setError('')
  }

  async function save(content) {
    setSaving(true)
    setError('')
    try {
      const parsed = JSON.parse(content)
      await api.updateUnits({ content })
      setData(parsed)
      close()
      flashSaved()
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  if (!data) return <p role="status">{error || 'Loading conversions…'}</p>
  // Keep legacy flat files in their original format when editing a rule.
  const keys = Object.keys(data)
  const flat = keys.length > 0 && Object.values(data).every(v => isObject(v) && 'value' in v)
  const groups = flat || !keys.length ? ['zh'] : keys
  const current = groups.includes(language) ? language : groups[0]
  const entries = flat ? data : data[current] ?? {}
  const rows = Object.entries(entries).filter(([name, rule]) =>
    [name, rule?.unit, rule?.type].join(' ').toLowerCase().includes(query.trim().toLowerCase()))

  return (
    <section className="card settings-panel text-sm">
      <div className="flex items-center justify-between gap-2">
        <h2>Unit conversions</h2>
        {!edit && raw === null && <button className="btn-secondary flex items-center gap-2" onClick={() => {
          clearSaved()
          setRaw(JSON.stringify(data, null, 2))
        }}><FileJson size={15} /> JSON</button>}
      </div>
      {saved && <p role="status" className="text-emerald-300">Conversions saved</p>}
      {raw !== null ? <>
        <p>Edit all language groups in units.json. Saving validates the entire file.</p>
        <Suspense fallback="Loading editor…">
          <JsonCodeMirror value={raw} onChange={setRaw} maxHeight="450px" minHeight="200px" />
        </Suspense>
        <div className="flex justify-end gap-2">
          <button className="btn-secondary" disabled={saving} onClick={close}>Cancel</button>
          <button className="btn-primary" disabled={saving} onClick={() => save(raw)}>Save JSON</button>
        </div>
      </> : <>
        <p className="text-slate-400">Shared rules apply across languages. A language-specific rule takes priority. Annotate adds a conversion in parentheses. Replace substitutes it directly.</p>
        {edit ? <>
          <h3 className="font-medium text-indigo-300">{languages[current] || current} · {edit.name ?? 'New rule'}</h3>
          <RuleForm {...edit} entries={entries} cancel={close} saving={saving}
            save={next => save(JSON.stringify(flat ? next : { ...data, [current]: next }, null, 2))} />
        </> : <>
          <div className="grid grid-cols-2 sm:grid-cols-[auto_1fr_auto] gap-2">
            <select className="input" aria-label="Language" value={current} onChange={e => { setLanguage(e.target.value); setQuery('') }}>
              {groups.map(key => <option key={key} value={key}>{languages[key] || key}</option>)}
            </select>
            <input type="search" className="input col-span-2 sm:col-span-1 order-last sm:order-none" aria-label="Filter rules" placeholder="Filter by name, unit or type" value={query} onChange={e => setQuery(e.target.value)} />
            <button className="btn-primary flex justify-center gap-1 items-center" onClick={() => { clearSaved(); setEdit({}) }}><Plus size={15} /> Add rule</button>
          </div>
          <div className="divide-y divide-slate-700/60">
            {!rows.length && <p>No matching rules</p>}
            {rows.map(([name, entry]) => (
              <button key={name} className="unit-row" onClick={() => { clearSaved(); setEdit({ name, entry }) }}>
                <span>{name}</span><ArrowRight size={14} />
                <span>{entry?.value} {entry?.unit}</span>
                <span className="hidden sm:block text-slate-400">{entry?.type}</span>
                <span className="text-indigo-300 text-xs capitalize">{entry?.action || 'annotate'}</span>
                <ChevronRight size={15} />
              </button>
            ))}
          </div>
        </>}
      </>}
      {error && <p role="alert" className="text-rose-300">{error}</p>}
    </section>
  )
}
