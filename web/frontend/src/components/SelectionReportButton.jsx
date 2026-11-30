import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Flag } from 'lucide-react'

const QUOTE_MAX = 500
const EST_HALF_W = 96

export default function SelectionReportButton({ containerRef, theme = 'dark', onReport }) {
  const [pos, setPos] = useState(null)   // { top, left } in viewport coords
  const [text, setText] = useState('')
  const btnRef = useRef(null)
  const timerRef = useRef(null)

  const hide = useCallback(() => { setPos(null); setText('') }, [])

  const sync = useCallback(() => {
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return hide()

    const raw = sel.toString().trim()
    if (!raw) return hide()

    const range = sel.getRangeAt(0)
    const root = containerRef?.current
    // Both ends must be inside the prose — a selection that runs into the
    // toolbar or the comments isn't a quote from the chapter.
    if (!root || !root.contains(range.commonAncestorContainer)) return hide()

    const rect = range.getBoundingClientRect()
    if (!rect || (rect.width === 0 && rect.height === 0)) return hide()

    const isCoarse = window.matchMedia?.('(pointer: coarse)').matches
    const halfW = (btnRef.current?.offsetWidth || EST_HALF_W * 2) / 2
    const minLeft = halfW + 8
    const maxLeft = Math.max(minLeft, window.innerWidth - halfW - 8)
    const placeBelow = isCoarse || rect.top < 96
    const top = placeBelow
      ? Math.min(window.innerHeight - 44, rect.bottom + 10)
      : Math.max(8, rect.top - 42)

    setText(raw.slice(0, QUOTE_MAX))
    setPos({
      top,
      left: Math.min(Math.max(minLeft, rect.left + rect.width / 2), maxLeft),
    })
  }, [containerRef, hide])

  // Refine horizontal clamp once the real button width is measurable.
  useLayoutEffect(() => {
    if (!pos || !btnRef.current) return
    const halfW = btnRef.current.offsetWidth / 2
    const minLeft = halfW + 8
    const maxLeft = Math.max(minLeft, window.innerWidth - halfW - 8)
    const clamped = Math.min(Math.max(minLeft, pos.left), maxLeft)
    if (Math.abs(clamped - pos.left) > 1) {
      setPos(prev => (prev ? { ...prev, left: clamped } : prev))
    }
  }, [pos])

  useEffect(() => {
    const scheduleSync = (delay = 0) => {
      clearTimeout(timerRef.current)
      timerRef.current = setTimeout(sync, delay)
    }
    const onEnd = () => scheduleSync(0)
    const onSelectionChange = () => {
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed) {
        clearTimeout(timerRef.current)
        hide()
      } else {
        // Debounced sync catches touch-handle adjustments and keyboard selection.
        scheduleSync(150)
      }
    }
    const onKeyDown = (e) => { if (e.key === 'Escape') hide() }

    document.addEventListener('mouseup', onEnd)
    document.addEventListener('touchend', onEnd)
    document.addEventListener('selectionchange', onSelectionChange)
    document.addEventListener('keydown', onKeyDown)
    // The pill is positioned in viewport coords, so it has to go away rather
    // than drift when the page moves under it.
    window.addEventListener('scroll', hide, true)
    window.addEventListener('resize', hide)
    return () => {
      clearTimeout(timerRef.current)
      document.removeEventListener('mouseup', onEnd)
      document.removeEventListener('touchend', onEnd)
      document.removeEventListener('selectionchange', onSelectionChange)
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('scroll', hide, true)
      window.removeEventListener('resize', hide)
    }
  }, [sync, hide])

  if (!pos || !text) return null

  const isDark = theme === 'dark'
  const pill = isDark
    ? 'bg-slate-700 text-slate-100 border-slate-600 hover:bg-slate-600'
    : theme === 'sepia'
      ? 'bg-amber-100 text-amber-900 border-amber-300 hover:bg-amber-200'
      : 'bg-white text-gray-700 border-stone-300 hover:bg-stone-100'

  return (
    <button
      ref={btnRef}
      type="button"
      // pointerdown, not click: a click would first collapse the selection.
      onPointerDown={(e) => { e.preventDefault(); onReport(text); hide() }}
      style={{ top: pos.top, left: pos.left, transform: 'translateX(-50%)' }}
      className={`fixed z-50 flex items-center gap-1.5 rounded-full border px-3 py-1.5
                  text-xs font-medium shadow-lg transition-colors whitespace-nowrap ${pill}`}
    >
      <Flag size={13} />
      Report translation error
    </button>
  )
}
