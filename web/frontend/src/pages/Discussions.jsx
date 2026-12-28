import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Lock, Pin, Plus, Sun, Sunset, Moon, MessagesSquare } from 'lucide-react'
import { useReaderPrefs } from '../hooks/useReaderPrefs'
import { useSite } from '../App'
import { getPublicTheme } from '../components/library/theme'
import { libraryHome } from '../lib/libraryHome'
import { bookForumLink, categories, commentRequest, commentTheme, loadIdentity, postLink } from '../lib/comments'
import { relativeTime } from '../lib/relativeTime'
import PublicFooter from '../components/library/PublicFooter'
import ModeratorSession from '../components/ModeratorSession'
import CommentForm from '../components/CommentForm'
import CommentTree from '../components/CommentTree'

const home = '/library/discussions'
const board = '/api/public/discussions'
const categoryLink = id => id ? `${home}?category=${id}` : home

const forumLink = topic => topic.book ? bookForumLink(topic.book.id) : categoryLink(topic.category)

function ForumLabel({ topic, t }) {
  return <Link to={forumLink(topic)} className={`font-medium [overflow-wrap:anywhere] ${t.link}`}>
    {topic.book ? topic.book.title : categories[topic.category]}
  </Link>
}

function Flags({ topic }) {
  return <>
    {topic.pinned && <Pin size={15} aria-label="Pinned" className="inline mr-2 text-indigo-500" />}
    {topic.locked && <Lock size={14} aria-label="Locked" className="inline mr-2 opacity-70" />}
  </>
}

function TopicList({ topics, t, book }) {
  if (!topics.length) return <p className={`py-16 text-center ${t.subtleText}`}>No topics here yet. Start the conversation.</p>
  return <div className={`border rounded-xl overflow-hidden ${t.panelBorder} ${t.panelBg}`}>
    <div className={`hidden sm:grid grid-cols-[1fr_6rem_8rem] px-5 py-3 text-xs font-medium ${t.panelSurface} ${t.subtleText}`}>
      <span>Topic</span><span className="text-center">Replies</span><span className="text-right">Last activity</span>
    </div>
    {topics.map(topic => (
      <article key={topic.id} className={`grid grid-cols-[1fr_auto] sm:grid-cols-[1fr_6rem_8rem] items-center gap-y-2 border-t first:border-t-0 ${t.panelBorder} px-4 sm:px-5 py-4`}>
        <div className="min-w-0 col-span-2 sm:col-span-1">
          <Link to={`${home}/${topic.id}`} className={`font-semibold [overflow-wrap:anywhere] ${t.title} hover:underline`}>
            <Flags topic={topic} />{topic.title}
          </Link>
          <div className={`mt-1.5 flex flex-wrap gap-x-2 items-center text-xs ${t.subtleText}`}>
            {!book && <ForumLabel topic={topic} t={t} />}
            {topic.author.moderator && <span className="rounded bg-indigo-600 text-white px-1.5 py-0.5">Moderator</span>}
            <span className="break-all">{topic.author.display_name} {topic.author.fingerprint && <span className="font-mono opacity-75">#{topic.author.fingerprint}</span>}</span>
          </div>
        </div>
        <span className={`sm:text-center text-sm tabular-nums ${t.subtleText}`}>{topic.replies}<span className="sm:hidden"> {topic.replies === 1 ? 'reply' : 'replies'}</span></span>
        <Link to={postLink(topic.id, topic.last_id)} className={`text-right text-sm hover:underline ${t.link}`} title="Go to latest post">{relativeTime(topic.activity)}</Link>
      </article>
    ))}
  </div>
}

export default function Discussions() {
  const { topicId } = useParams()
  const [params] = useSearchParams()
  const bookId = topicId ? null : params.get('book_id')
  const category = topicId || bookId ? null : params.get('category')
  const { pathname, search, hash } = useLocation()
  const post = topicId && (/^#post-([1-9][0-9]*)$/.exec(hash)?.[1] || params.get('post'))
  const page = params.get('page') || '1'
  const navigate = useNavigate()
  const client = useQueryClient()
  const { prefs, setPrefs, theme } = useReaderPrefs()
  const { public_site_name } = useSite()
  const t = getPublicTheme(prefs.theme)
  const [creating, setCreating] = useState(false)
  const [reply, setReply] = useState(null)
  const composer = useRef(null)
  const uuid = loadIdentity()?.uuid
  const query = new URLSearchParams({ page: post ? '1' : page })
  if (bookId) query.set('book_id', bookId)
  if (category) query.set('category', category)
  if (post) query.set('post', post)
  const path = `${board}${topicId ? '/' + topicId : ''}?${query}`
  const { data, error, refetch } = useQuery({
    queryKey: ['discussions', path, uuid],
    queryFn: () => commentRequest('GET', path, null, uuid, { cache: 'no-store' }),
    staleTime: 0, retry: false, gcTime: 0,
  })
  const topic = data?.topic
  const book = data?.book
  const title = topic?.title || book?.title || (bookId ? 'Book forum' : 'Discussion Board')
  const base = topic ? `${home}/${topic.id}` : bookId ? bookForumLink(bookId) : categoryLink(category)
  const pageLink = n => n === 1 ? base : `${base}${category || bookId ? '&' : '?'}page=${n}`

  // Keep the server's public origin when client navigation changes the page.
  const canonicalPath = data && pageLink(data.page)
  useEffect(() => {
    if (!canonicalPath) return
    const canonical = document.querySelector('link[rel="canonical"]')
    if (!canonical) return
    const original = canonical.href
    canonical.href = new URL(canonicalPath, original).href
    return () => { canonical.href = original }
  }, [canonicalPath])
  useEffect(() => {
    document.title = `${title} — ${public_site_name}`
  }, [title, public_site_name])
  useEffect(() => {
    setReply(null)
    setCreating(false)
    window.scrollTo(0, 0)
  }, [path])
  useEffect(() => {
    if (!data || !post) return
    // Replies can change pages or move to another topic after a link is shared.
    const resolved = postLink(data.topic.id, post, data.page)
    if (pathname + search + hash !== resolved) {
      navigate(resolved, { replace: true })
      return
    }
    document.getElementById(`post-${post}`)?.scrollIntoView({ block: 'center' })
  }, [data, post, pathname, search, hash, navigate])
  useEffect(() => {
    if (reply) composer.current?.querySelector('textarea')?.focus()
  }, [reply])

  const submitted = comment => {
    setCreating(false)
    setReply(null)
    client.invalidateQueries({ queryKey: ['discussions'] })
    navigate(postLink(comment.topic_id, comment.id))
  }
  const edit = async (id, body, title) => {
    await commentRequest('PUT', `/api/public/comments/${id}`, { body, title }, uuid)
    await refetch()
  }
  const remove = async id => {
    await commentRequest('DELETE', `/api/public/comments/${id}`, null, uuid)
    setReply(null)
    const result = await refetch()
    if (result.error) navigate(forumLink(topic))
  }
  const account = data?.viewer.account
  const canModerate = account?.role === 'moderator'
  const controls = async changes => {
    try {
      await commentRequest('PUT', `/api/public/community/topics/${topic.id}`, changes)
      await refetch()
    } catch (e) { alert(e.message) }
  }
  const relocate = async (comment, split) => {
    const value = prompt(split ? 'Title for the new topic, including nested replies' : 'Move this thread to topic ID')?.trim()
    if (!value) return
    if (!split && !/^[1-9][0-9]*$/.test(value)) return alert('Enter a numeric topic ID.')
    if (split && value.length > 120) return alert('Use 120 characters or fewer.')
    try {
      const result = await commentRequest('POST', `/api/public/community/topics/${topic.id}/relocate/${comment.id}`,
        split ? { title: value } : { destination: Number(value) })
      navigate(postLink(result.topic_id, comment.id))
    } catch (e) { alert(e.message) }
  }
  const form = { account, theme: { ...commentTheme(t), canModerate, relocate: canModerate && relocate }, themeMode: prefs.theme, captchaRequired: data?.viewer.captcha_required, onSubmitted: submitted }

  return <div className={`min-h-screen ${theme.bg} ${theme.text}`}>
    <header className={`border-b ${t.headerBg} ${t.headerBorder}`}>
      <div className="max-w-4xl mx-auto px-4 sm:px-6 py-4 flex items-center justify-between">
        <Link to={topicId || bookId ? home : libraryHome()} className={`inline-flex items-center gap-2 text-sm ${t.link}`}>
          <ArrowLeft size={16} /> {topicId || bookId ? 'Discussion Board' : 'Library'}
        </Link>
        <div className={`flex gap-1 rounded-lg p-1 ${t.toggleBg}`}>
          {Object.entries({ light: Sun, sepia: Sunset, dark: Moon }).map(([mode, Icon]) =>
            <button key={mode} aria-label={`${mode} theme`} aria-pressed={prefs.theme === mode}
              onClick={() => setPrefs(p => ({ ...p, theme: mode }))}
              className={`rounded-md p-2 ${prefs.theme === mode ? t.toggleActive : t.toggleInactive}`}><Icon size={16} /></button>)}
        </div>
      </div>
    </header>
    <main className="max-w-4xl mx-auto px-4 sm:px-6 py-8">
      {data && <div className="flex justify-end mb-3">
        <ModeratorSession account={account} theme={t} onChange={async () => {
          setReply(null)
          setCreating(false)
          await refetch()
        }} />
      </div>}
      {book && <div className={`flex items-center gap-3 text-sm ${t.subtleText}`}>
        <span>Book forum</span>
        <Link className={t.link} to={`/library/book/${book.id}`}>Book details</Link>
      </div>}
      {topic && <div className={`text-sm ${t.subtleText}`}>
        {topic.book && 'Book forum · '}<ForumLabel topic={topic} t={t} />
      </div>}
      <div className="flex flex-wrap gap-3 items-center justify-between mb-6 mt-2">
        <h1 className={`font-serif text-2xl sm:text-3xl font-semibold [overflow-wrap:anywhere] ${t.title}`}>
          {topic ? <Flags topic={topic} /> : <MessagesSquare size={24} className={`inline mr-3 ${t.accentText}`} />}{title}
        </h1>
        {!topicId && !creating && data && <button onClick={() => setCreating(true)}
          className="rounded-lg bg-indigo-600 text-white hover:bg-indigo-700 px-4 py-2 text-sm font-medium inline-flex items-center gap-1"><Plus size={16} />New topic</button>}
      </div>
      {!topicId && !bookId && <nav aria-label="Categories" className={`flex gap-x-5 gap-y-2 flex-wrap mb-5 text-sm ${t.subtleText}`}>
        {Object.entries({ '': 'All topics', ...categories }).map(([key, name]) =>
          <Link key={key} to={categoryLink(key)} aria-current={(category || '') === key ? 'page' : undefined}
            className={`pb-1 hover:underline ${(category || '') === key ? 'border-b-2 border-indigo-500 font-semibold ' + t.title : ''}`}>{name}</Link>)}
      </nav>}
      {error ? <p role="alert">{error.message} <button className={t.link} onClick={() => refetch()}>Retry</button></p> : !data ? <p>Loading…</p> : <>
        {topic && canModerate && <div className={`flex flex-wrap items-center gap-4 mb-5 text-sm ${t.link}`}>
          <span className={t.subtleText}>Topic #{topic.id}</span>
          {!topic.book && <select aria-label="Topic category" className={`rounded border p-1 ${t.inputBorder} ${t.inputBg} ${t.inputText}`}
            value={topic.category} onChange={e => controls({ category: e.target.value })}>
            {Object.entries(categories).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </select>}
          <button onClick={() => controls({ pinned: !topic.pinned })}>{topic.pinned ? 'Unpin' : 'Pin'} topic</button>
          <button onClick={() => controls({ locked: !topic.locked })}>{topic.locked ? 'Unlock' : 'Lock'} topic</button>
        </div>}
        {creating && <div className="mb-5"><CommentForm {...form} newTopic bookId={book?.id} defaultCategory={category || 'general'} onCancel={() => setCreating(false)} /></div>}
        {!topic ? <TopicList topics={data.topics} t={t} book={book} /> :
          <CommentTree theme={form.theme} comments={data.comments.map(c => c.id === topic.opening_id ? { ...c, topicTitle: topic.title } : c)}
            onReply={topic.locked ? null : setReply} onEdit={edit} onDelete={remove} />}
        {(data.page > 1 || data.has_next) && <nav aria-label="Pages" className={`flex justify-center gap-5 my-6 text-sm ${t.link}`}>
          {data.page > 1 && <Link to={pageLink(data.page - 1)}>Previous</Link>}
          <span className={t.subtleText}>Page {data.page}{data.pages && ` of ${data.pages}`}</span>
          {data.has_next && <Link to={pageLink(data.page + 1)}>Next</Link>}
        </nav>}
        {topic && <div ref={composer} className="mt-6">
          {topic.locked ? <p className={t.subtleText}>This topic is locked.</p> :
            data.comments.find(c => c.id === topic.opening_id)?.status !== 'deleted' || reply ? <>
              <h2 className="mb-2 font-medium">{reply ? `Replying to ${reply.display_name} · #${reply.id}` : 'Join the discussion'}</h2>
              <CommentForm {...form} topicId={topic.id} parentId={reply?.id} onCancel={reply ? () => setReply(null) : undefined} />
            </> : <p className={t.subtleText}>Choose a post above to reply.</p>}
        </div>}
      </>}
    </main>
    <PublicFooter t={t} siteName={public_site_name} className="max-w-4xl" />
  </div>
}
