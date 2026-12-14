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

it('toggles the IP ban on all matching comments without opening Details', async () => {
  const ip = '2001:db8::42'
  const comments = [1, 2, 3].map(id => ({ id, status: 'pending', body: 'Post', ip: id === 3 ? 'unknown' : ip }))
  vi.spyOn(api, 'listComments').mockResolvedValue({ items: comments })
  let bans = []
  vi.spyOn(api, 'listCommentBans').mockImplementation(async () => ({ items: bans }))
  const create = vi.spyOn(api, 'createCommentBan').mockImplementation(async () => {
    bans = [{ id: 53, kind: 'ip', value: ip, cf_pushed: 1 }]
    return { cf_pushed: true }
  })
  const remove = vi.spyOn(api, 'removeCommentBan').mockImplementation(async () => { bans = [] })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true).mockReturnValueOnce(false)
  render(<QueryClientProvider client={new QueryClient()}><CommentsAdmin /></QueryClientProvider>)
  const buttons = await screen.findAllByText('Ban IP via Cloudflare')
  expect(buttons).toHaveLength(2)
  expect(screen.getAllByText('IP ' + ip)).toHaveLength(2)
  fireEvent.click(buttons[0])
  expect(create).not.toHaveBeenCalled()
  fireEvent.click(buttons[1])
  expect(create).toHaveBeenCalledWith({ kind: 'ip', value: ip, reason: 'comment #2' })
  const unban = await screen.findAllByText('Unban IP')
  expect(unban).toHaveLength(2)
  fireEvent.click(unban[0])
  expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining(ip))
  expect(remove).toHaveBeenCalledWith(53)
  expect(await screen.findAllByText('Ban IP via Cloudflare')).toHaveLength(2)
})

it('offers retry and local removal for a ban without Cloudflare confirmation', async () => {
  const ip = '192.0.2.4'
  vi.spyOn(api, 'listComments').mockResolvedValue({ items: [{ id: 1, ip, status: 'approved' }] })
  vi.spyOn(api, 'listCommentBans').mockResolvedValue({
    items: [{ id: 5, kind: 'ip', value: ip, cf_pushed: 0, reason: 'comment #1' }],
  })
  render(<QueryClientProvider client={new QueryClient()}><CommentsAdmin /></QueryClientProvider>)
  await screen.findByText('Retry Cloudflare')
  expect(screen.getByText('Local ban')).toBeTruthy()
  expect(screen.getByText('Unban IP')).toBeTruthy()
  expect(screen.queryByText('Cloudflare banned')).toBeNull()
})
