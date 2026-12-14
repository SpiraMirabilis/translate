// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api } from '../services/api'
import { STORAGE_KEY } from '../lib/comments'
import ModeratorAccounts from './ModeratorAccounts'
import ModeratorSession from './ModeratorSession'
import CommentForm from './CommentForm'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('issues a moderator key once and allows dismissal', async () => {
  vi.spyOn(api, 'moderators').mockResolvedValue({ items: [] })
  const create = vi.spyOn(api, 'createModerator').mockResolvedValue({ key: 'example-key' })
  render(<QueryClientProvider client={new QueryClient()}><ModeratorAccounts /></QueryClientProvider>)
  fireEvent.change(screen.getByLabelText('Public name'), { target: { value: 'Host' } })
  fireEvent.change(screen.getByLabelText('Private email'), { target: { value: 'mod@example.com' } })
  fireEvent.click(screen.getByText('Add moderator'))
  await screen.findByText('example-key')
  expect(create).toHaveBeenCalledWith({ display_name: 'Host', email: 'mod@example.com' })
  fireEvent.click(screen.getByText('Dismiss'))
  expect(screen.queryByText('example-key')).toBeNull()
})

it('keeps sign-in keys and moderator identity out of guest storage', async () => {
  const guest = JSON.stringify({ uuid: 'guest', email: 'guest@example.com', displayName: 'Guest' })
  localStorage.setItem(STORAGE_KEY, guest)
  const request = vi.fn(async () => new Response(JSON.stringify({ comment: { id: 10 } })))
  vi.stubGlobal('fetch', request)
  const changed = vi.fn()
  render(<ModeratorSession theme={{}} onChange={changed} />)
  fireEvent.click(screen.getByText('Moderator sign in'))
  fireEvent.change(screen.getByLabelText('Moderator sign-in key'), { target: { value: 'example-key' } })
  fireEvent.click(screen.getByText('Sign in'))
  await waitFor(() => expect(changed).toHaveBeenCalledOnce())
  expect(request.mock.calls[0][0]).toBe('/api/public/community/login')
  cleanup()
  const submitted = vi.fn()
  render(<CommentForm account={{ display_name: 'Host', role: 'moderator' }}
    topicId={3} captchaRequired={false} onSubmitted={submitted} />)
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Hello' } })
  fireEvent.click(screen.getByRole('button', { name: 'Reply' }))
  await waitFor(() => expect(submitted).toHaveBeenCalledWith({ id: 10 }))
  const [path, options] = request.mock.calls[1]
  expect(path).toBe('/api/public/discussions/3/replies')
  expect(JSON.parse(options.body).as_account).toBe(true)
  expect(options.body).not.toContain('guest')
  expect(localStorage.getItem(STORAGE_KEY)).toBe(guest)
  expect(localStorage.length).toBe(1)
})

it('reopens the saved guest identity and keeps the draft when a name becomes reserved', async () => {
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ uuid: 'guest', email: 'g@example.com', displayName: 'Host' }))
  const request = vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'Choose another name.' }), {
      status: 409, headers: { 'X-Comment-Error': 'reserved-name' },
    }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ comment: { id: 1 } })))
  vi.stubGlobal('fetch', request)
  render(<CommentForm topicId={1} captchaRequired={false} />)
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Keep my draft' } })
  fireEvent.click(screen.getByRole('button', { name: 'Reply' }))
  await screen.findByText('Choose another name.')
  expect(screen.getByDisplayValue('Keep my draft')).toBeTruthy()
  fireEvent.change(screen.getByDisplayValue('Host'), { target: { value: 'Reader' } })
  fireEvent.click(screen.getByRole('button', { name: 'Reply' }))
  await waitFor(() => expect(JSON.parse(localStorage.getItem(STORAGE_KEY)).displayName).toBe('Reader'))
})
