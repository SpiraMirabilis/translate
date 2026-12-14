// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api } from '../services/api'
import CommentsAdmin from './CommentsAdmin'

vi.mock('../App', () => ({ useSite: () => ({ site_name: 'Test' }) }))

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('shows retained text and distinguishes older overwritten comments in Deleted', async () => {
  const deleted = [
    { id: 1, status: 'deleted', body: 'Original post', display_name: 'Reader' },
    { id: 2, status: 'deleted', body: '[removed]', display_name: 'Guest' },
  ]
  vi.spyOn(api, 'listComments').mockImplementation(async ({ status }) => ({
    items: status === 'deleted' ? deleted : [],
  }))
  vi.spyOn(api, 'listCommentBans').mockResolvedValue({ items: [] })
  const update = vi.spyOn(api, 'updateCommentAdmin').mockResolvedValue({})
  render(<QueryClientProvider client={new QueryClient()}><CommentsAdmin /></QueryClientProvider>)
  fireEvent.click(screen.getByRole('button', { name: 'Deleted' }))
  await screen.findByText('Original post')
  expect(screen.getByText('No other text is stored for this comment.')).toBeTruthy()
  fireEvent.click(screen.getAllByText('Details')[0])
  expect(screen.queryByText('Soft-delete')).toBeNull()
  expect(screen.getByText('Hard-delete')).toBeTruthy()
  fireEvent.click(screen.getAllByText('Restore and approve')[0])
  await waitFor(() => expect(update).toHaveBeenCalledWith(1, { status: 'approved' }))
})
