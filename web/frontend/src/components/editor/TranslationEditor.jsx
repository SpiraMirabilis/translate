import { useLayoutEffect, useRef } from 'react'
import { Compartment, Transaction } from '@codemirror/state'
import { Decoration, EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers, placeholder } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { highlightSegments } from '../../lib/editorHighlights'
import { CATEGORY_COLORS } from '../../utils/categories'

const theme = EditorView.theme({
  '&': { height: '100%', color: '#f1f5f9' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'inherit', lineHeight: 'inherit', overflowAnchor: 'none' },
  '.cm-content': { padding: '12px 0 16px', caretColor: '#e2e8f0' },
  '.cm-line': { padding: '4px 20px 4px 8px' },
  '.cm-gutters': { background: 'transparent', color: '#8495af', border: 'none' },
  '.cm-lineNumbers .cm-gutterElement': { minWidth: '40px', paddingRight: '8px', fontSize: '12px', lineHeight: 'var(--line-height)', paddingTop: '4px' },
  '.cm-activeLine': { background: '#222e49' },
  '.cm-activeLineGutter': { color: '#bfc2ff', background: 'transparent' },
}, { dark: true })

const highlights = new Compartment()
const spacing = new Compartment()
const typography = new Compartment()

function marks(doc, matcher, matches, active) {
  if (!matcher.list.length && !Object.keys(matches).length) return Decoration.none
  const ranges = []
  for (let i = 0; i < doc.lines; i++) {
    const line = doc.line(i + 1)
    let pos = line.from
    for (const { text, entity } of highlightSegments(line.text, matcher, true)) {
      if (entity && text.length) {
        const colors = CATEGORY_COLORS[entity.category] || CATEGORY_COLORS.characters
        ranges.push(Decoration.mark({ attributes: {
          style: `border-bottom:1px dotted ${colors.border}`,
        } }).range(pos, pos + text.length))
      }
      pos += text.length
    }
    for (const m of matches[i] || []) {
      const end = Math.min(line.length, m.col + m.length)
      if (end <= m.col) continue
      const selected = active?.field === m.field && active.line === i && active.col === m.col
      ranges.push(Decoration.mark({ class: selected ? 'bg-amber-500 text-slate-900' : 'bg-amber-400 text-slate-900' })
        .range(line.from + m.col, line.from + end))
    }
  }
  return Decoration.set(ranges, true)
}

// Observe the unpadded source spans. Measuring their parent rows instead would
// retain old spacing when text is shortened or the window gets wider.
function alignRows(view, source, measure, paired) {
  const rows = Array.from(source.querySelectorAll('[data-line-idx]'))
  const spans = rows.map(row => row.querySelector('[data-source-text]'))
  const heights = spans.map(span => span.getBoundingClientRect().height)
  function setMinimums() {
    const minimums = EditorView.decorations.compute(['doc'], ({ doc }) => {
      const ranges = []
      heights.slice(0, doc.lines).forEach((height, i) => {
        if (height) ranges.push(Decoration.line({ attributes: { style: paired
          ? `padding-top:${height + 4}px` : `min-height:${height}px` } }).range(doc.line(i + 1).from))
      })
      return Decoration.set(ranges)
    })
    view.dispatch({ effects: spacing.reconfigure(minimums) })
    view.requestMeasure(measure)
  }
  const observer = new ResizeObserver(entries => {
    for (const entry of entries) heights[Number(entry.target.parentElement.dataset.lineIdx)] = entry.target.getBoundingClientRect().height
    setMinimums()
  })
  spans.forEach(span => observer.observe(span))
  setMinimums()

  const scroller = view.scrollDOM
  function syncRows() {
    const doc = view.state.doc
    // CodeMirror virtualizes offscreen rows. Use its height estimates there
    // and its measured heights in the viewport, including fractional pixels.
    // Round cumulative positions to CSS layout precision so fractional
    // estimates don't lose a fraction of a pixel on every offscreen line.
    let bottom = 0
    rows.forEach((row, i) => {
      const top = bottom
      if (i < doc.lines) bottom = Math.round(view.lineBlockAt(doc.line(i + 1).from).bottom * 64) / 64
      const height = i < doc.lines ? (bottom - top) + 'px' : ''
      if (row.style.height !== height) row.style.height = height
    })
    // Leave scroll room for unmatched trailing lines on either side.
    const tail = heights.slice(doc.lines).reduce((sum, h) => sum + h, 0)
    view.contentDOM.style.paddingBottom = (16 + tail) + 'px'
    const docHeight = view.lineBlockAt(doc.length).bottom
    source.style.paddingBottom = (16 + Math.max(0, docHeight - bottom)) + 'px'
    source.scrollTop = scroller.scrollTop
  }
  const fromSource = () => { scroller.scrollTop = source.scrollTop }
  // The mobile source is a selectable overlay. Wheel events above a source
  // passage should scroll the same continuous document as the English rows.
  const wheel = e => {
    if (e.ctrlKey) return
    scroller.scrollTop += e.deltaY
    e.preventDefault()
  }
  if (paired) source.addEventListener('wheel', wheel, { passive: false })
  const fromEditor = () => { source.scrollTop = scroller.scrollTop }
  source.addEventListener('scroll', fromSource)
  scroller.addEventListener('scroll', fromEditor)
  return {
    syncRows,
    destroy() {
      observer.disconnect()
      source.removeEventListener('wheel', wheel)
      source.removeEventListener('scroll', fromSource)
      scroller.removeEventListener('scroll', fromEditor)
      rows.forEach(row => { row.style.height = '' })
      source.style.paddingBottom = ''
      view.contentDOM.style.paddingBottom = ''
      view.dispatch({ effects: spacing.reconfigure([]) })
    },
  }
}

export default function TranslationEditor({ editorRef, sourceRef, sourceLines, value, onChange, onLine, paired, size, mono, onSelection, matcher, matches, active }) {
  const host = useRef(null)
  const callbacks = useRef()
  const alignment = useRef(null)
  const measure = useRef({ read() {}, write() { alignment.current?.syncRows() } })
  useLayoutEffect(() => { callbacks.current = { onChange, onLine, value } })
  useLayoutEffect(() => {
    const view = new EditorView({
      parent: host.current, doc: callbacks.current.value,
      extensions: [
        theme, lineNumbers(), highlightActiveLine(), highlightActiveLineGutter(),
        EditorView.contentAttributes.of({ 'aria-label': 'English translation', lang: 'en' }), EditorView.lineWrapping,
        placeholder('No translation content yet.'), history(), keymap.of([...defaultKeymap, ...historyKeymap]),
        highlights.of([]), spacing.of([]), typography.of([]),
        EditorView.updateListener.of(update => {
          if (update.docChanged && !update.transactions.some(t => t.annotation(Transaction.remote))) {
            callbacks.current.onChange(update.state.doc.toString())
          }
          if (update.selectionSet || update.docChanged) {
            callbacks.current.onLine(update.state.doc.lineAt(update.state.selection.main.head).number - 1)
          }
          if (update.geometryChanged || update.viewportChanged || update.docChanged) update.view.requestMeasure(measure.current)
        }),
      ],
    })
    editorRef.current = view
    return () => {
      alignment.current?.destroy()
      alignment.current = null
      view.destroy()
      editorRef.current = null
    }
  }, [editorRef])

  useLayoutEffect(() => {
    // A font substitution can change line breaks without changing the pane
    // width or the source heights. Refresh CodeMirror's layout in that case.
    const view = editorRef.current
    view.dispatch({ effects: typography.reconfigure(EditorView.theme({
      '&': { fontSize: size + 'px', fontFamily: mono ? 'ui-monospace, monospace' : 'Inter, system-ui, sans-serif' },
    })) })
    view.requestMeasure(measure.current)
  }, [editorRef, size, mono])

  useLayoutEffect(() => {
    if (!sourceLines || !sourceRef.current) return
    const view = editorRef.current
    alignment.current = alignRows(view, sourceRef.current, measure.current, paired)
    return () => {
      alignment.current?.destroy()
      alignment.current = null
    }
  }, [editorRef, sourceRef, sourceLines, paired])

  useLayoutEffect(() => {
    const view = editorRef.current
    const doc = view.state.doc
    if (doc.toString() !== value) {
      view.dispatch({ changes: { from: 0, to: doc.length, insert: value }, annotations: Transaction.remote.of(true) })
    }
  }, [editorRef, value])

  useLayoutEffect(() => {
    const decorations = EditorView.decorations.compute(['doc'], ({ doc }) => marks(doc, matcher, matches, active))
    editorRef.current.dispatch({ effects: highlights.reconfigure(decorations) })
  }, [editorRef, matcher, matches, active])

  function showSelection() {
    const view = editorRef.current
    const selection = view.state.selection.main
    if (selection.empty) return onSelection(null)
    const rect = view.coordsAtPos(selection.head)
    onSelection(rect && { x: rect.left, y: rect.top })
  }
  return <div ref={host} onPointerUp={showSelection} onKeyUp={showSelection}
    onPointerDown={() => onSelection(null)} onScrollCapture={() => onSelection(null)}
    className="translation-host flex-1 min-h-0 min-w-0" />
}
