import ComboBox from './ComboBox'

export function baseModel(value) {
  // A saved browser override can be null even when the hook defaults to ''.
  return typeof value === 'string' ? value.split('#effort=')[0] : ''
}

export function EffortSelect({ providers, value, onChange, label }) {
  const spec = baseModel(value).trim()
  const colon = spec.indexOf(':')
  const name = colon < 0 ? 'openai' : spec.slice(0, colon).toLowerCase()
  const model = spec.slice(colon + 1)
  const provider = providers?.find(p => p.name === name || p.aliases?.includes(name))
  if (!model || !provider) return null

  // Agy publishes distinct model IDs for each effort level.
  const agy = provider.name === 'agy'
  const prefix = model.slice(0, model.lastIndexOf('-') + 1)
  const levels = agy && provider.models.includes(model)
    ? provider.models.filter(m => m.startsWith(prefix)).map(m => m.slice(prefix.length))
    : provider.effort_rules?.find(([pattern]) => new RegExp(pattern, 'i').test(model))?.[1]
  if (!levels?.length) return null
  const budget = /^\d+$/.test(levels[0])
  const title = budget ? 'Thinking tokens' : 'Reasoning effort'
  const selected = agy ? model.slice(prefix.length) : value.split('#effort=')[1] || ''
  function change(e) {
    const level = e.target.value
    if (agy) onChange(name + ':' + prefix + level)
    else onChange(level ? spec + '#effort=' + level : spec)
  }
  return (
    <label className="flex items-center justify-between gap-2 mt-2 text-xs text-slate-400">
      {title}
      <select className="input !w-auto !py-1 text-xs" aria-label={label + ' ' + title.toLowerCase()}
        value={selected} onChange={change}>
        {!agy && <option value="">Default</option>}
        {levels.map(level => <option key={level} value={level}>{level === '0' ? 'Off' : level}</option>)}
      </select>
    </label>
  )
}

export default function ModelField({ value, onChange, providers, label, options, ...props }) {
  const model = baseModel(value)
  // ComboBox also commits on outside clicks, including clicks on the effort control.
  function change(next) {
    if (next !== model) onChange(next)
  }
  return (
    <>
      {options
        ? <ComboBox {...props} options={options} value={model} onChange={change} />
        : <input {...props} value={model} onChange={e => change(e.target.value)} />}
      <EffortSelect providers={providers} value={value} onChange={onChange} label={label} />
    </>
  )
}
