import {
  createBrowserRouter, createRoutesFromElements, RouterProvider,
  Route, Navigate, useLocation, useRouteError, Link,
} from 'react-router-dom'
import {
  useState, useEffect, useLayoutEffect, useRef, useCallback, createContext, useContext,
  lazy, Suspense,
} from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { queryClient } from './lib/queryClient'
import { useReaderPrefs } from './hooks/useReaderPrefs'
import { api } from './services/api'
import { libraryHome, setPublicOnly, isPublicOnly } from './lib/libraryHome'
import { takeInlineJson } from './lib/inlineData'

// Route-split both public and admin pages so each landing only parses the code
// it needs (e.g. Library never downloads markdown-it/DOMPurify/Reader, and the
// public host never downloads the admin shell). web/app_factory.py emits
// <link rel="modulepreload"> for the matched public route chunk so direct
// landings incur no extra waterfall round trip.
const Reader          = lazy(() => import('./pages/Reader'))
const Library         = lazy(() => import('./pages/Library'))
const BookDetail      = lazy(() => import('./pages/BookDetail'))
const Discussions = lazy(() => import('./pages/Discussions'))
const About           = lazy(() => import('./pages/About'))
const NotFound        = lazy(() => import('./pages/NotFound'))
const Layout          = lazy(() => import('./components/Layout'))
const AdminProviders  = lazy(() => import('./components/AdminProviders'))
const Login           = lazy(() => import('./pages/Login'))

// Admin pages are route-split: they (and their heavy deps) load on demand,
// keeping the entry chunk lean for public readers.
const Dashboard       = lazy(() => import('./pages/Dashboard'))
const Books           = lazy(() => import('./pages/Books'))
const ChapterEditor   = lazy(() => import('./pages/ChapterEditor'))
const WriteEditor     = lazy(() => import('./pages/WriteEditor'))
const Studio          = lazy(() => import('./pages/Studio'))
const Entities        = lazy(() => import('./pages/Entities'))
const Queue           = lazy(() => import('./pages/Queue'))
const Settings        = lazy(() => import('./pages/Settings'))
const Help            = lazy(() => import('./pages/Help'))
const Recommendations = lazy(() => import('./pages/Recommendations'))
const ErrorReports = lazy(() => import('./pages/ErrorReports'))
const Scraping = lazy(() => import('./pages/Scraping'))
const Gaps = lazy(() => import('./pages/Gaps'))
const NovelUpdates = lazy(() => import('./pages/NovelUpdates'))
const CommentsAdmin   = lazy(() => import('./pages/CommentsAdmin'))
const ApiCalls        = lazy(() => import('./pages/ApiCalls'))
const ApiLogPage      = lazy(() => import('./pages/ApiLogPage'))
const ReaderStats     = lazy(() => import('./pages/ReaderStats'))
const FootnoteCandidates = lazy(() => import('./pages/FootnoteCandidates'))
const FootnoteReview  = lazy(() => import('./pages/FootnoteReview'))

function PageSpinner() {
  return (
    <div className="flex justify-center items-center py-24">
      <Loader2 size={28} className="animate-spin text-indigo-400" />
    </div>
  )
}

// Wrap a lazy route element in the shared Suspense fallback.
const lazyEl = (el) => <Suspense fallback={<PageSpinner />}>{el}</Suspense>
const pubEl  = (el) => <Suspense fallback={null}>{el}</Suspense>

// ------------------------------------------------------------------
// Site context — branding strings (site_name, public_site_name) shared app-wide
// ------------------------------------------------------------------
const DEFAULT_SITE_INFO = {
  site_name: 'T9',
  public_site_name: 'Boonnovels',
  library_title: '',
  nu_forum_username: '',
  azw3_available: false,
  previous_site_url: '',
  contact_email: '',
  abuse_email: '',
}
const SiteContext = createContext(DEFAULT_SITE_INFO)
export const useSite = () => useContext(SiteContext)

function SiteProvider({ children }) {
  const inlineSite = takeInlineJson('site-data')
  const [info, setInfo] = useState(() => (
    inlineSite?.data ? { ...DEFAULT_SITE_INFO, ...inlineSite.data } : DEFAULT_SITE_INFO
  ))
  useEffect(() => {
    if (inlineSite?.data) return
    api.getSiteInfo().then(setInfo).catch(e => console.warn('Failed to load site info:', e))
  }, [inlineSite])
  return <SiteContext.Provider value={info}>{children}</SiteContext.Provider>
}

// ------------------------------------------------------------------
// Auth context — lets route elements (created once at module scope for the
// data router) read live auth state without the router being rebuilt.
// ------------------------------------------------------------------
const AuthContext = createContext({ authState: null, onLoginSuccess: () => {} })

// ------------------------------------------------------------------
// WebSocket context — single connection, all pages share it
// ------------------------------------------------------------------
const WsContext = createContext(null)
export const useWs = () => useContext(WsContext)

function WsProvider({ children }) {
  const [connected, setConnected] = useState(false)
  const wsRef = useRef(null)
  const reconnectTimer = useRef(null)
  const listenersRef = useRef(new Set())
  const everConnectedRef = useRef(false)
  const unmountedRef = useRef(false)

  const subscribe = useCallback((fn) => {
    listenersRef.current.add(fn)
    return () => listenersRef.current.delete(fn)
  }, [])

  // Deliver a message to every listener. Each call is isolated so one bad
  // listener can't prevent the rest from receiving the message.
  const deliver = useCallback((msg) => {
    listenersRef.current.forEach(fn => {
      try { fn(msg) } catch { /* ignore listener errors */ }
    })
  }, [])

  const connect = useCallback(() => {
    if (unmountedRef.current) return
    if (wsRef.current?.readyState === WebSocket.OPEN) return
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const ws = new WebSocket(`${protocol}//${location.host}/ws`)
    wsRef.current = ws

    ws.onopen    = () => {
      setConnected(true)
      clearTimeout(reconnectTimer.current)
      // Synthetic event on RE-connect (not the first open) so consumers can
      // run one-shot catch-up (refetch status/lists missed while offline).
      if (everConnectedRef.current) deliver({ type: 'ws_reconnected' })
      everConnectedRef.current = true
    }
    ws.onclose   = () => {
      setConnected(false)
      // onclose also fires AFTER unmount cleanup calls ws.close() — without
      // the guard that schedules a zombie reconnect loop nobody can stop
      // (e.g. session expiry unmounts WsProvider; re-login mounts a second
      // provider while the orphan keeps cycling until a full page reload).
      if (unmountedRef.current) return
      reconnectTimer.current = setTimeout(connect, 2000)
    }
    ws.onerror   = () => ws.close()
    ws.onmessage = (e) => {
      let msg
      try {
        msg = JSON.parse(e.data)
      } catch { return /* ignore malformed frames */ }
      deliver(msg)
    }
  }, [deliver])

  useEffect(() => {
    unmountedRef.current = false
    connect()
    return () => {
      unmountedRef.current = true
      clearTimeout(reconnectTimer.current)
      wsRef.current?.close()
    }
  }, [connect])

  return (
    <WsContext.Provider value={{ connected, subscribe }}>
      {children}
    </WsContext.Provider>
  )
}

// Snapshot at module load before takeInlineJson() removes #library-data.
const INITIAL_HAS_INLINE_LIBRARY =
  typeof document !== 'undefined' && !!document.getElementById('library-data')

function RouteErrorFallback() {
  const err = useRouteError()
  const { theme } = useReaderPrefs()
  console.error('[RouteErrorFallback]', err)
  return (
    <div className={`min-h-screen ${theme.bg} ${theme.text} flex items-center justify-center p-6`}>
      <div className="max-w-md w-full text-center space-y-4">
        <h1 className="text-xl font-semibold">Something went wrong</h1>
        <p className="text-sm opacity-75">
          We ran into an unexpected error rendering this page.
        </p>
        <div className="flex items-center justify-center gap-3">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium transition-colors"
          >
            Reload page
          </button>
          <Link
            to={libraryHome()}
            className="px-4 py-2 rounded-lg border border-current/20 text-sm font-medium hover:opacity-80 transition-opacity"
          >
            Back to Library
          </Link>
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------
// Auth gate — pathless layout route that guards all admin routes
// ------------------------------------------------------------------
function AdminGate() {
  const { authState, onLoginSuccess } = useContext(AuthContext)
  const { pathname } = useLocation()
  // While /api/auth/status is in flight, let the public-only root shell paint
  // Library immediately from its inlined #library-data instead of blocking.
  if (!authState) {
    if (pathname === '/' && INITIAL_HAS_INLINE_LIBRARY) {
      return pubEl(<Library />)
    }
    return <PageSpinner />
  }
  if (authState.public_only) {
    if (authState.public_library && pathname === '/') {
      return pubEl(<Library />)
    }
    return pubEl(<NotFound publicLibrary={!!authState.public_library} />)
  }
  const needsLogin = authState.auth_required && !authState.authenticated
  if (needsLogin) {
    return lazyEl(<Login onSuccess={onLoginSuccess} />)
  }
  return (
    <WsProvider>
      <Suspense fallback={<PageSpinner />}>
        <AdminProviders />
      </Suspense>
    </WsProvider>
  )
}

// Catch-all for unknown top-level URIs: send unauthenticated users to the
// public library (when enabled) instead of exposing the admin shell; show a
// 404 otherwise.
function UnknownRoute() {
  const { authState } = useContext(AuthContext)
  if (!authState) return <PageSpinner />
  const needsLogin = authState.auth_required && !authState.authenticated
  // The public host answers unknown paths with a real 404 server-side, so a
  // client-side navigation must not quietly bounce them to the Library.
  if (needsLogin && authState.public_library && !authState.public_only) {
    return <Navigate to={libraryHome()} replace />
  }
  return pubEl(<NotFound publicLibrary={authState.public_library} />)
}

// ------------------------------------------------------------------
// Route tree — public routes are outside the auth gate (when enabled).
// Data router (createBrowserRouter) so ChapterEditor can use useBlocker for
// its unsaved-changes navigation guard. Built once at module scope; route
// elements read live auth state via AuthContext (context flows through
// RouterProvider), so the router never needs rebuilding.
// ------------------------------------------------------------------
const router = createBrowserRouter(createRoutesFromElements(
  <Route errorElement={<RouteErrorFallback />}>
    {/* Public routes — gated server-side via auth middleware when public library is off */}
    {/* The public host retired /library (its Library is "/"); only the admin host keeps it. */}
    {!isPublicOnly() && <Route path="/library" element={pubEl(<Library />)} />}
    <Route path="/library/discussions/:topicId?" element={pubEl(<Discussions />)} />
    <Route path="/library/about" element={pubEl(<About />)} />
    <Route path="/library/book/:bookId" element={pubEl(<BookDetail />)} />
    <Route path="/library/read/:bookId/:chapterNum" element={pubEl(<Reader isPublic />)} />
    <Route path="/library/read/:bookId" element={pubEl(<BookDetail />)} />
    <Route path="/read/:bookId/:chapterNum" element={pubEl(<Reader isPublic />)} />
    <Route path="/read/:bookId" element={pubEl(<Reader isPublic />)} />
    {/* Admin routes — auth gated. Only specific paths are listed, so
        unknown URIs fall through to the catch-all below rather than
        resolving to the Dashboard. */}
    <Route element={<AdminGate />}>
      {/* Admin reader — full-screen like the public one (outside Layout), but
          on the authenticated API, so private books and drafts are readable.
          The public /read routes only ever serve what a reader could see. */}
      <Route path="/books/:bookId/read/:chapterNum" element={lazyEl(<Reader />)} />
      <Route path="/books/:bookId/read" element={lazyEl(<Reader />)} />
      <Route path="/" element={lazyEl(<Layout />)}>
        <Route index element={lazyEl(<Dashboard />)} />
        <Route path="books" element={lazyEl(<Books />)} />
        <Route path="books/:bookId" element={lazyEl(<Books />)} />
        <Route path="books/:bookId/chapters/:chapterNum/edit" element={lazyEl(<ChapterEditor />)} />
        <Route path="books/:bookId/chapters/:chapterNum/write" element={lazyEl(<WriteEditor />)} />
        <Route path="books/:bookId/api-calls" element={lazyEl(<ApiCalls />)} />
        <Route path="api-logs" element={lazyEl(<ApiLogPage />)} />
        <Route path="reader-stats" element={lazyEl(<ReaderStats />)} />
        <Route path="studio" element={lazyEl(<Studio />)} />
        <Route path="entities" element={lazyEl(<Entities />)} />
        <Route path="queue" element={lazyEl(<Queue />)} />
        <Route path="recommendations" element={lazyEl(<Recommendations />)} />
        <Route path="error-reports" element={lazyEl(<ErrorReports />)} />
        <Route path="scraping" element={lazyEl(<Scraping />)} />
        <Route path="scraping/gaps" element={lazyEl(<Gaps />)} />
        <Route path="novelupdates" element={lazyEl(<NovelUpdates />)} />
        <Route path="comments" element={lazyEl(<CommentsAdmin />)} />
        <Route path="footnotes" element={lazyEl(<FootnoteCandidates />)} />
        <Route path="footnotes/:bookId" element={lazyEl(<FootnoteReview />)} />
        <Route path="settings" element={lazyEl(<Settings />)} />
        <Route path="help" element={lazyEl(<Help />)} />
      </Route>
    </Route>
    {/* Unknown URIs — redirect unauthenticated users to /library, else 404 */}
    <Route path="*" element={<UnknownRoute />} />
  </Route>
))

const INITIAL_READER_HOST =
  typeof document !== 'undefined' && document.documentElement.hasAttribute('data-reader-host')

export default function App() {
  const [authState, setAuthState] = useState(() => (
    INITIAL_READER_HOST
      ? { authenticated: false, auth_required: true, public_library: true, public_only: true }
      : null
  ))

  // Drop the server-rendered #ssr block only after React has committed its
  // initial render into #root (never before), so crawlers and users never see
  // an empty page between JS boot and first commit.
  useLayoutEffect(() => {
    const ssr = document.getElementById('ssr')
    if (ssr) ssr.remove()
  }, [])

  useEffect(() => {
    if (INITIAL_READER_HOST) return
    api.authStatus()
      .then(state => { setPublicOnly(state?.public_only); setAuthState(state) })
      .catch(() => {
        // Fail closed for admin routes rather than mounting admin WS on transient errors.
        setAuthState({
          auth_required: true,
          authenticated: false,
          public_library: true,
          public_only: isPublicOnly(),
        })
      })
  }, [])

  // Session expiry: any authenticated API call that gets a 401 dispatches
  // this event (see services/api.js). Flip to unauthenticated so the Login
  // screen renders in place — the SPA is never unloaded, so ChapterEditor's
  // localStorage draft survives for restore after re-login.
  useEffect(() => {
    const onUnauthorized = () => {
      setAuthState(prev => (prev ? { ...prev, auth_required: true, authenticated: false } : prev))
    }
    window.addEventListener('api:unauthorized', onUnauthorized)
    return () => window.removeEventListener('api:unauthorized', onUnauthorized)
  }, [])

  const handleLoginSuccess = useCallback(
    () => setAuthState(prev => (prev ? { ...prev, authenticated: true } : prev)),
    []
  )

  return (
    <QueryClientProvider client={queryClient}>
      <SiteProvider>
        <AuthContext.Provider value={{ authState, onLoginSuccess: handleLoginSuccess }}>
          <RouterProvider router={router} />
        </AuthContext.Provider>
      </SiteProvider>
    </QueryClientProvider>
  )
}
