// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import Entities from './Entities'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function setup(query) {
  const requests = []
  vi.stubGlobal('fetch', async path => {
    const url = new URL(path, 'http://localhost')
    const data = {}
    if (url.pathname.endsWith('/directory')) {
      data.books = [{ id: 1, title: 'Alpha', entries: 1 }, { id: 2, title: 'Beta', entries: 1 }]
    } else if (url.pathname === '/api/entities') {
      requests.push(url.searchParams)
      data.entities = [{ id: 10, book_id: 1, category: 'places', untranslated: '山', translation: 'Hill' }]
      data.total = 1
    }
    return Response.json(data)
  })
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/entities?' + query]}><Entities /></MemoryRouter>
  </QueryClientProvider>)
  return requests
}

it('adds and removes a book while keeping search and resetting pagination', async () => {
  const requests = setup('book=1&search=Hill&page=2')
  await screen.findByText('Hill')
  expect(screen.queryByRole('columnheader', { name: 'Book' })).toBeNull()
  fireEvent.focus(screen.getByPlaceholderText('Add book…'))
  fireEvent.click(screen.getByRole('option', { name: '2: Beta' }))
  await screen.findByRole('columnheader', { name: 'Book' })
  expect(requests.at(-1).getAll('book_id')).toEqual(['1', '2'])
  expect(requests.at(-1).get('offset')).toBe('0')
  expect(requests.at(-1).get('search')).toBe('Hill')
  expect(screen.getByRole('button', { name: 'Alpha #1' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Remove Alpha' }))
  await waitFor(() => expect(requests.at(-1).getAll('book_id')).toEqual(['2']))
  await screen.findByText('Hill')
  expect(screen.queryByRole('columnheader', { name: 'Book' })).toBeNull()
})

it.each([['global', false], ['all', true]])('shows the appropriate columns for %s', async (scope, visible) => {
  setup('book=' + scope + '&search=Hill')
  await screen.findByText('Hill')
  expect(!!screen.queryByRole('columnheader', { name: 'Book' })).toBe(visible)
})
