import { resolveChapter } from '../lib/readerAnchors'
import { useState, useEffect, useMemo, lazy, Suspense } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useParams, Link, useNavigate } from 'react-router-dom'
import { BookOpen, Loader2, ArrowLeft, Download, ChevronRight, Sun, Moon, Sunset, BookText, Rss, MessageCircle, MessagesSquare, X, Flag, ArrowUpDown, Search } from 'lucide-react'
import { useReaderPrefs } from '../hooks/useReaderPrefs'
import { useErrorReportsEnabled } from '../hooks/useErrorReportsEnabled'
import { useLocalStorage } from '../hooks/useLocalStorage'
import { useBookFeedLink } from '../hooks/useBookFeedLink'
import { useUrlModal } from '../hooks/useUrlState'
import { useSite } from '../App'
import { publicApi } from '../services/api'
const ReaderComments = lazy(() => import('../components/ReaderComments'))
const ReportErrorModal = lazy(() => import('../components/ReportErrorModal'))
import ErrorState from '../components/ErrorState'
import PublicFooter from '../components/library/PublicFooter'
import BookCover from '../components/library/BookCover'
import { getPublicTheme, statusChipClass } from '../components/library/theme'
import { bookForumLink } from '../lib/comments'
import { loadIdentity } from '../components/CommentForm'
import TagChips from '../components/TagChips'
import ProtagonistBadge from '../components/ProtagonistBadge'
import { libraryHome } from '../lib/libraryHome'
import { takeInlineJson } from '../lib/inlineData'

// Sentinel chapter_number for book-level discussions. Translated novels
// don't have a real "chapter 0" (prologues are conventionally Chapter 1
// with a Prologue title), so we overload it as the book-page target.
const BOOK_DISCUSSION_CH = 0

const THEME_TOGGLE = [
  { id: 'light', icon: Sun,    label: 'Light' },
  { id: 'sepia', icon: Sunset, label: 'Sepia' },
  { id: 'dark',  icon: Moon,   label: 'Dark'  },
]

const INITIAL_CHAPTERS = 50

export default function BookDetail() {
  const { bookId } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [showAll, setShowAll] = useState(false)
  const [chapterDesc, setChapterDesc] = useState(false)
  const [chapterQuery, setChapterQuery] = useState('')
  const { prefs, setPrefs, theme } = useReaderPrefs()
  const [progress] = useLocalStorage('reader-progress', {})
  const { site_name, public_site_name, azw3_available } = useSite()
  const t = getPublicTheme(prefs.theme)

  const commentsModal = useUrlModal('comments')
  const commentsOpen = commentsModal.isOpen
  const reportModal = useUrlModal('report')
  const reportsEnabled = useErrorReportsEnabled()

  // Identity header lets the API include the caller's own pending comments.
  const commentCountQuery = useQuery({
    queryKey: ['public', 'comment-count', bookId, BOOK_DISCUSSION_CH],
    queryFn: () => publicApi.getChapterCommentCount(bookId, BOOK_DISCUSSION_CH, loadIdentity()?.uuid),
    enabled: !!bookId,
  })
  const commentCount = commentCountQuery.data?.count || 0
  const commentsEnabled = commentCountQuery.data ? commentCountQuery.data.enabled !== false : true
  const refreshCommentCount = () =>
    queryClient.invalidateQueries({ queryKey: ['public', 'comment-count', bookId, BOOK_DISCUSSION_CH] })

  const inlineBook = takeInlineJson('book-data')
  const matchedInline = inlineBook && Number(inlineBook.data?.bookId) === Number(bookId)
  const bookQuery = useQuery({
    queryKey: ['public', 'books', 'detail', bookId],
    queryFn: () => publicApi.getBook(bookId),
    ...(matchedInline && inlineBook.data?.book
      ? { initialData: inlineBook.data.book, initialDataUpdatedAt: inlineBook.at }
      : {}),
  })
  const chaptersQuery = useQuery({
    queryKey: ['public', 'books', 'detail', bookId, 'chapters'],
    queryFn: () => publicApi.listChapters(bookId),
    ...(matchedInline && Array.isArray(inlineBook.data?.chapters)
      ? {
          initialData: {
            chapters: inlineBook.data.chapters.map(c =>
              Array.isArray(c) ? { chapter: c[0], title: c[1] ?? null, id: c[2] } : c
            ),
          },
          initialDataUpdatedAt: inlineBook.at,
        }
      : {}),
  })
  const book = bookQuery.data ?? null
  const chapters = useMemo(() => chaptersQuery.data?.chapters || [], [chaptersQuery.data])

  // Count the visit (the server skips known crawlers). Once per book id per
  // mount. This affects the lifetime counter only.
  useEffect(() => {
    if (!bookId) return
    publicApi.recordBookView(bookId).catch(() => {})
  }, [bookId])
  const loading = bookQuery.isPending || chaptersQuery.isPending
  const loadError = bookQuery.error || chaptersQuery.error
  const isNotFound = !loading && (loadError?.status === 404 || (!loadError && !book))

  // Which ebook format is currently downloading ('epub' | 'azw3' | null).
  const [downloading, setDownloading] = useState(null)
  const [kindleToast, setKindleToast] = useState(null)

  useEffect(() => {
    setShowAll(false)
    setChapterDesc(false)
    setChapterQuery('')
    setKindleToast(null)
  }, [bookId])

  useEffect(() => {
    if (book) document.title = `${book.title} — ${public_site_name}`
    return () => { document.title = site_name }
  }, [book, public_site_name, site_name])

  // Per-book RSS autodiscovery — no-op when the server already injected the tag
  useBookFeedLink(bookId, book?.title)

  const cycleTheme = (id) => setPrefs(p => ({ ...p, theme: id }))

  const handleEbookDownload = async (format) => {
    setDownloading(format)
    try {
      if (format === 'azw3') {
        try {
          const status = await publicApi.getAzw3Status(bookId)
          if (status && status.cached === false) {
            setKindleToast({
              type: 'info',
              msg: "Preparing your Kindle file — it's being generated on demand and can take a few minutes. "
                 + "It'll download automatically when it's ready. If it doesn't, check back in a few minutes.",
            })
          }
        } catch {
          // Status check failed — proceed with the download anyway.
        }
      }
      const res = await fetch(`/api/public/books/${bookId}/${format}`, { credentials: 'same-origin' })
      if (!res.ok) throw new Error('Download failed')
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const disposition = res.headers.get('content-disposition') || ''
      const utf8Match = disposition.match(/filename\*=UTF-8''([^;]+)/i)
      const asciiMatch = disposition.match(/filename="([^"]+)"/i)
      let parsedName = asciiMatch?.[1]
      if (utf8Match) {
        try { parsedName = decodeURIComponent(utf8Match[1]) } catch { /* keep fallback */ }
      }
      a.download = parsedName || `${book?.title || 'book'}.${format}`
      document.body.appendChild(a)
      a.click()
      a.remove()
      // Defer revoke so Safari/Firefox finish starting the blob download first.
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      setKindleToast(null)
    } catch {
      setKindleToast({
        type: 'error',
        msg: format === 'azw3'
          ? "Sorry — preparing the Kindle file didn't work. Please try again in a few minutes."
          : 'Sorry — the EPUB download failed. Please try again in a moment.',
      })
    } finally {
      setDownloading(null)
    }
  }

  // A 'reader-progress' entry is either a bare chapter number (legacy) or
  // { chapter, scrollRatio } — handle both shapes.
  const storedProgress = progress?.[bookId]
  const currentChapter = resolveChapter(storedProgress, chapters)
  const storedScrollRatio = (storedProgress && typeof storedProgress === 'object' && storedProgress.scrollRatio > 0)
    ? storedProgress.scrollRatio : 0
  const currentIdx = currentChapter != null ? chapters.findIndex(ch => ch.chapter === currentChapter) : -1
  const hasProgress = currentChapter != null
    && currentChapter > BOOK_DISCUSSION_CH
    && currentIdx >= 0
    && (currentChapter > 1 || storedScrollRatio > 0.05)
  const readPct = hasProgress && chapters.length > 0
    ? Math.min(100, Math.round(((currentIdx + 1) / chapters.length) * 100))
    : 0
  // First real chapter to open when there's no saved progress. Skips the
  // book-discussion sentinel and doesn't assume chapters start at 1.
  const firstChapter = chapters.find(ch => ch.chapter > BOOK_DISCUSSION_CH)?.chapter ?? 1
  // Highest-numbered published chapter (the list is already published-only).
  const latestChapter = chapters.reduce(
    (best, ch) => (ch.chapter > BOOK_DISCUSSION_CH && (!best || ch.chapter > best.chapter) ? ch : best),
    null,
  )

  const orderedChapters = useMemo(() => {
    const base = chapterDesc ? [...chapters].reverse() : chapters
    const q = chapterQuery.trim().toLowerCase()
    if (!q) return base
    return base.filter(ch =>
      String(ch.chapter).includes(q) || (ch.title || '').toLowerCase().includes(q)
    )
  }, [chapters, chapterDesc, chapterQuery])

  const isFilteringChapters = !!chapterQuery.trim()
  const allChaptersVisible = showAll || isFilteringChapters
  const primaryChapters = isFilteringChapters
    ? orderedChapters
    : orderedChapters.slice(0, INITIAL_CHAPTERS)
  const overflowChapters = isFilteringChapters
    ? []
    : orderedChapters.slice(INITIAL_CHAPTERS)

  const jumpToCurrentChapter = () => {
    setShowAll(true)
    setChapterQuery('')
    requestAnimationFrame(() => {
      document.getElementById(`chapter-row-${currentChapter}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
  }

  if (loading) {
    return (
      <div className={`min-h-screen ${theme.bg} ${theme.text} transition-colors duration-300`}>
        <header className={`${t.headerBg} border-b ${t.headerBorder}`}>
          <div className="max-w-4xl mx-auto px-6 py-4 flex items-center justify-between">
            <Link to={libraryHome()} className={`flex items-center gap-1.5 text-sm ${t.link}`}>
              <ArrowLeft size={16} /> Library
            </Link>
            <span className={`text-lg font-bold ${t.title} hidden sm:inline`}>{public_site_name}</span>
            <div className="w-24" />
          </div>
        </header>
        <main className="max-w-4xl mx-auto px-6 py-8 animate-pulse">
          <div className="flex flex-col sm:flex-row gap-6 sm:gap-8">
            <div className={`w-48 sm:w-56 aspect-[2/3] rounded-lg mx-auto sm:mx-0 ${t.skeleton}`} />
            <div className="flex-1 space-y-3 py-2">
              <div className={`h-8 w-3/4 rounded ${t.skeleton} mx-auto sm:mx-0`} />
              <div className={`h-5 w-1/3 rounded ${t.skeleton} mx-auto sm:mx-0`} />
              <div className={`h-4 w-1/2 rounded ${t.skeleton} mx-auto sm:mx-0`} />
              <div className="flex gap-2 pt-4 justify-center sm:justify-start">
                <div className={`h-10 w-36 rounded-lg ${t.skeleton}`} />
                <div className={`h-10 w-24 rounded-lg ${t.skeleton}`} />
              </div>
            </div>
          </div>
        </main>
      </div>
    )
  }

  if (isNotFound) {
    return (
      <div className={`min-h-screen ${theme.bg} ${theme.text} flex flex-col items-center justify-center gap-4`}>
        <BookText size={48} className="opacity-30" />
        <p className={`${t.subtitle} text-lg`}>Book not found</p>
        <Link to={libraryHome()} className={`${t.link} text-sm`}>Back to Library</Link>
      </div>
    )
  }

  if (loadError) {
    return (
      <div className={`min-h-screen ${theme.bg} ${theme.text}`}>
        <ErrorState
          size="page"
          className={theme.text}
          message="Couldn't load this book"
          detail={loadError.message || 'The connection may have dropped. Try again.'}
          onRetry={() => { bookQuery.refetch(); chaptersQuery.refetch() }}
          buttonClassName={t.btnSecondary}
        />
        <div className="text-center -mt-24">
          <Link to={libraryHome()} className={`${t.link} text-sm`}>Back to Library</Link>
        </div>
      </div>
    )
  }

  return (
    <div className={`min-h-screen ${theme.bg} ${theme.text} transition-colors duration-300`}>
      <a
        href="#book-detail-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-1.5 focus:rounded-md focus:bg-indigo-600 focus:text-white focus:text-sm"
      >
        Skip to main content
      </a>

      {/* Header */}
      <header className={`${t.headerBg} border-b ${t.headerBorder} shadow-sm transition-colors duration-300`}>
        <div className="max-w-4xl mx-auto px-4 sm:px-6 py-4 flex items-center justify-between">
          <Link to={libraryHome()} className={`flex items-center gap-1.5 text-sm font-medium ${t.link} transition-colors`}>
            <ArrowLeft size={16} />
            Library
          </Link>
          <Link to={libraryHome()} className="flex items-center gap-2">
            <BookOpen size={22} className={t.accentText} />
            <span className={`font-serif text-lg font-semibold ${t.title} tracking-tight hidden sm:inline`}>{public_site_name}</span>
          </Link>
          <div className={`flex items-center gap-0.5 ${t.toggleBg} rounded-lg p-1 transition-colors duration-300`} role="group" aria-label="Color theme">
            {THEME_TOGGLE.map(({ id, icon: Icon, label }) => (
              <button
                key={id}
                type="button"
                onClick={() => cycleTheme(id)}
                title={label}
                aria-label={`${label} theme`}
                aria-pressed={prefs.theme === id}
                className={`p-1.5 rounded-md transition-all duration-200 ${prefs.theme === id ? t.toggleActive : t.toggleInactive}`}
              >
                <Icon size={14} />
              </button>
            ))}
          </div>
        </div>
      </header>

      {/* Content */}
      <main id="book-detail-main" className="max-w-4xl mx-auto px-4 sm:px-6 py-8">
        {/* Book info section */}
        <div className="flex flex-col sm:flex-row gap-6 sm:gap-8">
          {/* Cover */}
          <div className="w-44 sm:w-56 flex-shrink-0 mx-auto sm:mx-0">
            <BookCover book={book} t={t} themeName={prefs.theme} size="high" priority className="shadow-lg" lift={false} />
          </div>

          {/* Metadata */}
          <div className="flex flex-col justify-center text-center sm:text-left min-w-0 flex-1">
            <div className="flex items-center gap-2 flex-wrap justify-center sm:justify-start">
              <h1 className={`font-serif text-2xl sm:text-[2rem] font-semibold ${t.title} leading-tight`}>{book.title}</h1>
              <ProtagonistBadge tags={book.tags} size="md" theme={prefs.theme} />
            </div>
            {book.source_title && (
              <p lang={book.source_language || 'zh'} className={`mt-1 text-lg ${t.author}`}>{book.source_title}</p>
            )}
            {/* NovelUpdates' name for the series, only when it isn't ours */}
            {book.nu_title && book.nu_title.trim().toLowerCase() !== (book.title || '').trim().toLowerCase() && (
              <p className={`mt-1 text-sm ${t.meta}`}>Also known as <em>{book.nu_title}</em></p>
            )}
            {book.author && (
              <p className={`mt-2 ${t.author}`}>{book.author}</p>
            )}
            <p className={`mt-1.5 text-sm ${t.meta} flex items-center gap-1.5 flex-wrap justify-center sm:justify-start tabular-nums`}>
              <span>
                {chapters.length} chapter{chapters.length !== 1 ? 's' : ''}
                {book.total_source_chapters > 0 && (
                  <> / {book.total_source_chapters} ({Math.min(100, Math.round((chapters.length / book.total_source_chapters) * 100))}%)</>
                )}
              </span>
              {book.source_language && <span>&middot; Source: {book.source_language}</span>}
              {book.status && book.status !== 'ongoing' && (
                <span className={`px-1.5 py-0.5 rounded text-[11px] font-medium ${statusChipClass(book.status, prefs.theme)}`}>{book.status}</span>
              )}
            </p>
            {latestChapter && (
              <Link
                to={`/library/read/${bookId}/${latestChapter.chapter}`}
                title={`Chapter ${latestChapter.chapter}${latestChapter.title ? `: ${latestChapter.title}` : ''}`}
                className={`mt-1.5 text-sm ${t.link} flex min-w-0 max-w-full gap-1 justify-center sm:justify-start transition-colors`}
              >
                <span className="shrink-0">Latest: Ch. {latestChapter.chapter}</span>
                {latestChapter.title && (
                  <span className="truncate">&middot; {latestChapter.title}</span>
                )}
              </Link>
            )}
            {book.tags && book.tags.length > 0 && (
              <div className="mt-2.5 flex justify-center sm:justify-start">
                <TagChips
                  tags={book.tags}
                  size="md"
                  theme={prefs.theme}
                  pill
                  chipClass={t.chip}
                  className="justify-center sm:justify-start"
                  onTagClick={(tag) => navigate(libraryHome(`?tag=${encodeURIComponent(tag)}`))}
                />
              </div>
            )}

            {/* Slim reading-progress bar when reader has progress */}
            {hasProgress && (
              <div className="mt-4 max-w-sm mx-auto sm:mx-0 w-full">
                <div className={`flex items-center justify-between text-xs ${t.meta} mb-1 tabular-nums`}>
                  <span>Reading progress</span>
                  <span>Ch. {currentChapter} of {chapters.length} ({readPct}%)</span>
                </div>
                <div className={`h-1.5 rounded-full ${t.progressTrack} overflow-hidden`}>
                  <div className={`h-full ${t.progressFill} transition-all`} style={{ width: `${readPct}%` }} />
                </div>
              </div>
            )}

            {/* Action buttons: full-width primary Read CTA on mobile + clean secondary row */}
            <div className="mt-5 flex flex-col sm:flex-row sm:flex-wrap items-stretch sm:items-center gap-2.5">
              {chapters.length > 0 ? (
                <Link
                  to={`/library/read/${bookId}/${hasProgress ? currentChapter : firstChapter}`}
                  className={`${t.btnPrimary} w-full sm:w-auto justify-center px-5 py-2.5 rounded-lg font-medium text-sm transition-colors inline-flex items-center gap-2 shadow-sm`}
                >
                  <BookOpen size={16} />
                  {hasProgress ? `Continue Reading (Ch. ${currentChapter})` : 'Start Reading'}
                </Link>
              ) : (
                <span className={`${t.btnSecondary} w-full sm:w-auto justify-center px-5 py-2.5 rounded-lg font-medium text-sm opacity-50 cursor-not-allowed inline-flex items-center gap-2`}>
                  <BookOpen size={16} />
                  No chapters yet
                </span>
              )}
              <div className="flex items-center gap-x-5 gap-y-1 flex-wrap justify-center sm:justify-start sm:ml-2">
                <button
                  type="button"
                  onClick={() => handleEbookDownload('epub')}
                  disabled={!!downloading || chapters.length === 0}
                  className={`${t.subtitle} ${t.hoverTextPrimary} py-1 font-medium text-sm transition-colors inline-flex items-center gap-1.5 ${downloading || chapters.length === 0 ? 'opacity-50 cursor-not-allowed' : ''}`}
                >
                  {downloading === 'epub' ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />}
                  {downloading === 'epub' ? 'Preparing...' : 'EPUB'}
                </button>
                {azw3_available && (
                  <button
                    type="button"
                    onClick={() => handleEbookDownload('azw3')}
                    disabled={!!downloading || chapters.length === 0}
                    title="Kindle-compatible AZW3 file"
                    className={`${t.subtitle} ${t.hoverTextPrimary} py-1 font-medium text-sm transition-colors inline-flex items-center gap-1.5 ${downloading || chapters.length === 0 ? 'opacity-50 cursor-not-allowed' : ''}`}
                  >
                    {downloading === 'azw3' ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />}
                    {downloading === 'azw3' ? 'Preparing...' : 'AZW3'}
                  </button>
                )}
                <a
                  href={`/api/public/books/${bookId}/feed.rss`}
                  title="RSS feed of newly translated chapters for this book"
                  className={`${t.subtitle} ${t.hoverTextPrimary} py-1 font-medium text-sm transition-colors inline-flex items-center gap-1.5`}
                >
                  <Rss size={15} />
                  RSS
                </a>
                {commentsEnabled && (
                  <button
                    type="button"
                    onClick={() => commentsModal.open()}
                    title="Book comments"
                    className={`${t.subtitle} ${t.hoverTextPrimary} py-1 font-medium text-sm transition-colors inline-flex items-center gap-1.5`}
                  >
                    <MessageCircle size={15} />
                    Comments
                    {commentCount > 0 && (
                      <span className="min-w-[18px] h-[18px] px-1 rounded-full bg-indigo-600 text-white text-[10px] font-medium flex items-center justify-center">
                        {commentCount > 99 ? '99+' : commentCount}
                      </span>
                    )}
                  </button>
                )}
                {commentsEnabled && (
                  <Link to={bookForumLink(bookId)}
                    className={`${t.link} py-1 font-medium text-sm inline-flex items-center gap-1.5`}>
                    <MessagesSquare size={15} /> Book forum
                  </Link>
                )}
                {reportsEnabled && (
                  <button
                    type="button"
                    onClick={() => reportModal.open()}
                    title="Report a translation error"
                    className={`${t.subtitle} ${t.hoverTextPrimary} py-1 font-medium text-sm transition-colors inline-flex items-center gap-1.5`}
                  >
                    <Flag size={15} />
                    Report an error
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>

        {/* Synopsis */}
        {book.description && (
          <section className="mt-10">
            <h2 className={`font-serif text-xl font-semibold ${t.sectionTitle} mb-3`}>Synopsis</h2>
            <div className={`border-t ${t.divider} pt-4`}>
              <p className={`font-serif text-[1.0625rem] max-w-[68ch] ${t.description} whitespace-pre-line leading-relaxed`}>{book.description}</p>
            </div>
          </section>
        )}

        {/* Chapters */}
        {chapters.length > 0 && (
          <section className="mt-10">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div className="flex items-baseline gap-2.5">
                <h2 className={`font-serif text-xl font-semibold ${t.sectionTitle}`}>Chapters</h2>
                {hasProgress && (
                  <button
                    type="button"
                    onClick={jumpToCurrentChapter}
                    className={`text-xs font-medium ${t.link} hover:underline`}
                  >
                    Jump to Ch. {currentChapter}
                  </button>
                )}
              </div>
              <div className="flex items-center gap-2">
                {chapters.length > 20 && (
                  <label className={`flex items-center gap-1.5 px-2.5 h-8 rounded-lg border ${t.searchBg} ${t.searchBorder}`}>
                    <Search size={13} className={`${t.meta} shrink-0`} />
                    <input
                      type="search"
                      value={chapterQuery}
                      onChange={e => setChapterQuery(e.target.value)}
                      placeholder="Filter chapters…"
                      aria-label="Filter chapters"
                      className={`w-32 sm:w-44 bg-transparent text-xs outline-none ${t.searchText}`}
                    />
                    {chapterQuery && (
                      <button type="button" onClick={() => setChapterQuery('')} aria-label="Clear chapter filter" className={t.meta}>
                        <X size={12} />
                      </button>
                    )}
                  </label>
                )}
                {chapters.length > 1 && (
                  <button
                    type="button"
                    onClick={() => setChapterDesc(d => !d)}
                    aria-pressed={chapterDesc}
                    title={chapterDesc ? 'Showing newest first' : 'Showing oldest first'}
                    className={`h-8 px-2.5 rounded-lg border ${t.panelBorder} ${t.btnSecondary} text-xs font-medium inline-flex items-center gap-1.5`}
                  >
                    <ArrowUpDown size={13} />
                    {chapterDesc ? 'Newest first' : 'Oldest first'}
                  </button>
                )}
              </div>
            </div>
            <div className={`border-t ${t.divider} pt-2 grid grid-cols-1 md:grid-cols-2 gap-x-6`}>
              {orderedChapters.length === 0 ? (
                <p className={`col-span-full py-8 text-center text-sm ${t.meta}`}>
                  No chapters match &ldquo;{chapterQuery.trim()}&rdquo;.
                </p>
              ) : (
                <>
                  {primaryChapters.map(ch => {
                    const isCurrent = currentChapter === ch.chapter
                    return (
                      <Link
                        id={`chapter-row-${ch.chapter}`}
                        key={ch.chapter}
                        to={`/library/read/${bookId}/${ch.chapter}`}
                        className={`cv-auto flex items-center py-2.5 px-3 rounded-lg transition-colors ${isCurrent ? t.progressHighlight : t.chapterRow} group`}
                      >
                        <span className={`min-w-[4.75rem] flex-shrink-0 text-sm font-mono tabular-nums ${t.chapterNum}`}>
                          Ch {ch.chapter}
                        </span>
                        <span className={`flex-1 min-w-0 text-sm ${isCurrent ? t.title : t.chapterTitle} font-medium truncate`}>
                          {ch.title || `Chapter ${ch.chapter}`}
                        </span>
                        <ChevronRight size={16} className={`${t.chapterNum} opacity-0 group-hover:opacity-100 transition-opacity flex-shrink-0`} />
                      </Link>
                    )
                  })}
                  {overflowChapters.length > 0 && (
                    // Keep remaining chapter links in the DOM behind the
                    // collapsible toggle so crawlers keep the full book→chapter
                    // link graph after React hydrates.
                    <div
                      id="book-more-chapters"
                      hidden={!allChaptersVisible}
                      className={allChaptersVisible ? 'contents' : undefined}
                    >
                      {overflowChapters.map(ch => {
                        const isCurrent = currentChapter === ch.chapter
                        return (
                          <Link
                            id={`chapter-row-${ch.chapter}`}
                            key={ch.chapter}
                            to={`/library/read/${bookId}/${ch.chapter}`}
                            className={`cv-auto flex items-center py-2.5 px-3 rounded-lg transition-colors ${isCurrent ? t.progressHighlight : t.chapterRow} group`}
                          >
                            <span className={`min-w-[4.75rem] flex-shrink-0 text-sm font-mono tabular-nums ${t.chapterNum}`}>
                              Ch {ch.chapter}
                            </span>
                            <span className={`flex-1 min-w-0 text-sm ${isCurrent ? t.title : t.chapterTitle} font-medium truncate`}>
                              {ch.title || `Chapter ${ch.chapter}`}
                            </span>
                            <ChevronRight size={16} className={`${t.chapterNum} opacity-0 group-hover:opacity-100 transition-opacity flex-shrink-0`} />
                          </Link>
                        )
                      })}
                    </div>
                  )}
                </>
              )}
            </div>
            {overflowChapters.length > 0 && !allChaptersVisible && (
              <button
                type="button"
                aria-expanded={showAll}
                aria-controls="book-more-chapters"
                onClick={() => setShowAll(true)}
                className={`mt-4 text-sm ${t.link} font-medium transition-colors`}
              >
                Show all {orderedChapters.length} chapters
              </button>
            )}
          </section>
        )}
      </main>

      <PublicFooter t={t} siteName={public_site_name} className="max-w-4xl" />

      {/* Defaults to "Book-wide issue" — a reader on this page hasn't got a
          chapter in front of them, so the picker starts unset. */}
      {reportsEnabled && reportModal.isOpen && (
        <Suspense fallback={null}>
          <ReportErrorModal
            open
            onClose={reportModal.close}
            bookId={Number(bookId)}
            bookTitle={book?.title}
            chapters={chapters}
            defaultChapter={null}
            theme={prefs.theme}
          />
        </Suspense>
      )}

      {commentsOpen && (
        <Suspense fallback={null}>
          <ReaderComments
            open
            onClose={() => { commentsModal.close(); refreshCommentCount() }}
            bookId={Number(bookId)}
            chapterNumber={BOOK_DISCUSSION_CH}
            themeMode={prefs.theme}
          />
        </Suspense>
      )}

      {kindleToast && (
        <div
          role={kindleToast.type === 'error' ? 'alert' : 'status'}
          className={`fixed bottom-6 left-1/2 -translate-x-1/2 z-50 max-w-md w-[calc(100%-2rem)]
                      ${t.toastBg} rounded-lg shadow-xl px-4 py-3 flex items-start gap-3 text-sm
                      border ${kindleToast.type === 'error' ? 'border-rose-500/60' : 'border-indigo-500/50'}`}
        >
          {kindleToast.type === 'error'
            ? <X size={16} className="text-rose-500 mt-0.5 shrink-0" />
            : <Loader2 size={16} className="text-indigo-500 mt-0.5 shrink-0 animate-spin" />}
          <span className="flex-1 leading-snug">{kindleToast.msg}</span>
          <button
            type="button"
            className={`${t.meta} ${t.hoverTextPrimary} transition-colors mt-0.5 shrink-0`}
            onClick={() => setKindleToast(null)}
            aria-label="Dismiss"
          >
            <X size={14} />
          </button>
        </div>
      )}
    </div>
  )
}
