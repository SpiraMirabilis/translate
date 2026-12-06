import { useCallback, useEffect, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { BookOpen, BookText, Sun, Moon, Sunset, MessageSquarePlus, Rss, Sparkles, Clock, Star, BookMarked, LibraryBig, Flag, Info, ChevronLeft } from 'lucide-react'
import { useReaderPrefs } from '../hooks/useReaderPrefs'
import { useLocalStorage } from '../hooks/useLocalStorage'
import RecommendModal from '../components/RecommendModal'
import ReportErrorModal from '../components/ReportErrorModal'
import { useErrorReportsEnabled } from '../hooks/useErrorReportsEnabled'
import ErrorState from '../components/ErrorState'
import { useUrlModal } from '../hooks/useUrlState'
import { useSite } from '../App'
import { publicApi } from '../services/api'
import { takeInlineJson } from '../lib/inlineData'
import { applyFilters, buildShelves, hasActiveFilters, libraryStats, EMPTY_FILTERS } from '../lib/libraryFilter'
import { LIBRARY_THEME } from '../components/library/theme'
import BookCard from '../components/library/BookCard'
import BookCardSkeleton from '../components/library/BookCardSkeleton'
import BookShelf from '../components/library/BookShelf'
import ContinueReadingCard from '../components/library/ContinueReadingCard'
import LibraryToolbar from '../components/library/LibraryToolbar'
import SiteTransferBanner from '../components/library/SiteTransferBanner'

const SORT_OPTIONS = [
  { id: 'trending',    label: 'Trending' },
  { id: 'popular',     label: 'Most Popular' },
  { id: 'updated',     label: 'Recently Updated' },
  { id: 'newly_added', label: 'Newly Added' },
  { id: 'title',       label: 'Title' },
]

const THEME_TOGGLE = [
  { id: 'light', icon: Sun,    label: 'Light' },
  { id: 'sepia', icon: Sunset, label: 'Sepia' },
  { id: 'dark',  icon: Moon,   label: 'Dark'  },
]

const GRID = 'grid grid-cols-[repeat(auto-fill,minmax(8.5rem,1fr))] sm:grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] gap-x-5 gap-y-8'

// Filters live in the query string so a narrowed view is a shareable link:
// ?q=…&tag=a,b&status=completed&lang=korean. The old single ?tag= deep link
// (from card chips, the book page) still reads correctly.
function readFilters(sp) {
  return {
    q: sp.get('q') || '',
    tags: (sp.get('tag') || '').split(',').map(s => s.trim().toLowerCase()).filter(Boolean),
    status: sp.get('status') || '',
    lang: (sp.get('lang') || '').toLowerCase(),
    // ?view=all collapses the shelves into the one sorted grid. Picking a sort
    // sets it: re-sorting the grid below the shelves is invisible from the top.
    view: sp.get('view') === 'all' ? 'all' : '',
  }
}

export default function Library() {
  const [sort, setSort] = useLocalStorage('library.sort', 'trending')
  const recommendModal = useUrlModal('recommend')
  const reportModal = useUrlModal('report')
  const reportsEnabled = useErrorReportsEnabled()
  const { prefs, setPrefs, theme } = useReaderPrefs()
  const { site_name, public_site_name, library_title, previous_site_url } = useSite()
  const t = LIBRARY_THEME[prefs.theme] || LIBRARY_THEME.dark
  const [searchParams, setSearchParams] = useSearchParams()
  const [progress, setProgress] = useLocalStorage('reader-progress', {})

  const dismissContinue = useCallback((bookId) => {
    setProgress(prev => {
      if (!prev || typeof prev !== 'object') return prev
      const next = { ...prev }
      delete next[bookId]
      delete next[String(bookId)]
      return next
    })
  }, [setProgress])

  const filters = useMemo(() => readFilters(searchParams), [searchParams])
  // Typing and chip toggles replace the history entry; leaving the shelves
  // pushes one, so Back brings them back.
  const updateFilters = useCallback((patch, { push = false } = {}) => {
    setSearchParams(prev => {
      const next = new URLSearchParams(prev)
      const f = { ...readFilters(prev), ...patch }
      f.q ? next.set('q', f.q) : next.delete('q')
      f.tags?.length ? next.set('tag', f.tags.join(',')) : next.delete('tag')
      f.status ? next.set('status', f.status) : next.delete('status')
      f.lang ? next.set('lang', f.lang) : next.delete('lang')
      f.view ? next.set('view', f.view) : next.delete('view')
      return next
    }, { replace: !push })
  }, [setSearchParams])
  const showAll = useCallback((nextSort) => {
    setSort(nextSort)
    if (filters.view !== 'all') updateFilters({ view: 'all' }, { push: true })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [filters.view, setSort, updateFilters])

  // The /library shell carries the default sort's payload inline (see
  // _index_for_library in web/app_factory.py), so the first paint needs no
  // API round trip. Only used when it matches the reader's chosen sort.
  const inline = takeInlineJson('library-data')
  const seeded = inline && inline.data?.sort === sort
  const { data, isPending: loading, error, refetch } = useQuery({
    queryKey: ['public', 'books', sort],
    queryFn: () => publicApi.listBooks(sort),
    ...(seeded ? { initialData: inline.data, initialDataUpdatedAt: inline.at } : {}),
  })
  const books = useMemo(() => data?.books || [], [data])
  const filtering = hasActiveFilters(filters)
  const listView = filtering || filters.view === 'all'
  const filtered = useMemo(() => (filtering ? applyFilters(books, filters) : books), [books, filters, filtering])
  const shelves = useMemo(() => (listView ? null : buildShelves(books, progress)), [books, progress, listView])
  const stats = useMemo(() => libraryStats(books), [books])
  const now = Date.now()

  useEffect(() => {
    document.title = library_title || public_site_name
    return () => { document.title = site_name }
  }, [library_title, public_site_name, site_name])

  const card = (book) => <BookCard key={book.id} book={book} t={t} themeName={prefs.theme} now={now} />

  const recommendCard = (
    <button key="recommend" type="button" onClick={() => recommendModal.open()} className="group block text-left min-w-0 self-start w-full">
      <div className={`aspect-[2/3] rounded-lg overflow-hidden ${t.cardBg} shadow-md group-hover:shadow-xl transition-shadow duration-300 relative border-2 border-dashed ${t.divider}`}>
        <div className="w-full h-full flex flex-col items-center justify-center p-4">
          <MessageSquarePlus size={32} className={`${t.chapters} mb-3 group-hover:scale-110 group-hover:text-indigo-500 transition-all duration-300`} />
          <span className={`text-sm font-medium ${t.author} text-center leading-tight`}>Recommend a Novel</span>
        </div>
      </div>
      <h3 className={`mt-2 font-semibold ${t.title} text-sm leading-tight ${t.titleHover} transition-colors`}>Recommend a Novel</h3>
      <p className={`mt-0.5 text-xs ${t.chapters}`}>Suggest one for translation</p>
    </button>
  )

  // The full grid: the last section under the shelves, or the whole page in
  // list view (where `action` is the way back to the shelves).
  const allBooks = (action) => (
    <section>
      <div className="flex items-baseline justify-between mb-4">
        <h2 className={`flex items-center gap-2 text-base font-semibold ${t.shelfTitle}`}>
          <LibraryBig size={16} className="text-indigo-500" /> All books
          <span className={`text-xs font-normal ${t.shelfMeta}`}>{SORT_OPTIONS.find(o => o.id === sort)?.label}</span>
        </h2>
        {action}
      </div>
      {books.length === 0 ? (
        <div className="text-center py-32">
          <BookText size={48} className="mx-auto mb-4 opacity-30" />
          <p className={`${t.subtitle} text-lg`}>No books available yet</p>
        </div>
      ) : (
        <div className={GRID}>{books.map(card)}{recommendCard}</div>
      )}
    </section>
  )

  return (
    <div className={`min-h-screen ${theme.bg} ${theme.text} transition-colors duration-300`}>
      <a
        href="#library-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-1.5 focus:rounded-md focus:bg-indigo-600 focus:text-white focus:text-sm"
      >
        Skip to main content
      </a>
      <header className={`${t.headerBg} border-b ${t.headerBorder} shadow-sm transition-colors duration-300`}>
        <div className="max-w-6xl mx-auto px-4 sm:px-6 pt-5 pb-4 sm:pt-7 sm:pb-5">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2.5 sm:gap-3">
                <BookOpen size={26} className="text-indigo-500 shrink-0" />
                <h1 className={`text-2xl sm:text-3xl font-bold ${t.title} tracking-tight truncate`}>{public_site_name}</h1>
              </div>
              <p className={`mt-1 ${t.subtitle} text-sm tabular-nums`}>
                {loading ? 'Loading the shelves…' : (
                  <>
                    {stats.books.toLocaleString()} novels · {stats.chapters.toLocaleString()} chapters
                    {stats.updatedThisWeek > 0 && <span className="hidden sm:inline"> · {stats.updatedThisWeek} updated this week</span>}
                  </>
                )}
              </p>
            </div>
            <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
              <a href="/api/public/feed.rss" title="RSS feed of recently translated chapters" aria-label="RSS feed of recently translated chapters"
                 className={`p-2 rounded-md transition-all duration-200 ${t.toggleInactive}`}>
                <Rss size={16} />
              </a>
              <div className={`flex items-center gap-0.5 ${t.toggleBg} rounded-lg p-1 transition-colors duration-300`} role="group" aria-label="Color theme">
                {THEME_TOGGLE.map(({ id, icon: Icon, label }) => (
                  <button key={id} type="button" onClick={() => setPrefs(p => ({ ...p, theme: id }))} title={label} aria-label={`${label} theme`} aria-pressed={prefs.theme === id}
                    className={`p-2 rounded-md transition-all duration-200 ${prefs.theme === id ? t.toggleActive : t.toggleInactive}`}>
                    <Icon size={16} />
                  </button>
                ))}
              </div>
            </div>
          </div>
          <nav aria-label="Library actions" className={`mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-sm ${t.subtitle}`}>
            <button type="button" onClick={() => recommendModal.open()}
              className="inline-flex items-center gap-1.5 hover:text-indigo-500 transition-colors">
              <MessageSquarePlus size={14} /> Recommend a Novel
            </button>
            {reportsEnabled && (
              <button type="button" onClick={() => reportModal.open()}
                className="inline-flex items-center gap-1.5 hover:text-indigo-500 transition-colors">
                <Flag size={14} /> Report an Error
              </button>
            )}
            <Link to="/library/about"
              className="inline-flex items-center gap-1.5 hover:text-indigo-500 transition-colors">
              <Info size={14} /> About Us
            </Link>
          </nav>
        </div>
      </header>

      {/* Sticky toolbar: search, sort, filters */}
      <div className={`sticky top-0 z-20 ${t.headerBg} border-b ${t.headerBorder} backdrop-blur-md transition-colors duration-300`}>
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-3">
          <LibraryToolbar
            books={books} filters={filters} onChange={updateFilters}
            sort={sort} setSort={showAll} sortOptions={SORT_OPTIONS}
            resultCount={filtering ? filtered.length : null} t={t}
          />
        </div>
      </div>

      <main id="library-main" className="max-w-6xl mx-auto px-4 sm:px-6 py-8">
        {!filtering && <SiteTransferBanner previousSiteUrl={previous_site_url} t={t} />}
        {loading ? (
          <div className={GRID}>
            {Array.from({ length: 15 }, (_, i) => <BookCardSkeleton key={i} t={t} />)}
          </div>
        ) : error ? (
          <ErrorState size="page" className={t.title} message="Couldn't load the library"
            detail={error.message || 'The connection may have dropped. Try again.'}
            onRetry={refetch} buttonClassName={t.errorButton} />
        ) : filtering ? (
          filtered.length === 0 ? (
            <div className="text-center py-32">
              <BookText size={48} className="mx-auto mb-4 opacity-30" />
              <p className={`${t.subtitle} text-lg`}>No books match these filters</p>
              <button onClick={() => updateFilters({ ...EMPTY_FILTERS, view: '' })} className="mt-3 text-sm text-indigo-500 hover:underline">Clear filters</button>
            </div>
          ) : (
            <div className={GRID}>{filtered.map(card)}{recommendCard}</div>
          )
        ) : listView ? (
          allBooks(
            <button onClick={() => updateFilters({ view: '' }, { push: true })}
              className={`inline-flex items-center gap-0.5 text-xs ${t.shelfMeta} hover:text-indigo-500 transition-colors`}>
              <ChevronLeft size={12} /> Back to shelves
            </button>
          )
        ) : (
          <>
            {shelves.continue.length > 0 && (
              <BookShelf title="Continue reading" icon={BookMarked} count={shelves.continue.length} t={t}>
                {shelves.continue.map(({ book, chapter }) => (
                  <ContinueReadingCard key={book.id} book={book} chapter={chapter} t={t} themeName={prefs.theme} onDismiss={dismissContinue} />
                ))}
              </BookShelf>
            )}
            {shelves.updated.length > 0 && (
              <BookShelf title="Recently updated" icon={Clock} count={shelves.updated.length} t={t}
                action={{ label: 'Sort by updated', onClick: () => showAll('updated') }}>
                {shelves.updated.map(card)}
              </BookShelf>
            )}
            {shelves.fresh.length > 0 && (
              <BookShelf title="New this month" icon={Sparkles} count={shelves.fresh.length} t={t}
                action={{ label: 'Sort by newest', onClick: () => showAll('newly_added') }}>
                {shelves.fresh.map(card)}
              </BookShelf>
            )}
            {shelves.picks.length > 0 && (
              <BookShelf title="Editor's choice" icon={Star} count={shelves.picks.length} t={t}
                action={{ label: 'See all', onClick: () => {
                  updateFilters({ tags: ["editor's choice"] }, { push: true })
                  window.scrollTo({ top: 0, behavior: 'smooth' })
                } }}>
                {shelves.picks.map(card)}
              </BookShelf>
            )}
            {allBooks()}
          </>
        )}
      </main>

      {recommendModal.isOpen && <RecommendModal onClose={recommendModal.close} theme={t} />}
      {/* No book is open here, so the modal asks which one. */}
      <ReportErrorModal
        open={reportsEnabled && reportModal.isOpen}
        onClose={reportModal.close}
        books={books}
        theme={prefs.theme}
      />
    </div>
  )
}
