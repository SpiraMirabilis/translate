/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'

describe('libraryHome public host detection', () => {
  beforeEach(() => {
    document.documentElement.removeAttribute('data-reader-host')
    document.body.innerHTML = ''
    vi.resetModules()
  })

  it('resolves to "/" synchronously when <html data-reader-host> is present (even without #library-data)', async () => {
    document.documentElement.setAttribute('data-reader-host', '')
    const { libraryHome, isPublicOnly } = await import('./libraryHome')
    expect(isPublicOnly()).toBe(true)
    expect(libraryHome()).toBe('/')
    expect(libraryHome('?tag=xianxia')).toBe('/?tag=xianxia')
  })

  it('defaults to "/library" on the admin host when neither marker is present', async () => {
    const { libraryHome, isPublicOnly } = await import('./libraryHome')
    expect(isPublicOnly()).toBe(false)
    expect(libraryHome()).toBe('/library')
    expect(libraryHome('?tag=xianxia')).toBe('/library?tag=xianxia')
  })
})
