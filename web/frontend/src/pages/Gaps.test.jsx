// @vitest-environment jsdom
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Gaps from './Gaps'
import { api } from '../services/api'

vi.mock('../App', () => ({ useSite: () => ({ site_name: 'Test' }) }))
vi.mock('../components/books/GapsModal', () => ({ default: () => null }))
vi.mock('../services/api', () => ({
  api: {
    getAllGaps: vi.fn(),
    actOnGap: vi.fn(async () => ({})),
    replaceAllGaps: vi.fn(async () => ({ requeued: 2, results: [] })),
  },
}))

const dup = (id, n, status = 'ready') => ({
  id, kind: 'duplicate', chapter_number: n, status,
  detail: { of: n - 1, similarity: 1, where: 'saved', ...(status === 'ready'
    ? { alt: { site: 'twkan.com', title: `第${n}章`, chars: 3000, preview: ['正文'] } } : {}) },
})

const payload = {
  enabled: true,
  books: [
    { book_id: 89, title: 'Attribute Cultivation', translating: false, audited_at: null,
      findings: [dup(1, 146), dup(2, 281)] },
    { book_id: 4, title: 'Mirror', translating: false, audited_at: null,
      findings: [dup(3, 13, 'open'), { id: 4, kind: 'number_gap', chapter_number: 25, status: 'open',
                                       detail: { first: 25, last: 25, count: 1 } }] },
  ],
}

function visit() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter><Gaps /></MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => { api.getAllGaps.mockResolvedValue(payload) })
afterEach(() => { cleanup(); vi.clearAllMocks() })

it('lists every book with its findings and filters by kind', async () => {
  visit()
  expect(await screen.findByText('Attribute Cultivation')).toBeTruthy()
  expect(screen.getByText('Mirror')).toBeTruthy()
  expect(screen.getByText(/4 findings in 2 books/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /Missing numbers/ }))
  await waitFor(() => expect(screen.queryByText('Attribute Cultivation')).toBeNull())
  expect(screen.getByText(/1 finding in 1 book/)).toBeTruthy()
})

it('replaces all found text for a book in one call', async () => {
  visit()
  fireEvent.click(await screen.findByRole('button', { name: /Replace all 2 found/ }))
  await waitFor(() => expect(api.replaceAllGaps).toHaveBeenCalledWith(89))
})

it('asks the server for another status', async () => {
  visit()
  await screen.findByText('Mirror')
  fireEvent.click(screen.getByRole('button', { name: 'Closed' }))
  await waitFor(() => expect(api.getAllGaps).toHaveBeenCalledWith({ statuses: 'fixed,dismissed,resolved' }))
})
