// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, fireEvent, cleanup } from '@testing-library/react'
import BookShelf from './BookShelf'
import { LIBRARY_THEME } from './theme'

afterEach(cleanup)

function mockGeometry(el, { clientWidth = 500, scrollWidth = 1200, scrollLeft = 0 } = {}) {
  Object.defineProperty(el, 'clientWidth', { value: clientWidth, configurable: true })
  Object.defineProperty(el, 'scrollWidth', { value: scrollWidth, configurable: true })
  let left = scrollLeft
  Object.defineProperty(el, 'scrollLeft', {
    get: () => left,
    set: (v) => { left = v },
    configurable: true,
  })
  el.scrollBy = vi.fn(({ left: delta }) => {
    left = Math.max(0, Math.min(scrollWidth - clientWidth, left + delta))
    fireEvent.scroll(el)
  })
  el.scrollTo = vi.fn(({ left: target }) => {
    left = Math.max(0, Math.min(scrollWidth - clientWidth, target))
    fireEvent.scroll(el)
  })
  return { getLeft: () => left, setLeft: (v) => { left = v } }
}

function setup(geom = {}, onCardClick = vi.fn()) {
  const utils = render(
    <BookShelf title="Recently updated" count={4} t={LIBRARY_THEME.dark}>
      {[1, 2, 3, 4].map(n => (
        <a key={n} href={`#book-${n}`} onClick={(e) => { e.preventDefault(); onCardClick(n) }}>
          Book {n}
        </a>
      ))}
    </BookShelf>,
  )
  const track = utils.getByRole('region', { name: 'Recently updated' })
  const state = mockGeometry(track, geom)
  fireEvent.scroll(track)
  return { ...utils, track, state, onCardClick }
}

describe('BookShelf', () => {
  it('hides scroll buttons when items fit without overflowing', () => {
    const { queryByRole, track } = setup({ clientWidth: 800, scrollWidth: 600 })
    expect(queryByRole('button', { name: /scroll recently updated/i })).toBeNull()
    expect(track.getAttribute('tabindex')).toBeNull()
  })

  it('shows right, then both, then left scroll buttons as the shelf scrolls', () => {
    const { queryByRole, getByRole, track, state } = setup({ clientWidth: 500, scrollWidth: 1200, scrollLeft: 0 })
    expect(queryByRole('button', { name: 'Scroll Recently updated left' })).toBeNull()
    const rightBtn = getByRole('button', { name: 'Scroll Recently updated right' })
    expect(track.getAttribute('tabindex')).toBe('0')

    fireEvent.click(rightBtn)
    expect(track.scrollBy).toHaveBeenCalledWith({ left: 400, behavior: 'smooth' })
    expect(state.getLeft()).toBe(400)
    expect(getByRole('button', { name: 'Scroll Recently updated left' })).toBeTruthy()
    expect(getByRole('button', { name: 'Scroll Recently updated right' })).toBeTruthy()

    fireEvent.click(getByRole('button', { name: 'Scroll Recently updated right' }))
    expect(state.getLeft()).toBe(700)
    expect(queryByRole('button', { name: 'Scroll Recently updated right' })).toBeNull()
    expect(getByRole('button', { name: 'Scroll Recently updated left' })).toBeTruthy()
  })

  it('keeps keyboard focus on the track if the focused edge button disappears', () => {
    const { getByRole, track } = setup({ clientWidth: 500, scrollWidth: 800, scrollLeft: 0 })
    const rightBtn = getByRole('button', { name: 'Scroll Recently updated right' })
    rightBtn.focus()
    expect(document.activeElement).toBe(rightBtn)

    fireEvent.click(rightBtn)
    expect(document.activeElement).toBe(track)
  })

  it('supports keyboard ArrowLeft/ArrowRight/Home/End on the track and between cards', () => {
    const { track, getByText } = setup({ clientWidth: 500, scrollWidth: 1200, scrollLeft: 0 })

    // On the track itself
    track.focus()
    fireEvent.keyDown(track, { key: 'ArrowRight' })
    expect(track.scrollBy).toHaveBeenCalledWith({ left: 225, behavior: 'smooth' })
    fireEvent.keyDown(track, { key: 'End' })
    expect(track.scrollTo).toHaveBeenCalledWith({ left: 1200, behavior: 'smooth' })
    fireEvent.keyDown(track, { key: 'Home' })
    expect(track.scrollTo).toHaveBeenCalledWith({ left: 0, behavior: 'smooth' })

    // Modifier keys are ignored (don't hijack browser back/forward)
    track.scrollBy.mockClear()
    fireEvent.keyDown(track, { key: 'ArrowLeft', altKey: true })
    expect(track.scrollBy).not.toHaveBeenCalled()

    // Between card links
    const link1 = getByText('Book 1')
    const link2 = getByText('Book 2')
    const link4 = getByText('Book 4')
    link1.focus()
    fireEvent.keyDown(link1, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(link2)
    fireEvent.keyDown(link2, { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(link1)
    fireEvent.keyDown(link1, { key: 'End' })
    expect(document.activeElement).toBe(link4)
    fireEvent.keyDown(link4, { key: 'Home' })
    expect(document.activeElement).toBe(link1)
  })

  it('scrolls on mouse click-and-drag and suppresses the accidental link click', () => {
    const { track, state, getByText, onCardClick } = setup({ clientWidth: 500, scrollWidth: 1200, scrollLeft: 100 })
    const link = getByText('Book 1')

    fireEvent.pointerDown(track, { pointerType: 'mouse', button: 0, clientX: 300, clientY: 100 })
    fireEvent.pointerMove(window, { pointerType: 'mouse', clientX: 200, clientY: 102 })
    expect(state.getLeft()).toBe(200)
    fireEvent.pointerUp(window, { pointerType: 'mouse', clientX: 200, clientY: 102 })

    // Browser fires a click on pointerup; capture handler swallows it after a drag.
    fireEvent.click(link)
    expect(onCardClick).not.toHaveBeenCalled()
  })

  it('allows normal clicks without triggering drag suppression', () => {
    const { track, state, getByText, onCardClick } = setup({ clientWidth: 500, scrollWidth: 1200, scrollLeft: 100 })
    const link = getByText('Book 1')

    fireEvent.pointerDown(track, { pointerType: 'mouse', button: 0, clientX: 300, clientY: 100 })
    fireEvent.pointerMove(window, { pointerType: 'mouse', clientX: 298, clientY: 100 })
    fireEvent.pointerUp(window, { pointerType: 'mouse', clientX: 298, clientY: 100 })
    fireEvent.click(link)

    expect(state.getLeft()).toBe(100)
    expect(onCardClick).toHaveBeenCalledWith(1)
  })

  it('leaves touch gestures untouched for native scrolling', () => {
    const { track, state } = setup({ clientWidth: 500, scrollWidth: 1200, scrollLeft: 100 })
    fireEvent.pointerDown(track, { pointerType: 'touch', button: 0, clientX: 300, clientY: 100 })
    fireEvent.pointerMove(window, { pointerType: 'touch', clientX: 150, clientY: 100 })
    fireEvent.pointerUp(window, { pointerType: 'touch', clientX: 150, clientY: 100 })
    expect(state.getLeft()).toBe(100)
  })
})
