import { useState } from 'react'
import { CornerDownRight, Edit2, Trash2, Loader2, Check, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import { postLink } from '../lib/comments'
import MarkdownView from './MarkdownView'
import { relativeTime } from '../lib/relativeTime'

export default function CommentItem({
  comment,
  ownUuid,
  onReply,
  onEdit,
  onDelete,
  theme = {},
}) {
  const [editing, setEditing] = useState(false)
  const [editTitle, setEditTitle] = useState(comment.topicTitle || '')
  const [editBody, setEditBody] = useState(comment.body || '')
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState('')

  const isOwn = !!comment.is_own || (ownUuid && comment.commenter_uuid === ownUuid)
  const isDeleted = comment.status === 'deleted'

  const handleEditSave = async () => {
    if (!editBody.trim()) return
    setBusy(true)
    setActionError('')
    try {
      await onEdit(comment.id, editBody.trim(), comment.topicTitle ? editTitle.trim() : undefined)
      setEditing(false)
    } catch (e) {
      setActionError(e.message || 'Failed to save changes.')
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteConfirm = async () => {
    setBusy(true)
    setActionError('')
    try {
      await onDelete(comment.id)
      setConfirmingDelete(false)
    } catch (e) {
      setActionError(e.message || 'Failed to delete comment.')
    } finally {
      setBusy(false)
    }
  }

  const cardBg = theme.cardBg || 'bg-white'
  const cardBorder = theme.cardBorder || 'border-stone-200'
  const nameCls = theme.nameText || 'text-gray-900'
  // Full literal hover class from the theme bundle — `hover:${nameCls}` is
  // invisible to the Tailwind scanner, so that CSS was never generated.
  const hoverNameCls = theme.hoverNameText || 'hover:text-gray-900'
  const timeCls = theme.subtleText || 'text-gray-500'
  const bodyCls = theme.bodyText || 'text-gray-800'

  return (
    <div id={comment.topic_id ? `post-${comment.id}` : undefined} className={`scroll-mt-6 rounded-lg border ${cardBorder} ${cardBg} p-3`}>
      <div className="flex items-baseline gap-2 flex-wrap">
        <span className={`font-medium text-sm ${nameCls}`}>
          {comment.display_name || 'Anonymous'}
          {comment.author?.moderator && <span className="ml-2 rounded bg-indigo-600 text-white text-[11px] px-1.5 py-0.5">Moderator</span>}
          {!isDeleted && comment.fingerprint && (
            <span className={`ml-1 text-[11px] font-normal font-mono opacity-60 ${timeCls}`}>
              ({comment.fingerprint})
            </span>
          )}
        </span>
        <span className={`text-xs ${timeCls}`}>{relativeTime(comment.created_at)}</span>
        {comment.topic_id && (
          <Link className={`text-xs hover:underline ${timeCls}`} to={postLink(comment.topic_id, comment.id, comment.page)}>
            #{comment.id}
          </Link>
        )}
        {comment.edited_at && !isDeleted && (
          <span className={`text-xs italic ${timeCls}`}>(edited)</span>
        )}
      </div>

      <div className="mt-1.5">
        {editing ? (
          <div className="space-y-2">
            {comment.topicTitle && <input aria-label="Topic title" value={editTitle} maxLength={120}
              onChange={e => setEditTitle(e.target.value)}
              className={`w-full px-2 py-1.5 rounded border text-sm ${theme.inputBorder} ${theme.inputBg} ${theme.inputText}`} />}
            <textarea
              value={editBody}
              onChange={e => setEditBody(e.target.value)}
              rows={4}
              maxLength={4000}
              className={`w-full px-2 py-1.5 rounded border text-sm ${theme.inputBorder || 'border-gray-300'} ${theme.inputBg || 'bg-white'} ${theme.inputText || 'text-gray-900'}`}
            />
            <div className="flex gap-1.5 justify-end">
              <button
                onClick={() => { setEditing(false); setEditBody(comment.body || ''); setActionError('') }}
                className={`px-2 py-1 rounded text-xs ${timeCls} ${hoverNameCls}`}
                disabled={busy}
              >
                <X size={12} className="inline -mt-0.5" /> Cancel
              </button>
              <button
                onClick={handleEditSave}
                disabled={busy || !editBody.trim()}
                className="px-3 py-1 rounded text-xs bg-indigo-600 text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {busy ? <Loader2 size={12} className="inline animate-spin" /> : <Check size={12} className="inline -mt-0.5" />} Save
              </button>
            </div>
          </div>
        ) : (
          <MarkdownView
            source={isDeleted ? '*[removed]*' : comment.body}
            className={`text-sm leading-relaxed ${bodyCls} ${isDeleted ? 'italic opacity-60' : ''}`}
          />
        )}
      </div>

      {!isDeleted && !editing && (
        <div className="mt-2 flex flex-wrap gap-3 text-xs items-center">
          {onReply && comment.depth < 5 && (
            <button onClick={() => onReply(comment)} className={`${timeCls} ${hoverNameCls} inline-flex items-center gap-1`}>
              <CornerDownRight size={12} /> Reply
            </button>
          )}
          {theme.relocate && comment.parent_id && <>
            <button className={timeCls} onClick={() => theme.relocate(comment, false)}>Move thread</button>
            <button className={timeCls} onClick={() => theme.relocate(comment, true)}>Split thread</button>
          </>}
          {(isOwn || theme.canModerate) && (
            confirmingDelete ? (
              <span className="inline-flex items-center gap-2">
                <span className="text-rose-500 font-medium">Delete?</span>
                <button
                  type="button"
                  onClick={handleDeleteConfirm}
                  disabled={busy}
                  className="text-rose-500 hover:underline font-semibold disabled:opacity-50"
                >
                  {busy ? 'Deleting…' : 'Confirm'}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmingDelete(false)}
                  disabled={busy}
                  className={`${timeCls} ${hoverNameCls}`}
                >
                  Cancel
                </button>
              </span>
            ) : (
              <>
                {isOwn && <button type="button" onClick={() => {
                  setEditBody(comment.body || '')
                  setEditTitle(comment.topicTitle || '')
                  setEditing(true)
                }} className={`${timeCls} ${hoverNameCls} inline-flex items-center gap-1`}>
                  <Edit2 size={12} /> Edit
                </button>}
                <button type="button" onClick={() => setConfirmingDelete(true)} disabled={busy} className={`${timeCls} hover:text-rose-500 inline-flex items-center gap-1 disabled:opacity-50`}>
                  <Trash2 size={12} /> {isOwn ? 'Delete' : 'Remove'}
                </button>
              </>
            )
          )}
        </div>
      )}

      {actionError && (
        <p className="mt-1.5 text-xs text-rose-500">{actionError}</p>
      )}
    </div>
  )
}
