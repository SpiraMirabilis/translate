import { useEffect, useMemo, useRef, useState } from 'react'
import { BookOpen, Loader2, X } from 'lucide-react'
import { api } from '../../services/api'
import { lineWords } from '../../lib/lineDictionary'
import { pinyinToMarked } from '../../lib/editorHighlights'
import { EditorDialog } from './EditorTools'

function Reading({ reading, word }) {
  const alternate = reading.simplified === word ? reading.traditional : reading.simplified
  return <div className="mt-1 text-sm leading-relaxed text-slate-200">
    <span className="mr-2 text-amber-300">{pinyinToMarked(reading.pinyin)}</span>
    {alternate !== word && <span lang="zh" className="mr-2 text-slate-400">{alternate}</span>}
    {reading.definitions.filter(Boolean).join('; ')}
  </div>
}

export default function LineDictionary({ source, translation, line, matcher, close }) {
  const [matches, setMatches] = useState(null)
  const [error, setError] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const [active, setActive] = useState(null)
  const refs = useRef(new Map())
  useEffect(() => {
    let cancelled = false
    api.dictLine(source)
      .then(result => { if (!cancelled) setMatches(result.matches) })
      .catch(err => { if (!cancelled) setError(err.message) })
    return () => { cancelled = true }
  }, [source, attempt])

  const result = useMemo(() => matches && lineWords(source, matches, matcher), [source, matches, matcher])
  function jump(word) {
    setActive(word)
    refs.current.get(word)?.scrollIntoView({ block: 'nearest' })
  }

  return <EditorDialog label={`Word breakdown for line ${line}`} close={close}>
    <div className="line-dictionary">
      <header className="flex items-center gap-3 px-5 py-3 border-b border-slate-700">
        <BookOpen size={18} className="text-indigo-300" />
        <h2 className="font-semibold flex-1">Word breakdown · Line {line}</h2>
        <button className="p-2" aria-label="Close word breakdown" onClick={close}><X size={18} /></button>
      </header>
      <div className="line-dictionary-body">
        <section className="p-5 overflow-auto bg-slate-950/40">
          <h3 className="text-sm text-slate-400 mb-3">Chinese source</h3>
          <div lang="zh" className="text-lg leading-loose whitespace-pre-wrap break-words">
            {result ? result.tokens.map(({ text, word }, i) => word
              ? <button key={i} aria-pressed={active === word} onClick={() => jump(word)}>{text}</button>
              : text) : source}
          </div>
          {result?.entries.length > 0 && <p className="text-xs text-slate-400 mt-3">Select a word to find its definition.</p>}
          {translation && <>
            <h3 className="text-sm text-slate-400 mt-6 mb-2">Translation</h3>
            <p className="leading-relaxed break-words">{translation}</p>
          </>}
        </section>
        <section aria-label="Definitions" className="overflow-auto px-5 py-2" tabIndex={0}>
          {error ? <div role="alert" className="py-4 text-rose-300">{error}
            <button className="btn-secondary ml-2" onClick={() => { setError(null); setAttempt(n => n + 1) }}>Retry</button>
          </div> : !result ? <p role="status" className="flex gap-2 items-center py-4">
            <Loader2 className="animate-spin" size={16} />Looking up words…</p>
            : !result.entries.length && <p className="py-4">No Chinese words found.</p>}
          {result?.entries.map(({ word, entity, readings, count }) =>
            <article key={word} className={active === word ? 'selected' : ''}
              ref={el => { if (el) refs.current.set(word, el); else refs.current.delete(word) }}>
              <div className="flex items-baseline gap-2">
                <h3 lang="zh" className="text-lg text-indigo-200">{word}</h3>
                {count > 1 && <span className="text-xs text-slate-400">×{count}</span>}
              </div>
              {entity && <p className="text-emerald-300 text-sm">Glossary · {entity.translation}</p>}
              {!entity && !readings.length && <p className="text-sm text-slate-400">No dictionary entry</p>}
              {readings.map((reading, i) => <Reading key={i} reading={reading} word={word} />)}
            </article>)}
        </section>
      </div>
    </div>
  </EditorDialog>
}
