// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { STORAGE_KEY } from '../lib/comments'
import ReaderComments from './ReaderComments'
import CommentForm from './CommentForm'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.unstubAllGlobals()
})

it('opens the book forum separately from the chapter composer', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ enabled: true, comments: [] })))
  render(<MemoryRouter><ReaderComments open bookId={17} chapterNumber={42} /></MemoryRouter>)
  const link = await screen.findByRole('link', { name: 'Book forum' })
  expect(link.getAttribute('href')).toBe('/library/discussions?book_id=17')
  expect(link.target).toBe('_blank')
})

it('posts a new topic to the selected book without a global category', async () => {
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ uuid: 'guest', email: 'g@example.com', displayName: 'Reader' }))
  const request = vi.fn(async () => Response.json({ comment: { id: 7 } }))
  vi.stubGlobal('fetch', request)
  const submitted = vi.fn()
  render(<CommentForm newTopic bookId={17} captchaRequired={false} onSubmitted={submitted} />)
  expect(screen.queryByRole('combobox')).toBeNull()
  fireEvent.change(screen.getByLabelText('Topic title'), { target: { value: 'Themes' } })
  fireEvent.change(screen.getByPlaceholderText(/Markdown supported/), { target: { value: 'Thoughts?' } })
  fireEvent.click(screen.getByText('Start topic'))
  await waitFor(() => expect(submitted).toHaveBeenCalledWith({ id: 7 }))
  const [url, options] = request.mock.calls[0]
  expect(url).toBe('/api/public/discussions')
  const payload = JSON.parse(options.body)
  expect(payload.book_id).toBe(17)
  expect(payload.category).toBeUndefined()
  expect(payload.chapter_number).toBeUndefined()
})
