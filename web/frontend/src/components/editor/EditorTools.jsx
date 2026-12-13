import { useEffect, useRef, useState } from 'react'
import { Bold, Italic, Code, Link2, Heading, List, Quote, Minus, X } from 'lucide-react'

const formats = [
  ['bold', Bold, 'Bold'], ['italic', Italic, 'Italic'], ['link', Link2, 'Link'],
  ['code', Code, 'Inline code'], ['h2', Heading, 'Heading'], ['list', List, 'List'],
  ['quote', Quote, 'Blockquote'], ['hr', Minus, 'Scene break'],
]

export function FormatButtons({ apply, compact }) {
  return formats.slice(0, compact ? 4 : undefined).map(([kind, Icon, label]) =>
    <button key={kind} title={label} aria-label={label} onMouseDown={e => e.preventDefault()}
      onClick={() => apply(kind)}><Icon size={15} />{!compact && label}</button>)
}

export function ToolPanel({ title, close, children }) {
  const ref = useRef(null)
  useEffect(() => {
    const previous = document.activeElement
    const el = ref.current
    el.querySelector('button').focus()
    function outside(e) {
      if (!el.contains(e.target) && !e.target.closest('[data-editor-tool]')) close()
    }
    function escape(e) {
      if (e.key === 'Escape') {
        close()
        previous?.focus()
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', escape)
    }
  }, [close])
  return <section ref={ref} className="editor-panel" aria-label={title}>
    <div className="flex justify-between items-center font-semibold pl-2">{title}
      <button aria-label="Close panel" onClick={close}><X size={16} /></button>
    </div>
    {children}
  </section>
}

export function Glossary({ entities, fresh, open }) {
  const [filter, setFilter] = useState('')
  const [onlyNew, setOnlyNew] = useState(fresh.length > 0)
  const terms = (onlyNew ? fresh : entities).filter(e =>
    (e.untranslated + ' ' + e.translation).toLowerCase().includes(filter.toLowerCase()))
  return <>
    <label><input type="checkbox" checked={onlyNew} onChange={e => setOnlyNew(e.target.checked)} />
      New in this chapter ({fresh.length})</label>
    <input className="input text-sm" type="search" placeholder="Filter glossary" value={filter}
      onChange={e => setFilter(e.target.value)} />
    <div className="overflow-auto max-h-64">
      {!terms.length && <p className="p-2 text-slate-400">No matching terms</p>}
      {terms.map(e => <button key={e.id} onClick={() => open(e.id)}>
        <span lang="zh">{e.untranslated}</span> → {e.translation}</button>)}
    </div>
  </>
}

export function ConflictReview({ localTitle, localText, remote, accept, close }) {
  const [message, setMessage] = useState('')
  return <EditorDialog label="Review conflict" close={close}>
    <section className="conflict-review card p-5 w-full max-w-5xl max-h-[92dvh] overflow-auto space-y-4">
      <h2 className="font-semibold">The saved chapter changed</h2>
      <p className="text-sm">Compare both versions. Keeping your draft makes the displayed server version the base for your next save. Saving will replace that version.</p>
      <div className="grid sm:grid-cols-2 gap-3">
        {[['Your draft', localTitle, localText], ['On server', remote.title, remote.content.join('\n')]].map(([label, title, text]) =>
          <div className="min-w-0" key={label}><strong>{label}</strong>
            <pre className="mt-2 bg-slate-950 p-3 text-sm font-sans whitespace-pre-wrap break-words max-h-[40dvh] overflow-auto">{title}{'\n\n'}{text}</pre>
          </div>)}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button autoFocus className="btn-secondary" onClick={close}>Cancel</button>
        <button className="btn-secondary" onClick={async () => {
          try { await navigator.clipboard.writeText(localTitle + '\n\n' + localText); setMessage('Copied') }
          catch { setMessage('Select your draft above to copy it manually.') }
        }}>Copy draft</button>
        <button className="btn-secondary" onClick={() => {
          if (window.confirm('Discard your draft and use the saved chapter?')) accept(false)
        }}>Use server version</button>
        <button className="btn-primary" disabled={!remote.translation_date} onClick={() => accept(true)}>Keep my draft</button>
        <span role="status">{message}</span>
      </div>
    </section>
  </EditorDialog>
}

// A native modal keeps Tab and Escape inside the review and restores focus.
export function EditorDialog({ label, close, children }) {
  const ref = useRef(null)
  useEffect(() => {
    const dialog = ref.current
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog ref={ref} aria-label={label} className="editor-dialog" onCancel={close}>
    {children}
  </dialog>
}

export function SplitHandle({ split, setSplit }) {
  function resize(value) {
    setSplit(Math.max(28, Math.min(65, Math.round(value))))
  }
  function drag(e) {
    if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
    const bounds = e.currentTarget.parentElement.getBoundingClientRect()
    resize(100 * (e.clientX - bounds.left) / bounds.width)
  }
  return <div role="separator" aria-label="Source width" aria-orientation="vertical"
    tabIndex={0} aria-valuenow={split} aria-valuemin={28} aria-valuemax={65}
    className="editor-split" title="Drag to resize · Double-click to reset"
    onDoubleClick={() => setSplit(42)}
    onPointerDown={e => e.currentTarget.setPointerCapture(e.pointerId)}
    onPointerMove={drag}
    onKeyDown={e => {
      if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return
      e.preventDefault()
      resize(split + (e.key === 'ArrowLeft' ? -1 : 1))
    }} />
}
