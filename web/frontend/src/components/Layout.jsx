import '../admin.css'
import { useState, useEffect } from 'react'
import { Outlet, NavLink, useMatch, useLocation } from 'react-router-dom'
import PromptHost from './jobs/PromptHost'
import ErrorBoundary from './ErrorBoundary'
import { useJobs } from '../hooks/useJobs'
import { useWs, useSite } from '../App'
import { api } from '../services/api'
import {
  PanelLeft, Layers, Languages, BookOpen, Database, ListChecks, Settings, HelpCircle, Wifi, WifiOff, Menu, X, ScrollText, MessageSquarePlus, MessageSquare, Users, Asterisk, Flag, CloudDownload, Newspaper, FileSearch
} from 'lucide-react'

const nav = [
  { to: '/',                icon: Languages,        label: 'Translate',       badgeKey: 'jobs' },
  { to: '/books',           icon: BookOpen,          label: 'Books'           },
  { to: '/studio',          icon: Layers,            label: 'Book studio'     },
  { to: '/entities',        icon: Database,          label: 'Entities'        },
  { to: '/queue',           icon: ListChecks,        label: 'Queue'           },
  { to: '/scraping',        icon: CloudDownload,     label: 'Scraping',        badgeKey: 'scrape',
    // Sub-pages show under their parent while you're in that section.
    children: [{ to: '/scraping/gaps', icon: FileSearch, label: 'Gaps', badgeKey: 'gaps' }] },
  { to: '/novelupdates',    icon: Newspaper,         label: 'NovelUpdates',    badgeKey: 'nu' },
  { to: '/recommendations', icon: MessageSquarePlus, label: 'Recommendations', badgeKey: 'recs' },
  { to: '/comments',        icon: MessageSquare,     label: 'Comments',        badgeKey: 'comments' },
  { to: '/error-reports',   icon: Flag,              label: 'Error Reports',   badgeKey: 'reports' },
  { to: '/footnotes',       icon: Asterisk,          label: 'Footnotes'       },
  { to: '/api-logs',        icon: ScrollText,        label: 'API Logs'        },
  { to: '/reader-stats',    icon: Users,             label: 'Reader Stats'    },
  { to: '/settings',        icon: Settings,          label: 'Settings'        },
  { to: '/help',            icon: HelpCircle,        label: 'Help'            },
]

export default function Layout() {
  const [adminCompact, setCompact] = useState(() => localStorage.getItem('adminCompact') === 'yes')
  const editing = useMatch('/books/:bookId/chapters/:chapterNum/edit')
  const [editorCompact, setEditorCompact] = useState(true)
  const compact = editing ? editorCompact : adminCompact
  const { connected } = useWs()
  const { site_name } = useSite()
  const [mobileOpen, setMobileOpen] = useState(false)
  const [newRecsCount, setNewRecsCount] = useState(0)
  const [unreadRepliesCount, setUnreadRepliesCount] = useState(0)
  const [pendingCommentsCount, setPendingCommentsCount] = useState(0)
  const [newReportsCount, setNewReportsCount] = useState(0)
  const [scrapeAttentionCount, setScrapeAttentionCount] = useState(0)
  const [nuAttentionCount, setNuAttentionCount] = useState(0)
  const [gapsCount, setGapsCount] = useState(0)
  const { pathname } = useLocation()
  // A section's sub-links show while you're on it or one of its sub-pages.
  const inSection = to => pathname === to || pathname.startsWith(`${to}/`)

  useEffect(() => {
    const fetchCounts = () => {
      api.countRecommendations('new')
        .then(data => setNewRecsCount(data.count || 0))
        .catch(e => console.warn('Failed to load recommendations badge count:', e))
      api.countUnreadReplies()
        .then(data => setUnreadRepliesCount(data.count || 0))
        .catch(e => console.warn('Failed to load reply badge count:', e))
      api.countCommentsAdmin('pending')
        .then(data => setPendingCommentsCount(data.count || 0))
        .catch(e => console.warn('Failed to load comments badge count:', e))
      api.countErrorReports('new')
        .then(data => setNewReportsCount(data.count || 0))
        .catch(e => console.warn('Failed to load error-report badge count:', e))
      // A job blocked on a challenge, a switched-on book failing or held, or a pause.
      api.scrapeCount()
        .then(data => setScrapeAttentionCount(data.count || 0))
        .catch(e => console.warn('Failed to load scrape badge count:', e))
      // A held series, a book waiting on a human decision, a blocked NU job, or a lane hold.
      // Gap findings with the real text ready to Replace, or still waiting for it.
      api.gapsCount()
        .then(data => setGapsCount(data.count || 0))
        .catch(e => console.warn('Failed to load gaps badge count:', e))
      api.nuCount()
        .then(data => setNuAttentionCount(data.count || 0))
        .catch(e => console.warn('Failed to load NovelUpdates badge count:', e))
    }
    fetchCounts()
    const interval = setInterval(fetchCounts, 5 * 60 * 1000)
    return () => clearInterval(interval)
  }, [])

  const { active } = useJobs()

  // New requests and unread email replies both surface on the Recommendations nav item.
  // The Translate badge counts live translations — prompts can now arrive while
  // you are on any page, so the nav is where you notice them.
  const badges = {
    recs: newRecsCount + unreadRepliesCount,
    comments: pendingCommentsCount,
    reports: newReportsCount,
    scrape: scrapeAttentionCount,
    nu: nuAttentionCount,
    gaps: gapsCount,
    jobs: active.length,
  }

  return (
    <div className="admin-shell flex h-screen overflow-hidden" style={editing ? { height: '100dvh' } : undefined}>
      {/* Mobile top bar */}
      <div className="md:hidden fixed top-0 left-0 right-0 z-40 flex items-center justify-between px-3 py-2 bg-slate-950 border-b border-slate-800">
        <div className="text-indigo-400 font-bold font-mono text-lg select-none">{site_name}</div>
        <div className="flex items-center gap-3">
          <div title={connected ? 'Connected' : 'Reconnecting…'}>
            {connected
              ? <Wifi size={14} className="text-emerald-400" />
              : <WifiOff size={14} className="text-rose-400 animate-pulse" />}
          </div>
          <button aria-label="Toggle navigation" className="text-slate-300 p-1" onClick={() => setMobileOpen(v => !v)}>
            {mobileOpen ? <X size={20} /> : <Menu size={20} />}
          </button>
        </div>
      </div>

      {/* Mobile nav overlay */}
      {mobileOpen && (
        <div className="md:hidden fixed inset-0 z-30 bg-black/60" onClick={() => setMobileOpen(false)}>
          <div className="absolute top-12 left-0 right-0 bottom-0 overflow-y-auto bg-slate-950 border-b border-slate-800 py-2" onClick={e => e.stopPropagation()}>
            {nav.flatMap(item => [item, ...(item.children && inSection(item.to)
              ? item.children.map(c => ({ ...c, sub: true })) : [])]).map(({ to, icon: Icon, label, badgeKey, children, sub }) => (
              <NavLink
                key={to}
                to={to}
                end={to === '/' || !!children}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) =>
                  `flex items-center gap-3 ${sub ? 'pl-11 pr-5' : 'px-5'} py-3 text-sm transition-colors
                   ${isActive
                     ? 'bg-indigo-600/20 text-indigo-300'
                     : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'}`
                }
              >
                <Icon size={16} />
                {label}
                {badgeKey && badges[badgeKey] > 0 && (
                  <span className="ml-auto min-w-[20px] h-[20px] flex items-center justify-center rounded-full bg-rose-500 text-white text-[10px] font-bold px-1.5">
                    {badges[badgeKey] > 99 ? '99+' : badges[badgeKey]}
                  </span>
                )}
              </NavLink>
            ))}
          </div>
        </div>
      )}

      <aside className={'desk-sidebar hidden md:flex ' + (compact ? 'compact' : '')}>
        <div className="desk-brand">
          {!compact && <><span><BookOpen size={20}/></span><strong className="truncate">{site_name}</strong></>}
          <button aria-label="Toggle sidebar" className="p-2 hover:text-white" onClick={() => {
            if (editing) return setEditorCompact(!compact)
            setCompact(!compact)
            localStorage.setItem('adminCompact', compact ? 'no' : 'yes')
          }}><PanelLeft size={16}/></button>
        </div>
        <nav aria-label="Administration" className="grow overflow-y-auto">
          {Object.entries({
            Workspace: ['/', '/books', '/entities', '/studio', '/footnotes'],
            Production: ['/queue', '/scraping', '/novelupdates'],
            Community: ['/comments', '/error-reports', '/recommendations', '/reader-stats'],
            System: ['/api-logs', '/settings', '/help'],
          }).map(([title, paths]) => <section key={title}>
            {!compact && <h2 className="desk-label">{title}</h2>}
            {paths.map(path => {
              const { to, icon: Icon, label, badgeKey, children } = nav.find(n => n.to === path)
              return <div key={to}>
                <NavLink to={to} end={to === '/' || !!children} title={label} aria-label={label}>
                  <Icon size={17}/>{!compact && label}
                  {badges[badgeKey] > 0 && <small>{badges[badgeKey] > 99 ? '99+' : badges[badgeKey]}</small>}
                </NavLink>
                {children && inSection(to) && children.map(c => (
                  <NavLink key={c.to} to={c.to} className="desk-sub" title={c.label} aria-label={c.label}>
                    <c.icon size={15}/>{!compact && c.label}
                    {badges[c.badgeKey] > 0 && <small>{badges[c.badgeKey] > 99 ? '99+' : badges[c.badgeKey]}</small>}
                  </NavLink>
                ))}
              </div>
            })}
          </section>)}
        </nav>
        <div className="desk-status" title={connected ? 'Connected' : 'Reconnecting'}>
          <i className={connected ? 'bg-emerald-400' : 'bg-orange-400'}/>
          {!compact && (connected ? 'Connected' : 'Reconnecting…')}
        </div>
      </aside>

      {/* Main */}
      <main className="min-w-0 flex-1 overflow-y-auto pt-12 md:pt-0">
        <Outlet />
      </main>

      {/* Interactive translation prompts, hosted globally so a book needing a
          decision reaches the user wherever they are. Boundaried because it
          renders on every admin page: a throw here would otherwise take the
          whole shell down, not just the prompt. */}
      <ErrorBoundary label="Translation prompts" silent>
        <PromptHost />
      </ErrorBoundary>
    </div>
  )
}
