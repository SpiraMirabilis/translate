export function resolveChapter(entry, chapters) {
  const number = typeof entry === 'number' ? entry : entry?.chapter
  if (entry?.chapterId && chapters.some((c) => c.id != null)) {
    return chapters.find((c) => c.id === entry.chapterId)?.chapter
  }
  return chapters.find((c) => c.chapter === number)?.chapter
}

function paragraphs(body) {
  return [...(body?.querySelectorAll('p,li,blockquote,h1,h2,h3,h4,td,th') || [])]
}

function normalize(text) {
  return text
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]/gu, '')
    .slice(0, 96)
}

export function capturePosition(container, body, chapter, chapterId) {
  const max = container.scrollHeight - container.clientHeight
  const scrollRatio = max > 0 ? Math.min(1, Math.max(0, container.scrollTop / max)) : 0
  const position = { chapter, chapterId, scrollRatio }
  if (scrollRatio === 0) return position
  const top = container.getBoundingClientRect().top + 64
  const nodes = paragraphs(body)
  const index = nodes.findIndex((node) => node.getBoundingClientRect().bottom > top)
  if (index >= 0) {
    const rect = nodes[index].getBoundingClientRect()
    const text = nodes[index].textContent.trim().slice(0, 140)
    if (text) position.anchor = { index, text, offset: (top - rect.top) / Math.max(1, rect.height) }
  }
  return position
}

export function findParagraph(nodes, anchor) {
  const key = normalize(anchor.text)
  if (!key) return null
  // Prefer an exact match, then a surviving start or end after a small edit.
  let best = null
  let score = Infinity
  nodes.forEach((node, i) => {
    const candidate = normalize(node.textContent)
    const near = key.length >= 32 && (candidate.startsWith(key.slice(0, 24)) || candidate.includes(key.slice(-24)))
    const distance = Math.abs(i - anchor.index) + (candidate === key ? 0 : near ? nodes.length : Infinity)
    if (distance < score) {
      best = node
      score = distance
    }
  })
  return best
}

export function restorePosition(container, body, position) {
  if (!container) return
  const target = position.anchor && findParagraph(paragraphs(body), position.anchor)
  if (target) {
    const rect = target.getBoundingClientRect()
    container.scrollTop +=
      rect.top - container.getBoundingClientRect().top - 64 + position.anchor.offset * rect.height
  } else {
    container.scrollTop = (position.scrollRatio || 0) * (container.scrollHeight - container.clientHeight)
  }
}

export function readBackup(raw) {
  const invalid = () => {
    throw new Error('Choose a valid T9 reading backup.')
  }
  const file = JSON.parse(raw)
  if (file?.version !== 1) invalid()
  function clean(item) {
    const { chapter, chapterId, scrollRatio = 0, anchor } = typeof item === 'number' ? { chapter: item } : item
    if (
      !Number.isSafeInteger(chapter) ||
      (chapterId != null && !Number.isSafeInteger(chapterId)) ||
      !Number.isFinite(scrollRatio) ||
      scrollRatio < 0 ||
      scrollRatio > 1
    )
      invalid()
    const out = { chapter, chapterId, scrollRatio }
    if (anchor) {
      const { text, index, offset } = anchor
      if (
        typeof text !== 'string' ||
        text.length > 140 ||
        !Number.isSafeInteger(index) ||
        !Number.isFinite(offset) ||
        Math.abs(offset) > 1000
      )
        invalid()
      out.anchor = { text, index, offset }
    }
    return out
  }
  function map(entries, bookmarks) {
    if (!entries || typeof entries !== 'object' || Array.isArray(entries)) invalid()
    return Object.fromEntries(
      Object.entries(entries).map(([id, item]) => {
        if (!/^\d+$/.test(id)) invalid()
        return [id, bookmarks ? item.map(clean) : clean(item)]
      }),
    )
  }
  return { progress: map(file.progress, false), bookmarks: map(file.bookmarks, true) }
}
