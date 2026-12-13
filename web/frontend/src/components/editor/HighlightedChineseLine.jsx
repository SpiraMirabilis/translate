import { memo, useMemo } from 'react'
import { CATEGORY_COLORS } from '../../utils/categories'
import { highlightSegments, applySearchHighlights } from '../../lib/editorHighlights'

// Intersect matches with each entity so even partial or cross-entity hits
// retain the glossary action and the original active match identity.
export default memo(function HighlightedChineseLine({ line, matcher, onEntityClick, searchMatches, activeMatch }) {
  const segments = useMemo(() => highlightSegments(line, matcher), [line, matcher])
  let offset = 0
  return segments.map(({ text, entity }, i) => {
    const start = offset
    offset += text.length
    const clip = m => {
      const col = Math.max(m.col, start)
      return { ...m, col: col - start, length: Math.min(offset, m.col + m.length) - col }
    }
    const matches = searchMatches?.map(clip).filter(m => m.length > 0)
    const content = applySearchHighlights(text, matches, activeMatch && clip(activeMatch))
      .map((part, j) => part.search
        ? <mark key={j} className={part.active ? 'bg-amber-500' : 'bg-amber-300'}>{part.text}</mark>
        : part.text)
    if (!entity) return <span key={i}>{content}</span>
    const colors = CATEGORY_COLORS[entity.category] || CATEGORY_COLORS.characters
    return <span key={i} className="cursor-pointer hover:bg-indigo-400/20"
      title={`${entity.translation} (${entity.category}) — click to edit`}
      style={{ borderBottom: `1px dotted ${colors.border}` }}
      onClick={e => {
        e.stopPropagation()
        if (window.getSelection()?.isCollapsed) onEntityClick(entity)
      }}>{content}</span>
  })
})
