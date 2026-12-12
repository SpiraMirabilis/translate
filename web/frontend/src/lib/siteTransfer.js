// New-domain half of the reader-state handoff after a domain move.
//
// localStorage belongs to one origin, so reading progress, reader prefs, the
// Library sort and the commenter identity stay behind on the old domain. The
// Library's SiteTransferBanner sends a reader to
// <previous_site_url>/transfer?n=<nonce> (web/services/site_transfer.py),
// which reads those keys there and comes back to "/#t9-transfer=<nonce>.<data>".
// consumeTransferFragment() runs in main.jsx before React renders, so every
// useLocalStorage() initialiser already sees the merged values.
//
// ⚠️ The nonce is the safety: a payload is applied only if its nonce is the one
// startTransfer() minted in this browser. Without it, anyone could link
// "https://<site>/#t9-transfer=…" and plant a commenter identity or prefs.

// Mirrored in web/services/site_transfer.py (TRANSFER_KEYS).
export const TRANSFER_KEYS = ['reader-progress', 'reader-bookmarks', 'reader-prefs', 'library.sort', 't9-commenter-identity']
export const STATE_KEY = 'site-transfer'           // 'done' | 'dismissed'
export const NONCE_KEY = 'site-transfer-nonce'
const FRAGMENT = '#t9-transfer='
const MAX_PAYLOAD = 512 * 1024

let lastResult = null

/** What the last consumeTransferFragment() did, for the banner to report. */
export function transferResult() {
  return lastResult
}

function parseJson(raw) {
  try { return JSON.parse(raw) } catch { return undefined }
}

function isPlainObject(v) {
  return !!v && typeof v === 'object' && !Array.isArray(v)
}

function decodeBase64Url(data) {
  const b64 = data.replace(/-/g, '+').replace(/_/g, '/')
  const bin = atob(b64 + '='.repeat((4 - (b64.length % 4)) % 4))
  const bytes = Uint8Array.from(bin, c => c.charCodeAt(0))
  return new TextDecoder().decode(bytes)
}

/**
 * Merge transferred items into storage. Nothing already here is overwritten:
 * a book this browser already has progress for keeps it, and every other key
 * is written only if absent. Returns the number of books whose progress came over.
 */
export function mergeItems(items, storage) {
  let books = 0
  for (const key of TRANSFER_KEYS) {
    const incoming = items[key]
    if (typeof incoming !== 'string' || parseJson(incoming) === undefined) continue
    const existing = storage.getItem(key)
    if (key === 'reader-progress' || key === 'reader-bookmarks') {
      const theirs = parseJson(incoming)
      if (!isPlainObject(theirs)) continue
      const ours = existing !== null ? parseJson(existing) : {}
      const base = isPlainObject(ours) ? ours : {}
      const merged = { ...base }
      for (const [bookId, entry] of Object.entries(theirs)) {
        if (!(bookId in base)) {
          merged[bookId] = entry
          if (key === 'reader-progress') books++
        }
      }
      storage.setItem(key, JSON.stringify(merged))
    } else if (existing === null) {
      storage.setItem(key, incoming)
    }
  }
  return books
}

/**
 * Apply a "#t9-transfer=" fragment if present, then strip it from the URL.
 * Returns {status: 'done', books} | {status: 'empty'} | {status: 'rejected'} | null.
 */
export function consumeTransferFragment(
  loc = window.location, storage = window.localStorage, history = window.history,
) {
  // Read the fragment BEFORE stripping it: window.location is live, so after
  // replaceState its hash is already "" (the first release lost every transfer
  // this way).
  const hash = loc.hash
  if (!hash.startsWith(FRAGMENT)) return null
  history.replaceState(history.state, '', loc.pathname + loc.search)
  const body = hash.slice(FRAGMENT.length)
  const dot = body.indexOf('.')
  const nonce = dot >= 0 ? body.slice(0, dot) : ''
  const data = dot >= 0 ? body.slice(dot + 1) : ''
  let result
  try {
    const expected = storage.getItem(NONCE_KEY)
    if (!nonce || !expected || nonce !== expected) {
      result = { status: 'rejected' }
    } else {
      storage.removeItem(NONCE_KEY)
      storage.setItem(STATE_KEY, 'done')
      if (!data) {
        result = { status: 'empty' }
      } else {
        if (data.length > MAX_PAYLOAD) throw new Error('payload too large')
        const payload = JSON.parse(decodeBase64Url(data))
        if (!isPlainObject(payload) || payload.v !== 1 || !isPlainObject(payload.items)) {
          throw new Error('bad payload')
        }
        result = { status: 'done', books: mergeItems(payload.items, storage) }
      }
    }
  } catch {
    result = { status: 'rejected' }
  }
  lastResult = result
  return result
}

function mintNonce() {
  const bytes = new Uint8Array(18)
  crypto.getRandomValues(bytes)
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

/** The old domain's /transfer URL, with a fresh nonce remembered here. */
export function startTransfer(previousSiteUrl, storage = window.localStorage) {
  const nonce = mintNonce()
  storage.setItem(NONCE_KEY, nonce)
  return `${previousSiteUrl.replace(/\/+$/, '')}/transfer?n=${encodeURIComponent(nonce)}`
}
