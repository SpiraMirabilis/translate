import { useState, useEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { MessageSquare, Trash2, Check, X, Ban, Sparkles, Loader2, ChevronDown, ChevronUp, Shield } from 'lucide-react'
import ModeratorAccounts from '../components/ModeratorAccounts'
import { bookForumLink, categories } from '../lib/comments'
import { api } from '../services/api'
import { useSite } from '../App'

const STATUS_TABS = [
  { value: 'pending',  label: 'Pending',  color: 'bg-amber-500/20 text-amber-300' },
  { value: 'approved', label: 'Approved', color: 'bg-emerald-500/20 text-emerald-300' },
  { value: 'blocked',  label: 'Blocked',  color: 'bg-rose-500/20 text-rose-300' },
  { value: 'deleted',  label: 'Deleted',  color: 'bg-slate-500/20 text-slate-400' },
]

function relTime(iso) {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (!t) return iso
  const diff = (Date.now() - t) / 1000
  if (diff < 60) return 'just now'
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  if (diff < 604800) return `${Math.floor(diff / 86400)}d ago`
  return new Date(iso).toLocaleString()
}

export default function CommentsAdmin() {
  const { site_name } = useSite()
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState('pending')
  const [discussions, setDiscussions] = useState(false)
  const [offset, setOffset] = useState(0)
  const [expanded, setExpanded] = useState(null)
  const [busy, setBusy] = useState({})
  const [changingBan, setChangingBan] = useState(null)
  const [showMods, setShowMods] = useState(false)
  const [showBans, setShowBans] = useState(false)

  const { data: commentsData, isPending: loading } = useQuery({
    queryKey: ['comments', filter, discussions, offset],
    queryFn: () => api.listComments({ status: filter, discussions, offset, limit: 200 }),
  })
  const items = commentsData?.items || []

  const { data: bansData, isError: bansError, refetch: reloadBans } = useQuery({
    queryKey: ['comment-bans'],
    staleTime: 0,
    queryFn: () => api.listCommentBans(),
  })
  const bans = bansData?.items || []
  const ipBans = new Map(bans.filter(b => b.kind === 'ip').map(b => [b.value, b]))

  const invalidateComments = () => queryClient.invalidateQueries({ queryKey: ['comments'] })
  const invalidateBans = () => queryClient.invalidateQueries({ queryKey: ['comment-bans'] })

  useEffect(() => {
    document.title = `Comments | ${site_name}`
    return () => { document.title = site_name }
  }, [site_name])

  const setItemBusy = (id, val) => setBusy(prev => ({ ...prev, [id]: val }))

  const moderate = async (c, change) => {
    setItemBusy(c.id, true)
    try {
      if (change === 'split' || change === 'move') {
        const split = change === 'split'
        const value = prompt(split ? 'Title for the new topic (includes all nested replies)' : 'Destination topic ID (includes all nested replies)')?.trim()
        if (!value) return
        if (!split && !/^[1-9][0-9]*$/.test(value)) return alert('Enter a numeric topic ID.')
        if (split && value.length > 120) return alert('Use 120 characters or fewer.')
        await api.relocateReply(c.topic_id, c.id, split ? { title: value } : { destination: Number(value) })
      } else {
        await api.moderateTopic(c.topic_id, change)
      }
      invalidateComments()
    } catch (e) {
      alert(e.message || 'Topic update failed.')
    } finally { setItemBusy(c.id, false) }
  }

  const handleStatus = async (id, newStatus) => {
    setItemBusy(id, true)
    try {
      await api.updateCommentAdmin(id, { status: newStatus })
      invalidateComments()
    } catch (e) {
      alert(e.message || 'Status update failed.')
    } finally { setItemBusy(id, false) }
  }

  const handleSoftDelete = async (id) => {
    if (!confirm('Hide this comment from readers? Admins can still read and restore it.')) return
    setItemBusy(id, true)
    try {
      await api.deleteCommentAdmin(id, true)
      invalidateComments()
    } catch (e) {
      alert(e.message || 'Soft delete failed.')
    } finally { setItemBusy(id, false) }
  }

  const handleHardDelete = async (id) => {
    if (!confirm('Hard-delete this comment? Will fail if it has replies.')) return
    setItemBusy(id, true)
    try {
      await api.deleteCommentAdmin(id, false)
      invalidateComments()
    } catch (e) {
      alert(e.message || 'Hard delete failed.')
    } finally { setItemBusy(id, false) }
  }

  const handleBan = async (kind, value, reason) => {
    if (!value) return
    const prompt = kind === 'ip'
      ? `Block ${value} locally and on Cloudflare? This affects everyone using this IP.`
      : `Ban ${kind} = ${value}?`
    if (!confirm(prompt)) return
    setChangingBan(value)
    try {
      const result = await api.createCommentBan({ kind, value, reason })
      if (kind === 'ip' && !result.cf_pushed) {
        alert('Local ban saved. Cloudflare did not confirm the block. Use Retry Cloudflare to try again.')
      } else if (kind !== 'ip') {
        alert(`Banned ${kind} ${value}`)
      }
    } catch (e) {
      alert(e.message || 'Ban failed.')
    } finally {
      await invalidateBans()
      setChangingBan(null)
    }
  }

  const handleRerunAutomod = async (id) => {
    setItemBusy(id, true)
    try {
      const result = await api.rerunAutomod(id)
      alert(`Verdict: ${result.verdict}\nReason: ${result.reason}`)
      invalidateComments()
    } catch (e) {
      alert(e.message || 'Automod failed.')
    } finally { setItemBusy(id, false) }
  }

  const handleUnban = async ban => {
    const prompt = ban.kind === 'ip' && ban.cf_pushed
      ? `Unban ${ban.value} locally and on Cloudflare?`
      : `Remove the local ban on ${ban.value}?`
    if (!confirm(prompt)) return
    setChangingBan(ban.value)
    try {
      await api.removeCommentBan(ban.id)
    } catch (e) {
      alert(e.message || 'Unban failed.')
    } finally {
      await invalidateBans()
      setChangingBan(null)
    }
  }

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <div className="flex items-center gap-3 mb-6">
        <MessageSquare size={24} className="text-indigo-400" />
        <h1 className="text-2xl font-bold text-slate-100">Comments</h1>
      </div>

      {/* Tabs */}
      <div className="flex gap-1 mb-4 flex-wrap">
        <label className="flex gap-2 items-center text-sm text-slate-300 mr-3">
          <input type="checkbox" checked={discussions} onChange={e => { setDiscussions(e.target.checked); setOffset(0) }} />
          Discussion Board only
        </label>
        {STATUS_TABS.map(tab => (
          <button
            key={tab.value}
            onClick={() => { setFilter(tab.value); setOffset(0) }}
            className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
              filter === tab.value
                ? 'bg-indigo-600 text-white'
                : 'bg-slate-800 text-slate-400 hover:text-slate-200 hover:bg-slate-700'
            }`}
          >
            {tab.label}
          </button>
        ))}
        <button className="px-3 py-1.5 rounded-lg text-sm bg-slate-800 text-slate-300" onClick={() => setShowMods(v => !v)}>Moderators</button>
        <button
          onClick={() => setShowBans(v => !v)}
          className={`ml-auto px-3 py-1.5 rounded-lg text-sm font-medium inline-flex items-center gap-1.5 transition-colors ${
            showBans
              ? 'bg-rose-600 text-white'
              : 'bg-slate-800 text-slate-400 hover:text-slate-200 hover:bg-slate-700'
          }`}
        >
          <Shield size={14} /> Bans ({bans.length})
        </button>
      </div>

      {bansError && <p role="alert" className="mb-3 text-sm text-amber-300">
        Could not load IP bans. <button className="underline" onClick={() => reloadBans()}>Retry</button>
      </p>}
      {showMods && <ModeratorAccounts />}
      {/* Bans panel */}
      {showBans && (
        <div className="mb-4 p-3 bg-slate-900 border border-slate-700 rounded-lg">
          <h3 className="text-sm font-semibold text-slate-200 mb-2">Active bans</h3>
          {bans.length === 0 ? (
            <p className="text-sm text-slate-500">No active bans.</p>
          ) : (
            <div className="space-y-1">
              {bans.map(b => (
                <div key={b.id} className="flex items-center gap-2 text-sm">
                  <span className="font-mono text-xs px-2 py-0.5 rounded bg-slate-800 text-slate-300">{b.kind}</span>
                  <span className="font-mono text-slate-300 truncate">{b.value}</span>
                  {b.kind === 'ip' && b.cf_pushed === 1 && (
                    <span className="text-xs px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300" title="Pushed to Cloudflare edge">CF</span>
                  )}
                  {b.reason && <span className="text-xs text-slate-500 truncate flex-1">— {b.reason}</span>}
                  <button disabled={!!changingBan} onClick={() => handleUnban(b)} className="ml-auto text-rose-400 hover:text-rose-300 text-xs">
                    Remove
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {(offset > 0 || items.length === 200) && <div className="flex gap-4 text-sm text-indigo-300 mb-3">
        {offset > 0 && <button onClick={() => setOffset(offset - 200)}>Previous</button>}
        {items.length === 200 && <button onClick={() => setOffset(offset + 200)}>Next</button>}
      </div>}
      {/* Comments list */}
      {loading ? (
        <div className="flex justify-center py-16">
          <Loader2 size={28} className="animate-spin text-indigo-400" />
        </div>
      ) : items.length === 0 ? (
        <div className="text-center py-16 text-slate-500">
          <MessageSquare size={40} className="mx-auto mb-3 opacity-30" />
          <p>No {filter} comments.</p>
        </div>
      ) : (
        <div className="space-y-2">
          {items.map(c => {
            const isExp = expanded === c.id
            const ip = c.ip && c.ip !== 'unknown' ? c.ip : null
            const ban = ipBans.get(ip)
            return (
              <div key={c.id} className="card border border-slate-700 rounded-lg overflow-hidden">
                <div className="p-3">
                  <div className="flex items-center gap-2 text-sm mb-1.5 flex-wrap">
                    <span className="font-medium text-slate-200">{c.display_name}</span>
                    <span className="text-xs text-slate-500 font-mono">#{(c.commenter_uuid || '').slice(-8)}</span>
                    <span className="text-xs text-slate-500">·</span>
                    {c.topic_id ? <a className="text-xs text-indigo-300 hover:underline break-all"
                      href={`/library/discussions/${c.topic_id}?post=${c.id}`}>Topic #{c.topic_id} · {c.topic_title} · Post #{c.id}</a>
                      : <span className="text-xs text-slate-500">book {c.book_id} ch {c.chapter_number}</span>}
                    {c.parent_id && <span className="text-xs text-slate-500">· reply to #{c.parent_id}</span>}
                    <span className="text-xs text-slate-500">· {relTime(c.created_at)}</span>
                    {c.edited_at && <span className="text-xs text-slate-500 italic">· edited</span>}
                    {c.automod_state && (
                      <span className={`text-xs px-1.5 py-0.5 rounded ${
                        c.automod_state === 'genuine' ? 'bg-emerald-500/20 text-emerald-300'
                        : c.automod_state === 'spam' ? 'bg-rose-500/20 text-rose-300'
                        : c.automod_state === 'unsure' ? 'bg-amber-500/20 text-amber-300'
                        : 'bg-slate-700 text-slate-400'
                      }`} title={c.automod_reason || ''}>
                        AI: {c.automod_state}
                      </span>
                    )}
                    <div className="ml-auto flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-mono text-slate-300 break-all">IP {ip || 'unknown'}</span>
                      {ip && bansData && !bansError && (changingBan === ip
                        ? <Loader2 aria-label="Updating IP ban" size={14} className="animate-spin text-slate-300" />
                        : ban ? <>
                          {ban.cf_pushed
                            ? <span className="text-rose-300">Cloudflare banned</span>
                            : <span className="text-amber-300">Local ban</span>}
                          {!ban.cf_pushed && <button disabled={!!changingBan} className="text-amber-300 hover:underline"
                            onClick={() => handleBan('ip', ip, ban.reason)}>Retry Cloudflare</button>}
                          <button disabled={!!changingBan} onClick={() => handleUnban(ban)}
                            className="rounded bg-emerald-500/10 px-2 py-1 text-emerald-300 hover:bg-emerald-500/20">
                            Unban IP
                          </button>
                        </> : <button disabled={!!changingBan} onClick={() => handleBan('ip', ip, `comment #${c.id}`)}
                          className="inline-flex items-center gap-1 rounded bg-rose-500/10 px-2 py-1 text-rose-300 hover:bg-rose-500/20">
                          <Ban size={12} /> Ban IP via Cloudflare
                        </button>)}
                    </div>
                  </div>
                  <p className="text-sm text-slate-300 whitespace-pre-wrap break-words">{c.body}</p>
                  {c.status === 'deleted' && c.body === '[removed]' && (
                    <p className="mt-1 text-xs text-slate-400">No other text is stored for this comment.</p>
                  )}

                  {c.topic_id && <div className="flex flex-wrap items-center gap-3 mt-3 text-xs text-indigo-300">
                    {c.forum_book_id
                      ? <a className="hover:underline break-words" href={bookForumLink(c.forum_book_id)}>Book forum · {c.forum_book_title}</a>
                      : <select aria-label="Topic category" disabled={busy[c.id]} className="bg-slate-800 rounded p-1"
                      value={c.category} onChange={e => moderate(c, { category: e.target.value })}>
                      {Object.entries(categories).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                    </select>}
                    <button disabled={busy[c.id]} onClick={() => moderate(c, { pinned: !c.pinned })}>{c.pinned ? 'Unpin' : 'Pin'} topic</button>
                    <button disabled={busy[c.id]} onClick={() => moderate(c, { locked: !c.locked })}>{c.locked ? 'Unlock' : 'Lock'} topic</button>
                    {c.id !== c.opening_id && <>
                      <button disabled={busy[c.id]} onClick={() => moderate(c, 'move')}>Move thread</button>
                      <button disabled={busy[c.id]} onClick={() => moderate(c, 'split')}>Split into topic</button>
                    </>}
                  </div>}
                  {/* Action row */}
                  <div className="mt-2 flex flex-wrap gap-1.5 items-center">
                    {c.status !== 'approved' && (
                      <button
                        onClick={() => handleStatus(c.id, 'approved')}
                        disabled={busy[c.id]}
                        className="px-2 py-1 rounded text-xs bg-emerald-600 hover:bg-emerald-700 text-white inline-flex items-center gap-1 disabled:opacity-50"
                      >
                        <Check size={12} /> {c.status === 'deleted' ? 'Restore and approve' : 'Approve'}
                      </button>
                    )}
                    {c.status !== 'pending' && (
                      <button
                        onClick={() => handleStatus(c.id, 'pending')}
                        disabled={busy[c.id]}
                        className="px-2 py-1 rounded text-xs bg-amber-600 hover:bg-amber-700 text-white inline-flex items-center gap-1 disabled:opacity-50"
                      >
                        Re-pend
                      </button>
                    )}
                    {c.status !== 'blocked' && (
                      <button
                        onClick={() => handleStatus(c.id, 'blocked')}
                        disabled={busy[c.id]}
                        className="px-2 py-1 rounded text-xs bg-rose-600 hover:bg-rose-700 text-white inline-flex items-center gap-1 disabled:opacity-50"
                      >
                        <X size={12} /> Block
                      </button>
                    )}
                    <button
                      onClick={() => handleRerunAutomod(c.id)}
                      disabled={busy[c.id]}
                      className="px-2 py-1 rounded text-xs bg-slate-700 hover:bg-slate-600 text-slate-200 inline-flex items-center gap-1 disabled:opacity-50"
                      title="Re-run AI moderation"
                    >
                      <Sparkles size={12} /> AI
                    </button>
                    <button
                      onClick={() => setExpanded(isExp ? null : c.id)}
                      className="px-2 py-1 rounded text-xs bg-slate-800 hover:bg-slate-700 text-slate-300 inline-flex items-center gap-1"
                    >
                      {isExp ? <ChevronUp size={12} /> : <ChevronDown size={12} />} Details
                    </button>
                  </div>

                  {/* Expanded details */}
                  {isExp && (
                    <div className="mt-3 pt-3 border-t border-slate-700 grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs text-slate-400">
                      <div>
                        <span className="font-medium text-slate-300">UUID:</span>{' '}
                        <span className="font-mono break-all">{c.commenter_uuid}</span>
                        <button
                          onClick={() => handleBan('uuid', c.commenter_uuid, `comment #${c.id}`)}
                          className="ml-2 text-rose-400 hover:text-rose-300 inline-flex items-center gap-1"
                        >
                          <Ban size={10} /> ban UUID
                        </button>
                      </div>
                      <div>
                        <span className="font-medium text-slate-300">Email:</span>{' '}
                        <span className="font-mono break-all">{c.email || '(none)'}</span>
                        {c.email && (
                          <button
                            onClick={() => handleBan('email', c.email, `comment #${c.id}`)}
                            className="ml-2 text-rose-400 hover:text-rose-300 inline-flex items-center gap-1"
                          >
                            <Ban size={10} /> ban email
                          </button>
                        )}
                      </div>
                      <div>
                        <span className="font-medium text-slate-300">User-Agent:</span>{' '}
                        <span className="break-all opacity-80">{c.user_agent || '(none)'}</span>
                      </div>
                      {c.automod_reason && (
                        <div className="sm:col-span-2">
                          <span className="font-medium text-slate-300">AI reason:</span>{' '}
                          {c.automod_reason}
                        </div>
                      )}
                      <div className="sm:col-span-2 flex gap-2 pt-2">
                        {c.status !== 'deleted' && <button
                          onClick={() => handleSoftDelete(c.id)}
                          className="px-2 py-1 rounded bg-slate-700 hover:bg-slate-600 text-slate-200 inline-flex items-center gap-1"
                        >
                          <Trash2 size={12} /> Soft-delete
                        </button>}
                        <button
                          onClick={() => handleHardDelete(c.id)}
                          className="px-2 py-1 rounded bg-rose-700 hover:bg-rose-600 text-white inline-flex items-center gap-1"
                        >
                          <Trash2 size={12} /> Hard-delete
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
