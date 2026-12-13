// @vitest-environment jsdom
import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import { render, act, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { EditorView } from '@codemirror/view'
import ChapterEditor from './ChapterEditor'
import { api } from '../services/api'

vi.mock('../services/api', () => ({ api: {
  getChapter: vi.fn(),
  getBook: async () => ({ id: 1, title: 'Test book' }),
  listProviders: async () => ({}),
  listEntities: async () => ({}),
  listChapters: async () => ({ chapters: [{ chapter: 1 }] }),
  wpGetSettings: async () => ({}),
  updateChapter: vi.fn(),
  searchBook: vi.fn(async () => ({ results: [] })),
  previewReplace: vi.fn(),
  replaceInBook: vi.fn(),
  undoReplace: vi.fn(),
} }))

const chapter = {
  title: 'Title', chapter: 1, content: ['Hello', 'Goodbye'],
  untranslated: ['你好', '# 分节', '再见'], translation_date: '2026-01-01',
}
const key = 'chapterDraft:1:1'

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  Range.prototype.getClientRects = () => []
  Range.prototype.getBoundingClientRect = () => new DOMRect()
  HTMLElement.prototype.scrollIntoView = () => {}
  api.getChapter.mockResolvedValue(chapter)
})

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function mount(query = '') {
  const router = createMemoryRouter([
    { path: '/books/:bookId/chapters/:chapterNum/edit', element: <ChapterEditor /> },
  ], { initialEntries: ['/books/1/chapters/1/edit' + query] })
  return render(<RouterProvider router={router} />)
}

it('preserves source lines and keeps newer edits recoverable after a slow save', async () => {
  const ui = mount()
  await screen.findByText('Goodbye')
  const view = EditorView.findFromDOM(ui.container.querySelector('.cm-content'))
  const edit = insert => act(() => view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert } }))
  expect(view.state.doc.toString()).toBe('Hello\nGoodbye')
  expect(ui.container.textContent).toContain('你好')
  expect(ui.container.textContent).toContain('# 分节')
  let resolve
  api.updateChapter.mockReturnValueOnce(new Promise(r => { resolve = r }))
  const btn = screen.getByRole('button', { name: /^Save/ })
  edit('sent')
  fireEvent.click(btn)
  fireEvent.keyDown(view.contentDOM, { key: 's', ctrlKey: true })
  expect(api.updateChapter).toHaveBeenCalledTimes(1)
  expect(api.updateChapter.mock.calls[0][2].content).toEqual(['sent'])
  edit('newer')
  await waitFor(() => expect(localStorage.getItem(key)).toContain('newer'), { timeout: 4000 })
  await act(async () => { resolve({ translation_date: 'v2' }) })
  expect(view.state.doc.toString()).toBe('newer')
  expect(btn.disabled).toBe(false)
  expect(localStorage.getItem(key)).toContain('newer')
  api.updateChapter.mockResolvedValueOnce({ translation_date: 'v3' })
  await act(async () => fireEvent.click(btn))
  expect(api.updateChapter.mock.calls[1][2].expected_translation_date).toBe('v2')
  expect(localStorage.getItem(key)).toBe(null)
}, 10000)

it('offers a divergent draft independent of the browser clock', async () => {
  localStorage.setItem(key, JSON.stringify({ savedAt: 1, baseVersion: 'old', text: 'recover me' }))
  mount()
  fireEvent.click(await screen.findByText('Restore'))
  expect(await screen.findByText('recover me')).toBeTruthy()
})

it('previews title-only hits, refreshes the open chapter and undoes only the applied operation', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  const counts = { affected_chapters: 1, title_replacements: 1, total_replacements: 0 }
  api.previewReplace.mockResolvedValueOnce({ ...counts, plan_id: 'plan' })
  api.replaceInBook.mockResolvedValueOnce({ ...counts, can_undo: true, operation_id: 'op' })
  api.undoReplace.mockResolvedValueOnce({})
  mount('?search=Title&searchBook=1')
  const inp = await screen.findByPlaceholderText('Replace...')
  fireEvent.change(inp, { target: { value: 'World' } })
  api.getChapter.mockResolvedValueOnce({ ...chapter, title: 'World' })
  const all = screen.getByTitle('Replace all translated matches')
  await waitFor(() => expect(all.disabled).toBe(false))
  fireEvent.click(all)
  const undo = await screen.findByText('Undo')
  expect(await screen.findByText('"World"')).toBeTruthy()
  expect(api.previewReplace).toHaveBeenCalledOnce()
  expect(api.replaceInBook.mock.calls[0][1].plan_id).toBe('plan')
  expect(api.updateChapter).not.toHaveBeenCalled()
  fireEvent.click(undo)
  expect(api.undoReplace).toHaveBeenCalledWith(1, 'op')
  expect(await screen.findByText('"Title"')).toBeTruthy()
})

it('uses local offsets after emoji and dotted I, preserving literal dollar signs', async () => {
  api.getChapter.mockResolvedValueOnce({ ...chapter, content: ['İ 🦊 Fox'] })
  api.searchBook.mockResolvedValueOnce({ results: [{
    chapter_number: 1,
    matches: [{ field: 'translated', line: 0, col: 4, length: 3 }],
  }] })
  mount('?search=Fox&searchBook=1')
  fireEvent.change(await screen.findByPlaceholderText('Replace...'), { target: { value: '$1' } })
  fireEvent.click(await screen.findByTitle('Replace current match'))
  expect(await screen.findByText('İ 🦊 $1')).toBeTruthy()
})

it('reserves space for wrapped source text without adding whitespace to the document', async () => {
  const rect = HTMLElement.prototype.getBoundingClientRect
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function () {
    if (this.hasAttribute('data-source-text')) return new DOMRect(0, 0, 300, 68.25)
    return rect.call(this)
  })
  const ui = mount()
  await screen.findByText('Goodbye')
  const view = EditorView.findFromDOM(ui.container.querySelector('.cm-content'))
  expect(view.contentDOM.querySelector('.cm-line').style.minHeight).toBe('68.25px')
  expect(view.state.doc.toString()).toBe('Hello\nGoodbye')
  fireEvent.click(screen.getByTitle('Hide Chinese source'))
  expect(view.contentDOM.querySelector('.cm-line').style.minHeight).toBe('')
  expect(view.state.doc.toString()).toBe('Hello\nGoodbye')
})
