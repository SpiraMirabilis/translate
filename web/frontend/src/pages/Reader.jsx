import { useState, useEffect, useCallback, useRef, useMemo, lazy, Suspense } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useParams, useSearchParams, useNavigate, useLocation, Link } from 'react-router-dom'
import { api, publicApi } from '../services/api'
import { bustUrl } from '../services/cacheBust'
import { useLocalStorage } from '../hooks/useLocalStorage'
import { useBookFeedLink } from '../hooks/useBookFeedLink'
import { useReaderView } from '../hooks/useReaderView'
import { useReaderPrefs } from '../hooks/useReaderPrefs'
import { useErrorReportsEnabled } from '../hooks/useErrorReportsEnabled'
import { useUrlModal } from '../hooks/useUrlState'
import { capturePosition, restorePosition, resolveChapter } from '../lib/readerAnchors'
const ReaderBookmarks = lazy(() => import('../components/ReaderBookmarks'))
const ReaderTOC = lazy(() => import('../components/ReaderTOC'))
const ReaderSettings = lazy(() => import('../components/ReaderSettings'))
const ReaderSearch = lazy(() => import('../components/ReaderSearch'))
const ReaderComments = lazy(() => import('../components/ReaderComments'))
const ReaderTerms = lazy(() => import('../components/ReaderTerms'))
const ReportErrorModal = lazy(() => import('../components/ReportErrorModal'))
import SelectionReportButton from '../components/SelectionReportButton'
const EntityFormModal = lazy(() => import('../components/EntityFormModal'))
import { loadIdentity } from '../components/CommentForm'
import { CATEGORY_COLORS } from '../utils/categories'
import { buildTermMatcher, applyTermHighlights, clearTermHighlights } from '../lib/readerHighlights'
import { renderInline, renderSegment, splitSegments, parseFootnotes, markFootnoteLine, markFootnoteRefs, linkifyFootnotes, isFootnoteDef, stripFootnoteLine, stripFootnoteRefs } from '../lib/chapterMarkdown'
import FootnotePopover from '../components/FootnotePopover'
import ErrorState from '../components/ErrorState'
import { useSite } from '../App'
import {
  ArrowLeft, List, Bookmark, Settings2, ChevronLeft, ChevronRight, Loader2, Maximize, Minimize, Search, MessageCircle, Languages, Flag, MoreVertical, BookOpen
} from 'lucide-react'
import { libraryHome, isPublicOnly } from '../lib/libraryHome'
import { takeInlineJson } from '../lib/inlineData'
import { getPublicTheme } from '../components/library/theme'

const parseCh = (v) => (v != null && v !== '' && Number.isFinite(+v) ? +v : null)

const BOT_UA_RE = /bot|crawl|spider|slurp|inspectiontool|googleother|mediapartners|apis-google|adsbot|bingpreview|applebot|facebookexternalhit|discordbot|twitterbot|whatsapp|telegrambot|headlesschrome|lighthouse/i
const isCrawlerClient = () =>
  typeof navigator !== 'undefined' &&
  (navigator.webdriver === true || BOT_UA_RE.test(navigator.userAgent || ''))

// A 'reader-progress' localStorage entry is either a bare chapter number
// (legacy shape) or { chapter, scrollRatio }. Read both shapes forever —
// existing readers have the old shape saved.
const progressChapter = (entry) =>
  typeof entry === 'number' ? entry : (entry?.chapter ?? null)
const progressScrollRatio = (entry) =>
  (entry && typeof entry === 'object' && entry.scrollRatio > 0) ? entry.scrollRatio : 0

// How often (at most) the in-chapter scroll position is persisted.
const SCROLL_SAVE_MS = 1000

// In-chapter illustrations are stored in content as a line ⟦IMG:<id>⟧.
const IMG_MARKER_RE = /^\s*⟦IMG:([0-9a-f]{4,})⟧\s*$/
const illustrationId = (line) => {
  if (typeof line !== 'string') return null
  const m = line.match(IMG_MARKER_RE)
  return m ? m[1] : null
}

// The admin chapter endpoints return a chapter as stored, heading line and
// all; the public API strips it (web/api/public.py::_shape_public_chapter) and
// the reader renders its own title bar. Mirror that strip for the admin reader
// — only a LEADING line, so the 1:1 source/translated pairing "Both" mode
// relies on stays aligned.
function stripHeadingLines(ch) {
  const out = { ...ch }
  const content = ch.content || []
  if (content.length && /^Chapter\s+\d+(?:\s*[:—–-]\s*.+)?$/i.test(content[0].trim())) out.content = content.slice(1)
  const src = ch.untranslated || []
  if (out.content !== content && src.length && /^(?:#+\s|第\d+章)/.test(src[0]) && !/[。；，]$/.test(src[0])) {
    out.untranslated = src.slice(1)
  }
  return out
}

export default function Reader({ isPublic = false }) {
  const { bookId, chapterNum: chapterNumParam } = useParams()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const { prefs, setPrefs, theme, contentStyle, marginClass } = useReaderPrefs()
  const [progress, setProgress] = useLocalStorage('reader-progress', {})
  const { site_name, public_site_name } = useSite()

  // Use public or authenticated API depending on context
  const readerApi = isPublic ? publicApi : api
  // List path for error/not-found recovery & footer breadcrumb; title-bar back goes to book detail
  const listPath = isPublic ? libraryHome() : '/books'
  const backPath = isPublic ? `/library/book/${bookId}` : `/books/${bookId}`
  // Where chapter URLs live. The admin reader has its own route behind the
  // login gate — the public one only serves public books and published
  // chapters, so a private book or a draft 404s there. Public links always
  // use the canonical /library/read/{bookId} form.
  const readBase = !isPublic ? `/books/${bookId}/read` : `/library/read/${bookId}`

  const resumeReading = useLocation().state?.resumeReading
  const [currentNum, setCurrentNum] = useState(
    () => resumeReading ? null : parseCh(chapterNumParam) ?? parseCh(searchParams.get('chapter'))
  )
  // Drawer overlays — URL-driven so the browser back button closes them
  const tocModal = useUrlModal('toc')
  const bookmarks = useUrlModal('bookmarks')
  const settingsModal = useUrlModal('settings')
  const searchModal = useUrlModal('search')
  const commentsModal = useUrlModal('comments')
  const termsModal = useUrlModal('terms')
  const reportModal = useUrlModal('report')
  const entityModal = useUrlModal('editEntity', { idKey: 'ent' })
  const tocOpen = tocModal.isOpen
  const settingsOpen = settingsModal.isOpen
  const searchOpen = searchModal.isOpen
  const commentsOpen = commentsModal.isOpen
  const termsOpen = termsModal.isOpen
  const reportOpen = reportModal.isOpen
  const reportsEnabled = useErrorReportsEnabled()
  // Text the reader highlighted before hitting "Report this"; the modal
  // pre-fills its quote field from it. Empty when they opened the form from
  // the toolbar instead.
  const [reportQuote, setReportQuote] = useState('')
  const [commentCount, setCommentCount] = useState(0)
  const [commentsEnabled, setCommentsEnabled] = useState(true)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [barVisible, setBarVisible] = useState(true)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [scrollPct, setScrollPct] = useState(0)
  const pendingSearchRef = useRef(null)
  const canFullscreen = typeof document !== 'undefined' && !!document.fullscreenEnabled

  // Entity support (visible when authenticated or auth disabled)
  const [canEdit, setCanEdit] = useState(false)
  const [entities, setEntities] = useState([])
  const editingEntity = entityModal.isOpen
    ? entities.find(e => String(e.id) === entityModal.id)
    : null

  const contentRef = useRef(null)
  // The rendered chapter text itself (contentRef is the scroll container) —
  // term highlights are applied to this subtree after React writes its HTML.
  const bodyRef = useRef(null)
  const queryClient = useQueryClient()
  // Cache scope: readerApi differs by isPublic, so keep the caches separate.
  const scope = isPublic ? 'public' : 'admin'

  // Server-inlined initial payload for /library/read/{book}/{n} (see
  // _index_for_book in web/app_factory.py) so first paint renders real prose
  // and prev/next links without waiting on an API waterfall.
  const inlineChapter = isPublic ? takeInlineJson('chapter-data') : null
  const matchedInlineBook =
    !!inlineChapter && Number(inlineChapter.data?.bookId) === Number(bookId)
  const matchedInlineCh =
    matchedInlineBook && inlineChapter.data?.chapter?.chapter === currentNum

  // Defer loading the full (potentially multi-thousand-row) chapter list on
  // public chapter landings that already carry #chapter-data (book, prose, and
  // prev/next) until the reader actually interacts, opens TOC/Report, or
  // navigates to another chapter — keeping bounces and crawler WRS renders lean.
  const [hasInteracted, setHasInteracted] = useState(false)
  useEffect(() => {
    if (hasInteracted) return
    const mark = () => setHasInteracted(true)
    window.addEventListener('pointerdown', mark, { once: true, passive: true })
    window.addEventListener('touchstart', mark, { once: true, passive: true })
    window.addEventListener('keydown', mark, { once: true, passive: true })
    window.addEventListener('wheel', mark, { once: true, passive: true })
    return () => {
      window.removeEventListener('pointerdown', mark)
      window.removeEventListener('touchstart', mark)
      window.removeEventListener('keydown', mark)
      window.removeEventListener('wheel', mark)
    }
  }, [hasInteracted])

  const needChapterList =
    !isPublic ||
    !matchedInlineCh ||
    currentNum == null ||
    bookmarks.isOpen || tocOpen ||
    reportOpen ||
    (hasInteracted && !isCrawlerClient())

  // Load book + chapter list
  const bookQuery = useQuery({
    queryKey: [scope, 'book', bookId],
    queryFn: () => readerApi.getBook(bookId),
    ...(matchedInlineBook && inlineChapter.data?.book
      ? { initialData: inlineChapter.data.book, initialDataUpdatedAt: inlineChapter.at }
      : {}),
  })
  const chaptersQuery = useQuery({
    queryKey: [scope, 'chapters', bookId],
    queryFn: () => readerApi.listChapters(bookId),
    enabled: !!bookId && needChapterList,
  })
  const book = bookQuery.data ?? null
  const chapters = useMemo(
    () => (chaptersQuery.data?.chapters || []).slice().sort((a, b) => a.chapter - b.chapter),
    [chaptersQuery.data]
  )
  // Do not block rendering of a known chapter on the full chapter list — the
  // chapter itself can render immediately from #chapter-data or chapterQuery.
  const loading = bookQuery.isPending || (currentNum == null && chaptersQuery.isPending)
  // book not found, public library off, or connection error
  const bookError = bookQuery.error || (currentNum == null ? chaptersQuery.error : null)

  // Determine the initial chapter once per book, after the chapter list loads.
  // Guarded by ref so background refetches of the list never reset position.
  const initializedBookRef = useRef(null)
  // Saved in-chapter position to restore once the target chapter renders.
  const pendingScrollRef = useRef(null)
  // Reset per-book state when navigating directly from one book to another.
  useEffect(() => {
    if (initializedBookRef.current != null && initializedBookRef.current !== bookId) {
      setCurrentNum(parseCh(chapterNumParam) ?? parseCh(searchParams.get('chapter')))
      setActiveFootnote(null)
      setActiveTerm(null)
    }
  }, [bookId]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (initializedBookRef.current === bookId) return
    const fromRoute = parseCh(chapterNumParam)
    const fromQuery = parseCh(searchParams.get('chapter'))
    const explicit = resumeReading ? null : fromRoute ?? fromQuery
    if (explicit == null && chaptersQuery.data == null) return
    initializedBookRef.current = bookId
    const stored = progress[bookId]
    const fromStorage = chapters.length ? resolveChapter(stored, chapters) : progressChapter(stored)
    const initial = explicit ?? fromStorage ?? chapters[0]?.chapter ?? 1
    setCurrentNum(prev => (prev === initial ? prev : initial))
    // Restore the reading position only when landing back on the saved chapter.
    const ratio = progressScrollRatio(stored)
    if (ratio > 0 && initial === fromStorage) {
      pendingScrollRef.current = { ...stored, chapter: initial }
    }
  }, [bookId, chaptersQuery.data, chapters]) // eslint-disable-line react-hooks/exhaustive-deps

  // Check if user can edit entities (authenticated or auth disabled).
  // Skip on the public-only host where admin editing does not exist.
  useEffect(() => {
    if (isPublic && isPublicOnly()) return
    api.authStatus()
      .then(({ auth_required, authenticated }) => {
        setCanEdit(!auth_required || authenticated)
      })
      .catch(() => setCanEdit(false))
  }, [isPublic])

  // Load entities when authenticated (decorative for reading — warn only)
  useEffect(() => {
    if (!canEdit || !bookId) return
    api.listEntities({ book_id: parseInt(bookId), include_global: true })
      .then(res => setEntities(res.entities || []))
      .catch(e => { console.warn('Failed to load entities:', e); setEntities([]) })
  }, [canEdit, bookId])

  const reloadEntities = useCallback(() => {
    if (!canEdit || !bookId) return
    api.listEntities({ book_id: parseInt(bookId), include_global: true })
      .then(res => setEntities(res.entities || []))
      .catch(e => console.warn('Failed to reload entities:', e))
  }, [canEdit, bookId])

  // Comment count + per-book toggle (refreshed on chapter change and after drawer close)
  const refreshCommentCount = useCallback(() => {
    if (!bookId || currentNum == null) return
    const identity = loadIdentity()
    publicApi.getChapterCommentCount(bookId, currentNum, identity?.uuid)
      .then(data => {
        setCommentCount(data.count || 0)
        setCommentsEnabled(data.enabled !== false)
      })
      .catch(e => {
        console.warn('Failed to load comment count:', e)
        setCommentCount(0)
        setCommentsEnabled(true)
      })
  }, [bookId, currentNum])

  useEffect(() => {
    refreshCommentCount()
  }, [refreshCommentCount])

  const newInChapter = useMemo(
    () => entities.filter(e => e.origin_chapter === currentNum && e.book_id === parseInt(bookId)),
    [entities, currentNum, bookId]
  )

  // Chapter content. Retries once after 600ms on transient failure (iOS
  // Safari occasionally drops in-flight fetches mid-navigation, which
  // previously surfaced as a blank "Chapter " page with no error.)
  const chapterQuery = useQuery({
    queryKey: [scope, 'chapter', bookId, currentNum],
    queryFn: async () => {
      const data = await readerApi.getChapter(bookId, currentNum)
      if (!data) throw new Error('Empty response')
      return isPublic ? data : stripHeadingLines(data)
    },
    enabled: currentNum != null,
    ...(matchedInlineCh && inlineChapter.data?.chapter
      ? { initialData: inlineChapter.data.chapter, initialDataUpdatedAt: inlineChapter.at }
      : {}),
    retry: 1,
    retryDelay: 600,
  })
  const chapter = chapterQuery.data ?? null
  const chapterId = chapter?.id ?? chapters.find(c => c.chapter === currentNum)?.id
  const chapterError = chapterQuery.error
  const chapterLoading = currentNum == null || chapterQuery.isPending

  // Prefetch the next two chapters into the query cache so that tap-next is
  // instant. Deferred briefly so short bounces and crawler renders don't
  // trigger speculative fetches. One request per chapter, at the chapter's
  // own URL — the same URL a direct visit uses, so the Cloudflare edge copy
  // is shared (a /chapters/batch?nums= key never is). On a landing whose
  // chapter list hasn't loaded yet, the inlined `next` is enough for one.
  const inlineNext = matchedInlineCh ? inlineChapter.data?.next?.chapter : null
  useEffect(() => {
    if (currentNum == null || !chapterQuery.data || isCrawlerClient()) return
    let targets
    const idx = chapters.findIndex(c => c.chapter === currentNum)
    if (idx >= 0) targets = chapters.slice(idx + 1, idx + 3).map(c => c.chapter)
    else if (inlineNext != null) targets = [inlineNext]
    else return
    const missing = targets.filter(n => !queryClient.getQueryData([scope, 'chapter', bookId, n]))
    if (missing.length === 0) return
    const timer = setTimeout(() => {
      for (const n of missing) {
        readerApi.getChapter(bookId, n)
          .then(ch => {
            if (ch) queryClient.setQueryData([scope, 'chapter', bookId, n],
                                             isPublic ? ch : stripHeadingLines(ch))
          })
          .catch(() => { /* ignore — prefetch is best-effort */ })
      }
    }, 1500)
    return () => clearTimeout(timer)
  }, [bookId, currentNum, chapterQuery.data, chapters, inlineNext, readerApi, queryClient, scope, isPublic])

  // Count a view once the reader has actually settled on a visible chapter.
  // Deliberately decoupled from fetching: the prefetch above pulls chapters
  // that may never be read, and a cached chapter is read without any fetch at
  // all. Tapping through faster than the dwell never counts (the cleanup
  // cancels the timer). Admin-side reading is not public reader traffic, so
  // only the public reader beacons.
  useReaderView(isPublic && !isCrawlerClient(), bookId, currentNum, chapter?.chapter)

  // Page title — match seo_html.chapter_page() on public pages and never
  // overwrite the SSR <title> with a placeholder while loading.
  useEffect(() => {
    if (!book && !chapter && currentNum == null) return
    const n = chapter?.chapter ?? currentNum
    const chLabel = n != null
      ? (chapter?.title ? `Chapter ${n}: ${chapter.title}` : `Chapter ${n}`)
      : (chapter?.title || '')
    const parts = []
    if (chLabel) parts.push(chLabel)
    if (book?.title) parts.push(book.title)
    if (isPublic && public_site_name) parts.push(public_site_name)
    if (parts.length > 0) document.title = parts.join(' — ')
    return () => { document.title = isPublic ? public_site_name : site_name }
  }, [book, chapter, currentNum, isPublic, site_name, public_site_name])

  // Per-book RSS autodiscovery — no-op when the server already injected the tag
  useBookFeedLink(bookId, book?.title)

  // Save progress + update URL. Preserve the query string so drawer modal
  // state (?modal=toc etc.) survives chapter-to-chapter navigation.
  // Goes through the router (not raw replaceState) so react-router's location
  // stays in sync — a raw replaceState left its pathname stale, and the next
  // drawer open/close (which navigates) snapped the URL back to the
  // mount-time chapter.
  useEffect(() => {
    if (currentNum != null) {
      setProgress(prev => {
        const old = prev[bookId]
        const same = chapterId && old?.chapterId ? old.chapterId === chapterId : progressChapter(old) === currentNum
        const position = same && typeof old === 'object' ? old : { scrollRatio: 0 }
        return { ...prev, [bookId]: { ...position, chapter: currentNum, chapterId: chapterId ?? position.chapterId } }
      })
      const path = `${readBase}/${currentNum}${window.location.search}${window.location.hash}`
      if (`${window.location.pathname}${window.location.search}${window.location.hash}` !== path) {
        navigate(path, { replace: true })
      }
    }
  }, [currentNum, bookId, chapterId, setProgress, readBase, navigate])

  // External URL changes (back/forward through a search deep link, a Link to
  // another chapter of the same book) flow route-param → state. Internal navs
  // set state first and the effect above writes the same param back, so this
  // no-ops for them.
  useEffect(() => {
    const fromRoute = parseCh(chapterNumParam)
    if (!resumeReading && fromRoute != null) {
      setCurrentNum(prev => (prev === fromRoute ? prev : fromRoute))
    }
  }, [chapterNumParam, bookId, resumeReading])

  // Chapter selection from an open drawer (TOC, search) closes the drawer and
  // switches chapters in ONE history operation: navigate to the new chapter
  // path with the modal param stripped, replacing the pushed drawer entry.
  // Calling setCurrentNum() + modal.close() separately races — close() pops
  // back to the pre-drawer entry (old chapter path) after the URL-writer
  // effect has run, and the route-param sync effect snaps the chapter back.
  const selectChapter = useCallback((n, highlightQuery = null) => {
    if (highlightQuery) {
      pendingSearchRef.current = { chapter: n, query: highlightQuery }
    }
    setCurrentNum(n)
    const sp = new URLSearchParams(window.location.search)
    sp.delete('modal')
    sp.delete('ent')
    const qs = sp.toString()
    navigate(`${readBase}/${n}${qs ? `?${qs}` : ''}${window.location.hash}`, { replace: true })
  }, [readBase, navigate])

  // Scroll to top & reset chrome/popovers on chapter change
  useEffect(() => {
    contentRef.current?.scrollTo(0, 0)
    lastScroll.current = 0
    maxScroll.current = 0
    setBarVisible(true)
    setMobileMenuOpen(false)
    setScrollPct(0)
    setActiveFootnote(null)
    setActiveTerm(null)
  }, [currentNum])

  // Scroll to and pulse-highlight the first matched block after a ReaderSearch jump.
  useEffect(() => {
    const pending = pendingSearchRef.current
    if (!pending || !chapter || chapter.chapter !== pending.chapter || !bodyRef.current) return
    pendingSearchRef.current = null
    const needle = pending.query.trim().toLowerCase()
    if (!needle) return
    requestAnimationFrame(() => {
      const root = bodyRef.current
      if (!root) return
      const blocks = root.querySelectorAll('p, li, blockquote, h1, h2, h3, h4, td, th')
      for (const el of blocks) {
        if ((el.textContent || '').toLowerCase().includes(needle)) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' })
          el.classList.remove('search-hit-flash')
          void el.offsetWidth
          el.classList.add('search-hit-flash')
          break
        }
      }
    })
  }, [chapter])

  // Restore the saved in-chapter scroll position (once), after the target
  // chapter's content has actually rendered. Declared after the scroll-to-top
  // effect so the restore wins on the initial load; navigating to a different
  // chapter first discards the pending restore.
  useEffect(() => {
    const pending = pendingScrollRef.current
    if (!pending || !chapter) return
    pendingScrollRef.current = null
    if (chapter.chapter !== pending.chapter) return
    const el = contentRef.current
    if (!el) return
    // rAF: let layout settle before measuring scrollHeight.
    requestAnimationFrame(() => {
      if (!pending.chapterId || !chapter.id || pending.chapterId === chapter.id) restorePosition(el, bodyRef.current, pending)
    })
  }, [chapter])

  // Fullscreen
  const toggleFullscreen = useCallback(() => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(() => {})
    } else {
      document.exitFullscreen().catch(() => {})
    }
  }, [])

  useEffect(() => {
    const onChange = () => setIsFullscreen(!!document.fullscreenElement)
    document.addEventListener('fullscreenchange', onChange)
    return () => document.removeEventListener('fullscreenchange', onChange)
  }, [])

  // Keyboard nav + Ctrl+F
  useEffect(() => {
    function onKey(e) {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'f') {
        e.preventDefault()
        if (!searchOpen) searchModal.open()
        return
      }
      if (e.key === 'Escape') {
        if (bookmarks.isOpen) bookmarks.close()
        else if (reportOpen) reportModal.close()
        else if (searchOpen) searchModal.close()
        else if (termsOpen) termsModal.close()
        else if (commentsOpen) commentsModal.close()
        else if (settingsOpen) settingsModal.close()
        else if (tocOpen) tocModal.close()
        else if (entityModal.isOpen) entityModal.close()
        return
      }
      if (bookmarks.isOpen || tocOpen || settingsOpen || searchOpen || commentsOpen || termsOpen || reportOpen || entityModal.isOpen) return
      if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return
      const el = document.activeElement
      const tag = el?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el?.isContentEditable) return
      if (e.key === 'ArrowLeft') goChapter(-1)
      if (e.key === 'ArrowRight') goChapter(1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }) // intentionally no deps — uses latest closure

  // Auto-hide top bar on scroll — requires meaningful upward scroll to reappear
  const lastScroll = useRef(0)
  const maxScroll = useRef(0)
  // Refs for the throttled scroll-position save: the trailing timeout must see
  // the chapter at fire time, not the one captured when scrolling started.
  const currentNumRef = useRef(currentNum)
  currentNumRef.current = currentNum
  const currentIdRef = useRef(chapterId)
  currentIdRef.current = chapterId
  const capture = useCallback(() => {
    if (contentRef.current && bodyRef.current && currentNumRef.current != null) {
      return capturePosition(contentRef.current, bodyRef.current, currentNumRef.current, currentIdRef.current)
    }
  }, [])
  const scrollSaveTimer = useRef(null)
  const flushScrollRatio = useCallback(() => {
    clearTimeout(scrollSaveTimer.current)
    scrollSaveTimer.current = null
    const saved = capture()
    if (saved) setProgress(prev => ({ ...prev, [bookId]: saved }))
  }, [bookId, setProgress, capture])

  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === 'hidden') flushScrollRatio()
    }
    window.addEventListener('pagehide', flushScrollRatio)
    document.addEventListener('visibilitychange', onHide)
    return () => {
      flushScrollRatio()
      window.removeEventListener('pagehide', flushScrollRatio)
      document.removeEventListener('visibilitychange', onHide)
    }
  }, [flushScrollRatio])

  const showProgressBar = prefs.showProgressBar !== false

  // Keep scrollPct accurate when the progress bar is toggled back on mid-chapter.
  useEffect(() => {
    if (!showProgressBar) return
    const el = contentRef.current
    if (!el) return
    const max = el.scrollHeight - el.clientHeight
    setScrollPct(max > 0 ? Math.min(100, Math.max(0, (el.scrollTop / max) * 100)) : 0)
  }, [showProgressBar])

  const handleScroll = useCallback(() => {
    const el = contentRef.current
    if (!el) return
    const y = el.scrollTop
    if (y > 0) setHasInteracted(true)
    if (showProgressBar) {
      const max = el.scrollHeight - el.clientHeight
      setScrollPct(max > 0 ? Math.min(100, Math.max(0, (y / max) * 100)) : 0)
    }
    if (y > lastScroll.current && y > 80) {
      // Scrolling down — hide bar and track furthest point
      setBarVisible(false)
      setMobileMenuOpen(false)
      maxScroll.current = y
    } else if (y <= 80 || maxScroll.current - y > 50) {
      // Near top, or scrolled up 50px from the furthest-down point
      setBarVisible(true)
      maxScroll.current = 0
    }
    lastScroll.current = y

    // Persist the in-chapter position (throttled) so reopening the book
    // restores the reading position, not just the chapter.
    if (scrollSaveTimer.current == null) {
      scrollSaveTimer.current = setTimeout(flushScrollRatio, SCROLL_SAVE_MS)
    }
  }, [flushScrollRatio, showProgressBar])

  const currentIdx = chapters.findIndex(c => c.chapter === currentNum)
  const inlineAdj = matchedInlineCh ? inlineChapter.data : null
  const prevChapter = currentIdx > 0
    ? chapters[currentIdx - 1]
    : (chapters.length === 0 ? (inlineAdj?.prev ?? null) : null)
  const nextChapter = currentIdx >= 0 && currentIdx < chapters.length - 1
    ? chapters[currentIdx + 1]
    : (chapters.length === 0 ? (inlineAdj?.next ?? null) : null)

  const goChapter = useCallback((dir) => {
    const target = dir < 0 ? prevChapter : nextChapter
    if (target) setCurrentNum(target.chapter)
  }, [prevChapter, nextChapter])

  // Swipe gesture navigation
  const touchStart = useRef(null)
  const touchStartY = useRef(null)
  const touchStartTime = useRef(null)
  const anyOverlayOpen = bookmarks.isOpen || tocOpen || settingsOpen || searchOpen || commentsOpen || termsOpen || reportOpen || entityModal.isOpen
  const handleTouchStart = useCallback((e) => {
    if (anyOverlayOpen || e.touches.length !== 1) {
      touchStart.current = null
      return
    }
    // Don't hijack horizontal scrolling inside wide tables or code blocks.
    let node = e.target
    while (node && node !== contentRef.current) {
      if (node.nodeType === 1) {
        if (node.classList?.contains('table-wrap') || node.tagName === 'PRE') return
        if (node.scrollWidth > node.clientWidth + 4) {
          const ox = window.getComputedStyle(node).overflowX
          if (ox === 'auto' || ox === 'scroll') return
        }
      }
      node = node.parentNode
    }
    touchStart.current = e.touches[0].clientX
    touchStartY.current = e.touches[0].clientY
    touchStartTime.current = Date.now()
  }, [anyOverlayOpen])

  const handleTouchEnd = useCallback((e) => {
    if (touchStart.current === null) return
    const dx = e.changedTouches[0].clientX - touchStart.current
    const dy = e.changedTouches[0].clientY - touchStartY.current
    const elapsed = Date.now() - touchStartTime.current
    touchStart.current = null
    touchStartY.current = null
    touchStartTime.current = null
    // Ignore if user is selecting text
    const selection = window.getSelection()
    if (selection && selection.toString().length > 0) return
    // Must be a quick swipe (under 2s), min 80px horizontal, and more horizontal than vertical
    if (elapsed < 2000 && Math.abs(dx) > 80 && Math.abs(dx) > Math.abs(dy) * 1.5) {
      if (dx > 0) goChapter(-1)  // swipe right → previous
      else goChapter(1)           // swipe left → next
    }
  }, [goChapter])

  // Theme-driven classes
  const isDark = prefs.theme === 'dark'
  const barBg = isDark ? 'bg-slate-900/95 border-slate-700' : prefs.theme === 'sepia' ? 'bg-amber-100/95 border-amber-200' : 'bg-white/95 border-stone-200'
  const barText = isDark ? 'text-slate-300' : 'text-gray-600'
  const barTextStrong = isDark ? 'text-slate-100' : 'text-gray-900'
  // Full literal class (not `${barHover}`) so the Tailwind scanner
  // actually generates the hover rule.
  const barHover = isDark ? 'hover:text-slate-100' : 'hover:text-gray-900'
  const navBtnClass = isDark
    ? 'bg-slate-800 text-slate-300 hover:bg-slate-700 border-slate-700'
    : prefs.theme === 'sepia'
      ? 'bg-amber-100 text-amber-900 hover:bg-amber-200 border-amber-200'
      : 'bg-stone-100 text-gray-700 hover:bg-stone-200 border-stone-200'

  // Footnotes: parse the bottom [n] definitions from the displayed lines and show a
  // modeless popover on click. Hooks must run before any early return below.
  const fnLines = useMemo(() => (
    (prefs.contentMode === 'source' && chapter?.untranslated?.length)
      ? (chapter?.untranslated || [])
      : (chapter?.content || [])
  ), [prefs.contentMode, chapter])
  const { map: footnotes, ids: fnIds } = useMemo(() => parseFootnotes(fnLines), [fnLines])
  // "Disable Annotations": same scan, but markers and definition lines are
  // removed from the display instead of linkified.
  const hideAnnotations = !!prefs.disableAnnotations
  // ── Glossary term highlights ─────────────────────────────────────────
  // Enabled by default (useReaderPrefs); when on, terms that carry a note get a
  // dotted underline and show it on hover (tap pins it open on touch). The query
  // is shared with the Terms modal by queryKey, so opening one does not refetch.
  const highlightTerms = !!prefs.highlightTerms
  const charactersOnly = prefs.highlightCharactersOnly !== false
  const termsQuery = useQuery({
    queryKey: [scope, 'chapter-terms', bookId, currentNum],
    queryFn: () => readerApi.getChapterTerms(bookId, currentNum),
    enabled: (highlightTerms || termsOpen) && currentNum != null,
    staleTime: 5 * 60 * 1000,
  })
  const termMatcher = useMemo(() => (
    highlightTerms
      ? buildTermMatcher(termsQuery.data?.terms, {
          charactersOnly,
          genderedCategories: termsQuery.data?.gendered_categories || [],
        })
      : null
  ), [highlightTerms, charactersOnly, termsQuery.data])

  const [activeTerm, setActiveTerm] = useState(null)
  useEffect(() => { if (!termMatcher) setActiveTerm(null) }, [termMatcher])

  // Hover opens the note, leaving closes it; a click pins it so touch devices
  // (which get no hover) and anyone wanting to read a long note can keep it up.
  //
  // Closing is deferred by a beat and cancelled if the pointer lands on the
  // popover itself: a note placed over its own term (no room below near the
  // foot of the page) would otherwise close the instant it appeared, put the
  // pointer back on the term, and flicker open/closed forever.
  const termCloseTimer = useRef(null)
  const cancelTermClose = useCallback(() => {
    if (termCloseTimer.current) {
      clearTimeout(termCloseTimer.current)
      termCloseTimer.current = null
    }
  }, [])
  const closeTermSoon = useCallback(() => {
    cancelTermClose()
    termCloseTimer.current = setTimeout(() => {
      termCloseTimer.current = null
      setActiveTerm(prev => (prev && !prev.pinned ? null : prev))
    }, 150)
  }, [cancelTermClose])
  useEffect(() => cancelTermClose, [cancelTermClose])

  const onTermOver = useCallback((e) => {
    const el = e.target.closest?.('.term-note')
    if (!el) return
    cancelTermClose()
    setActiveTerm(prev => (prev?.pinned ? prev : {
      label: el.dataset.term, text: el.dataset.note,
      rect: el.getBoundingClientRect(), pinned: false,
    }))
  }, [cancelTermClose])
  const onTermOut = useCallback((e) => {
    if (!e.target.closest?.('.term-note')) return
    closeTermSoon()
  }, [closeTermSoon])

  const [activeFootnote, setActiveFootnote] = useState(null)
  // Turning annotations off removes the popover's anchor — close it too.
  useEffect(() => { if (hideAnnotations) setActiveFootnote(null) }, [hideAnnotations])
  const closeFootnote = useCallback(() => setActiveFootnote(null), [])
  const closeTerm = useCallback(() => { cancelTermClose(); setActiveTerm(null) }, [cancelTermClose])
  const onFootnoteClick = useCallback((e) => {
    if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return
    const termEl = e.target.closest?.('.term-note')
    if (termEl) {
      e.preventDefault()
      setActiveFootnote(null)
      setActiveTerm({
        label: termEl.dataset.term, text: termEl.dataset.note,
        rect: termEl.getBoundingClientRect(), pinned: true,
      })
      return
    }
    const ref = e.target.closest?.('.footnote-ref')
    if (!ref) return
    e.preventDefault()
    const n = ref.getAttribute('data-fn')
    if (!footnotes[n]) return
    cancelTermClose()
    setActiveTerm(null)
    setActiveFootnote({ n, text: footnotes[n], rect: ref.getBoundingClientRect() })
  }, [footnotes, cancelTermClose])

  const contentMode = prefs.contentMode || 'translated'
  const hasSource = !!(chapter?.has_source || chapter?.untranslated?.length)

  // #chapter-data omits raw untranslated lines to keep HTML payloads lean; if a
  // reader switches to Source or Both mode, pull the full chapter on demand.
  useEffect(() => {
    if (
      isPublic &&
      contentMode !== 'translated' &&
      chapter?.has_source &&
      !chapter?.untranslated?.length &&
      !chapterQuery.isFetching
    ) {
      chapterQuery.refetch()
    }
  }, [isPublic, contentMode, chapter, chapterQuery])

  // Illustration URL: prefer the CDN URL baked into the payload, else fall back
  // to the API route (which itself redirects to CDN or serves local).
  const illustrationSrc = useCallback((imgId) =>
    bustUrl(
      chapter?.illustrations?.[imgId] ||
      `${isPublic ? '/api/public' : '/api'}/books/${bookId}/illustration/${imgId}`
    ), [chapter, isPublic, bookId])

  // Memoized: the markdown parse + DOMPurify pass over the whole chapter is
  // expensive, and the top bar hiding/showing on scroll re-renders this
  // component constantly. Only re-render the text when its inputs change.
  const chapterBody = useMemo(() => {
    if (!chapter) return null
    const translatedLines = chapter.content || []
    const sourceLines = chapter.untranslated || []
    return contentMode === 'both' && hasSource ? (
      // Interleaved: source line then translated line. Aligned 1:1, so
      // only inline Markdown (bold/italic/code/links) is rendered here —
      // block grouping would break the per-line pairing.
      translatedLines.map((line, i) => {
        // Key illustrations off the translated line only (reconciliation
        // guarantees every marker survives there); source/translated
        // marker indices may differ, so using both would double-render.
        const imgId = illustrationId(line)
        if (imgId) {
          return (
            <img key={i} src={illustrationSrc(imgId)}
              alt="" loading="lazy" className="block mx-auto my-6 max-w-full rounded" />
          )
        }
        let src = sourceLines[i]
        if (illustrationId(src)) src = ''  // hide raw source marker token
        // Rich-table sentinel markers (⟦TABLE⟧/⟦TR⟧/…) are structural — in
        // Both mode the table can't render as a table, so at least hide the
        // marker lines instead of showing them literally. Cell text still
        // shows as ordinary paired lines.
        const TBL = /^\s*⟦\/?(?:TABLE|TR|TH|TD)(?::(?:left|center|right))?⟧\s*$/
        if (typeof line === 'string' && TBL.test(line)) line = ''
        if (typeof src === 'string' && TBL.test(src)) src = ''
        // Annotations off: hide definition lines (blanked, not removed — the
        // 1:1 source/translated pairing must keep its indices) and strip
        // inline markers instead of linkifying them.
        if (hideAnnotations && isFootnoteDef(line, fnIds)) line = ''
        const isEmpty = (!line || !line.trim()) && (!src || !src.trim())
        // Both mode splits the paragraph gap between the pair margin and the
        // blank-line spacer (1rem + 1rem at the default), so it follows the
        // Paragraph Spacing setting too and collapses to nothing at 0.
        if (isEmpty) return <div key={i} style={{ height: 'calc(var(--para-gap, 2rem) / 2)' }} />
        return (
          <div key={i} className="cv-auto" style={{ marginBottom: 'calc(var(--para-gap, 2rem) / 2)' }}>
            {src && src.trim() && (
              <p className={`mb-1 text-[0.85em] ${isDark ? 'text-slate-500' : prefs.theme === 'sepia' ? 'text-amber-800/50' : 'text-gray-400'}`}>
                {src}
              </p>
            )}
            {line && line.trim() && (
              <p className="chapter-markdown" dangerouslySetInnerHTML={{ __html: hideAnnotations
                ? renderInline(stripFootnoteLine(line, fnIds))
                : linkifyFootnotes(renderInline(markFootnoteLine(line, fnIds))) }} />
            )}
          </div>
        )
      })
    ) : (
      // Single mode (source or translated): full block-level Markdown,
      // split into segments around illustration markers.
      splitSegments(hideAnnotations ? stripFootnoteRefs(fnLines, fnIds) : markFootnoteRefs(fnLines, fnIds))
        .map((seg, i) => seg.type === 'img' ? (
          <img key={i} src={illustrationSrc(seg.id)}
            alt="" loading="lazy" className="block mx-auto my-6 max-w-full rounded" />
        ) : (
          <div key={i} className="chapter-markdown" dangerouslySetInnerHTML={{ __html: linkifyFootnotes(renderSegment(seg)) }} />
        ))
    )
  }, [chapter, contentMode, hasSource, fnLines, fnIds, hideAnnotations, illustrationSrc, isDark, prefs.theme])

  // Mark noted terms in the rendered chapter. This runs against the live DOM
  // rather than the markdown pipeline: the chapter is injected as an HTML
  // string, and rewriting that string to add <span>s would mean parsing HTML
  // with a regex. Re-runs whenever the rendered body or the matcher changes,
  // and unmarks on the way out so turning the setting off restores the text.
  useEffect(() => {
    if (loading || chapterLoading) return
    const root = bodyRef.current
    if (!root) return
    clearTermHighlights(root)
    if (!termMatcher) return
    applyTermHighlights(root, termMatcher,
      (t) => (CATEGORY_COLORS[t.category] || CATEGORY_COLORS.characters).border)
    return () => clearTermHighlights(root)
  }, [termMatcher, chapterBody, loading, chapterLoading])

  const readMinutes = useMemo(() => {
    if (!chapter) return null
    const lines = contentMode === 'source' && hasSource
      ? (chapter.untranslated || [])
      : (chapter.content || [])
    const joined = lines.filter(l => typeof l === 'string').join(' ')
    if (contentMode === 'source' && hasSource) {
      const chars = joined.replace(/\s+/g, '').length
      return Math.max(1, Math.round(chars / 500))
    }
    const words = joined.trim() ? joined.trim().split(/\s+/).length : 0
    return words > 0 ? Math.max(1, Math.round(words / 220)) : null
  }, [chapter, contentMode, hasSource])

  // Single-tap on empty prose toggles the top bar on touch devices so readers
  // don't have to scroll upward just to reach settings or TOC.
  const handleContentTap = useCallback((e) => {
    if (mobileMenuOpen) {
      setMobileMenuOpen(false)
      return
    }
    if (!window.matchMedia?.('(pointer: coarse)').matches) return
    if (e.target.closest?.('a, button, .footnote-ref, .term-note, summary, input, textarea, select')) return
    const sel = window.getSelection()
    if (sel && !sel.isCollapsed) return
    setBarVisible(v => !v)
  }, [mobileMenuOpen])

  if (loading) {
    return (
      <div className={`min-h-screen ${theme.bg} flex items-center justify-center`}>
        <Loader2 size={32} className="animate-spin text-indigo-400" />
      </div>
    )
  }

  if (bookError) {
    return (
      <div className={`min-h-screen ${theme.bg}`}>
        <ErrorState
          size="page"
          className={theme.text}
          message="Couldn't load this book"
          detail={bookError.message || 'The connection may have dropped. Try again.'}
          onRetry={() => { bookQuery.refetch(); chaptersQuery.refetch() }}
          buttonClassName={navBtnClass}
        />
        <div className="text-center -mt-24">
          <Link to={listPath} className="text-indigo-400 hover:underline inline-block">{isPublic ? 'Back to Library' : 'Back to Books'}</Link>
        </div>
      </div>
    )
  }

  if (!book) {
    return (
      <div className={`min-h-screen ${theme.bg} flex items-center justify-center`}>
        <div className="text-center">
          <p className={`${theme.text} text-lg`}>Book not found</p>
          <Link to={listPath} className="text-indigo-400 hover:underline mt-2 inline-block">{isPublic ? 'Back to Library' : 'Back to Books'}</Link>
        </div>
      </div>
    )
  }

  const pt = getPublicTheme(prefs.theme)

  // contentMode/hasSource/illustrationSrc/chapterBody computed via hooks above
  // the early returns.

  return (
    <div className={`min-h-screen ${theme.bg} ${theme.text} transition-colors duration-300`}>
      <a
        href="#reader-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-1.5 focus:rounded-md focus:bg-indigo-600 focus:text-white focus:text-sm"
      >
        Skip to chapter content
      </a>

      {/* 2px reading progress bar pinned to the top viewport edge */}
      {chapter && showProgressBar && (
        <div
          aria-hidden="true"
          className="fixed top-0 left-0 right-0 z-40 h-0.5 pointer-events-none bg-transparent"
        >
          <div
            className={`h-full transition-[width] duration-150 ${pt.progressFill}`}
            style={{ width: `${scrollPct}%` }}
          />
        </div>
      )}

      {/* Top bar */}
      <div className={`fixed top-0 left-0 right-0 z-30 border-b backdrop-blur-sm transition-transform duration-300
        ${barBg} ${barVisible ? 'translate-y-0' : '-translate-y-full'}`}>
        <div className="max-w-4xl mx-auto px-3 sm:px-4 h-12 flex items-center gap-1.5 sm:gap-2">
          <Link to={backPath} className={`${barText} ${barHover} p-1.5 rounded`} title="Back to book" aria-label="Back to book">
            <ArrowLeft size={20} />
          </Link>
          <div className="flex-1 min-w-0 text-center px-1">
            <span className={`text-sm font-medium ${barTextStrong} truncate block`}>
              {book.title}
            </span>
            {chapter && (
              <span className={`text-xs ${barText} truncate block`}>
                Chapter {chapter.chapter}{chapter.title ? `: ${chapter.title}` : ''}
              </span>
            )}
          </div>
          <button type="button" onClick={() => tocModal.open()} className={`${barText} ${barHover} p-1.5 rounded`} title="Table of Contents" aria-label="Table of Contents">
            <List size={20} />
          </button>
          {/* Desktop inline secondary actions */}
          <div className="hidden sm:flex items-center gap-1">
            {commentsEnabled && (
              <button type="button" onClick={() => commentsModal.open()} className={`${barText} ${barHover} p-1.5 rounded relative`} title="Comments" aria-label="Comments">
                <MessageCircle size={20} />
                {commentCount > 0 && (
                  <span className="absolute -top-0.5 -right-0.5 min-w-[16px] h-4 px-1 rounded-full bg-indigo-600 text-white text-[10px] font-medium flex items-center justify-center">
                    {commentCount > 99 ? '99+' : commentCount}
                  </span>
                )}
              </button>
            )}
            <button type="button" onClick={() => termsModal.open()} className={`${barText} ${barHover} p-1.5 rounded`} title="Terms in this chapter" aria-label="Terms in this chapter">
              <Languages size={20} />
            </button>
            {reportsEnabled && (
              <button type="button" onClick={() => { setReportQuote(''); reportModal.open() }} className={`${barText} ${barHover} p-1.5 rounded`} title="Report an error" aria-label="Report an error">
                <Flag size={20} />
              </button>
            )}
            <button type="button" onClick={() => searchModal.open()} className={`${barText} ${barHover} p-1.5 rounded`} title="Search (Ctrl+F)" aria-label="Search book">
              <Search size={20} />
            </button>
            {canFullscreen && (
              <button type="button" onClick={toggleFullscreen} className={`${barText} ${barHover} p-1.5 rounded`} title={isFullscreen ? 'Exit Full Screen' : 'Full Screen'} aria-label={isFullscreen ? 'Exit Full Screen' : 'Full Screen'}>
                {isFullscreen ? <Minimize size={20} /> : <Maximize size={20} />}
              </button>
            )}
          </div>
          {/* Mobile overflow menu for secondary tools so 375px viewports never crowd */}
          <div className="relative sm:hidden">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(o => !o)}
              aria-label="More reader tools"
              aria-expanded={mobileMenuOpen}
              className={`${barText} ${barHover} p-1.5 rounded relative`}
            >
              <MoreVertical size={20} />
              {commentsEnabled && commentCount > 0 && (
                <span className="absolute top-1 right-1 w-2 h-2 rounded-full bg-indigo-500" />
              )}
            </button>
            {mobileMenuOpen && (
              <div className={`absolute right-0 mt-1.5 w-48 rounded-xl border shadow-xl py-1 z-40 ${pt.panelBg} ${pt.panelBorder}`}>
                {commentsEnabled && (
                  <button type="button" onClick={() => { setMobileMenuOpen(false); commentsModal.open() }}
                    className={`w-full px-3.5 py-2.5 text-sm flex items-center gap-2.5 ${pt.title} ${pt.hoverBg}`}>
                    <MessageCircle size={16} className={pt.subtleText} />
                    <span className="flex-1 text-left">Comments</span>
                    {commentCount > 0 && (
                      <span className="px-1.5 py-0.5 rounded-full bg-indigo-600 text-white text-[10px] font-medium">
                        {commentCount > 99 ? '99+' : commentCount}
                      </span>
                    )}
                  </button>
                )}
                <button type="button" onClick={() => { setMobileMenuOpen(false); termsModal.open() }}
                  className={`w-full px-3.5 py-2.5 text-sm flex items-center gap-2.5 ${pt.title} ${pt.hoverBg}`}>
                  <Languages size={16} className={pt.subtleText} />
                  <span>Terms this chapter</span>
                </button>
                <button type="button" onClick={() => { setMobileMenuOpen(false); searchModal.open() }}
                  className={`w-full px-3.5 py-2.5 text-sm flex items-center gap-2.5 ${pt.title} ${pt.hoverBg}`}>
                  <Search size={16} className={pt.subtleText} />
                  <span>Search book</span>
                </button>
                {reportsEnabled && (
                  <button type="button" onClick={() => { setMobileMenuOpen(false); setReportQuote(''); reportModal.open() }}
                    className={`w-full px-3.5 py-2.5 text-sm flex items-center gap-2.5 ${pt.title} ${pt.hoverBg}`}>
                    <Flag size={16} className={pt.subtleText} />
                    <span>Report an error</span>
                  </button>
                )}
              </div>
            )}
          </div>
          <button type="button" onClick={() => bookmarks.open()} className={'p-1.5 rounded ' + barText + ' ' + barHover} title="Bookmarks" aria-label="Bookmarks">
            <Bookmark size={19} />
          </button>
          <button type="button" onClick={() => settingsModal.open()} className={`${barText} ${barHover} p-1.5 rounded`} title="Settings" aria-label="Reading settings">
            <Settings2 size={20} />
          </button>
        </div>
      </div>

      {/* Content area */}
      <div
        id="reader-content"
        ref={contentRef}
        className="h-dvh overflow-y-auto pt-14 pb-8"
        onScroll={handleScroll}
        onClick={handleContentTap}
        onTouchStart={handleTouchStart}
        onTouchEnd={handleTouchEnd}
      >
        {!chapter && !chapterLoading && !chapterError && chaptersQuery.isSuccess && chapters.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-32 gap-2">
            <p className="text-lg">No chapters yet</p>
            <p className={`text-sm ${pt.subtleText}`}>
              This book doesn&apos;t have any published chapters.
            </p>
          </div>
        ) : chapterLoading ? (
          <div className="flex justify-center py-32">
            <Loader2 size={28} className="animate-spin text-indigo-400" />
          </div>
        ) : chapterError || !chapter ? (
          <ErrorState
            size="page"
            className={theme.text}
            message="Couldn't load this chapter"
            detail="The connection may have dropped. Try again, or use Previous/Next to reload."
            onRetry={() => chapterQuery.refetch()}
            buttonClassName={navBtnClass}
          />
        ) : (
          <article className={`${marginClass} mx-auto py-8 transition-all duration-300`}>
            {/* Chapter heading */}
            <header className="mb-10 text-center">
              <p className={`text-xs font-medium uppercase tracking-[0.14em] ${pt.subtleText}`}>
                Chapter {chapter?.chapter}{readMinutes ? ` · ~${readMinutes} min read` : ''}
              </p>
              <h1 className="text-2xl sm:text-3xl font-bold mt-2 leading-tight" style={{ fontFamily: contentStyle.fontFamily }}>
                {chapter?.title || `Chapter ${chapter?.chapter}`}
              </h1>
              <div aria-hidden="true" className="w-12 h-px mx-auto mt-5 bg-current opacity-20" />
            </header>

            {/* New entities in this chapter */}
            {canEdit && newInChapter.length > 0 && (
              <details className="mb-6 text-xs">
                <summary className={`cursor-pointer select-none ${
                  isDark ? 'text-indigo-400/70 hover:text-indigo-400'
                    : prefs.theme === 'sepia' ? 'text-amber-800/60 hover:text-amber-800'
                    : 'text-indigo-500/70 hover:text-indigo-600'
                }`}>
                  {newInChapter.length} new entit{newInChapter.length === 1 ? 'y' : 'ies'} in this chapter
                </summary>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {newInChapter.map(ent => {
                    const colors = CATEGORY_COLORS[ent.category] || CATEGORY_COLORS.characters
                    return (
                      <span
                        key={ent.id}
                        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded cursor-pointer
                                   hover:brightness-150 transition-all"
                        style={{ backgroundColor: colors.bg, borderBottom: `1px dashed ${colors.border}` }}
                        title={`${ent.category} — click to edit`}
                        onClick={() => entityModal.open(ent.id)}
                      >
                        <span className={isDark ? 'text-slate-400' : prefs.theme === 'sepia' ? 'text-amber-900/70' : 'text-gray-500'}>{ent.untranslated}</span>
                        <span className={isDark ? 'text-slate-600' : prefs.theme === 'sepia' ? 'text-amber-800/40' : 'text-gray-400'}>&rarr;</span>
                        <span className={isDark ? 'text-slate-300' : prefs.theme === 'sepia' ? 'text-amber-900' : 'text-gray-700'}>{ent.translation}</span>
                      </span>
                    )
                  })}
                </div>
              </details>
            )}

            {/* Chapter text (memoized — see chapterBody above) */}
            <div ref={bodyRef} style={contentStyle}
                 onClick={onFootnoteClick} onKeyDown={onFootnoteClick}
                 onMouseOver={onTermOver} onMouseOut={onTermOut}>
              {chapterBody}
            </div>

            {/* End-of-chapter engagement bar */}
            {(commentsEnabled || reportsEnabled) && (
              <div className={`mt-14 pt-6 border-t ${pt.divider} flex flex-wrap items-center justify-center gap-3`}>
                {commentsEnabled && (
                  <button
                    type="button"
                    onClick={() => commentsModal.open()}
                    className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg border text-sm font-medium transition-colors ${navBtnClass}`}
                  >
                    <MessageCircle size={15} />
                    Comments{commentCount > 0 ? ` (${commentCount})` : ''}
                  </button>
                )}
                {reportsEnabled && (
                  <button
                    type="button"
                    onClick={() => { setReportQuote(''); reportModal.open() }}
                    className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg border text-sm font-medium transition-colors ${navBtnClass}`}
                  >
                    <Flag size={15} />
                    Report an error
                  </button>
                )}
              </div>
            )}

            {/* Bottom navigation — real <Link> elements so crawlers and
                middle-click/open-in-new-tab follow chapter and library links. */}
            <nav aria-label="Chapter navigation" className="mt-8 mb-8 space-y-5">
              <div className="flex items-center justify-between gap-3">
                {prevChapter ? (
                  <Link
                    to={`${readBase}/${prevChapter.chapter}`}
                    rel="prev"
                    onClick={(e) => {
                      if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && e.button === 0) {
                        setCurrentNum(prevChapter.chapter)
                      }
                    }}
                    className={`flex items-center gap-2 px-3.5 py-2.5 rounded-lg border transition-colors text-sm min-w-0 max-w-[48%] ${navBtnClass}`}
                  >
                    <ChevronLeft size={16} className="shrink-0" />
                    <div className="text-left min-w-0">
                      <div className="text-xs opacity-70">Previous</div>
                      <div className="truncate">{prevChapter.title || `Ch. ${prevChapter.chapter}`}</div>
                    </div>
                  </Link>
                ) : <div />}
                {nextChapter ? (
                  <Link
                    to={`${readBase}/${nextChapter.chapter}`}
                    rel="next"
                    onClick={(e) => {
                      if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && e.button === 0) {
                        setCurrentNum(nextChapter.chapter)
                      }
                    }}
                    className={`flex items-center gap-2 px-3.5 py-2.5 rounded-lg border transition-colors text-sm min-w-0 max-w-[48%] ${navBtnClass}`}
                  >
                    <div className="text-right min-w-0">
                      <div className="text-xs opacity-70">Next</div>
                      <div className="truncate">{nextChapter.title || `Ch. ${nextChapter.chapter}`}</div>
                    </div>
                    <ChevronRight size={16} className="shrink-0" />
                  </Link>
                ) : (
                  <Link
                    to={backPath}
                    className={`inline-flex items-center gap-2 px-4 py-2.5 rounded-lg border transition-colors text-sm font-medium ${navBtnClass}`}
                  >
                    <BookOpen size={15} />
                    Back to Book
                  </Link>
                )}
              </div>
              <div className={`flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-xs ${pt.subtleText}`}>
                <Link to={listPath} className="hover:underline">
                  {isPublic ? public_site_name : 'Books'}
                </Link>
                <span aria-hidden="true">&rsaquo;</span>
                <Link to={backPath} className="hover:underline truncate max-w-[18rem]">
                  {book.title}
                </Link>
              </div>
            </nav>
          </article>
        )}
      </div>

      {/* Drawers — lazy-loaded on demand so initial chapter paint stays lean */}
      {tocOpen && (
        <Suspense fallback={null}>
          <ReaderTOC
            open
            onClose={tocModal.close}
            book={book}
            chapters={chapters}
            currentChapter={currentNum}
            onSelect={selectChapter}
            isPublic={isPublic}
            theme={prefs.theme}
          />
        </Suspense>
      )}
      {bookmarks.isOpen && <Suspense fallback={null}>
        <ReaderBookmarks t={pt} {...{ bookId, chapters, capture, progress, setProgress }} close={bookmarks.close}
          jump={(n, mark) => {
            if (n === currentNum) restorePosition(contentRef.current, bodyRef.current, mark)
            else pendingScrollRef.current = { ...mark, chapter: n }
            selectChapter(n)
          }} />
      </Suspense>}
      {settingsOpen && (
        <Suspense fallback={null}>
          <ReaderSettings
            open
            onClose={settingsModal.close}
            prefs={prefs}
            setPrefs={setPrefs}
            hasSource={hasSource}
          />
        </Suspense>
      )}
      {searchOpen && (
        <Suspense fallback={null}>
          <ReaderSearch
            open
            onClose={searchModal.close}
            bookId={bookId}
            onNavigate={selectChapter}
            theme={prefs.theme}
            api={readerApi}
          />
        </Suspense>
      )}
      {termsOpen && (
        <Suspense fallback={null}>
          <ReaderTerms
            open
            onClose={termsModal.close}
            bookId={bookId}
            chapterNumber={currentNum}
            theme={prefs.theme}
            api={readerApi}
            scope={scope}
            canEdit={canEdit}
            // Opening another modal swaps the `modal` param, which closes this
            // one on its own — an explicit close() first would navigate(-1) and
            // race the push (see the ReaderTOC note). Back returns here.
            onEditEntity={(id) => entityModal.open(id)}
          />
        </Suspense>
      )}
      {/* Highlight prose → a "Report this" pill over the selection. The pill is
          fixed-positioned, so it lives here rather than inside the article. */}
      {reportsEnabled && !reportOpen && (
        <SelectionReportButton
          containerRef={bodyRef}
          theme={prefs.theme}
          onReport={(text) => { setReportQuote(text); reportModal.open() }}
        />
      )}
      {reportOpen && (
        <Suspense fallback={null}>
          <ReportErrorModal
            open
            onClose={reportModal.close}
            bookId={Number(bookId)}
            bookTitle={book?.title}
            chapters={chapters}
            defaultChapter={currentNum}
            initialQuote={reportQuote}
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
            chapterNumber={currentNum}
            themeMode={prefs.theme}
          />
        </Suspense>
      )}

      {/* Footnote popover (modeless, non-blocking) */}
      <FootnotePopover
        footnote={activeFootnote}
        theme={prefs.theme}
        onClose={closeFootnote}
      />

      {/* Glossary-term note, same popover with the term as its label */}
      <FootnotePopover
        footnote={activeTerm}
        theme={prefs.theme}
        onClose={closeTerm}
        onMouseEnter={cancelTermClose}
        onMouseLeave={closeTermSoon}
      />

      {/* Entity edit modal */}
      {editingEntity && (
        <Suspense fallback={null}>
          <EntityFormModal
            entity={editingEntity}
            onClose={entityModal.close}
            onSaved={() => { entityModal.close(); reloadEntities() }}
          />
        </Suspense>
      )}
    </div>
  )
}
