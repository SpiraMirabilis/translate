import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { X, MessageCircle, ExternalLink, Loader2 } from 'lucide-react'
import CommentForm, { loadIdentity } from './CommentForm'
import ModeratorSession from './ModeratorSession'
import CommentTree from './CommentTree'
import { getPublicTheme } from './library/theme'

import { bookForumLink, commentRequest, commentTheme } from '../lib/comments'

export default function ReaderComments({ open, onClose, bookId, chapterNumber, themeMode = 'light' }) {
  const [comments, setComments] = useState([])
  const [enabled, setEnabled] = useState(true)
  const [viewer, setViewer] = useState({ is_trusted: false, captcha_required: true })
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [replyTo, setReplyTo] = useState(null)
  const [postedThisSession, setPostedThisSession] = useState(false)
  const identity = loadIdentity()
  const ownUuid = identity?.uuid || null
  const loadSeqRef = useRef(0)

  // Clear chapter-specific state when switching chapters/books.
  useEffect(() => {
    setReplyTo(null)
    setComments([])
    setError('')
  }, [bookId, chapterNumber])

  const load = useCallback(async ({ fresh = false } = {}) => {
    if (!bookId || chapterNumber == null) return
    const seq = ++loadSeqRef.current
    setLoading(true)
    setError('')
    try {
      const data = await commentRequest(
        'GET',
        `/api/public/comments/chapter/${bookId}/${chapterNumber}`,
        null,
        ownUuid,
        fresh ? { cache: 'no-store' } : undefined,
      )
      if (seq !== loadSeqRef.current) return
      setComments(data.comments || [])
      setEnabled(data.enabled !== false)
      if (data.viewer) setViewer(data.viewer)
    } catch (e) {
      if (seq !== loadSeqRef.current) return
      setError(e.message || 'Failed to load comments.')
    } finally {
      if (seq === loadSeqRef.current) setLoading(false)
    }
  }, [bookId, chapterNumber, ownUuid])

  useEffect(() => {
    if (open) load()
  }, [open, load])

  const handleSubmitted = useCallback(() => {
    setReplyTo(null)
    setPostedThisSession(true)
    load({ fresh: true })
  }, [load])

  const captchaRequired = viewer.captcha_required && !postedThisSession

  // Edit/delete rethrow on failure so CommentItem can show inline feedback;
  // the reload in `finally` rolls the optimistic update back either way.
  const handleEdit = useCallback(async (id, body) => {
    // Optimistic update so the edit reflects immediately; load() confirms.
    const editedAt = new Date().toISOString()
    setComments(prev => prev.map(c => (c.id === id ? { ...c, body, edited_at: editedAt } : c)))
    try {
      await commentRequest('PUT', `/api/public/comments/${id}`, { body }, ownUuid)
    } finally {
      await load({ fresh: true })
    }
  }, [load, ownUuid])

  const handleDelete = useCallback(async (id) => {
    // Optimistic: mark as removed locally so the user sees instant feedback.
    const deletedAt = new Date().toISOString()
    setComments(prev => prev.map(c => (
      c.id === id ? { ...c, status: 'deleted', body: '[removed]', deleted_at: deletedAt } : c
    )))
    try {
      await commentRequest('DELETE', `/api/public/comments/${id}`, null, ownUuid)
    } finally {
      await load({ fresh: true })
    }
  }, [load, ownUuid])

  if (!open) return null

  const t = getPublicTheme(themeMode)
  const panelBg = t.panelBg
  const borderColor = t.panelBorder
  const textPrimary = t.title
  const hoverTextPrimary = t.hoverTextPrimary
  const textSecondary = t.subtleText

  // Theme bundle for child components
  const childTheme = { ...commentTheme(t), canModerate: viewer.account?.role === 'moderator' }

  return (
    <>
      <div className="fixed inset-0 z-40 bg-black/40" onClick={onClose} />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Comments"
        className={`fixed inset-x-0 bottom-0 z-50 ${panelBg} border-t ${borderColor} shadow-2xl rounded-t-xl flex flex-col h-[75vh] max-h-[85vh]`}
      >
        {/* Header */}
        <div className={`px-4 py-3 border-b ${borderColor} flex items-center justify-between shrink-0`}>
          <div className="flex items-center gap-2">
            <MessageCircle size={18} className={textPrimary} />
            <h2 className={`font-semibold ${textPrimary}`}>
              Comments {comments.length > 0 && <span className={`text-xs font-normal ${textSecondary}`}>({comments.filter(c => c.status !== 'deleted').length})</span>}
            </h2>
          </div>
          {chapterNumber > 0 && enabled && !loading && !error && (
            <Link to={bookForumLink(bookId)} target="_blank" rel="noopener noreferrer"
              title="Open the book forum in a new tab"
              className={`ml-auto mr-4 inline-flex items-center gap-1 text-sm font-medium ${t.link}`}>
              Book forum <ExternalLink size={14} />
            </Link>
          )}
          <button type="button" onClick={onClose} aria-label="Close comments" className={`${textSecondary} ${hoverTextPrimary} p-1 rounded`}>
            <X size={18} />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-4 py-3">
          <div className="max-w-2xl mx-auto space-y-4">
            {!enabled ? (
              <p className={`text-sm ${textSecondary} text-center py-12`}>
                Comments are disabled for this book.
              </p>
            ) : (
              <>
                <ModeratorSession account={viewer.account} theme={t} onChange={() => {
                  setReplyTo(null)
                  setPostedThisSession(false)
                  return load({ fresh: true })
                }} />
                {/* Top-level form (only when not actively replying) */}
                {!loading && !error && !replyTo && (
                  <CommentForm
                    account={viewer.account}
                    bookId={bookId}
                    chapterNumber={chapterNumber}
                    onSubmitted={handleSubmitted}
                    theme={childTheme}
                    themeMode={themeMode}
                    captchaRequired={captchaRequired}
                  />
                )}

                {/* List */}
                {loading && (
                  <div className="flex justify-center py-6">
                    <Loader2 size={20} className={`${textSecondary} animate-spin`} />
                  </div>
                )}

                {error && (
                  <p className="text-sm text-rose-500 text-center py-3">{error}</p>
                )}

                {!loading && !error && comments.length === 0 && (
                  <p className={`text-sm ${textSecondary} text-center py-6`}>
                    Be the first to comment.
                  </p>
                )}

                {!loading && comments.length > 0 && (
                  <CommentTree
                    comments={comments}
                    ownUuid={ownUuid}
                    theme={childTheme}
                    onReply={(c) => setReplyTo(c)}
                    onEdit={handleEdit}
                    onDelete={handleDelete}
                  />
                )}

                {/* Reply form anchored at bottom when active */}
                {replyTo && (
                  <div className={`sticky bottom-0 pt-3 pb-1 -mx-4 px-4 border-t ${borderColor} ${panelBg}`}>
                    <p className={`text-xs ${textSecondary} mb-1.5`}>
                      Replying to <span className={textPrimary}>{replyTo.display_name}</span>
                    </p>
                    <CommentForm
                      account={viewer.account}
                      key={replyTo.id}
                      parentId={replyTo.id}
                      bookId={bookId}
                      chapterNumber={chapterNumber}
                      onSubmitted={handleSubmitted}
                      onCancel={() => setReplyTo(null)}
                      theme={childTheme}
                      themeMode={themeMode}
                      captchaRequired={captchaRequired}
                    />
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </>
  )
}
