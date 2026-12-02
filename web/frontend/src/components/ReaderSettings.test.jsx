// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest'
import { render, fireEvent, cleanup, within, renderHook, act } from '@testing-library/react'
import ReaderSettings from './ReaderSettings'
import { useReaderPrefs } from '../hooks/useReaderPrefs'

afterEach(() => {
  cleanup()
  localStorage.clear()
})

function SettingsHarness() {
  const { prefs, setPrefs } = useReaderPrefs()
  return (
    <ReaderSettings
      open
      onClose={() => {}}
      prefs={prefs}
      setPrefs={setPrefs}
      hasSource={false}
    />
  )
}

describe('ReaderSettings progress bar toggle', () => {
  it('defaults showProgressBar to true in useReaderPrefs, including for legacy stored prefs', () => {
    const { result } = renderHook(() => useReaderPrefs())
    expect(result.current.prefs.showProgressBar).toBe(true)

    localStorage.setItem('reader-prefs', JSON.stringify({ theme: 'sepia', fontSize: 20 }))
    const { result: legacy } = renderHook(() => useReaderPrefs())
    expect(legacy.current.prefs.showProgressBar).toBe(true)

    act(() => legacy.current.setPrefs(p => ({ ...p, showProgressBar: false })))
    expect(legacy.current.prefs.showProgressBar).toBe(false)
  })

  it('starts On by default and toggles Off and back On in Reading Settings', () => {
    const { getByRole } = render(<SettingsHarness />)
    const group = getByRole('group', { name: 'Reading progress bar' })
    const onBtn = within(group).getByRole('button', { name: 'On' })
    const offBtn = within(group).getByRole('button', { name: 'Off' })

    expect(onBtn.getAttribute('aria-pressed')).toBe('true')
    expect(offBtn.getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(offBtn)
    expect(offBtn.getAttribute('aria-pressed')).toBe('true')
    expect(onBtn.getAttribute('aria-pressed')).toBe('false')
    expect(JSON.parse(localStorage.getItem('reader-prefs')).showProgressBar).toBe(false)

    fireEvent.click(onBtn)
    expect(onBtn.getAttribute('aria-pressed')).toBe('true')
    expect(offBtn.getAttribute('aria-pressed')).toBe('false')
    expect(JSON.parse(localStorage.getItem('reader-prefs')).showProgressBar).toBe(true)
  })
})
