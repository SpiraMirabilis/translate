// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import FootnoteReview from './FootnoteReview'
import { api } from '../services/api'

vi.mock('../App', () => ({ useSite: () => ({ site_name: 'Test' }) }))
vi.mock('../services/api', () => ({ api: {
  listFootnoteCandidates: vi.fn(),
  batchFootnoteCandidates: vi.fn(),
  updateFootnoteCandidate: vi.fn(),
  getBook: async () => ({ title: 'Example' }),
  footnoteContext: async () => ({ lines: ['A jade gate.'], source_index: 0 }),
} }))

afterEach(() => { cleanup(); vi.clearAllMocks() })

async function mount() {
  const rows = ['jade gate', 'red thread'].map((term_en, i) => ({
    id: i + 1, chapter_number: i + 1, term_en, status: 'pending', body: 'Example note', dup: i === 1,
  }))
  api.listFootnoteCandidates.mockImplementation(async () => ({ candidates: rows.map(r => ({ ...r })) }))
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/footnotes/42']}>
      <Routes><Route path="/footnotes/:bookId" element={<FootnoteReview />} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>)
  await screen.findByText('jade gate')
  return rows
}

it('places a selection and offers a focused retry for misses', async () => {
  const rows = await mount()
  api.batchFootnoteCandidates.mockImplementationOnce(async () => {
    Object.assign(rows[0], { status: 'accepted', footnote_status: 'active' })
    return { updated: 1, results: [{ id: 1, outcome: 'placed' }, { id: 2, outcome: 'skipped', reason: 'Missing term' }] }
  })
  fireEvent.click(screen.getByText('Select 2 shown'))
  fireEvent.click(screen.getByRole('button', { name: 'Place selected' }))
  expect(api.batchFootnoteCandidates).toHaveBeenCalledWith('42', [1, 2], 'place')
  await screen.findByText('Missing term')
  await waitFor(() => expect(screen.getByText(/View issues/).disabled).toBe(false))
  fireEvent.click(screen.getByText(/View issues/))
  expect(screen.queryByText('jade gate')).toBeNull()
  expect(screen.getByText('red thread')).toBeTruthy()
})

it('clears hidden selections and sends only matching ids to Keep', async () => {
  await mount()
  api.batchFootnoteCandidates.mockResolvedValueOnce({ updated: 1, results: [{ id: 2, outcome: 'placed' }] })
  fireEvent.click(screen.getByText('jade gate'))
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '#2' } })
  expect(screen.queryByText('Place selected')).toBeNull()
  fireEvent.click(screen.getByText('red thread'))
  fireEvent.click(screen.getAllByText('Keep & place')[0])
  expect(api.batchFootnoteCandidates).toHaveBeenCalledWith('42', [2], 'accepted')
  await screen.findByText(/1 kept/)
})

it('submits the edited anchor and approval together', async () => {
  await mount()
  api.updateFootnoteCandidate.mockResolvedValueOnce({ results: [{ id: 1, outcome: 'placed', kept: true }] })
  fireEvent.click(screen.getAllByText('Edit')[0])
  await screen.findByText('First exact match highlighted.')
  fireEvent.change(screen.getByLabelText('English anchor'), { target: { value: 'gate' } })
  fireEvent.click(screen.getByText('Save & keep'))
  expect(api.updateFootnoteCandidate).toHaveBeenCalledWith(1, {
    status: 'accepted', term_en: 'gate', body: 'Example note',
  })
  await screen.findByText(/1 kept/)
})
