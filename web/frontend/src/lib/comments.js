export const STORAGE_KEY = 't9-commenter-identity'

export function loadIdentity() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed === 'object' && parsed.uuid) return parsed
  } catch { /* ignore */ }
  return null
}

export function saveIdentity(identity) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(identity))
  } catch { /* ignore */ }
}

export function makeUuid() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID()
  }
  // Fallback (RFC 4122 v4) for environments without crypto.randomUUID
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
    const r = (Math.random() * 16) | 0
    const v = c === 'x' ? r : (r & 0x3) | 0x8
    return v.toString(16)
  })
}

export async function commentRequest(method, path, body, uuid, opts = {}) {
  const headers = { 'Content-Type': 'application/json', 'X-Community-Action': '1' }
  if (uuid) headers['X-Commenter-UUID'] = uuid
  const res = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers,
    body: body ? JSON.stringify(body) : undefined,
    cache: opts.cache,           // 'no-store' to bypass the 60s browser cache
  })
  if (!res.ok) {
    let detail
    try { detail = (await res.json()).detail } catch { detail = res.statusText }
    throw new Error(detail || `HTTP ${res.status}`)
  }
  return res.json()
}

export const postLink = (topicId, postId, page = 1) =>
  `/library/discussions/${topicId}${page > 1 ? `?page=${page}` : ''}#post-${postId}`

export const bookForumLink = bookId => `/library/discussions?book_id=${bookId}`

export const categories = { general: 'General', requests: 'Requests', 'site-issues': 'Site Issues' }

export function commentTheme(t) {
  return {
    ...t, cardBg: t.panelSurface, cardBorder: t.panelBorder,
    nameText: t.title, hoverNameText: t.hoverTextPrimary,
    formBg: t.panelSurface, threadBorder: t.panelBorder, modalText: t.title,
  }
}
