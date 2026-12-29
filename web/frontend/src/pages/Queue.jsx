import { useState, useEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../services/api'
import { useLocalStorage } from '../hooks/useLocalStorage'
import { useJobs } from '../hooks/useJobs'
import {
  Play, Trash2, Upload, FileText, Loader2, ListChecks, X, StopCircle, RefreshCw, Info,
  NotebookPen,
} from 'lucide-react'
import JobList from '../components/jobs/JobList'
import ModelField from '../components/ModelField'
import BookPicker from '../components/BookPicker'

export default function Queue() {
  const queryClient = useQueryClient()
  const [filterBook, setFilterBook] = useLocalStorage('queue.filterBook', '')
  const [showUpload, setShowUpload] = useState(false)
  const [error, setError] = useState(null)
  // "Waiting for a free slot" etc. — informational, not an error.
  const [notice, setNotice] = useState(null)
  // Not persisted: a sticky priority box would quietly make every start jump
  // the line. It applies to the next start, then clears.
  const [priority, setPriority] = useState(false)
  const [starting, setStarting] = useState(false)
  // The one queue row whose instructions editor is open (id), or null.
  const [editingId, setEditingId] = useState(null)

  // Job state is shared and keyed by book — several can run at once.
  const {
    isBookRunning, atCapacity, maxConcurrent, markStarted,
    active: activeJobsList, pending: pendingStarts, pendingFor, jobFor, refresh: refreshJobs,
  } = useJobs()
  const [translationModel, setTranslationModel] = useLocalStorage('queue.translationModel', '')
  const [adviceModel, setAdviceModel]             = useLocalStorage('shared.adviceModel', '')
  const [cleaningModel, setCleaningModel]         = useLocalStorage('shared.cleaningModel', '')
  const [noReview, setNoReviewRaw]                = useLocalStorage('queue.noReview', false)
  const [twoPass, setTwoPassRaw]                  = useLocalStorage('queue.twoPass', false)
  // Mutually exclusive: two-pass review is meaningless when entity review is skipped
  const setNoReview = (v) => { setNoReviewRaw(v); if (v) setTwoPassRaw(false) }
  const setTwoPass = (v) => { setTwoPassRaw(v); if (v) setNoReviewRaw(false) }
  // Stale localStorage can have both set, which disables both checkboxes. Reset to neither.
  useEffect(() => {
    if (noReview && twoPass) { setNoReviewRaw(false); setTwoPassRaw(false) }
  }, [noReview, twoPass, setNoReviewRaw, setTwoPassRaw])
  const [noClean, setNoClean]                     = useLocalStorage('queue.noClean', false)
  const [noStream, setNoStream]                   = useLocalStorage('queue.noStream', false)
  const [saveAsDraft, setSaveAsDraft]             = useLocalStorage('queue.saveAsDraft', false)
  const [autoProcess, setAutoProcess]             = useLocalStorage('queue.autoProcess', false)
  const [maxChapters, setMaxChapters]             = useLocalStorage('queue.maxChapters', '')

  const queueQuery = useQuery({
    queryKey: ['queue', filterBook || null],
    queryFn: () => api.listQueue(filterBook ? parseInt(filterBook) : undefined),
  })
  const queue = queueQuery.data?.items || []
  // Which books currently have queued chapters — the response includes the
  // full distinct set (independent of the active filter), so the drop-down
  // stays correct without a second unfiltered fetch. Fall back to deriving
  // it from items in case an older backend doesn't send book_ids.
  const queuedBookIds = queueQuery.data?.book_ids || [...new Set(queue.map(it => it.book_id))]
  const loading = queueQuery.isPending
  const invalidateQueue = () => queryClient.invalidateQueries({ queryKey: ['queue'] })

  // Pickers only need id + title; ['books', …] keeps WsQueryBridge's
  // prefix invalidation working.
  const booksQuery = useQuery({ queryKey: ['books', 'minimal'], queryFn: () => api.listBooksMinimal() })
  const books = booksQuery.data?.books || []
  // The filter drop-down is built from `books`; when that fetch is slow, fails
  // or is starved (it's the heaviest admin call), the list silently collapses
  // to "All books" and looks like a queue bug. Surface the real state instead.
  const booksBroken = !booksQuery.isPending && books.length === 0

  const providersQuery = useQuery({ queryKey: ['providers'], queryFn: () => api.listProviders() })
  const providers = providersQuery.data?.providers || []

  // No local job state and no WebSocket handler here: both live in useJobs, so
  // this page and Dashboard can no longer disagree about what is running.
  // Prompts are shown by the global PromptHost, so there is nothing to
  // navigate to either.

  const runOptions = () => ({
    translation_model: translationModel || null,
    advice_model: adviceModel || null,
    cleaning_model: cleaningModel || null,
    no_review: noReview,
    two_pass: twoPass,
    no_clean: noClean,
    no_stream: noStream,
    save_as_draft: saveAsDraft,
    auto_process: autoProcess,
    max_chapters: autoProcess && maxChapters ? parseInt(maxChapters) : null,
    priority,
  })

  // Every start goes through the start queue: it begins at once when a slot
  // is free, otherwise it waits (shown under the running jobs) and begins on
  // its own when one frees up.
  const handleProcessAll = async () => {
    setError(null); setNotice(null); setStarting(true)
    try {
      const res = await api.processAllBooks(runOptions())
      const queued = res.queued || []
      if (queued.length) {
        setNotice(`Started ${res.started.length}; ${queued.length} book${queued.length === 1 ? '' : 's'} waiting for a free slot.`)
      }
      setPriority(false)
    } catch (e) {
      setError(e.message)
    } finally {
      setStarting(false)
      refreshJobs()
    }
  }

  const handleProcessNext = async () => {
    setError(null); setNotice(null); setStarting(true)
    const bookId = filterBook ? parseInt(filterBook) : null
    try {
      const res = await api.processNext({ book_id: bookId, ...runOptions() })
      if (res?.status === 'queued') {
        setNotice(`All ${maxConcurrent} slots are busy — waiting at position ${res.position}${res.priority ? ' (priority)' : ''}. It starts on its own when a slot frees up.`)
      } else {
        markStarted(res?.item?.book_id ?? bookId, res?.job_id)
      }
      setPriority(false)
    } catch (e) {
      setError(e.message)
    } finally {
      setStarting(false)
      refreshJobs()
    }
  }

  const handleCancelJob = async (bookId, jobId) => {
    try { await api.cancelJob(bookId, jobId) } catch (e) { setError(e.message) }
    refreshJobs()
  }

  const handleStopAuto = async (bookId, jobId) => {
    try { await api.stopAutoProcess(bookId, jobId) } catch (e) { setError(e.message) }
    refreshJobs()
  }

  const handleRemove = async (id) => {
    try {
      await api.removeQueueItem(id)
    } catch (e) {
      setError(e.message)
      return
    }
    invalidateQueue()
  }

  const handleRelease = async (id) => {
    try {
      await api.releaseQueueItem(id)
    } catch (e) {
      setError(e.message)
      return
    }
    invalidateQueue()
  }

  const handleClear = async () => {
    const bookName = books.find(b => String(b.id) === String(filterBook))?.title || `Book ${filterBook}`
    if (!confirm(`Clear all queued chapters for "${bookName}"?`)) return
    try {
      await api.clearQueue(parseInt(filterBook))
    } catch (e) {
      setError(e.message)
      return
    }
    invalidateQueue()
  }

  // Per book, not global: a job on another book must not disable this book's
  // controls. Only the capacity check stays global.
  const filterBookId = filterBook ? parseInt(filterBook) : null
  const filterBookRunning = isBookRunning(filterBookId)
  const filterBookJob = jobFor(filterBookId)
  const filterBookWaiting = filterBookId != null
    && pendingFor(filterBookId).some(p => p.kind === 'queue')
  const fullTitle = `All ${maxConcurrent} translation slots are in use — this will wait for the next free one`

  const modelOptions = providers.flatMap(p =>
    (p.models || []).map(m => `${p.name}:${m}`)
  )

  return (
    <div className="p-6 max-w-4xl mx-auto">
      <div className="flex items-center justify-between mb-5 flex-wrap gap-2">
        <h1 className="text-lg font-semibold text-slate-200">Queue</h1>
        <div className="flex gap-2 flex-wrap">
          <button className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => setShowUpload(true)}>
            <Upload size={13} /> Upload File
          </button>
          {queue.length > 0 && filterBook && (
            <button
              className="btn-danger flex items-center gap-1.5 text-xs"
              onClick={handleClear}
              disabled={filterBookRunning}
              title={filterBookRunning ? 'This book is translating' : undefined}
            >
              <X size={13} /> Clear Queue
            </button>
          )}
          {filterBookRunning && autoProcess && filterBookJob?.auto_process ? (
            <button
              className="btn-danger flex items-center gap-1.5"
              onClick={() => handleStopAuto(filterBookId)}
              title="Finish the current chapter then stop"
            >
              <StopCircle size={13} /> Stop after current
            </button>
          ) : (
            <button
              className="btn-primary flex items-center gap-1.5"
              onClick={handleProcessNext}
              disabled={filterBookRunning || starting || queue.length === 0}
              title={
                filterBookRunning ? 'This book is already translating'
                  : filterBookWaiting ? 'Already waiting for a slot — starting again updates its settings'
                  : atCapacity ? fullTitle
                  : undefined
              }
            >
              {filterBookRunning
                ? <><Loader2 size={13} className="animate-spin" /> Processing…</>
                : autoProcess
                  ? <><RefreshCw size={13} /> {atCapacity ? 'Queue Auto-process' : 'Start Auto-process'}</>
                  : <><Play size={13} /> {atCapacity ? 'Queue Next' : 'Process Next'}</>}
            </button>
          )}
          {/* One worker per queued book, up to the concurrency limit. */}
          <button
            className="btn-primary flex items-center gap-1.5"
            onClick={handleProcessAll}
            disabled={starting || queuedBookIds.length === 0}
            title={atCapacity
              ? fullTitle
              : 'Start one worker per book with queued chapters; books past the slot limit wait their turn'}
          >
            <RefreshCw size={13} /> Process All Books
          </button>
        </div>
      </div>

      {/* Model settings */}
      <div className="card p-4 mb-5">
        <p className="text-xs font-medium text-slate-400 mb-3">Translation settings for next job</p>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div>
            <label className="label">Translation model</label>
            <ModelField providers={providers} label="Translation"
              value={translationModel}
              onChange={setTranslationModel}
              options={modelOptions}
              placeholder="Default"
            />
          </div>
          <div>
            <label className="label flex items-center gap-1">
              Advice model
              <span className="relative group">
                <Info size={11} className="text-slate-500 hover:text-slate-300 cursor-help" />
                <span className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 w-56 px-3 py-2 rounded bg-slate-700 text-xs text-slate-200 leading-relaxed opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto transition-opacity z-50 shadow-lg">
                  Suggests translations for new entity names. A small, cheap model works well here — e.g. oai:gpt-5-mini or claude:claude-haiku-4-5.
                </span>
              </span>
            </label>
            <ModelField providers={providers} label="Advice"
              value={adviceModel}
              onChange={setAdviceModel}
              options={modelOptions}
              placeholder="Default"
            />
          </div>
          <div>
            <label className="label flex items-center gap-1">
              Cleaning model
              <span className="relative group">
                <Info size={11} className="text-slate-500 hover:text-slate-300 cursor-help" />
                <span className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 w-56 px-3 py-2 rounded bg-slate-700 text-xs text-slate-200 leading-relaxed opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto transition-opacity z-50 shadow-lg">
                  Filters out common words misidentified as entities. A small, cheap model works well — e.g. oai:gpt-5-mini or claude:claude-haiku-4-5.
                </span>
              </span>
            </label>
            <ModelField providers={providers} label="Cleaning"
              value={cleaningModel}
              onChange={setCleaningModel}
              options={modelOptions}
              placeholder="Same as translation"
            />
          </div>
        </div>
        <div className="flex items-center gap-x-6 gap-y-2 mt-3 flex-wrap">
          <label
            className={`flex items-center gap-2 text-sm select-none ${twoPass ? 'text-slate-500 cursor-not-allowed' : 'text-slate-300 cursor-pointer'}`}
            title={twoPass ? 'Disabled because Two-pass is on' : ''}
          >
            <input
              type="checkbox"
              checked={noReview}
              disabled={twoPass}
              onChange={e => setNoReview(e.target.checked)}
            />
            Skip entity review
          </label>
          <label
            className={`flex items-center gap-2 text-sm select-none ${noReview ? 'text-slate-500 cursor-not-allowed' : 'text-slate-300 cursor-pointer'}`}
            title={noReview ? 'Disabled because Skip Review is on' : ''}
          >
            <input
              type="checkbox"
              checked={twoPass}
              disabled={noReview}
              onChange={e => setTwoPass(e.target.checked)}
            />
            Two-pass review
            <span className="relative group">
              <Info size={13} className="text-slate-500 hover:text-slate-300 cursor-help" />
              <span className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 w-64 px-3 py-2 rounded bg-slate-700 text-xs text-slate-200 leading-relaxed opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto transition-opacity z-50 shadow-lg">
                Identifies and translates entities in a first pass, then waits for your review before translating the chapter prose. Your edited entity names are used directly by the model in the second pass — no after-the-fact substitution. Doubles input tokens; output tokens unchanged.
              </span>
            </span>
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={noClean}
              onChange={e => setNoClean(e.target.checked)}
            />
            Skip entity cleaning
            <span className="relative group">
              <Info size={13} className="text-slate-500 hover:text-slate-300 cursor-help" />
              <span className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 w-64 px-3 py-2 rounded bg-slate-700 text-xs text-slate-200 leading-relaxed opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto transition-opacity z-50 shadow-lg">
                A second pass using the cleaning model to ensure new entities are only proper nouns. Recommended when using DeepSeek or smaller parameter models, which tend to classify generic terms as entities. Uses very few output tokens, and cleaning model is recommended to be a mini-model like Claude Haiku or gpt-5-mini, or similar.
              </span>
            </span>
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={noStream}
              onChange={e => setNoStream(e.target.checked)}
            />
            Disable streaming
            <span className="relative group">
              <Info size={13} className="text-slate-500 hover:text-slate-300 cursor-help" />
              <span className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 w-64 px-3 py-2 rounded bg-slate-700 text-xs text-slate-200 leading-relaxed opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto transition-opacity z-50 shadow-lg">
                Wait for each chunk to complete before processing instead of streaming tokens. The progress bar won&apos;t update during generation, but useful for diagnosing provider issues or when streaming is unreliable.
              </span>
            </span>
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={saveAsDraft}
              onChange={e => setSaveAsDraft(e.target.checked)}
            />
            Save as drafts
            <span className="relative group">
              <Info size={13} className="text-slate-500 hover:text-slate-300 cursor-help" />
              <span className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 w-64 px-3 py-2 rounded bg-slate-700 text-xs text-slate-200 leading-relaxed opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto transition-opacity z-50 shadow-lg">
                Translated chapters are saved unpublished — invisible on the public site until you publish them (per chapter, or batch-publish with a schedule from the Books page). Default is to publish immediately.
              </span>
            </span>
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={autoProcess}
              onChange={e => {
                const val = e.target.checked
                setAutoProcess(val)
                if (!val && filterBookRunning) {
                  api.stopAutoProcess(filterBookId).catch(() => {})
                }
              }}
            />
            Auto-process queue
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={priority}
              onChange={e => setPriority(e.target.checked)}
            />
            Priority
            <span className="relative group">
              <Info size={13} className="text-slate-500 hover:text-slate-300 cursor-help" />
              <span className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 w-64 px-3 py-2 rounded bg-slate-700 text-xs text-slate-200 leading-relaxed opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto transition-opacity z-50 shadow-lg">
                When every slot is busy, starts wait their turn in order. A priority start goes to the front and takes the next free slot. Applies to the next start only.
              </span>
            </span>
          </label>
          {autoProcess && (
            <input
              type="number"
              min="1"
              placeholder="All"
              value={maxChapters}
              onChange={e => setMaxChapters(e.target.value)}
              className="input w-20 text-xs"
              title="Max chapters to process (blank = all)"
            />
          )}
        </div>
      </div>

      {/* One card per running book. The old single banner also told the user to
          "go to the Translate tab" for a prompt; PromptHost now shows prompts
          wherever they are. */}
      {notice && (
        <p className="text-xs text-amber-300 mb-3">{notice}</p>
      )}
      {(activeJobsList.length > 0 || pendingStarts.length > 0) && (
        <div className="card p-4 mb-4 border-indigo-700 bg-indigo-950/40 space-y-3">
          <JobList onCancel={handleCancelJob} onStopAuto={handleStopAuto} />
          {autoProcess && (
            <p className="text-xs text-slate-500">
              Auto-processing{maxChapters ? ` (limit: ${maxChapters})` : ''} — {queue.length} chapter{queue.length !== 1 ? 's' : ''} remaining
            </p>
          )}
        </div>
      )}

      {/* Filter */}
      <div className="mb-4 flex items-center gap-3">
        <BookPicker
          className="w-72"
          books={books.filter(b => queuedBookIds.includes(b.id))}
          value={filterBook}
          onChange={setFilterBook}
          extraOptions={[
            { value: '', label: 'All books' },
            /* A saved filter whose book has since drained out of the queue is no
               longer among the books above — without this the picker would show
               a bare "Book N" with no hint of why the list is empty. */
            ...(filterBook && !books.some(b => queuedBookIds.includes(b.id) && String(b.id) === String(filterBook))
              ? [{
                  value: filterBook,
                  label: books.find(b => String(b.id) === String(filterBook))?.title
                    ? `${filterBook}: ${books.find(b => String(b.id) === String(filterBook)).title} (no queued chapters)`
                    : `Book ${filterBook} (no queued chapters)`,
                }]
              : []),
          ]}
        />
        {booksQuery.isPending && (
          <span className="text-xs text-slate-500 flex items-center gap-1">
            <Loader2 size={12} className="animate-spin" /> loading books…
          </span>
        )}
        {booksBroken && (
          <button className="btn-ghost text-xs text-amber-400 flex items-center gap-1"
                  onClick={() => booksQuery.refetch()}
                  title={booksQuery.error?.message || 'The book list came back empty'}>
            <RefreshCw size={12} /> book list unavailable — retry
          </button>
        )}
      </div>

      {(error || queueQuery.error || booksQuery.error) && (
        <p className="text-rose-400 text-sm mb-4">
          {error || queueQuery.error?.message || `Book list: ${booksQuery.error.message}`}
        </p>
      )}

      {loading ? (
        <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 size={14} className="animate-spin" /> Loading…</div>
      ) : queue.length === 0 ? (
        <div className="card p-8 text-center text-slate-500">
          <ListChecks size={32} className="mx-auto mb-3 opacity-40" />
          <p>Queue is empty. Upload files to add chapters.</p>
        </div>
      ) : (
        <div className="card divide-y divide-slate-700">
          {queue.map((item, i) => {
            const processing = item.status === 'processing'
            const hasInstructions = !!(item.chapter_instructions || '').trim()
            const editing = editingId === item.id
            return (
              <div key={item.id}>
              <div className="flex items-center gap-3 px-4 py-3">
                <span className="text-xs text-slate-600 w-5 text-right">{i + 1}</span>
                {processing
                  ? <Loader2 size={14} className="text-amber-400 shrink-0 animate-spin" />
                  : <FileText size={14} className="text-slate-500 shrink-0" />}
                <div className="flex-1 min-w-0">
                  <p className="text-sm text-slate-200 truncate">
                    {item.title || `Item ${item.id}`}
                    {processing && (
                      <span className="ml-2 align-middle text-[10px] uppercase tracking-wide text-amber-400 border border-amber-400/40 rounded px-1 py-0.5">
                        In progress
                      </span>
                    )}
                  </p>
                  <p className="text-xs text-slate-500">
                    {item.book_title || `Book ${item.book_id}`}
                    {item.chapter_number ? ` · Ch. ${item.chapter_number}` : ''}
                    {item.retranslation_reason && (
                      <span className="ml-2 text-slate-400" title={item.retranslation_reason}>· retranslation</span>
                    )}
                  </p>
                  {hasInstructions && !editing && (
                    <p className="text-xs text-sky-300/80 truncate mt-0.5" title={item.chapter_instructions}>
                      <NotebookPen size={11} className="inline mr-1 -mt-0.5" />
                      {item.chapter_instructions}
                    </p>
                  )}
                </div>
                <button
                  className={`btn-ghost p-1.5 shrink-0 ${hasInstructions ? 'text-sky-300' : ''} hover:text-sky-300`}
                  onClick={() => setEditingId(editing ? null : item.id)}
                  title={hasInstructions ? 'Edit instructions for this chapter' : 'Add instructions for this chapter'}
                >
                  <NotebookPen size={13} />
                </button>
                {/* A claimed row is strandable only when ITS OWN book has no live
                    worker — a job on another book has no claim on it, and gating
                    on "anything running" made the escape hatch useless as soon as
                    a second book started. */}
                {processing && !isBookRunning(item.book_id) && (
                  <button
                    className="btn-ghost p-1.5 text-xs hover:text-amber-300 shrink-0"
                    onClick={() => handleRelease(item.id)}
                    title="Worker is gone — return this chapter to the queue"
                  >
                    <RefreshCw size={13} />
                  </button>
                )}
                <button
                  className="btn-ghost p-1.5 hover:text-rose-400 shrink-0"
                  onClick={() => handleRemove(item.id)}
                  disabled={processing || isBookRunning(item.book_id)}
                >
                  <Trash2 size={13} />
                </button>
              </div>
              {editing && (
                <InstructionsEditor
                  item={item}
                  processing={processing}
                  onClose={() => setEditingId(null)}
                  onSaved={() => { setEditingId(null); invalidateQueue() }}
                />
              )}
              </div>
            )
          })}
        </div>
      )}

      {showUpload && (
        <UploadModal books={books} onClose={() => setShowUpload(false)} onDone={(uploadedBookId) => {
          setShowUpload(false)
          // Show the book just uploaded to (for "create book", the new id).
          if (uploadedBookId) setFilterBook(String(uploadedBookId))
          invalidateQueue()
        }} />
      )}
    </div>
  )
}


// One-click starting points for the common case: a chapter (or a passage in
// it) that models refuse. Inserted into the box, not sent as-is — the useful
// part is usually naming WHICH passage, which only the editor knows.
const INSTRUCTION_PRESETS = [
  {
    label: 'Leave a passage untranslated',
    text: 'If there is any passage in this chapter you cannot or will not translate, '
      + 'do not refuse the chapter: copy that passage unchanged, in the original language, '
      + 'in its place among the translated lines, and translate everything else normally. '
      + 'A human will translate it.',
  },
  {
    label: 'Skip a passage',
    text: 'Omit the passage beginning "…" and ending "…". Put a single line reading '
      + '[Passage omitted] in its place and translate the rest of the chapter normally.',
  },
]

function InstructionsEditor({ item, processing, onClose, onSaved }) {
  const [text, setText] = useState(item.chapter_instructions || '')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState(null)
  const MAX = 4000  // mirrors MAX_CHAPTER_INSTRUCTIONS in queue_api.py

  const save = async (value) => {
    setSaving(true)
    setErr(null)
    try {
      await api.setQueueInstructions(item.id, value.trim() || null)
      onSaved()
    } catch (e) {
      setErr(e.message)
      setSaving(false)
    }
  }

  const insert = (preset) =>
    setText(t => (t.trim() ? `${t.trimEnd()}\n\n${preset}` : preset))

  return (
    <div className="px-4 pb-4 pl-12 space-y-2">
      <p className="text-xs text-slate-400">
        Instructions for the translator, added to this chapter&apos;s prompt only
        (both passes of a two-pass run, every chunk).
        {processing && ' This chapter is translating now — the change applies the next time it is translated.'}
      </p>
      {item.retranslation_reason && (
        <p className="text-xs text-slate-500">
          <span className="text-slate-400">Retranslation reason (already sent):</span> {item.retranslation_reason}
        </p>
      )}
      <textarea
        className="input w-full text-sm font-mono min-h-[96px]"
        value={text}
        onChange={e => setText(e.target.value)}
        maxLength={MAX}
        autoFocus
        placeholder='e.g. Leave the passage from "…" to "…" in the original Chinese, inline; translate the rest.'
        onKeyDown={e => {
          if (e.key === 'Escape') onClose()
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) save(text)
        }}
      />
      <div className="flex flex-wrap items-center gap-2">
        {INSTRUCTION_PRESETS.map(p => (
          <button key={p.label} type="button" className="btn-ghost text-xs border border-slate-600 rounded px-2 py-1"
                  onClick={() => insert(p.text)} title={p.text}>
            + {p.label}
          </button>
        ))}
        <span className="flex-1" />
        <span className="text-xs text-slate-500">{text.length}/{MAX}</span>
        {item.chapter_instructions && (
          <button type="button" className="btn-ghost text-xs hover:text-rose-400" disabled={saving}
                  onClick={() => save('')}>
            Clear
          </button>
        )}
        <button type="button" className="btn-ghost text-xs" onClick={onClose} disabled={saving}>Cancel</button>
        <button type="button" className="btn-primary text-xs flex items-center gap-1" disabled={saving}
                onClick={() => save(text)}>
          {saving && <Loader2 size={12} className="animate-spin" />} Save
        </button>
      </div>
      {err && <p className="text-xs text-rose-400">{err}</p>}
    </div>
  )
}


function UploadModal({ books, onClose, onDone }) {
  const [files, setFiles] = useState([])
  const [bookId, setBookId] = useState('')
  const [chapterNum, setChapterNum] = useState('')
  const [createBook, setCreateBook] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState(null)
  // Set when a bulk upload reports chapters that already exist; drives the
  // Keep / Discard prompt. { label, numbers }
  const [conflict, setConflict] = useState(null)

  const isEpub = files.length === 1 && files[0].name.toLowerCase().endsWith('.epub')
  const isFb2 = files.length === 1 && /\.fb2(\.zip)?$/.test(files[0].name.toLowerCase())
  const isJson = files.length === 1 && files[0].name.toLowerCase().endsWith('.json')
  const isBook = isEpub || isFb2 || isJson  // single-file book formats: create-book support
  const isBatch = files.length > 1

  const handleFileChange = (e) => {
    const selected = Array.from(e.target.files || [])
    setFiles(selected)
    setCreateBook(false)
    setConflict(null)
  }

  // One upload attempt. `onConflict` is 'ask' (default — backend reports
  // collisions), 'keep' (queue duplicates anyway), or 'discard' (skip them).
  const doUpload = async (onConflict) => {
    if (isBook) {
      const fd = new FormData()
      fd.append('file', files[0])
      if (bookId) fd.append('book_id', bookId)
      fd.append('create_book', createBook ? 'true' : 'false')
      fd.append('on_conflict', onConflict)
      return isJson ? api.uploadJson(fd) : isFb2 ? api.uploadFb2(fd) : api.uploadEpub(fd)
    }
    if (isBatch) {
      const fd = new FormData()
      for (const f of files) fd.append('files', f)
      fd.append('book_id', bookId)
      if (chapterNum) fd.append('start_chapter', chapterNum)
      fd.append('on_conflict', onConflict)
      return api.uploadBatch(fd)
    }
    // Single text file. A flat-text novel (several chapter headers) is split
    // server-side and can hit the duplicate prompt; a lone chapter never does.
    const fd = new FormData()
    fd.append('file', files[0])
    fd.append('book_id', bookId)
    if (chapterNum) fd.append('chapter_number', chapterNum)
    fd.append('on_conflict', onConflict)
    return api.uploadToQueue(fd)
  }

  const handleUpload = async () => {
    if (files.length === 0) { setError('No file selected'); return }
    if (!isBook && !bookId) { setError('Select a book'); return }
    if (isBook && !bookId && !createBook) { setError('Select a book'); return }

    setUploading(true); setError(null)
    try {
      const res = await doUpload('ask')
      if (res && res.status === 'conflict') {
        setConflict({ label: res.existing_label, numbers: res.existing_numbers })
        setUploading(false)
        return
      }
      onDone(res?.book_id || bookId)
    } catch (e) {
      setError(e.message); setUploading(false)
    }
  }

  const resolveConflict = async (mode) => {  // 'keep' | 'discard'
    setConflict(null); setUploading(true); setError(null)
    try {
      const res = await doUpload(mode)
      onDone(res?.book_id || bookId)
    } catch (e) {
      setError(e.message); setUploading(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="card w-full max-w-md p-6 space-y-4 shadow-2xl">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold text-slate-200">Upload to Queue</h2>
          <button className="btn-ghost p-1" onClick={onClose}><X size={16} /></button>
        </div>

        <div className="space-y-3">
          <div>
            <label className="label">Files (.txt, .epub, .fb2 or .json)</label>
            <input type="file" accept=".txt,.epub,.fb2,.zip,.json" multiple className="input py-1 text-sm" onChange={handleFileChange} />
            {isBatch && (
              <p className="text-xs text-slate-500 mt-1">
                {files.length} text files selected — will be sorted by chapter number or filename
              </p>
            )}
          </div>

          <div>
            <label className="label">Book {isBook ? '' : '*'}</label>
            <BookPicker
              books={books}
              value={createBook ? '__create__' : bookId}
              onChange={v => {
                if (v === '__create__') {
                  setCreateBook(true)
                  setBookId('')
                } else {
                  setCreateBook(false)
                  setBookId(v)
                }
              }}
              placeholder="Select…"
              extraOptions={isBook
                ? [{ value: '__create__', label: `Create book from this ${isJson ? 'JSON' : isFb2 ? 'FB2' : 'EPUB'}` }]
                : []}
            />
          </div>
          {!isBook && (
            <div>
              <label className="label">{isBatch ? 'Starting chapter # (optional)' : 'Chapter # (optional)'}</label>
              <input className="input" type="number" min="1" value={chapterNum} onChange={e => setChapterNum(e.target.value)}
                placeholder={isBatch ? 'Auto-detect from filenames' : ''}
              />
              {isBatch ? (
                <p className="text-xs text-slate-500 mt-1">
                  Chapter numbers are extracted from filenames when possible (e.g. chapter_001.txt, 003.txt)
                </p>
              ) : (
                <p className="text-xs text-slate-500 mt-1">
                  A file with several chapter headers (第N章 …, or 001 …) is split into chapters,
                  numbered in order from this number (default: the first header&apos;s).
                </p>
              )}
            </div>
          )}
        </div>

        {error && <p className="text-rose-400 text-sm">{error}</p>}

        {conflict ? (
          <div className="space-y-3 rounded border border-amber-700/50 bg-amber-950/30 p-3">
            <p className="text-sm text-amber-200">
              Chapter{conflict.numbers?.length === 1 ? '' : 's'} {conflict.label} already exist{conflict.numbers?.length === 1 ? 's' : ''} in this book.
            </p>
            <p className="text-xs text-slate-400">
              <strong className="text-slate-300">Keep</strong> queues them anyway (re-translates/overwrites).{' '}
              <strong className="text-slate-300">Discard</strong> skips the duplicates and queues only the new chapters.
            </p>
            <div className="flex justify-end gap-2">
              <button className="btn-secondary" onClick={() => setConflict(null)} disabled={uploading}>Cancel</button>
              <button className="btn-secondary" onClick={() => resolveConflict('discard')} disabled={uploading}>Discard</button>
              <button className="btn-primary" onClick={() => resolveConflict('keep')} disabled={uploading}>Keep</button>
            </div>
          </div>
        ) : (
          <div className="flex justify-end gap-2">
            <button className="btn-secondary" onClick={onClose}>Cancel</button>
            <button className="btn-primary flex items-center gap-1.5" onClick={handleUpload} disabled={uploading}>
              {uploading ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />}
              Upload{isBatch ? ` ${files.length} files` : ''}
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
