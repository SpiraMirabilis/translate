import { Children, useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'

const DRAG_THRESHOLD = 6
const EDGE_EPSILON = 2

function scrollBehavior() {
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
    return 'auto'
  }
  return 'smooth'
}

// A titled horizontal row. Children are fixed-width cards; the row scrolls
// sideways and bleeds to the page edge on phones so the cut-off card hints
// that there is more. The row's pt-1 is the room for the editor's-choice ring
// (2px ring + 2px offset, drawn outside the cover): overflow-x-auto clips the
// y axis too, so without it the top of the gilding is cut off.
//
// Desktop navigation: edge chevron buttons + fade cues whenever cards overflow,
// mouse click-and-drag (touch keeps native momentum scroll), and keyboard
// ArrowLeft/ArrowRight/Home/End navigation.
export default function BookShelf({ title, icon: Icon, count, action, t, children }) {
  const trackRef = useRef(null)
  const leftBtnRef = useRef(null)
  const rightBtnRef = useRef(null)
  const suppressClickRef = useRef(false)
  const dragCleanupRef = useRef(null)

  const [canScroll, setCanScroll] = useState({ left: false, right: false })
  const [dragging, setDragging] = useState(false)

  const items = Children.toArray(children)
  const overflows = canScroll.left || canScroll.right

  const measure = useCallback(() => {
    const el = trackRef.current
    if (!el) return
    const left = el.scrollLeft > EDGE_EPSILON
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - EDGE_EPSILON
    if ((!left && document.activeElement === leftBtnRef.current) ||
        (!right && document.activeElement === rightBtnRef.current)) {
      el.focus({ preventScroll: true })
    }
    setCanScroll(prev => (prev.left === left && prev.right === right ? prev : { left, right }))
  }, [])

  useEffect(() => {
    const el = trackRef.current
    if (!el) return
    measure()
    el.addEventListener('scroll', measure, { passive: true })
    let ro
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(measure)
      ro.observe(el)
    } else {
      window.addEventListener('resize', measure)
    }
    return () => {
      el.removeEventListener('scroll', measure)
      if (ro) ro.disconnect()
      else window.removeEventListener('resize', measure)
    }
  }, [measure, items.length])

  useEffect(() => () => dragCleanupRef.current?.(), [])

  const scrollByAmount = useCallback((delta) => {
    const el = trackRef.current
    if (!el) return
    el.scrollBy?.({ left: delta, behavior: scrollBehavior() })
  }, [])

  const scrollByPage = useCallback((dir) => {
    const el = trackRef.current
    if (!el) return
    const step = Math.max(Math.round(el.clientWidth * 0.8), 180)
    scrollByAmount(dir * step)
  }, [scrollByAmount])

  const onKeyDown = useCallback((e) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return
    const tag = e.target?.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
    const el = trackRef.current
    if (!el) return

    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      const dir = e.key === 'ArrowRight' ? 1 : -1
      const item = e.target?.closest?.('[data-shelf-item]')
      if (item && el.contains(item)) {
        const nodes = [...el.querySelectorAll('[data-shelf-item]')]
        const next = nodes[nodes.indexOf(item) + dir]
        if (next) {
          e.preventDefault()
          const focusable = next.querySelector('a, button, [tabindex]:not([tabindex="-1"])')
          focusable?.focus({ preventScroll: true })
          next.scrollIntoView?.({ behavior: scrollBehavior(), inline: 'nearest', block: 'nearest' })
          return
        }
      }
      if (!overflows) return
      e.preventDefault()
      const step = e.shiftKey
        ? Math.max(Math.round(el.clientWidth * 0.8), 180)
        : Math.max(Math.round(el.clientWidth * 0.45), 160)
      scrollByAmount(dir * step)
      return
    }

    if (e.key === 'Home' || e.key === 'End') {
      const toEnd = e.key === 'End'
      const item = e.target?.closest?.('[data-shelf-item]')
      if (item && el.contains(item)) {
        const nodes = [...el.querySelectorAll('[data-shelf-item]')]
        const target = toEnd ? nodes[nodes.length - 1] : nodes[0]
        if (target) {
          e.preventDefault()
          const focusable = target.querySelector('a, button, [tabindex]:not([tabindex="-1"])')
          focusable?.focus({ preventScroll: true })
          el.scrollTo?.({ left: toEnd ? el.scrollWidth : 0, behavior: scrollBehavior() })
          return
        }
      }
      if (!overflows) return
      e.preventDefault()
      el.scrollTo?.({ left: toEnd ? el.scrollWidth : 0, behavior: scrollBehavior() })
    }
  }, [overflows, scrollByAmount])

  const onPointerDown = useCallback((e) => {
    if (e.pointerType !== 'mouse' || e.button !== 0 || !overflows) return
    const el = trackRef.current
    if (!el) return
    dragCleanupRef.current?.()

    const startX = e.clientX
    const startY = e.clientY
    const startLeft = el.scrollLeft
    let active = false

    const onMove = (ev) => {
      const dx = ev.clientX - startX
      const dy = ev.clientY - startY
      if (!active) {
        if (Math.abs(dx) < DRAG_THRESHOLD || Math.abs(dx) <= Math.abs(dy)) return
        active = true
        setDragging(true)
      }
      el.scrollLeft = startLeft - dx
    }

    const cleanup = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
      window.removeEventListener('blur', onUp)
      dragCleanupRef.current = null
    }

    const onUp = () => {
      cleanup()
      if (active) {
        setDragging(false)
        suppressClickRef.current = true
        setTimeout(() => { suppressClickRef.current = false }, 0)
      }
    }

    dragCleanupRef.current = cleanup
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
    window.addEventListener('blur', onUp)
  }, [overflows])

  const onClickCapture = useCallback((e) => {
    if (!suppressClickRef.current) return
    suppressClickRef.current = false
    e.preventDefault()
    e.stopPropagation()
  }, [])

  return (
    <section className="mb-10">
      <div className="flex items-baseline justify-between mb-2">
        <h2 className={`flex items-center gap-2 text-base font-semibold ${t.shelfTitle}`}>
          {Icon && <Icon size={16} className="text-indigo-500" />}
          {title}
          {count != null && <span className={`text-xs font-normal ${t.shelfMeta}`}>{count}</span>}
        </h2>
        {action && (
          <button onClick={action.onClick} className={`inline-flex items-center gap-0.5 text-xs ${t.shelfMeta} hover:text-indigo-500 transition-colors`}>
            {action.label} <ChevronRight size={12} />
          </button>
        )}
      </div>
      <div className="relative -mx-4 sm:-mx-6">
        {canScroll.left && (
          <>
            <div aria-hidden="true" className={`pointer-events-none absolute inset-y-0 left-0 z-20 w-10 sm:w-14 bg-gradient-to-r ${t.shelfFade || ''} to-transparent`} />
            <button
              ref={leftBtnRef}
              type="button"
              onClick={() => scrollByPage(-1)}
              aria-label={`Scroll ${title} left`}
              className={`hidden sm:flex [@media(hover:hover)]:flex items-center justify-center absolute left-1.5 sm:left-2 top-[5.875rem] sm:top-[7rem] -translate-y-1/2 z-20 w-9 h-9 rounded-full border transition-all ${t.shelfButton || ''}`}
            >
              <ChevronLeft size={18} />
            </button>
          </>
        )}
        <div
          ref={trackRef}
          tabIndex={overflows ? 0 : undefined}
          role="region"
          aria-label={title}
          onKeyDown={onKeyDown}
          onPointerDown={onPointerDown}
          onClickCapture={onClickCapture}
          onDragStart={overflows ? (e) => e.preventDefault() : undefined}
          className={`isolate px-4 sm:px-6 flex gap-4 overflow-x-auto pt-1 pb-2 scroll-px-4 sm:scroll-px-6 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/60 focus-visible:rounded-lg ${dragging ? 'cursor-grabbing [&_*]:cursor-grabbing select-none' : `${overflows ? 'cursor-grab ' : ''}snap-x`}`}
        >
          {items.map((c, i) => (
            <div key={c?.key ?? i} data-shelf-item="" className="w-[7.5rem] sm:w-36 shrink-0 snap-start">{c}</div>
          ))}
        </div>
        {canScroll.right && (
          <>
            <div aria-hidden="true" className={`pointer-events-none absolute inset-y-0 right-0 z-20 w-10 sm:w-14 bg-gradient-to-l ${t.shelfFade || ''} to-transparent`} />
            <button
              ref={rightBtnRef}
              type="button"
              onClick={() => scrollByPage(1)}
              aria-label={`Scroll ${title} right`}
              className={`hidden sm:flex [@media(hover:hover)]:flex items-center justify-center absolute right-1.5 sm:right-2 top-[5.875rem] sm:top-[7rem] -translate-y-1/2 z-20 w-9 h-9 rounded-full border transition-all ${t.shelfButton || ''}`}
            >
              <ChevronRight size={18} />
            </button>
          </>
        )}
      </div>
    </section>
  )
}
