// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { api } from '../services/api'
import HarnessDialog from './HarnessDialog'

const codex = { title: 'Codex', provider: 'codex' }
const agy = { title: 'Antigravity', provider: 'agy' }

function mount() {
  return render(<QueryClientProvider client={new QueryClient()}>
    <HarnessDialog />
  </QueryClientProvider>)
}

beforeEach(() => {
  localStorage.clear()
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { fireEvent(this, new Event('close')) }
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('offers once, then shows just the missing agent on every rejected request', async () => {
  const status = vi.spyOn(api, 'harnesses').mockResolvedValue([codex, agy])
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
    detail: { message: 'Install Codex', missing_harnesses: ['codex'] },
  }), { status: 409 })))
  mount()
  await screen.findByText('Antigravity')
  fireEvent.click(screen.getByText('Close'))
  cleanup()
  mount()
  await waitFor(() => expect(status).toHaveBeenCalledTimes(2))
  expect(screen.queryByRole('dialog')).toBeNull()
  for (let attempt = 0; attempt < 2; attempt++) {
    await expect(api.translate({ model: 'cx:model' })).rejects.toThrow('Install Codex')
    await screen.findByText('Codex')
    expect(screen.queryByText('Antigravity')).toBeNull()
    fireEvent.click(screen.getByText('Close'))
  }
})

it('installs on demand and cancels the device flow on close', async () => {
  vi.spyOn(api, 'harnesses').mockResolvedValueOnce([codex]).mockResolvedValue([{ ...codex, installed: true }])
  const install = vi.spyOn(api, 'installHarness').mockResolvedValue({})
  vi.spyOn(api, 'startCodexLogin').mockResolvedValue({ ticket: 'private' })
  const poll = vi.spyOn(api, 'pollCodexLogin').mockResolvedValue({ status: 'waiting', code: 'TEST-CODE' })
  mount()
  fireEvent.click(await screen.findByText('Install'))
  expect(install).toHaveBeenCalledWith('codex')
  fireEvent.click(await screen.findByText('Sign in with Codex'))
  await screen.findByText('TEST-CODE')
  expect(screen.getByRole('link').href).toBe('https://auth.openai.com/codex/device')
  fireEvent.click(screen.getByText('Close'))
  expect(poll).toHaveBeenCalledWith('private', true)
})
