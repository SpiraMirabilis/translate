import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../services/api'

export default function FootnoteEdit({ row, busy, save, cancel }) {
  const [term, setTerm] = useState(row.term_en || '')
  const [body, setBody] = useState(row.body)
  const [selection, setSelection] = useState('')
  const container = useRef(null)
  const { data, error } = useQuery({
    queryKey: ['footnote-context', row.id],
    queryFn: () => api.footnoteContext(row.id),
    retry: false,
  })
  const anchor = term.trim()
  const index = anchor && data ? data.lines.findIndex(line => line.includes(anchor)) : -1
  const focus = index >= 0 ? index : data?.source_index
  useEffect(() => {
    const box = container.current
    const line = box?.children[focus]
    if (line) box.scrollTop = line.offsetTop - box.clientHeight / 3
  }, [focus, data])
  const capture = () => {
    const range = window.getSelection()
    const value = range?.toString().trim()
    setSelection(value && container.current.contains(range.anchorNode) &&
      container.current.contains(range.focusNode) && !value.includes('\n') ? value : '')
  }
  const submit = keep => save({ term_en: anchor, body: body.trim(), ...(keep && { status: 'accepted' }) })
  return (
    <div className="mt-3 grid lg:grid-cols-2 gap-4 text-sm">
      <div>
        <label className="block">English anchor
          <input className="input mt-1" value={term} onChange={e => setTerm(e.target.value)} />
        </label>
        <label className="block mt-3">Footnote text
          <textarea className="input mt-1" rows={4} value={body} onChange={e => setBody(e.target.value)} />
        </label>
        <div className="flex gap-1 flex-wrap mt-2">
          <button className="btn-primary" disabled={busy || !body.trim()} onClick={() => submit(true)}>Save & keep</button>
          <button className="btn-secondary" disabled={busy || !body.trim()} onClick={() => submit(false)}>Save only</button>
          <button className="btn-ghost" disabled={busy} onClick={cancel}>Cancel</button>
        </div>
      </div>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2 mb-1">
          <span className="text-slate-300">Translation · Ch. {row.chapter_number}</span>
          <button className="btn-secondary text-xs ml-auto" disabled={!selection || busy}
                  onMouseDown={e => e.preventDefault()} onClick={() => setTerm(selection)}>Use selection</button>
        </div>
        {error ? <p role="alert">{error.message}</p> : !data ? 'Loading translation…' : <>
          <div className="text-xs mb-2 text-slate-400">
            {index >= 0 ? 'First exact match highlighted.' : 'No exact match. Select text below to change the anchor.'}
          </div>
          <div ref={container} onMouseUp={capture} onTouchEnd={capture} onKeyUp={capture}
               className="relative bg-slate-950/50 h-48 overflow-auto rounded-lg p-3 space-y-2 text-slate-300">
            {data.lines.map((line, i) => {
              const pos = line.indexOf(anchor)
              return <p key={i}>{i !== index ? line : <>
                {line.slice(0, pos)}<mark className="bg-amber-300/25 text-amber-200">{anchor}</mark>{line.slice(pos + anchor.length)}
              </>}</p>
            })}
          </div>
        </>}
      </div>
    </div>
  )
}
