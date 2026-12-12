// @vitest-environment jsdom
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Books from './Books'
import { api } from '../services/api'

vi.mock('../services/api', () => ({
  api: {
    listBooks: vi.fn(),
    bookCatalog: vi.fn(),
    getBook: vi.fn(),
    getAllTags: vi.fn(async () => ({ tags: [] })),
    updateBook: vi.fn(async () => ({})),
    listChapters: vi.fn(),
    listBooksMinimal: vi.fn(),
  },
}))

const first = { id: 42, title: 'A Tale', is_public: true, comments_enabled: true, chapter_count: 108 }
const details = {
  ...first,
  notes: 'Notes from the detail endpoint',
  description: 'A full synopsis',
  tags: ['Romance'],
}
const catalog = {
  books: [first],
  counts: { all: 21, public: 19, private: 2, originals: 1 },
  page: 1,
  total: 21,
  languages: ['zh'],
}

function visit(url = '/books') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30000 } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/books/:bookId?" element={<Books />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  HTMLElement.prototype.scrollIntoView = vi.fn()
  api.bookCatalog.mockResolvedValue(catalog)
  api.getBook.mockResolvedValue(details)
  api.listChapters.mockResolvedValue({
    chapters: Array.from({ length: 108 }, (_, i) => ({ chapter: i + 1, title: 'Part ' + (i + 1) })),
  })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  sessionStorage.clear()
})

it('loads a single summary page and hydrates the editor only on demand', async () => {
  visit()
  await screen.findByText('A Tale')
  expect(api.bookCatalog).toHaveBeenCalledWith(expect.objectContaining({ page: 1, limit: 20 }))
  expect(api.listBooks).not.toHaveBeenCalled()
  expect(api.getBook).not.toHaveBeenCalled()
  expect(api.listBooksMinimal).not.toHaveBeenCalled()
  expect(api.listChapters).not.toHaveBeenCalled()
  fireEvent.click(screen.getByLabelText('Edit A Tale'))
  await screen.findByDisplayValue(details.description)
  expect(api.getBook).toHaveBeenCalledWith(42)
  fireEvent.click(screen.getByText('Save'))
  await waitFor(() =>
    expect(api.updateBook).toHaveBeenCalledWith(
      42,
      expect.objectContaining({ notes: details.notes, tags: details.tags }),
    ),
  )
  await waitFor(() => expect(api.bookCatalog).toHaveBeenCalledTimes(2))
})

it('never opens a blank create form when a direct edit link fails', async () => {
  api.getBook.mockRejectedValueOnce(new Error('No such book'))
  visit('/books?modal=editBook&book=99')
  await screen.findByText('No such book')
  expect(screen.queryByText('New Book')).toBeNull()
  expect(screen.queryByText('Save')).toBeNull()
  fireEvent.click(screen.getByText('Close'))
  await waitFor(() => expect(screen.queryByText('No such book')).toBeNull())
})

it('resets the page for new searches and keeps filters after visiting a book', async () => {
  visit()
  fireEvent.click((await screen.findAllByLabelText('Next page'))[0])
  await waitFor(() => expect(api.bookCatalog).toHaveBeenCalledWith(expect.objectContaining({ page: 2 })))
  fireEvent.change(screen.getByLabelText('Find a book'), { target: { value: 'Tale' } })
  await waitFor(() =>
    expect(api.bookCatalog).toHaveBeenCalledWith(expect.objectContaining({ search: 'Tale', page: 1 })),
  )
  fireEvent.click(screen.getByText('A Tale'))
  fireEvent.click(await screen.findByText('All books'))
  expect((await screen.findByLabelText('Find a book')).value).toBe('Tale')
})

it('opens a book independently of the catalog, bounding chapter rows and keeping cross-page selections', async () => {
  visit('/books/42')
  fireEvent.click(await screen.findByLabelText('Select chapter 1'))
  expect(api.bookCatalog).not.toHaveBeenCalled()
  expect(screen.queryByLabelText('Select chapter 51')).toBeNull()
  fireEvent.click(screen.getAllByLabelText('Next page')[0])
  fireEvent.click(await screen.findByLabelText('Select chapter 51'))
  expect(screen.getByText('2 selected')).toBeTruthy()
  fireEvent.click(screen.getByText('Select all 108'))
  expect(screen.getByText('108 selected')).toBeTruthy()
})
