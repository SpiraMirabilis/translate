import { useState } from 'react'
import { commentRequest } from '../lib/comments'

export default function ModeratorSession({ account, theme, onChange }) {
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async event => {
    event.preventDefault()
    const key = new FormData(event.currentTarget).get('key')
    setBusy(true)
    setError('')
    try {
      await commentRequest('POST', '/api/public/community/' + (account ? 'logout' : 'login'), account ? {} : { key })
      setOpen(false)
      await onChange()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return <form onSubmit={submit} className={`text-xs flex flex-wrap gap-2 items-center ${theme.subtleText}`}>
    {account ? <>
      <strong>{account.display_name} · Moderator</strong>
      <button type="submit" disabled={busy} className={theme.link}>Sign out</button>
    </> : open ? <>
      <input name="key" type="password" autoComplete="current-password" required autoFocus
        aria-label="Moderator sign-in key" placeholder="Moderator sign-in key"
        className={`px-2 py-1.5 rounded border ${theme.inputBorder} ${theme.inputBg} ${theme.inputText}`} />
      <button type="submit" disabled={busy} className={theme.link}>Sign in</button>
      <button type="button" onClick={() => { setOpen(false); setError('') }}>Cancel</button>
    </> : <button type="button" onClick={() => setOpen(true)} className="hover:underline">Moderator sign in</button>}
    {error && <span role="alert" className="text-rose-500">{error}</span>}
  </form>
}
