import { useState } from 'react'
import { ArrowRightLeft, Check, X } from 'lucide-react'
import { startTransfer, transferResult, STATE_KEY } from '../../lib/siteTransfer'

function hostOf(url) {
  try { return new URL(url).host } catch { return '' }
}

function readState() {
  try { return localStorage.getItem(STATE_KEY) } catch { return null }
}

// After a domain move: offer to bring a reader's progress over from the old
// domain (lib/siteTransfer.js), and report a finished transfer once. Hidden when
// previous_site_url is blank and once done or dismissed. Not hidden for readers
// who already have progress here: most returning readers arrive through an old
// chapter link and have read a page before they ever see the Library, and the
// merge never overwrites anything this browser already has.
export default function SiteTransferBanner({ previousSiteUrl, t }) {
  const [result, setResult] = useState(() => transferResult())
  const [state, setState] = useState(readState)
  const oldHost = hostOf(previousSiteUrl)

  const dismiss = () => {
    try { localStorage.setItem(STATE_KEY, 'dismissed') } catch { /* ignore */ }
    setState('dismissed')
  }

  const box = `mb-8 flex items-start gap-3 rounded-lg border ${t.divider} ${t.panelSurface} px-4 py-3 text-sm`
  const close = (onClick) => (
    <button type="button" onClick={onClick} aria-label="Dismiss"
      className={`ml-auto shrink-0 p-1 rounded ${t.toggleInactive}`}>
      <X size={14} />
    </button>
  )

  if (result && result.status !== 'rejected') {
    const msg = result.status === 'done' && result.books > 0
      ? `Welcome back! Your reading progress for ${result.books} ${result.books === 1 ? 'novel' : 'novels'} came over from ${oldHost}.`
      : `Welcome back! There was no saved reading progress on ${oldHost} to bring over.`
    return (
      <div className={box} role="status">
        <Check size={16} className="mt-0.5 shrink-0 text-emerald-500" />
        <p className={t.bodyText}>{msg}</p>
        {close(() => setResult(null))}
      </div>
    )
  }

  if (!oldHost || state === 'dismissed' || state === 'done') return null

  return (
    <div className={box}>
      <ArrowRightLeft size={16} className="mt-0.5 shrink-0 text-indigo-500" />
      <p className={t.bodyText}>
        Read with us at <span className="font-medium">{oldHost}</span>? We&apos;ve moved here.{' '}
        <button type="button" className={`font-medium underline-offset-2 hover:underline ${t.link}`}
          onClick={() => window.location.assign(startTransfer(previousSiteUrl))}>
          Bring your reading progress over
        </button>
      </p>
      {close(dismiss)}
    </div>
  )
}
