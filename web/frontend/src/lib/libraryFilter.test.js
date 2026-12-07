import { describe, it, expect } from 'vitest'
import {
  applyFilters, buildShelves, libraryStats, tagsWithLanguage, filterChips, filterVocab,
  continueReading, hasActiveFilters, sortTags, pickSpotlight, SHELF_LEAD,
} from './libraryFilter'

const NOW = new Date('2026-10-11T12:00:00Z').getTime()
const iso = (hoursAgo) => new Date(NOW - hoursAgo * 3600 * 1000).toISOString()

const books = [
  { id: 1, title: 'Mirror of the Divine Emperor', source_title: '神帝之镜', nu_title: 'Looking Glass of the God-King', author: 'A', description: 'A xianxia saga',
    tags: ['xianxia', 'female protagonist', 'no romance'], status: 'ongoing', source_language: 'zh',
    chapter_count: 1754, created_date: iso(24 * 400), last_chapter_date: iso(3) },
  { id: 2, title: 'Genius Warlock', author: 'B', description: 'Western fantasy',
    tags: ['western fantasy', 'male protagonist'], status: 'completed', source_language: 'ko',
    chapter_count: 369, created_date: iso(24 * 200), last_chapter_date: iso(24 * 90) },
  { id: 3, title: 'New Arrival', author: 'C', description: '',
    tags: ['xianxia', 'male protagonist', "editor's choice"], status: 'ongoing-trial', source_language: 'zh',
    chapter_count: 12, created_date: iso(24 * 3), last_chapter_date: iso(36) },
]
const ids = (list) => list.map(b => b.id)

describe('tagsWithLanguage', () => {
  it('prepends the language tag once', () => {
    expect(tagsWithLanguage(books[1])).toEqual(['korean', 'western fantasy', 'male protagonist'])
    expect(tagsWithLanguage({ tags: ['Korean'], source_language: 'kr' })).toEqual(['Korean'])
    expect(tagsWithLanguage({ tags: ['x'], source_language: null })).toEqual(['x'])
  })
})

describe('applyFilters', () => {
  it('returns everything for empty filters', () => {
    expect(ids(applyFilters(books, {}))).toEqual([1, 2, 3])
    expect(hasActiveFilters({ q: ' ', tags: [], status: '', lang: '' })).toBe(false)
  })
  it('matches every query word across title/author/description/tags, case-insensitively', () => {
    expect(ids(applyFilters(books, { q: 'MIRROR' }))).toEqual([1])
    expect(ids(applyFilters(books, { q: '神帝' }))).toEqual([1])
    expect(ids(applyFilters(books, { q: 'looking glass' }))).toEqual([1])
    expect(ids(applyFilters(books, { q: 'xianxia' }))).toEqual([1, 3])
    expect(ids(applyFilters(books, { q: 'xianxia saga' }))).toEqual([1])
    expect(ids(applyFilters(books, { q: 'nothing here' }))).toEqual([])
  })
  it('requires every selected tag (AND), language tags included', () => {
    expect(ids(applyFilters(books, { tags: ['xianxia'] }))).toEqual([1, 3])
    expect(ids(applyFilters(books, { tags: ['xianxia', 'female protagonist'] }))).toEqual([1])
    expect(ids(applyFilters(books, { tags: ['korean'] }))).toEqual([2])
  })
  it('groups ongoing-trial under ongoing', () => {
    expect(ids(applyFilters(books, { status: 'ongoing' }))).toEqual([1, 3])
    expect(ids(applyFilters(books, { status: 'completed' }))).toEqual([2])
  })
  it('filters by language', () => {
    expect(ids(applyFilters(books, { lang: 'ko' }))).toEqual([])  // lang is the tag, not the code
    expect(ids(applyFilters(books, { lang: 'korean' }))).toEqual([2])
  })
})

describe('filterChips', () => {
  const nu = {
    genres: [{ id: 1, name: 'Xianxia' }, { id: 2, name: 'Fantasy' }, { id: 3, name: 'Smut' }],
    tags: [{ id: 9, name: 'Male Protagonist' }, { id: 10, name: 'Female Protagonist' }, { id: 11, name: 'Cooking' }],
  }
  it('offers NU genres and tags that some book carries, most-carried first', () => {
    const { genres, tags } = filterChips(books, nu)
    expect(genres).toEqual([{ tag: 'xianxia', count: 2 }])
    expect(tags).toEqual([
      { tag: 'male protagonist', count: 2 },
      { tag: 'female protagonist', count: 1 },
      { tag: 'no romance', count: 1 },          // house tag, no NU equivalent
    ])
  })
  it('never offers fandom tags, editor\'s choice or a genre twice', () => {
    const v = filterVocab(nu)
    expect(v.tags).not.toContain("editor's choice")
    expect(v.tags).not.toContain('xianxia')
    expect(v.tags).not.toContain('harry potter')
  })
  it('falls back to tag_vocab.json before the NU list loads', () => {
    const { genres, tags } = filterChips(books, undefined)
    expect(genres).toEqual([{ tag: 'xianxia', count: 2 }, { tag: 'western fantasy', count: 1 }])
    expect(tags.map(c => c.tag)).toContain('no romance')
  })
  it('sortTags follows the vocabulary, unknowns last', () => {
    expect(sortTags(['harry potter', 'male protagonist', 'xianxia'])).toEqual(['xianxia', 'male protagonist', 'harry potter'])
  })
})

describe('shelves', () => {
  it('builds updated / new / picks rows', () => {
    const s = buildShelves(books, {}, NOW)
    expect(ids(s.updated)).toEqual([1, 3])   // within 48h, newest first
    expect(ids(s.fresh)).toEqual([3])        // too few other new books: stays whole
    expect(ids(s.picks)).toEqual([3])        // showcase: never deduped
    expect(s.continue).toEqual([])
  })
  it('New this month skips books already on Continue reading', () => {
    const quiet = { ...books[2], id: 4, last_chapter_date: iso(24 * 10) }
    expect(ids(buildShelves([...books, quiet], {}, NOW).fresh)).toEqual([3, 4])
    expect(ids(buildShelves([...books, quiet], { 3: 1 }, NOW).fresh)).toEqual([4])
  })
  it('New this month drops the books leading Recently updated when enough others remain', () => {
    const fresh = (id, updatedHoursAgo) => ({ id, title: `N${id}`, tags: [], chapter_count: 5,
      created_date: iso(24 * 2), last_chapter_date: iso(updatedHoursAgo) })
    // 10..13 lead Recently updated; 20..23 are new but quiet.
    const leading = [10, 11, 12, 13].map((id, i) => fresh(id, i + 1))
    const quiet = [20, 21, 22, 23].map(id => fresh(id, 24 * 5))
    const s = buildShelves([...leading, ...quiet], {}, NOW)
    expect(ids(s.updated)).toEqual([10, 11, 12, 13])
    expect(ids(s.fresh).sort()).toEqual([20, 21, 22, 23])
    // Only three others: the shelf keeps everything rather than shrinking to a stub.
    expect(buildShelves([...leading, ...quiet.slice(1)], {}, NOW).fresh).toHaveLength(7)
    // A new book past the lead of Recently updated stays on both shelves.
    const many = Array.from({ length: SHELF_LEAD + 1 }, (_, i) => fresh(100 + i, i + 1))
    const out = buildShelves([...many, ...quiet], {}, NOW)
    expect(ids(out.fresh)).toContain(100 + SHELF_LEAD)
    expect(ids(out.fresh)).not.toContain(100)
  })
  it('pickSpotlight is stable within a day, rotates daily, and prefers picks with cover + blurb', () => {
    const picks = [
      { id: 5, cover_image: 'c', description: 'd' },
      { id: 2, cover_image: 'c', description: 'd' },
      { id: 9, cover_image: '', description: 'd' },
    ]
    const day = 24 * 3600 * 1000
    const morning = new Date(2026, 11, 6, 8).getTime()
    const a = pickSpotlight(picks, morning)
    expect(pickSpotlight([...picks].reverse(), morning + 6 * 3600 * 1000)).toBe(a)
    expect([2, 5]).toContain(a.id)
    expect(pickSpotlight(picks, morning + day).id).not.toBe(a.id)
    expect(pickSpotlight([picks[2]], morning).id).toBe(9)
    expect(pickSpotlight([], morning)).toBeNull()
  })
  it('continueReading reads both progress shapes and skips unknown books', () => {
    const progress = { 1: { chapter: 45, scrollRatio: 0.3 }, '2': 10, 99: 5 }
    expect(continueReading(books, progress)).toEqual([
      { book: books[0], chapter: 45 }, { book: books[1], chapter: 10 },
    ])
  })
})

describe('libraryStats', () => {
  it('sums chapters and counts books updated this week', () => {
    expect(libraryStats(books, NOW)).toEqual({ books: 3, chapters: 2135, updatedThisWeek: 2 })
  })
})
