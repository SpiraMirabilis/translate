import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Search, X, SlidersHorizontal, ChevronDown } from 'lucide-react'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import { publicApi } from '../../services/api'
import { filterChips, languageChips, hasActiveFilters } from '../../lib/libraryFilter'

const STATUS_OPTIONS = [
  { id: '',          label: 'All' },
  { id: 'ongoing',   label: 'Ongoing' },
  { id: 'completed', label: 'Completed' },
  { id: 'hiatus',    label: 'Hiatus' },
]

const PROTAGONIST = [
  { tag: 'female protagonist', label: '♀ Female MC' },
  { tag: 'male protagonist',   label: '♂ Male MC' },
]
const PROTAGONIST_SET = new Set(PROTAGONIST.map(p => p.tag))

// The toolbar is sticky, so its always-visible chip row is one line: only the
// most-carried genres sit there (selected ones are promoted), the rest move
// into the Filters panel. Tags shown there before "Show all" likewise.
const GENRE_PREVIEW = 8
const TAG_PREVIEW = 30

function Chip({ active, onClick, t, children, count }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`inline-flex shrink-0 items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium border transition-colors whitespace-nowrap ${active ? t.chipActive : t.chip}`}
    >
      {children}
      {count != null && !active && <span className={`${t.chipCount} tabular-nums`}>{count}</span>}
    </button>
  )
}

// Search + sort + filter chips. Filters are owned by the page (URL state);
// this component only renders them and reports changes. The search box is
// debounced locally so typing never thrashes the URL.
export default function LibraryToolbar({ books, filters, onChange, sort, setSort, sortOptions, resultCount, t }) {
  const [q, setQ] = useState(filters.q || '')
  const debouncedQ = useDebouncedValue(q, 200)
  const inputRef = useRef(null)
  const toolbarRef = useRef(null)
  const [more, setMore] = useState(false)
  const [tagQuery, setTagQuery] = useState('')
  const [allTags, setAllTags] = useState(false)

  // Close the "More" filter drawer on Escape or outside click.
  useEffect(() => {
    if (!more) return
    const onDown = (e) => {
      if (toolbarRef.current && !toolbarRef.current.contains(e.target)) setMore(false)
    }
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setMore(false)
      }
    }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [more])

  // NovelUpdates' genres + tags drive the chips; only the ones some book
  // carries are offered. A 404 (vocabulary not fetched yet) falls back to
  // tag_vocab.json inside filterChips.
  const { data: nuVocab } = useQuery({
    queryKey: ['public', 'nu-tags'],
    queryFn: publicApi.getNuTags,
    staleTime: 60 * 60 * 1000,
    retry: false,
  })
  const chips = useMemo(() => filterChips(books, nuVocab), [books, nuVocab])

  // Local → URL, and URL → local (back button, "Clear all").
  useEffect(() => { if (debouncedQ !== (filters.q || '')) onChange({ q: debouncedQ }) }, [debouncedQ]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if ((filters.q || '') !== q) setQ(filters.q || '') }, [filters.q]) // eslint-disable-line react-hooks/exhaustive-deps

  // "/" focuses the search box from anywhere on the page (unless a dialog or input is active).
  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return
      if (document.querySelector('[role="dialog"]')) return
      const el = document.activeElement
      const tag = el?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el?.isContentEditable) return
      e.preventDefault()
      inputRef.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const selected = new Set((filters.tags || []).map(s => s.toLowerCase()))
  const toggleTag = (tag) => {
    const next = new Set(selected)
    next.has(tag) ? next.delete(tag) : next.add(tag)
    onChange({ tags: [...next] })
  }
  const active = hasActiveFilters(filters)
  const langs = languageChips(books)
  const topGenres = chips.genres.filter((c, i) => i < GENRE_PREVIEW || selected.has(c.tag))
  const moreGenres = chips.genres.filter(c => !topGenres.includes(c))
  // Protagonist tags have dedicated top-level chips — don't duplicate them in "More".
  const drawerTags = chips.tags.filter(c => !PROTAGONIST_SET.has(c.tag))
  const visibleTopTags = new Set([
    ...PROTAGONIST_SET,
    ...topGenres.map(c => c.tag),
  ])
  // Selected tags not represented on the visible top bar (e.g. "editor's choice"
  // or deep-linked custom/drawer tags) get dismissible active chips so the user
  // can always see and clear what is filtering the catalog.
  const extraSelectedTags = [...selected].filter(tag => !visibleTopTags.has(tag))
  const moreCount = drawerTags.filter(c => selected.has(c.tag)).length + (filters.lang ? 1 : 0)
  const tq = tagQuery.trim().toLowerCase()
  const matchingTags = tq ? drawerTags.filter(c => c.tag.includes(tq)) : drawerTags
  const shownTags = tq || allTags
    ? matchingTags
    : matchingTags.filter((c, i) => i < TAG_PREVIEW || selected.has(c.tag))

  const clearAll = () => {
    setQ('')
    onChange({ q: '', tags: [], status: '', lang: '', view: '' })
  }

  return (
    <div ref={toolbarRef} className="space-y-2.5">
      <div className="flex items-center gap-2">
        <label className={`flex-1 min-w-0 flex items-center gap-2 px-3 h-9 rounded-lg border ${t.searchBg} ${t.searchBorder} transition-colors`}>
          <Search size={15} className="opacity-60 shrink-0" />
          <input
            ref={inputRef}
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search titles, authors, tags…"
            title="Searches the title, the original and NovelUpdates titles, the author and tags"
            aria-label="Search books"
            className={`flex-1 min-w-0 bg-transparent text-sm outline-none ${t.searchText}`}
          />
          {q ? (
            <button type="button" onClick={() => setQ('')} aria-label="Clear search" className="opacity-60 hover:opacity-100"><X size={14} /></button>
          ) : (
            <kbd className={`hidden sm:inline text-[10px] px-1.5 py-0.5 rounded border ${t.divider} opacity-60`}>/</kbd>
          )}
        </label>
        <select
          value={sort}
          onChange={(e) => setSort(e.target.value)}
          aria-label="Sort books"
          className={`h-9 w-[7.5rem] sm:w-40 shrink-0 text-sm rounded-lg px-2.5 border focus:outline-none focus:ring-2 focus:ring-indigo-400 ${t.selectBg || `${t.toggleBg} ${t.title}`}`}
        >
          {sortOptions.map(opt => <option key={opt.id} value={opt.id}>{opt.label}</option>)}
        </select>
        <button type="button" onClick={() => setMore(m => !m)} aria-expanded={more}
          aria-label={`Filters${moreCount ? ` (${moreCount} active)` : ''}`}
          className={`inline-flex shrink-0 items-center gap-1.5 h-9 px-2.5 sm:px-3 rounded-lg text-sm font-medium border transition-colors whitespace-nowrap ${moreCount ? t.chipActive : t.selectBg}`}>
          <SlidersHorizontal size={14} />
          <span className="hidden sm:inline">Filters</span>
          {moreCount > 0 && <span className="tabular-nums">{moreCount}</span>}
          <ChevronDown size={13} className={`hidden sm:block transition-transform ${more ? 'rotate-180' : ''}`} />
        </button>
      </div>

      {/* One line at every width: it scrolls sideways rather than wrapping, so
          the sticky bar keeps its height. */}
      <div className="flex items-center gap-3">
        <div className="relative flex-1 min-w-0 -mx-4 sm:mx-0">
          <div className="flex items-center gap-1.5 flex-nowrap overflow-x-auto px-4 sm:px-0 pr-8 sm:pr-8 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <div className={`inline-flex shrink-0 rounded-full p-0.5 ${t.toggleBg}`} role="group" aria-label="Status">
              {STATUS_OPTIONS.map(s => (
                <button key={s.id} type="button" onClick={() => onChange({ status: s.id })} aria-pressed={filters.status === s.id}
                  className={`px-2.5 py-0.5 rounded-full text-xs font-medium transition-colors ${filters.status === s.id ? t.toggleActive : t.toggleInactive}`}>
                  {s.label}
                </button>
              ))}
            </div>
            <span className={`w-px h-5 mx-0.5 shrink-0 ${t.toggleBg}`} />
            {PROTAGONIST.map(p => (
              <Chip key={p.tag} t={t} active={selected.has(p.tag)} onClick={() => toggleTag(p.tag)}>{p.label}</Chip>
            ))}
            <span className={`w-px h-5 mx-0.5 shrink-0 ${t.toggleBg}`} />
            {topGenres.map(c => (
              <Chip key={c.tag} t={t} active={selected.has(c.tag)} onClick={() => toggleTag(c.tag)}>{c.tag}</Chip>
            ))}
            {extraSelectedTags.map(tag => (
              <Chip key={`sel:${tag}`} t={t} active onClick={() => toggleTag(tag)}>
                {tag} <X size={11} />
              </Chip>
            ))}
          </div>
          {/* Right-edge scroll cue */}
          <div aria-hidden="true" className={`pointer-events-none absolute inset-y-0 right-0 w-8 bg-gradient-to-l ${t.shelfFade} to-transparent`} />
        </div>
        {active && (
          <button type="button" onClick={clearAll}
            className={`hidden sm:inline-flex shrink-0 items-center gap-1 text-xs font-medium whitespace-nowrap ${t.toggleInactive}`}>
            <X size={12} /> Clear all{resultCount != null && <span className="opacity-80">· {resultCount} book{resultCount === 1 ? '' : 's'}</span>}
          </button>
        )}
      </div>

      {/* Always-visible active-filter summary bar on mobile so Clear All never scrolls out of sight */}
      {active && (
        <div className="flex sm:hidden items-center justify-between text-xs pt-0.5">
          <span className={t.shelfMeta}>
            {resultCount != null ? `${resultCount} book${resultCount === 1 ? '' : 's'} shown` : 'Filters active'}
          </span>
          <button type="button" onClick={clearAll}
            className={`inline-flex items-center gap-1 font-medium ${t.link}`}>
            <X size={12} /> Clear all
          </button>
        </div>
      )}

      {more && (
        <div className={`grid gap-2 pt-2 border-t ${t.divider} max-h-[40vh] overflow-y-auto overscroll-contain`}>
          {moreGenres.length > 0 && (
            <div className="flex items-baseline gap-2">
              <span className={`text-[11px] uppercase tracking-wide w-16 shrink-0 ${t.chipCount}`}>Genres</span>
              <div className="flex-1 min-w-0 flex items-baseline gap-1.5 flex-wrap">
                {moreGenres.map(c => (
                  <Chip key={c.tag} t={t} count={c.count} active={selected.has(c.tag)} onClick={() => toggleTag(c.tag)}>{c.tag}</Chip>
                ))}
              </div>
            </div>
          )}
          {drawerTags.length > 0 && (
            <div className="flex items-baseline gap-2">
              <span className={`text-[11px] uppercase tracking-wide w-16 shrink-0 ${t.chipCount}`}>Tags</span>
              <div className="flex-1 min-w-0 space-y-2">
                {drawerTags.length > TAG_PREVIEW && (
                  <label className={`flex items-center gap-1.5 px-2 h-7 max-w-xs rounded-md border ${t.searchBg} ${t.searchBorder}`}>
                    <Search size={12} className="opacity-50 shrink-0" />
                    <input
                      type="search"
                      value={tagQuery}
                      onChange={(e) => setTagQuery(e.target.value)}
                      placeholder={`Find a tag (${drawerTags.length})…`}
                      aria-label="Find a tag"
                      className={`flex-1 min-w-0 bg-transparent text-xs outline-none ${t.searchText}`}
                    />
                  </label>
                )}
                <div className="flex items-baseline gap-1.5 flex-wrap">
                  {shownTags.map(c => (
                    <Chip key={c.tag} t={t} count={c.count} active={selected.has(c.tag)} onClick={() => toggleTag(c.tag)}>{c.tag}</Chip>
                  ))}
                  {tq && !matchingTags.length && <span className={`text-xs ${t.chipCount}`}>No tag matches “{tagQuery.trim()}”.</span>}
                  {!tq && matchingTags.length > shownTags.length && (
                    <button type="button" onClick={() => setAllTags(true)} className={`text-xs underline ${t.toggleInactive}`}>
                      Show all {matchingTags.length}
                    </button>
                  )}
                  {!tq && allTags && matchingTags.length > TAG_PREVIEW && (
                    <button type="button" onClick={() => setAllTags(false)} className={`text-xs underline ${t.toggleInactive}`}>
                      Show fewer
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}
          {langs.length > 1 && (
            <div className="flex items-baseline gap-2 flex-wrap">
              <span className={`text-[11px] uppercase tracking-wide w-16 shrink-0 ${t.chipCount}`}>Language</span>
              {langs.map(c => (
                <Chip key={c.tag} t={t} count={c.count} active={filters.lang === c.tag}
                  onClick={() => onChange({ lang: filters.lang === c.tag ? '' : c.tag })}>{c.tag}</Chip>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
