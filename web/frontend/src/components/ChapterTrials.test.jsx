// @vitest-environment jsdom
import { it, expect, vi, afterEach } from 'vitest'
import { render, fireEvent, cleanup } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api } from '../services/api'
import ChapterTrials from './ChapterTrials'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('compares queued translations and shows both panel scores and proposals', async () => {
  const models = ['a:one', 'b:two']
  const reviewers = ['claudecode:fable', 'codex:gpt-6.3-astra']
  const data = { queue: [{ id: 5, chapter: 4, title: 'Next' }], chapter: [], models, reviewers, history: [] }
  const act = vi.fn().mockResolvedValue({ id: 'run' })
  const candidate = { content: ['New text'], entities: {}, note_updates: { 王: { gender: 'female' } } }
  vi.spyOn(api, 'studio').mockResolvedValue({
    models, reviewers, source: ['原文'], status: 'complete',
    translations: { 'a:one': candidate, 'b:two': { content: ['Another'], entities: {}, note_updates: {} } },
    reviews: { 'a:one': {
      [reviewers[0]]: { translation: 80, entities: 90 },
      [reviewers[1]]: { translation: 89, entities: 88 },
    } },
  })
  const ui = render(
    <QueryClientProvider client={new QueryClient()}>
      <ChapterTrials data={data} act={act} book={3} />
    </QueryClientProvider>,
  )
  const selects = ui.getAllByRole('combobox')
  models.forEach((value, i) => fireEvent.change(selects[i + 2], { target: { value } }))
  fireEvent.click(ui.getByLabelText(reviewers[1]))
  fireEvent.click(ui.getByText('Approve paid calls and compare'))
  expect(act).toHaveBeenCalledWith('3/trials', {
    models, reviewers, source_id: 5, source_type: 'queue', approve_charge: true,
  }, false)
  expect(await ui.findByText(/Translation 84.5\/100 · Entities 89\/100/)).toBeTruthy()
  fireEvent.click(ui.getByText('Translations'))
  for (const text of ['原文', 'New text', 'Another']) expect(ui.getByText(text)).toBeTruthy()
  fireEvent.click(ui.getByText('Entity proposals'))
  expect(ui.getByText(/female/)).toBeTruthy()
})
