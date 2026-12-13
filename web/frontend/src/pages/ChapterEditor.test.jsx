// @vitest-environment jsdom
import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import { render, act, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { EditorView } from '@codemirror/view'
import { undo, redo } from '@codemirror/commands'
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
  listChapterGenderedEntities: vi.fn(),
  previewPronounRepair: vi.fn(),
  retranslate: vi.fn(),
  dictLine: vi.fn(),
  dictLookup: vi.fn(),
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
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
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

it('preserves selection, undo and redo through preview and lets Tab leave the editor', async () => {
  const ui = mount()
  await screen.findByText('Goodbye')
  const view = EditorView.findFromDOM(ui.container.querySelector('.cm-content'))
  act(() => view.dispatch({ changes: { from: 5, insert: '!' }, selection: { anchor: 2, head: 5 } }))
  const preview = screen.getByTitle('Toggle rendered Markdown preview')
  fireEvent.click(preview)
  expect(screen.getByLabelText('Chapter preview')).toBeTruthy()
  fireEvent.click(preview)
  expect(EditorView.findFromDOM(ui.container.querySelector('.cm-content'))).toBe(view)
  expect(view.state.selection.main.from).toBe(2)
  expect(view.state.selection.main.to).toBe(5)
  act(() => { undo(view) })
  expect(view.state.doc.toString()).toBe('Hello\nGoodbye')
  act(() => { redo(view) })
  expect(view.state.doc.toString()).toBe('Hello!\nGoodbye')
  expect(fireEvent.keyDown(view.contentDOM, { key: 'Tab', shiftKey: true })).toBe(true)
})

it('saves the in-progress title and handles a conflict without losing the local edit', async () => {
  api.updateChapter.mockRejectedValueOnce(Object.assign(new Error('Conflict'), { status: 409 }))
  mount()
  fireEvent.click(await screen.findByTitle('Click to edit chapter title'))
  const title = screen.getByLabelText('Chapter title')
  fireEvent.change(title, { target: { value: 'Revised' } })
  fireEvent.keyDown(title, { key: 's', metaKey: true })
  const compare = await screen.findByText('Compare versions')
  expect(api.updateChapter.mock.calls[0][2].title).toBe('Revised')
  api.getChapter.mockResolvedValueOnce({ ...chapter, title: 'Elsewhere', translation_date: 'v2' })
  fireEvent.click(compare)
  await screen.findByText(/Elsewhere/)
  fireEvent.click(screen.getByText('Keep my draft'))
  expect(screen.getByText('"Revised"')).toBeTruthy()
  expect(api.updateChapter).toHaveBeenCalledTimes(1)
  api.updateChapter.mockResolvedValueOnce({ translation_date: 'v3' })
  await act(async () => fireEvent.keyDown(window, { key: 's', ctrlKey: true }))
  expect(api.updateChapter.mock.calls[1][2].expected_translation_date).toBe('v2')
})

it('reveals hidden source for a search hit and restores translation-only view on close', async () => {
  localStorage.setItem('editor.showSource', 'false')
  mount('?search=你好&searchScope=untranslated')
  expect((await screen.findByText('你好')).tagName).toBe('MARK')
  fireEvent.keyDown(screen.getByPlaceholderText('Search...'), { key: 'Escape' })
  expect(screen.queryByText('你好')).toBeNull()
})

it('focuses the selected line and applies an undoable retranslation without saving', async () => {
  localStorage.setItem('editor.retranslateModel', JSON.stringify('mock:model'))
  api.retranslate.mockResolvedValueOnce({ translation: 'Hi' })
  const ui = mount()
  await screen.findByText('Goodbye')
  fireEvent.click(screen.getByLabelText('Focus translation line 2'))
  const view = EditorView.findFromDOM(ui.container.querySelector('.cm-content'))
  expect(view.state.selection.main.head).toBe(6)
  fireEvent.click(screen.getByLabelText('Retranslate line 1'))
  fireEvent.click(await screen.findByText('Translate'))
  fireEvent.click(await screen.findByText('Apply to line 1'))
  expect(view.state.doc.toString()).toBe('Hi\nGoodbye')
  act(() => { undo(view) })
  expect(view.state.doc.toString()).toBe('Hello\nGoodbye')
  expect(api.updateChapter).not.toHaveBeenCalled()
})

it('stops pronoun repair when saving fails and previews before applying to the draft', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.updateChapter.mockRejectedValueOnce(new Error('Save failed'))
  const ui = mount()
  await screen.findByText('Goodbye')
  const view = EditorView.findFromDOM(ui.container.querySelector('.cm-content'))
  act(() => view.dispatch({ changes: { from: 5, insert: ' Sam' } }))
  fireEvent.click(screen.getByLabelText('Review'))
  fireEvent.click(screen.getByText('Repair pronouns'))
  await screen.findByText('Save failed')
  expect(api.listChapterGenderedEntities).not.toHaveBeenCalled()
  api.updateChapter.mockResolvedValueOnce({ translation_date: 'v2' })
  api.listChapterGenderedEntities.mockResolvedValueOnce({ entities: [{ entity_id: 7, translation: 'Sam', gender: 'female' }] })
  api.previewPronounRepair.mockResolvedValueOnce({ status: 'preview', diffs: [{
    chapter_number: 1, before: ['Hello Sam', 'Goodbye'], after: ['Hello Sam', 'Goodbye to her'], changed_indices: [1],
  }] })
  fireEvent.click(screen.getByLabelText('Review'))
  fireEvent.click(screen.getByText('Repair pronouns'))
  fireEvent.change(await screen.findByRole('combobox'), { target: { value: '7' } })
  fireEvent.click(screen.getByText('Preview repair'))
  const apply = await screen.findByText('Apply to draft')
  expect(view.state.doc.toString()).toBe('Hello Sam\nGoodbye')
  fireEvent.click(apply)
  expect(view.state.doc.toString()).toBe('Hello Sam\nGoodbye to her')
  act(() => { undo(view) })
  expect(view.state.doc.toString()).toBe('Hello Sam\nGoodbye')
  expect(api.updateChapter).toHaveBeenCalledTimes(2)
})

it('keeps partial source selections copy-only even when a line number is known', async () => {
  localStorage.setItem('editor.retranslateModel', JSON.stringify('mock:model'))
  api.retranslate.mockResolvedValueOnce({ translation: 'You' })
  const ui = mount()
  await screen.findByText('Goodbye')
  const source = ui.container.querySelector('[data-source-text]')
  const selection = window.getSelection()
  const range = document.createRange()
  range.setStart(source.firstChild.firstChild, 0)
  range.setEnd(source.firstChild.firstChild, 1)
  selection.removeAllRanges()
  selection.addRange(range)
  fireEvent.mouseUp(source)
  fireEvent.click(await screen.findByText('Retranslate'))
  fireEvent.click(await screen.findByText('Translate'))
  expect(await screen.findByText('Copy')).toBeTruthy()
  expect(screen.queryByText(/Apply to line/)).toBeNull()
  expect(api.retranslate.mock.calls[0][0].text).toBe('你')
})

it('keeps the source preference when editing a chapter with no source', async () => {
  api.getChapter.mockResolvedValueOnce({ ...chapter, untranslated: [] })
  mount()
  await screen.findByText('Goodbye')
  expect(screen.queryByText('Compare')).toBeNull()
  fireEvent.click(screen.getByText('Translation'))
  expect(localStorage.getItem('editor.showSource')).toBeNull()
})

it('opens a line dictionary with selectable words in a single request', async () => {
  const source = '你好，世界！你好。'
  api.getChapter.mockResolvedValueOnce({ ...chapter, untranslated: [source] })
  api.dictLine.mockResolvedValueOnce({ matches: {
    你好: [{ simplified: '你好', traditional: '你好', pinyin: 'ni3 hao3', definitions: ['hello'] }],
    世界: [{ simplified: '世界', traditional: '世界', pinyin: 'shi4 jie4', definitions: ['world'] }],
  } })
  mount()
  fireEvent.click(await screen.findByLabelText('Review'))
  fireEvent.click(screen.getByText('Break down source line 1'))
  await screen.findByRole('dialog', { name: 'Word breakdown for line 1' })
  const buttons = await screen.findAllByRole('button', { name: '你好' })
  expect(buttons.length).toBe(2)
  fireEvent.click(buttons[1])
  expect(buttons[0].getAttribute('aria-pressed')).toBe('true')
  expect(screen.getByText('nǐ hǎo')).toBeTruthy()
  expect(screen.getByText('world')).toBeTruthy()
  expect(api.dictLine).toHaveBeenCalledExactlyOnceWith(source)
  expect(api.dictLookup).not.toHaveBeenCalled()
  fireEvent.click(screen.getByLabelText('Close word breakdown'))
  expect(screen.queryByRole('dialog')).toBeNull()
})
