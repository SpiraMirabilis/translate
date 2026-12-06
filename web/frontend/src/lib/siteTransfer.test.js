import { describe, it, expect, beforeEach } from 'vitest'
import {
  consumeTransferFragment, mergeItems, startTransfer, NONCE_KEY, STATE_KEY,
} from './siteTransfer'

function memoryStorage(init = {}) {
  const m = new Map(Object.entries(init))
  return {
    getItem: k => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: k => m.delete(k),
    dump: () => Object.fromEntries(m),
  }
}

function encode(obj) {
  const bytes = new TextEncoder().encode(JSON.stringify(obj))
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function fakeLocation(hash) {
  return { hash, pathname: '/', search: '' }
}

function fakeHistory(loc) {
  // Like the real one: replaceState rewrites the (live) location.
  return {
    state: null, calls: [],
    replaceState(s, t, url) { this.calls.push(url); if (loc) loc.hash = '' },
  }
}

const NONCE = 'abcdefghijklmnopqrstuvwx'

describe('consumeTransferFragment', () => {
  let storage
  beforeEach(() => { storage = memoryStorage({ [NONCE_KEY]: NONCE }) })

  it('ignores URLs without the fragment', () => {
    expect(consumeTransferFragment(fakeLocation('#top'), storage, fakeHistory())).toBe(null)
  })

  it('merges a payload carrying the minted nonce and strips the fragment', () => {
    const items = {
      'reader-progress': JSON.stringify({ 7: { chapter: 12, scrollRatio: 0.4 }, 9: 3 }),
      'reader-prefs': JSON.stringify({ theme: 'sepia' }),
      't9-commenter-identity': JSON.stringify({ uuid: 'u1', name: 'Reader' }),
      'evil-key': '"x"',
    }
    const loc = fakeLocation(`#t9-transfer=${NONCE}.${encode({ v: 1, items })}`)
    const history = fakeHistory(loc)
    const res = consumeTransferFragment(loc, storage, history)
    expect(res).toEqual({ status: 'done', books: 2 })
    expect(history.calls).toEqual(['/'])
    const out = storage.dump()
    expect(JSON.parse(out['reader-progress'])).toEqual({ 7: { chapter: 12, scrollRatio: 0.4 }, 9: 3 })
    expect(JSON.parse(out['reader-prefs'])).toEqual({ theme: 'sepia' })
    expect(out['evil-key']).toBeUndefined()
    expect(out[NONCE_KEY]).toBeUndefined()
    expect(out[STATE_KEY]).toBe('done')
  })

  it('rejects a payload whose nonce this browser never minted', () => {
    const items = { 't9-commenter-identity': JSON.stringify({ uuid: 'attacker' }) }
    const res = consumeTransferFragment(fakeLocation(`#t9-transfer=wrongnonce1234567890.${encode({ v: 1, items })}`), storage, fakeHistory())
    expect(res).toEqual({ status: 'rejected' })
    expect(storage.getItem('t9-commenter-identity')).toBe(null)
  })

  it('rejects any payload when no nonce was minted', () => {
    storage = memoryStorage()
    const items = { 'reader-prefs': '{}' }
    const res = consumeTransferFragment(fakeLocation(`#t9-transfer=${NONCE}.${encode({ v: 1, items })}`), storage, fakeHistory())
    expect(res.status).toBe('rejected')
    expect(storage.getItem('reader-prefs')).toBe(null)
  })

  it('reads the fragment before replaceState clears the live location', () => {
    const items = { 'reader-progress': JSON.stringify({ 3: 7 }) }
    const loc = fakeLocation(`#t9-transfer=${NONCE}.${encode({ v: 1, items })}`)
    expect(consumeTransferFragment(loc, storage, fakeHistory(loc))).toEqual({ status: 'done', books: 1 })
    expect(loc.hash).toBe('')
    expect(JSON.parse(storage.getItem('reader-progress'))).toEqual({ 3: 7 })
  })

  it('reports an empty handoff', () => {
    expect(consumeTransferFragment(fakeLocation(`#t9-transfer=${NONCE}.`), storage, fakeHistory())).toEqual({ status: 'empty' })
    expect(storage.getItem(STATE_KEY)).toBe('done')
  })

  it('survives a corrupt payload', () => {
    const res = consumeTransferFragment(fakeLocation(`#t9-transfer=${NONCE}.@@@`), storage, fakeHistory())
    expect(res.status).toBe('rejected')
  })
})

describe('mergeItems', () => {
  it('never overwrites what this browser already has', () => {
    const storage = memoryStorage({
      'reader-progress': JSON.stringify({ 7: 50 }),
      'reader-prefs': JSON.stringify({ theme: 'dark' }),
    })
    const books = mergeItems({
      'reader-progress': JSON.stringify({ 7: 12, 8: 4 }),
      'reader-prefs': JSON.stringify({ theme: 'light' }),
      'library.sort': '"title"',
    }, storage)
    expect(books).toBe(1)
    expect(JSON.parse(storage.getItem('reader-progress'))).toEqual({ 7: 50, 8: 4 })
    expect(JSON.parse(storage.getItem('reader-prefs'))).toEqual({ theme: 'dark' })
    expect(storage.getItem('library.sort')).toBe('"title"')
  })

  it('skips values that are not JSON', () => {
    const storage = memoryStorage()
    mergeItems({ 'reader-prefs': 'not json' }, storage)
    expect(storage.getItem('reader-prefs')).toBe(null)
  })
})

describe('startTransfer', () => {
  it('mints and remembers a nonce', () => {
    const storage = memoryStorage()
    const url = startTransfer('https://reader.example.com/', storage)
    const nonce = storage.getItem(NONCE_KEY)
    expect(nonce).toMatch(/^[A-Za-z0-9_-]{16,64}$/)
    expect(url).toBe(`https://reader.example.com/transfer?n=${nonce}`)
  })
})
