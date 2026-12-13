// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import EntityFormModal from './EntityFormModal'
import { api } from '../services/api'

// Vitest shares modules between suites. Reload the modal against this suite's API mock.
vi.hoisted(() => vi.resetModules())

vi.mock('../services/api', () => ({ api: {
  getBookCategories: async () => ({}),
  getEntityContext: async () => ({}),
  getAdvice: vi.fn(),
  updateEntity: vi.fn(),
  propagateChange: vi.fn(),
} }))

beforeEach(() => {
  // jsdom doesn't implement the native dialog methods.
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
})

afterEach(() => {
  cleanup()
  delete HTMLDialogElement.prototype.showModal
  delete HTMLDialogElement.prototype.close
  vi.clearAllMocks()
})

function mount() {
  const entity = { id: 7, untranslated: '耿格格', translation: 'Gege Geng', category: 'characters', book_id: 201 }
  render(<EntityFormModal entity={entity} onClose={vi.fn()} onSaved={vi.fn()} />)
  return screen.getByRole('button', { name: 'Ask AI for translation suggestions' })
}

it('waits for submit, discards cancelled instructions and allows the default request', async () => {
  api.getAdvice.mockResolvedValue({ message: 'Options', options: ['A', 'B', 'C'] })
  const ask = mount()
  fireEvent.click(ask)
  const dialog = within(screen.getByRole('dialog'))
  fireEvent.change(dialog.getByRole('textbox'), { target: { value: 'Never sent' } })
  fireEvent.click(dialog.getByText('Cancel'))
  expect(api.getAdvice).not.toHaveBeenCalled()
  fireEvent.click(ask)
  expect(within(screen.getByRole('dialog')).getByRole('textbox').value).toBe('')
  fireEvent.click(screen.getByText('Submit'))
  await screen.findByText('Options')
  expect(api.getAdvice).toHaveBeenCalledTimes(1)
  expect(api.getAdvice.mock.calls[0][0].instructions).toBeUndefined()
})

it('shows a fifth option and leaves propagation to the normal save workflow', async () => {
  api.getAdvice.mockResolvedValue({ message: 'Options', options: ['A', 'B', 'C', 'D', 'Lady Geng'] })
  fireEvent.click(mount())
  const instructions = 'Give me five options without transliterating the rank.'
  fireEvent.change(screen.getByLabelText(/What would you like/), { target: { value: instructions } })
  fireEvent.click(screen.getByText('Submit'))
  fireEvent.click(await screen.findByText('Lady Geng'))
  expect(api.getAdvice).toHaveBeenCalledWith(expect.objectContaining({ instructions, entity_id: 7 }))
  expect(api.updateEntity).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Save'))
  await screen.findByText('Translation Changed')
  expect(api.updateEntity).toHaveBeenCalledWith(7, expect.objectContaining({ translation: 'Lady Geng' }))
  expect(api.propagateChange).not.toHaveBeenCalled()
  expect(screen.getByText('Find and replace in all chapters')).toBeTruthy()
})

it.each([
  ['Use both', 'Lady Geng', 'Use Lady for this rank.'],
  ['Use translation only', 'Lady Geng', 'My draft'],
  ['Update note only', 'Gege Geng', 'Household rank'],
])('applies the chosen fields with %s', async (choice, translation, note) => {
  api.getAdvice.mockResolvedValue({
    message: 'Advice', options: ['Lady Geng'], note: 'Household rank',
    notes: { 'Lady Geng': 'Use Lady for this rank.' },
  })
  const ask = mount()
  fireEvent.change(screen.getByLabelText('Translation note'), { target: { value: 'My draft' } })
  fireEvent.click(ask)
  fireEvent.click(screen.getByText('Submit'))
  fireEvent.click(await screen.findByText(choice))
  expect(api.getAdvice).toHaveBeenCalledWith(expect.objectContaining({ note: 'My draft' }))
  expect(api.updateEntity).not.toHaveBeenCalled()
  expect(screen.getByLabelText('Translation note').value).toBe(note)
  fireEvent.click(screen.getByText('Save'))
  expect(api.updateEntity).toHaveBeenCalledWith(7, expect.objectContaining({ translation, note }))
  if (translation === 'Gege Geng') expect(screen.queryByText('Translation Changed')).toBeNull()
  else await screen.findByText('Translation Changed')
})
