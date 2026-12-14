import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../services/api'

export default function ModeratorAccounts() {
  const { data, error, refetch } = useQuery({ queryKey: ['moderators'], queryFn: api.moderators })
  const [issued, setIssued] = useState(null)
  const [busy, setBusy] = useState(false)
  const change = async (account, active, form) => {
    if (account && !confirm(`${active ? 'Issue a new key for' : 'Disable'} ${account.display_name}? This signs them out everywhere.`)) return
    setBusy(true)
    setIssued(null)
    try {
      const result = account
        ? await api.changeModerator(account.id, { active })
        : await api.createModerator(Object.fromEntries(new FormData(form)))
      setIssued(result.key)
      form?.reset()
      await refetch()
    } catch (e) {
      alert(e.message)
    } finally {
      setBusy(false)
    }
  }
  return <div className="mb-5 p-4 rounded-lg bg-slate-900 space-y-3 text-sm text-slate-300">
    <p>Moderators can post with a badge, remove public comments, and manage topics. They have no access to the admin panel.</p>
    <form className="flex flex-wrap gap-2" onSubmit={e => { e.preventDefault(); change(null, true, e.currentTarget) }}>
      <input required name="display_name" maxLength={40} placeholder="Public name" aria-label="Public name" className="bg-slate-800 rounded px-3 py-2" />
      <input required name="email" type="email" maxLength={255} placeholder="Private email" aria-label="Private email" className="bg-slate-800 rounded px-3 py-2" />
      <button disabled={busy} className="px-3 py-2 bg-indigo-600 text-white rounded">Add moderator</button>
    </form>
    {issued && <div className="rounded border border-amber-600 p-3 space-y-2">
      <p>Save this sign-in key now. It is shown once. Share it privately with the moderator for use on the Discussion Board.</p>
      <code className="block select-all break-all text-amber-300">{issued}</code>
      <button onClick={() => setIssued(null)} className="underline">Dismiss</button>
    </div>}
    {error && <p role="alert">{error.message}</p>}
    {data?.items.map(a => <div className="flex items-center flex-wrap gap-3" key={a.id}>
      <strong>{a.display_name}</strong><span>{a.email}</span>
      <button disabled={busy} className="text-indigo-300" onClick={() => change(a, true)}>{a.active ? 'Rotate key' : 'Reactivate'}</button>
      {!!a.active && <button disabled={busy} className="text-rose-400" onClick={() => change(a, false)}>Disable</button>}
    </div>)}
  </div>
}
