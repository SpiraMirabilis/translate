import { useCallback, useEffect, useMemo, lazy, Suspense } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { BookOpen, BookText, Sun, Moon, Sunset, MessagesSquare, MessageSquarePlus, Rss, Sparkles, Clock, Star, BookMarked, LibraryBig, ChevronLeft } from 'lucide-react'
import { useReaderPrefs } from '../hooks/useReaderPrefs'
import { useLocalStorage } from '../hooks/useLocalStorage'
const RecommendModal = lazy(() => import('../components/RecommendModal'))
const ReportErrorModal = lazy(() => import('../components/ReportErrorModal'))
import { useErrorReportsEnabled } from '../hooks/useErrorReportsEnabled'
import ErrorState from '../components/ErrorState'
import { useUrlModal } from '../hooks/useUrlState'
import { useSite } from '../App'
import { publicApi } from '../services/api'
import { takeInlineJson } from '../lib/inlineData'
import { applyFilters, buildShelves, hasActiveFilters, libraryStats, pickSpotlight, progressChapter, EMPTY_FILTERS } from '../lib/libraryFilter'
import { LIBRARY_THEME } from '../components/library/theme'
import BookCard from '../components/library/BookCard'
import BookCardSkeleton from '../components/library/BookCardSkeleton'
import BookShelf from '../components/library/BookShelf'
import ContinueReadingCard from '../components/library/ContinueReadingCard'
import LibraryToolbar from '../components/library/LibraryToolbar'
import SiteTransferBanner from '../components/library/SiteTransferBanner'
import Spotlight from '../components/library/Spotlight'
import PublicFooter from '../components/library/PublicFooter'
import { CARD_TITLE } from '../components/library/BookCard'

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
  const spotlight = useMemo(() => (shelves ? pickSpotlight(shelves.picks) : null), [shelves])
  const spotlightChapter = spotlight ? progressChapter(progress?.[spotlight.id] ?? progress?.[String(spotlight.id)]) : null
  const now = Date.now()

  useEffect(() => {
    document.title = library_title || public_site_name
    return () => { document.title = site_name }
  }, [library_title, public_site_name, site_name])

  const card = (book) => <BookCard key={book.id} book={book} t={t} themeName={prefs.theme} now={now} />

  const recommendCard = (
    <button key="recommend" type="button" onClick={() => recommendModal.open()} className="group block text-left min-w-0 self-start w-full">
      <div className={`aspect-[2/3] rounded-md border border-dashed ${t.divider} flex flex-col items-center justify-center p-4 transition-colors group-hover:border-indigo-400`}>
        <MessageSquarePlus size={28} className={`${t.chapters} group-hover:text-indigo-500 transition-colors`} />
      </div>
      <h3 className={`${CARD_TITLE} ${t.title} ${t.titleHover} transition-colors`}>Recommend a novel</h3>
      <p className={`mt-0.5 text-xs ${t.chapters}`}>Suggest one for translation</p>
    </button>
  )

  // The full grid: the last section under the shelves, or the whole page in
  // list view (where `action` is the way back to the shelves).
  const allBooks = (action) => (
    <section>
      <div className="flex items-baseline justify-between mb-4">
        <h2 className={`flex items-center gap-2 font-serif text-lg font-semibold ${t.shelfTitle}`}>
          <LibraryBig size={16} className={t.accentText} /> All books
          <span className={`font-sans text-xs font-normal ${t.shelfMeta}`}>{SORT_OPTIONS.find(o => o.id === sort)?.label}</span>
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
      <header className={`${t.headerBg} transition-colors duration-300`}>
        <div className="max-w-6xl mx-auto px-4 sm:px-6 pt-4 pb-1 sm:pt-5 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <BookOpen size={24} className={`${t.accentText} shrink-0`} />
            <h1 className={`font-serif text-2xl sm:text-[1.75rem] font-semibold ${t.title} tracking-tight truncate`}>{public_site_name}</h1>
          </div>
          <div className="flex items-center gap-1 sm:gap-2 shrink-0">
            <nav aria-label="Library actions" className={`hidden sm:flex items-center gap-5 mr-3 text-sm ${t.subtitle}`}>
              <button type="button" onClick={() => recommendModal.open()} className="hover:text-indigo-500 transition-colors">Recommend a novel</button>
              <Link to="/library/discussions" className="hover:text-indigo-500 transition-colors">Discussion</Link>
              <Link to="/library/about" className="hover:text-indigo-500 transition-colors">About</Link>
            </nav>
            <Link to="/library/discussions" aria-label="Discussion" className={`sm:hidden p-2 ${t.toggleInactive}`}><MessagesSquare size={17} /></Link>
            <a href="/api/public/feed.rss" title="RSS feed of recently translated chapters" aria-label="RSS feed of recently translated chapters"
               className={`p-2 rounded-md transition-colors ${t.toggleInactive}`}>
              <Rss size={16} />
            </a>
            <div className={`flex items-center gap-0.5 ${t.toggleBg} rounded-lg p-1 transition-colors duration-300`} role="group" aria-label="Color theme">
              {THEME_TOGGLE.map(({ id, icon: Icon, label }) => (
                <button key={id} type="button" onClick={() => setPrefs(p => ({ ...p, theme: id }))} title={label} aria-label={`${label} theme`} aria-pressed={prefs.theme === id}
                  className={`p-1.5 rounded-md transition-colors duration-200 ${prefs.theme === id ? t.toggleActive : t.toggleInactive}`}>
                  <Icon size={15} />
                </button>
              ))}
            </div>
          </div>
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

      <main id="library-main" className="max-w-6xl mx-auto px-4 sm:px-6 pt-6 pb-10">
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
              <BookShelf title="Continue reading" icon={BookMarked} t={t}>
                {shelves.continue.map(({ book, chapter }) => (
                  <ContinueReadingCard key={book.id} book={book} chapter={chapter} t={t} themeName={prefs.theme} onDismiss={dismissContinue} />
                ))}
              </BookShelf>
            )}
            <Spotlight book={spotlight} chapter={spotlightChapter} t={t} themeName={prefs.theme} />
            {shelves.updated.length > 0 && (
              <BookShelf title="Recently updated" icon={Clock} t={t}
                action={{ label: 'See all', onClick: () => showAll('updated') }}>
                {shelves.updated.map(card)}
              </BookShelf>
            )}
            {shelves.fresh.length > 0 && (
              <BookShelf title="New this month" icon={Sparkles} t={t}
                action={{ label: 'See all', onClick: () => showAll('newly_added') }}>
                {shelves.fresh.map(card)}
              </BookShelf>
            )}
            {shelves.picks.length > 0 && (
              <BookShelf title="Editor's choice" icon={Star} t={t}
                action={{ label: 'See all', onClick: () => {
                  updateFilters({ tags: ["editor's choice"] }, { push: true })
                  window.scrollTo({ top: 0, behavior: 'smooth' })
                } }}>
                {shelves.picks.map(card)}
              </BookShelf>
            )}
            {allBooks()}
            <p className={`mt-10 text-center text-xs tabular-nums ${t.shelfMeta}`}>
              {stats.books.toLocaleString()} novels · {stats.chapters.toLocaleString()} chapters
              {stats.updatedThisWeek > 0 && <> · {stats.updatedThisWeek} updated this week</>}
            </p>
          </>
        )}
      </main>

      <PublicFooter t={t} siteName={public_site_name} onRecommend={() => recommendModal.open()}
        onReport={reportsEnabled ? () => reportModal.open() : undefined} />

      {recommendModal.isOpen && (
        <Suspense fallback={null}>
          <RecommendModal onClose={recommendModal.close} theme={t} />
        </Suspense>
      )}
      {/* No book is open here, so the modal asks which one. */}
      {reportsEnabled && reportModal.isOpen && (
        <Suspense fallback={null}>
          <ReportErrorModal
            open
            onClose={reportModal.close}
            books={books}
            theme={prefs.theme}
          />
        </Suspense>
      )}
    </div>
  )
}
