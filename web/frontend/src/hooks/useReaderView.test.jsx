// @vitest-environment jsdom
import { renderHook, cleanup } from '@testing-library/react'
import { it, vi, expect, beforeEach, afterEach } from 'vitest'
import { publicApi } from '../services/api'
import { useReaderView } from './useReaderView'

vi.mock('../services/api', () => ({ publicApi: { recordChapterView: vi.fn() } }))
const post = publicApi.recordChapterView
const tick = (ms) => vi.advanceTimersByTimeAsync(ms)
let visible
beforeEach(() => {
  vi.useFakeTimers()
  post.mockReset().mockResolvedValue(undefined)
  visible = true
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => (visible ? 'visible' : 'hidden'))
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('counts cached navigation after visible dwell and expires deduplication', async () => {
  const { rerender } = renderHook((n) => useReaderView(true, 5, n, n), { initialProps: 1 })
  await tick(2900)
  rerender(2)
  await tick(2900)
  visible = false
  document.dispatchEvent(new Event('visibilitychange'))
  await tick(5000)
  visible = true
  document.dispatchEvent(new Event('visibilitychange'))
  await tick(2900)
  expect(post).not.toHaveBeenCalled()
  await tick(100)
  rerender(1)
  await tick(3000)
  rerender(2)
  await tick(3000)
  expect(post.mock.calls).toEqual([
    [5, 2],
    [5, 1],
  ])
  await tick(1800001)
  rerender(1)
  await tick(3000)
  expect(post.mock.calls).toEqual([
    [5, 2],
    [5, 1],
    [5, 1],
  ])
})

it('skips a mismatched placeholder and retries one transient failure', async () => {
  post.mockRejectedValueOnce(new TypeError('offline'))
  const { rerender } = renderHook((n) => useReaderView(true, 1, 2, n), { initialProps: 1 })
  await tick(4000)
  expect(post).not.toHaveBeenCalled()
  rerender(2)
  await tick(12000)
  expect(post.mock.calls).toEqual([
    [1, 2],
    [1, 2],
  ])
})
