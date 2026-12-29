// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { api } from '../services/api'
import Settings from './Settings'

vi.mock('../services/api', () => ({
  api: {
    harnesses: vi.fn(async () => []),
    listProviders: vi.fn(async () => ({ providers: [] })),
    getSettings: vi.fn(async () => ({ site_name: 'T9', public_library: true })),
    updateSettings: vi.fn(async () => ({})),
    getUnits: vi.fn(),
    updateUnits: vi.fn(async () => ({})),
  },
}))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

function mount(section = 'branding') {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/settings?section=' + section]}><Settings /></MemoryRouter>
    </QueryClientProvider>,
  )
}

it('saves only the current section and keeps other drafts until discarded', async () => {
  mount()
  fireEvent.change(await screen.findByLabelText('Site name'), { target: { value: 'New' } })
  fireEvent.click(screen.getByRole('link', { name: 'Reader access' }))
  fireEvent.click(screen.getByRole('checkbox', { name: /Public library/ }))
  fireEvent.click(screen.getByText('Save changes'))
  await screen.findByText('Changes saved')
  expect(api.updateSettings).toHaveBeenCalledWith({ public_library: false })
  fireEvent.click(screen.getByRole('link', { name: /Branding/ }))
  expect(screen.getByLabelText('Site name').value).toBe('New')
  fireEvent.click(screen.getByText('Discard'))
  expect(screen.getByLabelText('Site name').value).toBe('T9')
})

it('retains edits after a server validation error', async () => {
  api.updateSettings.mockRejectedValueOnce(new Error('Invalid address'))
  mount()
  fireEvent.change(await screen.findByLabelText('Public contact address'), { target: { value: 'oops' } })
  fireEvent.click(screen.getByText('Save changes'))
  expect((await screen.findByRole('alert')).textContent).toContain('Invalid address')
  expect(screen.getByLabelText('Public contact address').value).toBe('oops')
})

it('edits a unit without losing custom fields or other language groups', async () => {
  const rule = { value: 500, type: 'length', unit: 'm', strict: true, custom: 2 }
  const data = { zh: { li: rule }, ja: { ri: rule } }
  api.getUnits.mockResolvedValueOnce({ content: JSON.stringify(data) })
  mount('units')
  fireEvent.click(await screen.findByText('li'))
  fireEvent.change(screen.getByLabelText('Multiplier'), { target: { value: '490' } })
  fireEvent.click(screen.getByText('Save rule'))
  await screen.findByText('Conversions saved')
  const updated = JSON.parse(api.updateUnits.mock.calls[0][0].content)
  expect(updated.zh.li).toMatchObject({ ...rule, value: 490 })
  expect(updated.ja).toEqual(data.ja)
})

it('saves effort with its model and hides unsupported controls', async () => {
  api.listProviders.mockResolvedValueOnce({ providers: [
    { name: 'codex', aliases: ['cx'], effort_rules: [['^gpt-6', ['low', 'medium', 'high', 'persistent']]] },
  ] })
  api.getSettings.mockResolvedValueOnce({ translation_model: 'cx:gpt-6.3-astra#effort=high' })
  mount('models')
  const effort = await screen.findByLabelText('Translation reasoning effort')
  expect(effort.value).toBe('high')
  const model = screen.getByLabelText('Translation model')
  expect(model.value).toBe('cx:gpt-6.3-astra')
  fireEvent.change(effort, { target: { value: 'persistent' } })
  fireEvent.click(screen.getByText('Save changes'))
  await screen.findByText('Changes saved')
  expect(api.updateSettings).toHaveBeenCalledWith({ translation_model: 'cx:gpt-6.3-astra#effort=persistent' })
  fireEvent.change(model, { target: { value: 'openai:gpt-4.1' } })
  expect(screen.queryByLabelText('Translation reasoning effort')).toBeNull()
})
