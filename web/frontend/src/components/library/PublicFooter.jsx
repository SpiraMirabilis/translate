import { Link } from 'react-router-dom'
import { Rss } from 'lucide-react'
import { libraryHome } from '../../lib/libraryHome'
import { useErrorReportsEnabled } from '../../hooks/useErrorReportsEnabled'

// The quiet links every public page ends with. The Library passes handlers so
// its modals open in place (filters kept); other pages link to the Library
// with the modal's URL param.
export default function PublicFooter({ t, siteName, onRecommend, onReport, className = 'max-w-6xl' }) {
  const reportsEnabled = useErrorReportsEnabled()
  const link = `${t.footerLink} transition-colors`
  const action = (label, modal, handler) => handler
    ? <button type="button" onClick={handler} className={link}>{label}</button>
    : <Link to={libraryHome(`?modal=${modal}`)} className={link}>{label}</Link>
  return (
    <footer className={`mt-8 border-t ${t.divider}`}>
      <div className={`${className} mx-auto px-4 sm:px-6 py-6 flex flex-wrap items-center justify-between gap-x-6 gap-y-3 text-sm ${t.footerText}`}>
        <Link to={libraryHome()} className={`font-serif font-semibold ${t.title}`}>{siteName}</Link>
        <nav aria-label="Site" className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <Link to="/library/discussions" className={link}>Discussion</Link>
          <Link to="/library/about" className={link}>About</Link>
          {action('Recommend a novel', 'recommend', onRecommend)}
          {reportsEnabled && action('Report an error', 'report', onReport)}
          <a href="/api/public/feed.rss" className={`inline-flex items-center gap-1.5 ${link}`}><Rss size={13} /> RSS</a>
        </nav>
      </div>
    </footer>
  )
}
