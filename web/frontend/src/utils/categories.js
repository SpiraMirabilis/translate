export const DEFAULT_CATEGORIES = [
  'characters', 'places', 'organizations', 'abilities',
  'titles', 'equipment', 'creatures'
]

// Categories that are gender-tracked by default when a book exposes no explicit
// per-category attribute map (mirrors backend DEFAULT_GENDERED_CATEGORIES).
export const DEFAULT_GENDERED_CATEGORIES = ['characters']

/**
 * Whether a category is gender-tracked, given a book's category-attributes map
 * (as returned by GET /api/books/{id}/categories — { category: [attrs] }).
 * Falls back to the "characters" default when no attribute map is available.
 */
export function isGenderedCategory(category, attributes) {
  if (!category) return false
  if (attributes && Object.prototype.hasOwnProperty.call(attributes, category)) {
    return (attributes[category] || []).includes('gender')
  }
  return DEFAULT_GENDERED_CATEGORIES.includes(category)
}

// rgba-based colors for entity highlighting overlays (used in ChapterEditor, Reader)
export const CATEGORY_COLORS = {
  characters:    { bg: 'rgba(99,102,241,0.28)',  border: 'rgba(99,102,241,0.6)' },   // indigo
  places:        { bg: 'rgba(34,197,94,0.28)',   border: 'rgba(34,197,94,0.6)' },    // green
  organizations: { bg: 'rgba(249,115,22,0.28)',  border: 'rgba(249,115,22,0.6)' },   // orange
  abilities:     { bg: 'rgba(168,85,247,0.28)',  border: 'rgba(168,85,247,0.6)' },   // purple
  titles:        { bg: 'rgba(236,72,153,0.28)',  border: 'rgba(236,72,153,0.6)' },   // pink
  equipment:     { bg: 'rgba(234,179,8,0.28)',   border: 'rgba(234,179,8,0.6)' },    // yellow
  creatures:     { bg: 'rgba(6,182,212,0.28)',   border: 'rgba(6,182,212,0.6)' },    // cyan
}

const DEFAULT_COLORS = {
  characters:    'badge-indigo',
  places:        'badge-emerald',
  organizations: 'badge-amber',
  abilities:     'badge-rose',
  titles:        'badge-slate',
  equipment:     'badge-slate',
  creatures:     'badge-indigo',
}

// HSL hues spread across the spectrum for dynamic categories
const DYNAMIC_HUES = [270, 190, 25, 330, 90, 160, 350, 210, 50, 130, 290, 10]

function hashString(str) {
  let hash = 0
  for (let i = 0; i < str.length; i++)
    hash = ((hash << 5) >>> 0) - hash + str.charCodeAt(i) >>> 0
  return hash
}

const LIGHT_COLORS = {
  characters:    'bg-indigo-100 text-indigo-800',
  places:        'bg-emerald-100 text-emerald-800',
  organizations: 'bg-amber-100 text-amber-900',
  abilities:     'bg-rose-100 text-rose-800',
  titles:        'bg-stone-200 text-stone-800',
  equipment:     'bg-stone-200 text-stone-800',
  creatures:     'bg-indigo-100 text-indigo-800',
}

/**
 * Returns badge styling for a category.
 * - For default categories: { className: 'badge badge-indigo' } (dark) or soft tinted classes (light/sepia)
 * - For dynamic categories: { className: 'badge', style: { backgroundColor, color } }
 */
export function getCatBadge(category, theme = 'dark') {
  const isLight = theme === 'light' || theme === 'sepia'
  if (DEFAULT_COLORS[category]) {
    return {
      className: isLight ? `badge ${LIGHT_COLORS[category]}` : `badge ${DEFAULT_COLORS[category]}`,
    }
  }
  const hue = DYNAMIC_HUES[hashString(category) % DYNAMIC_HUES.length]
  return {
    className: 'badge',
    style: isLight
      ? { backgroundColor: `hsl(${hue} 55% 88%)`, color: `hsl(${hue} 55% 24%)` }
      : { backgroundColor: `hsl(${hue} 50% 20%)`, color: `hsl(${hue} 60% 70%)` },
  }
}

/**
 * Spread helper: returns { className, style? } props for a badge element.
 * Usage: <span {...catBadgeProps(cat, 'extra classes')}>{cat}</span>
 */
export function catBadgeProps(category, extraClass = '') {
  const b = getCatBadge(category)
  return {
    className: [b.className, extraClass].filter(Boolean).join(' '),
    ...(b.style ? { style: b.style } : {}),
  }
}
