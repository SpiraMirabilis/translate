import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { X } from 'lucide-react'

// Floor for the scroll-capped placement: below this the box is too small to be
// worth reading, and overlapping the anchor is the lesser evil.
const MIN_HEIGHT = 80

// Small modeless, non-blocking popover. Renders a fixed-position box next to
// the anchor that opened it (no backdrop, so the page stays interactive).
// Dismisses on outside click, Escape, scroll, and resize.
//
// Serves two anchors: footnote markers ({ n, text, rect }, shown as "[n]") and
// highlighted glossary terms ({ label, text, rect }, shown as the term itself).
export default function FootnotePopover({ footnote, theme, onClose, onMouseEnter, onMouseLeave }) {
  const boxRef = useRef(null)
  const [pos, setPos] = useState(null)  // { left, top, maxHeight } in viewport coords, or null until measured

  const isDark = theme === 'dark'
  const isSepia = theme === 'sepia'

  // Position relative to the marker rect: below by default, flip above if it would
  // overflow the bottom. Clamp horizontally to the viewport.
  //
  // A note too tall for either side is NOT allowed to settle on top of its own
  // anchor: for a hover-opened term note that would pull the pointer off the
  // term, closing the popover, which puts the pointer back on the term, which
  // reopens it — a visible flicker loop. Instead it takes the roomier side and
  // scrolls inside a capped height.
  useLayoutEffect(() => {
    const rect = footnote?.rect
    const box = boxRef.current
    if (!rect || !box) {
      setPos(null)
      return
    }
    const margin = 8
    const gap = 6
    // Measure unconstrained — a previous placement may have left a cap on the box,
    // and a fixed box shrinks to the room right of its `left`, so measured at the
    // anchor's x a term near the right edge yielded a sliver that the clamp below
    // then moved left without widening. Measure from x=0 (it's hidden until placed).
    box.style.maxHeight = ''
    box.style.left = '0px'
    const { width, height } = box.getBoundingClientRect()
    const left = Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin))

    const spaceBelow = window.innerHeight - rect.bottom - gap - margin
    const spaceAbove = rect.top - gap - margin

    let nextPos
    if (height <= spaceBelow) {
      nextPos = { left, top: rect.bottom + gap, maxHeight: null }
    } else if (height <= spaceAbove) {
      nextPos = { left, top: rect.top - height - gap, maxHeight: null }
    } else if (spaceAbove > spaceBelow) {
      const maxHeight = Math.max(MIN_HEIGHT, spaceAbove)
      nextPos = { left, top: Math.max(margin, rect.top - gap - maxHeight), maxHeight }
    } else {
      nextPos = { left, top: rect.bottom + gap, maxHeight: Math.max(MIN_HEIGHT, spaceBelow) }
    }
    // Restore inline style before React commits so even if nextPos.left equals
    // the previous pos.left (causing React to skip rewriting style.left), the
    // box is never left pinned at 0px.
    box.style.left = `${nextPos.left}px`
    box.style.maxHeight = nextPos.maxHeight ? `${nextPos.maxHeight}px` : ''
    setPos(nextPos)
  }, [footnote])

  // Dismiss handlers — only attached while the popover is actually open.
  // Uses pointerdown so touch taps outside dismiss the popover on mobile too.
  useEffect(() => {
    if (!footnote) return
    function onDown(e) {
      if (boxRef.current && !boxRef.current.contains(e.target) &&
          !e.target.closest?.('.footnote-ref, .term-note')) {
        onClose()
      }
    }
    // Capture-phase scroll sees the popover's own inner scrolling too; only a
    // scroll that moves the anchor should dismiss it.
    function onScrollOrResize(e) {
      if (e?.target && boxRef.current?.contains(e.target)) return
      onClose()
    }
    function onKey(e) { if (e.key === 'Escape') onClose() }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    window.addEventListener('scroll', onScrollOrResize, true)
    window.addEventListener('resize', onScrollOrResize)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('scroll', onScrollOrResize, true)
      window.removeEventListener('resize', onScrollOrResize)
    }
  }, [footnote, onClose])

  if (!footnote) return null

  const boxClass = isDark
    ? 'bg-slate-800 border-slate-600 text-slate-200'
    : isSepia
      ? 'bg-amber-50 border-amber-300 text-amber-900'
      : 'bg-white border-stone-300 text-gray-800'

  const headerBg = isDark ? 'bg-slate-800' : isSepia ? 'bg-amber-50' : 'bg-white'

  const closeButton = (
    <button
      onClick={onClose}
      aria-label="Close"
      className={`shrink-0 sticky top-0 -mr-1 -mt-0.5 rounded p-0.5 ${isDark ? 'hover:bg-slate-700' : 'hover:bg-black/10'}`}
    >
      <X size={14} />
    </button>
  )

  const labelAccent = isDark ? 'text-indigo-400' : isSepia ? 'text-indigo-700' : 'text-indigo-600'

  return (
    <div
      ref={boxRef}
      role="dialog"
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className={`fixed z-50 max-w-[320px] rounded-lg border shadow-xl text-sm leading-relaxed overscroll-contain ${boxClass}`}
      style={{
        left: pos ? pos.left : 0,
        top: pos ? pos.top : footnote.rect.bottom + 6,
        maxHeight: pos?.maxHeight || undefined,
        overflowY: pos?.maxHeight ? 'auto' : undefined,
        visibility: pos ? 'visible' : 'hidden',
      }}
    >
      {footnote.label ? (
        // Term note: the label is a whole term ("Immortal Venerable Subtle
        // Wisdom"), too wide to sit beside the note the way "[n]" does — in one
        // row it starved the note down to a few letters per line. It gets its
        // own header line instead, sticky so the close button stays reachable
        // when a long note scrolls.
        <>
          <div className={`sticky top-0 flex items-start gap-2 px-3 pt-3 pb-1 rounded-t-lg ${headerBg}`}>
            <span className={`font-semibold min-w-0 flex-1 break-words ${labelAccent}`}>{footnote.label}</span>
            {closeButton}
          </div>
          <p className="px-3 pb-3 break-words">{footnote.text}</p>
        </>
      ) : (
        <div className="flex items-start gap-2 p-3">
          <span className={`font-semibold shrink-0 ${labelAccent}`}>[{footnote.n}]</span>
          <span className="min-w-0 break-words">{footnote.text}</span>
          {closeButton}
        </div>
      )}
    </div>
  )
}
