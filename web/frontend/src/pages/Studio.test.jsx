// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api } from '../services/api'
import Studio from './Studio'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('opens library continuity, pages by ten and scopes actions to the flagged book', async () => {
  vi.spyOn(api, 'listBooksMinimal').mockResolvedValue({ books: [{ id: 7, title: 'Example' }] })
  const warning = { chapter: 42, line: 3, kind: 'Name', message: 'Check name', fingerprint: 'flag' }
  const chapter = { book_id: 7, book_title: 'Example', chapter: 42, title: 'Latest',
    translation_date: '2026-12-01T12:00:00', warnings: [warning] }
  const studio = vi.spyOn(api, 'studio').mockImplementation(async path => {
    if (path === 'inbox') return []
    if (path === 'review') return { chapters: [chapter], next: 10 }
    if (path === 'review?offset=10') return { chapters: [{ ...chapter, title: 'Earlier', warnings: [] }], next: null }
    if (path === '7/review') return { saved: 1, public: 0, source: 1, warnings: [warning], next: null }
    if (path === '7/exceptions') return {}
    throw new Error(path)
  })
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/studio']}><Studio /></MemoryRouter>
  </QueryClientProvider>)
  fireEvent.click(screen.getByText('Continuity'))
  await screen.findByText('Latest')
  expect(screen.getByRole('combobox').value).toBe('All books')
  expect(screen.queryByText(/Hold high-risk/)).toBeNull()
  expect(screen.getByText(/line 3/).getAttribute('href')).toBe('/books/7/chapters/42/edit?line=3')
  vi.spyOn(window, 'prompt').mockReturnValue('Known title')
  fireEvent.click(screen.getByText('Mark intentional'))
  await waitFor(() => expect(studio).toHaveBeenCalledWith('7/exceptions', { fingerprint: 'flag', reason: 'Known title' }))
  await screen.findByText('Saved.')
  fireEvent.click(screen.getByText('Older'))
  await screen.findByText('Earlier')
  expect(screen.getByText('Older').disabled).toBe(true)
  expect(screen.getByText('No outstanding flags')).toBeTruthy()
  fireEvent.click(screen.getByText('Newer'))
  fireEvent.click(await screen.findByTitle('Filter by this book'))
  await screen.findByText(/Hold high-risk/)
  expect(screen.getByRole('combobox').value).toBe('7: Example')
  fireEvent.focus(screen.getByRole('combobox'))
  fireEvent.click(screen.getByRole('option', { name: 'All books' }))
  await screen.findByText('Latest')
})
