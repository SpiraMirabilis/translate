// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Discussions from './Discussions'

vi.mock('../App', () => ({ useSite: () => ({ public_site_name: 'Test' }) }))
vi.mock('../components/ModeratorSession', () => ({ default: () => null }))
vi.mock('../components/library/PublicFooter', () => ({ default: () => null }))

afterEach(() => {
  cleanup()
  document.querySelector('link[rel="canonical"]')?.remove()
  vi.unstubAllGlobals()
  delete HTMLElement.prototype.scrollIntoView
})

function Location() {
  const { pathname, search, hash } = useLocation()
  return <output>{pathname + search + hash}</output>
}

it('resolves a moved reply, scrolls to it and keeps the opening link on page one', async () => {
  const canonical = document.createElement('link')
  canonical.rel = 'canonical'
  canonical.href = 'https://reader.example/library/discussions/11'
  document.head.append(canonical)
  vi.stubGlobal('scrollTo', vi.fn())
  const scroll = vi.fn()
  HTMLElement.prototype.scrollIntoView = scroll
  const request = vi.fn(async () => new Response(JSON.stringify({
    topic: { id: 12, opening_id: 1, title: 'Long topic', category: 'general', locked: true },
    comments: [1, 79].map(id => ({
      id, topic_id: 12, page: id === 1 ? 1 : 2, body: 'Hello', status: 'approved',
    })),
    viewer: {}, page: 2, pages: 2,
  })))
  vi.stubGlobal('fetch', request)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/library/discussions/11#post-79']}>
      <Location />
      <Routes><Route path="/library/discussions/:topicId" element={<Discussions />} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>)
  await screen.findByText('/library/discussions/12?page=2#post-79')
  await waitFor(() => expect(scroll.mock.instances.at(-1)?.id).toBe('post-79'))
  expect(canonical.href).toBe('https://reader.example/library/discussions/12?page=2')
  expect(request.mock.calls[0][0]).toBe('/api/public/discussions/11?page=1&post=79')
  expect(screen.getByText('#79').getAttribute('href')).toBe('/library/discussions/12?page=2#post-79')
  expect(screen.getByText('#1').getAttribute('href')).toBe('/library/discussions/12#post-1')
  expect(screen.getByText('Previous').getAttribute('href')).toBe('/library/discussions/12')
})
