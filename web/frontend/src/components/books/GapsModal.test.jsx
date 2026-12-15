// @vitest-environment jsdom
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import GapsModal, { rangeHeadline } from './GapsModal'
import { api } from '../../services/api'

vi.mock('../../services/api', () => ({
  api: {
    getBookGaps: vi.fn(),
    getGapRanges: vi.fn(),
    fillGapRange: vi.fn(async () => ({ status: 'queued', task_id: 7 })),
    shiftGapRun: vi.fn(async () => ({ moved: [245, 246, 247, 248, 249, 250], into: 244 })),
    actOnGap: vi.fn(async () => ({ status: 'queued', task_id: 9 })),
    runGapAudit: vi.fn(async () => ({})),
    searchSources: vi.fn(), addSource: vi.fn(), actOnSource: vi.fn(), replaceAllGaps: vi.fn(),
  },
}))

const opt = (id, site, extra) => ({ source_id: id, site, primary: id === 10, ...extra })

// Book 28 before the shift: a note took ch244, ch245–250 are one ahead.
const before = {
  translating: false,
  fills: [],
  ranges: [
    { first: 244, last: 244, free: 1, kind: 'hole', notes: true, shift: null, closed_by_shift: 251,
      options: [opt(10, '69shuba.com', { fits: false, count: 0, note_count: 1, notes: ['244.请假条'],
                                          problem: 'nothing but notes between our neighbours' })] },
    { first: 251, last: 499, free: 249, kind: 'missing', best: null,
      shift: { first: 245, last: 250, into: 244, by: -1, evidence: 6 },
      options: [opt(10, '69shuba.com', { fits: false, count: 250, problem: 'lists 250 chapters for 249 free numbers' }),
                opt(388, 'wfxs.tw', { fits: false, count: 249,
                                      problem: 'the right count, but its numbering skips or repeats (第481章 → 第483章)' })] },
  ],
}
const after = {
  translating: false,
  fills: [],
  ranges: [{ first: 250, last: 499, free: 250, kind: 'missing', best: 10, shift: null,
             options: [opt(10, '69shuba.com', { fits: true, count: 250, first_title: '251.第250章 ，时代推手（十九）',
                                                 last_title: '500.第499章 ，海市蜃楼' })] }],
}
const gaps = {
  book_id: 28, title: 'Great Jin', source_title: '大晋铁饭碗', enabled: true, translating: false,
  audited_at: null, sources: [], search: null,
  findings: [
    { id: 37, kind: 'number_gap', chapter_number: 244, status: 'open', detail: { first: 244, last: 244, count: 1 } },
    { id: 436, kind: 'alt_gap', chapter_number: 298, status: 'open',
      detail: { after: 297, free: true, title: '第298章 ，萬楓什來曆', site: 'novels.com.tw', url: 'u' } },
    { id: 440, kind: 'alt_gap', chapter_number: 600, status: 'open',
      detail: { after: 599, free: true, title: '第600章', site: 'twkan.com', url: 'u2' } },
  ],
}

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <GapsModal bookId={28} title="Great Jin" onClose={() => {}} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  api.getBookGaps.mockResolvedValue(gaps)
  api.getGapRanges.mockResolvedValue(before)
})
afterEach(() => { cleanup(); vi.clearAllMocks() })

it('offers the shift, then the fill it makes possible', async () => {
  open()
  expect(await screen.findByText('ch 251–499 · 249 missing')).toBeTruthy()
  expect(screen.getByText('ch 244 · skipped number')).toBeTruthy()
  expect(screen.getByText(/Shifting ch 245–250 down \(offered below\) moves ch 245 into this number/)).toBeTruthy()
  expect(screen.getByText(/第481章 → 第483章/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Fill from/ })).toBeNull()

  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.getGapRanges.mockResolvedValue(after)
  fireEvent.click(screen.getByRole('button', { name: /Shift ch 245–250 → ch 244–249/ }))
  await waitFor(() => expect(api.shiftGapRun).toHaveBeenCalledWith(28, 245, 250))
  expect(await screen.findByText(/Moved ch 245–250 down to ch 244–249/)).toBeTruthy()

  fireEvent.click(await screen.findByRole('button', { name: /Fill from 69shuba.com/ }))
  await waitFor(() => expect(api.fillGapRange).toHaveBeenCalledWith(28, 250, 499, 10))
})

it('a declined confirm shifts nothing', async () => {
  open()
  vi.spyOn(window, 'confirm').mockReturnValue(false)
  fireEvent.click(await screen.findByRole('button', { name: /Shift ch 245–250/ }))
  expect(api.shiftGapRun).not.toHaveBeenCalled()
})

it('fetches a chapter only another source lists, unless a missing range covers it', async () => {
  open()
  expect(await screen.findByText(/Part of the missing ch 251–499 above/)).toBeTruthy()
  const fetches = await screen.findAllByRole('button', { name: /Fetch from/ })
  expect(fetches).toHaveLength(1)
  fireEvent.click(fetches[0])
  await waitFor(() => expect(api.actOnGap).toHaveBeenCalledWith(28, 440, 'fetch'))
  expect(await screen.findByText(/Fetch queued/)).toBeTruthy()
})

it('headlines', () => {
  expect(rangeHeadline({ first: 5, last: 5, free: 1, kind: 'missing' })).toBe('ch 5 · 1 missing')
  expect(rangeHeadline({ first: 5, last: 7, free: 3, kind: 'hole' })).toBe('ch 5–7 · skipped numbers')
})
