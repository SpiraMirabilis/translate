import { useId, useRef, useState, useLayoutEffect } from 'react'
import { Sparkles } from 'lucide-react'

export default function EntityAdviceButton({ entity, loading, onSubmit }) {
  const dialog = useRef(null)
  const title = useId()
  const [open, setOpen] = useState(false)

  useLayoutEffect(() => {
    if (open) dialog.current.showModal()
  }, [open])

  function submit(event) {
    event.preventDefault()
    const instructions = event.currentTarget.elements.instructions.value.trim()
    dialog.current.close()
    onSubmit(instructions)
  }

  return <>
    <button
      type="button"
      className="btn-ghost p-1.5 shrink-0"
      title="Ask AI for translation suggestions"
      aria-label="Ask AI for translation suggestions"
      aria-haspopup="dialog"
      disabled={loading || !entity.untranslated.trim()}
      onClick={() => setOpen(true)}
    >
      <Sparkles size={14} className={loading ? 'animate-pulse text-indigo-400' : 'text-slate-400'} />
    </button>
    {open && <dialog
      ref={dialog}
      aria-labelledby={title}
      className="card m-auto w-[calc(100%-2rem)] max-w-md p-5 text-left text-slate-200 shadow-2xl backdrop:bg-black/60"
      onKeyDown={e => e.stopPropagation()}
      onClose={() => setOpen(false)}
    >
      <form className="space-y-4" onSubmit={submit}>
        <div>
          <h2 id={title} className="font-semibold">Translation advice</h2>
          <p className="mt-1 text-sm text-slate-400 break-words whitespace-normal">
            {entity.untranslated}{entity.translation && <> → <span className="text-slate-100">{entity.translation}</span></>}
          </p>
        </div>
        {entity.note && <div className="text-xs text-slate-400">
          <strong>Current note</strong>
          <p className="mt-1 max-h-28 overflow-y-auto whitespace-pre-wrap break-words">{entity.note}</p>
        </div>}
        <label className="block text-sm whitespace-normal">
          What would you like to change? <span className="text-slate-400">(optional)</span>
          <textarea className="input mt-2" name="instructions" rows={4} maxLength={4000}
            placeholder="For example, give me five English equivalents for the rank and keep the surname." />
        </label>
        <p className="text-xs text-slate-400 whitespace-normal">Submit without instructions for three suggestions.</p>
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={() => dialog.current.close()}>Cancel</button>
          <button type="submit" className="btn-primary">Submit</button>
        </div>
      </form>
    </dialog>}
  </>
}

export function AdviceResults({ advice, currentNote, onApply, onClose }) {
  function apply(patch) {
    onApply(patch)
    onClose()
  }

  const hasNotes = advice.note || Object.keys(advice.notes || {}).length
  return (
    <div className="mt-2 bg-slate-900/70 rounded p-3 space-y-3 text-xs whitespace-normal break-words">
      <p className="text-slate-300 leading-relaxed whitespace-pre-wrap">{advice.message}</p>
      {!!hasNotes && currentNote && <p className="text-slate-400">
        <strong>Current note</strong> · {currentNote}
      </p>}
      {advice.note && <div className="border-t border-slate-700 pt-2 space-y-2">
        <p className="text-slate-300">{advice.note}</p>
        <button type="button" className="btn-secondary text-xs" onClick={() => apply({ note: advice.note })}>
          Update note only
        </button>
      </div>}
      <div className="flex flex-wrap gap-2">
        {(advice.options || []).map(translation => {
          const note = advice.notes?.[translation]
          if (typeof note !== 'string') return (
            <button key={translation} type="button" onClick={() => apply({ translation })}
              className="px-2 py-1 rounded bg-indigo-900/60 hover:bg-indigo-800 text-indigo-200 border border-indigo-700">
              {translation}
            </button>
          )
          return <div key={translation} className="w-full space-y-2 border-t border-slate-700 pt-2">
            <strong className="text-sm text-slate-100">{translation}</strong>
            <p className="text-slate-300 whitespace-pre-wrap"><span className="text-indigo-300">Suggested note</span> · {note}</p>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className="btn-secondary text-xs" onClick={() => apply({ translation, note })}>
                Use both
              </button>
              <button type="button" className="text-indigo-300 hover:underline" onClick={() => apply({ translation })}>
                Use translation only
              </button>
            </div>
          </div>
        })}
      </div>
      <button type="button" className="text-slate-400 hover:text-slate-200" onClick={onClose}>Dismiss</button>
    </div>
  )
}
