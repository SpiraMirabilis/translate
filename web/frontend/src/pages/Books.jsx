import { useState, useEffect, useRef, useCallback, memo, lazy, Suspense } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../services/api'
import BookCatalog, { BookCover, BookStatus, Pager } from '../components/books/BookCatalog'
import {
  Plus,
  Trash2,
  Edit2,
  ArrowLeft,
  PenLine,
  Globe,
  Clock,
  BookOpen,
  Loader2,
  CheckCircle2,
  Sparkles,
  Square,
  CheckSquare,
  Code,
} from 'lucide-react'
import TagChips from '../components/TagChips'
import ProtagonistBadge from '../components/ProtagonistBadge'
import { useUrlModal, useUrlState } from '../hooks/useUrlState'
import BookActionsMenu from '../components/books/BookActionsMenu'
import { publishStatus } from '../components/PublishMenu'

const GlobalSearchModal = lazy(() => import('../components/GlobalSearchModal'))
const RetroactiveReviewModal = lazy(() => import('../components/RetroactiveReviewModal'))
const BookFormModal = lazy(() => import('../components/books/BookFormModal'))
const PromptEditorModal = lazy(() => import('../components/books/PromptEditorModal'))
const BookModulesModal = lazy(() => import('../components/books/BookModulesModal'))
const SourceModal = lazy(() => import('../components/books/SourceModal'))
const NovelUpdatesModal = lazy(() => import('../components/books/NovelUpdatesModal'))
const WordPressPublishModal = lazy(() => import('../components/books/WordPressPublishModal'))
const CategoryManagerModal = lazy(() => import('../components/books/CategoryManagerModal'))
const PronounRepairBookModal = lazy(() => import('../components/books/PronounRepairBookModal'))
const RetranslateModal = lazy(() => import('../components/books/RetranslateModal'))
const BatchRetranslateModal = lazy(() => import('../components/books/BatchRetranslateModal'))
const BatchPublishModal = lazy(() => import('../components/books/BatchPublishModal'))

function Loading({ query, onClose }) {
  return (
    <div className={onClose ? 'fixed inset-0 z-50 bg-black/60 grid place-items-center' : ''}>
      <div className="card p-5 flex items-center gap-3 text-sm" role="status">
        {query?.error ? (
          <>
            {query.error.message}
            <button className="btn-secondary" onClick={() => query.refetch()}>
              Retry
            </button>
          </>
        ) : (
          <>
            <Loader2 size={16} className="animate-spin" /> Loading…
          </>
        )}
        {onClose && (
          <button className="btn-ghost" onClick={onClose}>
            Close
          </button>
        )}
      </div>
    </div>
  )
}

const chapterLimit = 50

export default function Books() {
  const { bookId: bookIdParam } = useParams()
  const expandedBook = bookIdParam ? parseInt(bookIdParam, 10) : null
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  // URL-driven modals (push history — back button closes them)
  const searchModal = useUrlModal('search')
  const editBookModal = useUrlModal('editBook', { idKey: 'book' })
  const promptModal = useUrlModal('prompt', { idKey: 'book' })
  const retranslateModal = useUrlModal('retranslate', { paramKeys: ['book', 'ch'] })
  const batchRetranslateModal = useUrlModal('batchRetranslate', { idKey: 'book' })
  const publishModal = useUrlModal('publish', { idKey: 'book' })
  const categoriesModal = useUrlModal('categories', { idKey: 'book' })
  const reviewModal = useUrlModal('review', { idKey: 'book' })
  const pronounRepairModal = useUrlModal('pronounRepair', { idKey: 'book' })
  const modulesModal = useUrlModal('modules', { idKey: 'book' })
  const sourceModal = useUrlModal('source', { idKey: 'book' })
  const nuModal = useUrlModal('nu', { idKey: 'book' })

  // Chapter selection for batch retranslate — too large to live in the URL,
  // so it's kept local and keyed by book id.
  const [batchChaptersById, setBatchChaptersById] = useState({})

  const [exporting, setExporting] = useState(null) // 'bookId-format' or null
  const [batchPublishFor, setBatchPublishFor] = useState(null) // bookId or null
  const [selected, setSelected] = useState({}) // { bookId: Set of chapter numbers }
  const lastCheckedRef = useRef({}) // { bookId: chapter number } — shift-select anchor, never rendered
  const [batchBusy, setBatchBusy] = useState(false)

  // Deep links must work even if the catalog is filtered or on another page.
  const bookQuery = useQuery({
    queryKey: ['books', 'detail', String(expandedBook)],
    queryFn: () => api.getBook(expandedBook),
    enabled: expandedBook != null,
  })
  const book = bookQuery.data
  const creating = editBookModal.isOpen && editBookModal.id === 'new'
  const activeModal = [
    editBookModal,
    promptModal,
    modulesModal,
    publishModal,
    categoriesModal,
    reviewModal,
    pronounRepairModal,
  ].find((modal) => modal.isOpen)
  // A form seeds its state once. Don't reuse an invalidated record while
  // fetching a fresh copy on re-open, or overwrite a draft during a WS refresh.
  const modalId = activeModal && !creating ? Number(activeModal.id) : null
  const modalQuery = useQuery({
    queryKey: ['bookDialog', modalId],
    queryFn: () => api.getBook(modalId),
    enabled: modalId != null,
    gcTime: 0,
  })
  const pendingModal =
    activeModal ||
    [retranslateModal, batchRetranslateModal, sourceModal, nuModal, searchModal].find((m) => m.isOpen)
  const modalBook = modalQuery.data
  const searchBooks = useQuery({
    queryKey: ['books', 'minimal'],
    queryFn: () => api.listBooksMinimal(),
    enabled: searchModal.isOpen,
  })
  const [chapterPage, setChapterPage] = useUrlState('page', '1')
  const chapterTop = useRef(null)
  const pageTop = useRef(null)
  useEffect(() => {
    pageTop.current?.scrollIntoView?.({ block: 'start' })
  }, [expandedBook])
  const invalidateBooks = () => queryClient.invalidateQueries({ queryKey: ['books'] })

  const chaptersQuery = useQuery({
    queryKey: ['chapters', expandedBook],
    queryFn: () => api.listChapters(expandedBook),
    enabled: expandedBook != null,
  })
  // Keyed-by-book shape kept so the render code below reads naturally; only
  // the expanded book's chapters are ever displayed.
  const chapters =
    expandedBook != null && chaptersQuery.data ? { [expandedBook]: chaptersQuery.data.chapters || [] } : {}
  // Ref mirror so per-row callbacks can stay identity-stable (memoized rows).
  const chaptersRef = useRef(chapters)
  chaptersRef.current = chapters
  const invalidateChapters = (bookId) => queryClient.invalidateQueries({ queryKey: ['chapters', bookId] })

  // Ctrl+F opens global search
  useEffect(() => {
    function onKey(e) {
      if ((e.ctrlKey || e.metaKey) && e.key === 'f') {
        e.preventDefault()
        searchModal.open()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [searchModal])

  const handleDelete = async ({ id, title }) => {
    if (!confirm('Delete “' + title + '” and all its chapters?')) return
    try {
      await api.deleteBook(id)
      if (expandedBook === id) navigate('/books', { replace: true })
      invalidateBooks()
    } catch (e) {
      alert(`Failed to delete book: ${e.message}`)
    }
  }

  const handleDeleteChapter = useCallback(
    async (bookId, num) => {
      if (!confirm(`Delete chapter ${num}?`)) return
      try {
        await api.deleteChapter(bookId, num)
        setSelected((old) => {
          const next = new Set(old[bookId])
          next.delete(num)
          return { ...old, [bookId]: next }
        })
        queryClient.invalidateQueries({ queryKey: ['books'] })
        queryClient.invalidateQueries({ queryKey: ['chapters', bookId] })
      } catch (e) {
        alert(`Failed to delete chapter: ${e.message}`)
      }
    },
    [queryClient],
  )

  // Original works: create an empty chapter and jump into the write editor.
  const handleNewChapter = async (bookId) => {
    try {
      const res = await api.createChapter(bookId)
      invalidateChapters(bookId)
      invalidateBooks()
      navigate(`/books/${bookId}/chapters/${res.chapter_number}/write`)
    } catch (e) {
      alert(`Failed to create chapter: ${e.message}`)
    }
  }

  const handleExport = async (bookId, format) => {
    setExporting(`${bookId}-${format}`)
    try {
      const blob = await api.exportBook(bookId, format)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const extMap = { epub: 'epub', azw3: 'azw3', markdown: 'md', html: 'html', text: 'txt' }
      a.download = `book_${bookId}.${extMap[format] || 'txt'}`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      alert(`Export failed: ${e.message}`)
    } finally {
      setExporting(null)
    }
  }

  const handleInvalidateCache = async (bookId) => {
    if (
      !confirm('Delete the cached EPUB for this book (local disk + Spaces)? The next export will regenerate it.')
    )
      return
    try {
      const res = await api.invalidateEpubCache(bookId)
      alert(res?.spaces_purged ? 'EPUB cache cleared (disk + Spaces).' : 'EPUB cache cleared (disk).')
    } catch (e) {
      alert(`Failed to clear EPUB cache: ${e.message}`)
    }
  }

  // The daily source check, run now: reads the TOC and, when the book's
  // scraping mode is on, queues anything new (and may auto-translate it).
  const handleCheckSource = async (book) => {
    try {
      await api.scrapeCheckNow(book.id)
      const state = await api.getBookScrape(book.id)
      alert(
        state.state?.mode === 'off'
          ? 'TOC check queued. Scraping is off for this book, so it will only refresh the TOC — open Source Scraping to link it and pick a mode.'
          : 'Source check queued — new chapters will be scraped into the queue. Progress is on the Scraping page.',
      )
    } catch (e) {
      alert(`Could not queue the check: ${e.message}`)
    }
  }

  const togglePublic = async (book) => {
    try {
      await api.updateBook(book.id, { is_public: !book.is_public })
      invalidateBooks()
    } catch (e) {
      alert(`Failed to update visibility: ${e.message}`)
    }
  }

  const toggleComments = async (book) => {
    const next = !(book.comments_enabled !== 0 && book.comments_enabled !== false)
    try {
      await api.setBookCommentsEnabled(book.id, next)
      invalidateBooks()
    } catch (e) {
      alert(`Failed to update comments setting: ${e.message}`)
    }
  }

  const getSelected = (bookId) => selected[bookId] || new Set()
  const selectedCount = (bookId) => getSelected(bookId).size

  const toggleChapter = useCallback((bookId, chapterNum, shiftKey) => {
    // Read the anchor now: the updater below runs later (during the next
    // render), after the ref has already moved on to this click.
    const lastChecked = lastCheckedRef.current[bookId]
    lastCheckedRef.current[bookId] = chapterNum
    setSelected((prev) => {
      const cur = new Set(prev[bookId] || [])
      const chapterList = (chaptersRef.current[bookId] || []).map((c) => c.chapter)
      if (shiftKey && lastChecked != null) {
        const lastIdx = chapterList.indexOf(lastChecked)
        const curIdx = chapterList.indexOf(chapterNum)
        if (lastIdx !== -1 && curIdx !== -1) {
          const [from, to] = lastIdx < curIdx ? [lastIdx, curIdx] : [curIdx, lastIdx]
          for (let i = from; i <= to; i++) cur.add(chapterList[i])
        }
      } else {
        if (cur.has(chapterNum)) cur.delete(chapterNum)
        else cur.add(chapterNum)
      }
      return { ...prev, [bookId]: cur }
    })
  }, [])

  const openRetranslate = retranslateModal.open
  const handleRetranslateChapter = useCallback(
    (bookId, chapterNum) => {
      openRetranslate({ book: bookId, ch: chapterNum })
    },
    [openRetranslate],
  )

  const selectAll = (bookId) => {
    const all = new Set((chapters[bookId] || []).map((c) => c.chapter))
    setSelected((prev) => ({ ...prev, [bookId]: all }))
  }

  const unselectAll = (bookId) => {
    setSelected((prev) => ({ ...prev, [bookId]: new Set() }))
  }

  const handleBatchDelete = async (bookId) => {
    const nums = [...getSelected(bookId)]
    if (!nums.length) return
    if (!confirm(`Delete ${nums.length} chapter(s)?`)) return
    setBatchBusy(true)
    try {
      await api.batchDeleteChapters(bookId, nums)
      invalidateBooks()
      invalidateChapters(bookId)
      unselectAll(bookId)
    } catch (e) {
      alert(e.message)
    } finally {
      setBatchBusy(false)
    }
  }

  const handleBatchProofread = async (bookId) => {
    const nums = [...getSelected(bookId)]
    if (!nums.length) return
    setBatchBusy(true)
    try {
      await api.batchProofread(bookId, nums, true)
      invalidateChapters(bookId)
      unselectAll(bookId)
    } catch (e) {
      alert(e.message)
    } finally {
      setBatchBusy(false)
    }
  }

  const handleBatchRequeue = (bookId) => {
    const nums = [...getSelected(bookId)].sort((a, b) => a - b)
    if (!nums.length) return
    setBatchChaptersById((prev) => ({ ...prev, [bookId]: nums }))
    batchRetranslateModal.open(bookId)
  }

  const actions = (book) => (
    <BookActionsMenu
      book={book}
      exporting={exporting}
      onExport={handleExport}
      onPublish={() => publishModal.open(book.id)}
      onCategories={() => categoriesModal.open(book.id)}
      onReview={() => reviewModal.open(book.id)}
      onPrompt={() => promptModal.open(book.id)}
      onApiLogs={() => navigate(`/books/${book.id}/api-calls`)}
      onFootnotes={() => navigate(`/footnotes/${book.id}`)}
      onEdit={() => editBookModal.open(book.id)}
      onDelete={() => handleDelete(book)}
      onPronounRepair={() => pronounRepairModal.open(book.id)}
      onModules={() => modulesModal.open(book.id)}
      onSource={() => sourceModal.open(book.id)}
      onCheckSource={() => handleCheckSource(book)}
      onNovelUpdates={() => nuModal.open(book.id)}
      onInvalidateCache={() => handleInvalidateCache(book.id)}
      onVisibility={() => togglePublic(book)}
      onComments={() => toggleComments(book)}
    />
  )
  const allChapters = chapters[expandedBook] || []
  const page = Math.max(1, Math.min(parseInt(chapterPage, 10) || 1, Math.ceil(allChapters.length / chapterLimit)))
  const chapterPager = (
    <Pager
      total={allChapters.length}
      page={page}
      limit={chapterLimit}
      onPage={(n) => {
        setChapterPage(String(n))
        chapterTop.current?.scrollIntoView({ block: 'start' })
      }}
    />
  )
  const saved = () => {
    activeModal.close()
    invalidateBooks()
  }

  return (
    <div className="desk-page books-page" ref={pageTop}>
      {expandedBook == null ? (
        <BookCatalog
          onCreate={() => editBookModal.open('new')}
          onSearch={() => searchModal.open()}
          onEdit={editBookModal.open}
          actions={actions}
        />
      ) : (
        <>
          <Link to="/books" className="catalog-back">
            <ArrowLeft size={16} /> All books
          </Link>
          {!book ? (
            <Loading query={bookQuery} />
          ) : (
            <>
              <header className="book-heading">
                <BookCover book={book} />
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
                    #{book.id} <BookStatus book={book} /> {book.is_public ? 'Public' : 'Private'}
                    {book.is_original ? 'Original' : book.source_language + ' → ' + book.language}
                  </div>
                  <h1 className="desk-title">{book.title}</h1>
                  <div className="text-sm text-slate-400">
                    {book.author} <ProtagonistBadge tags={book.tags} size="sm" />
                  </div>
                </div>
                <div className="catalog-buttons">
                  <Link to={'/books/' + book.id + '/read'} className="catalog-secondary">
                    <BookOpen size={16} /> Read
                  </Link>
                  <button className="btn-primary" onClick={() => editBookModal.open(book.id)}>
                    <Edit2 size={14} /> Edit book
                  </button>
                  {actions(book)}
                </div>
              </header>
              {book.tags?.length > 0 && (
                <details className="my-4 text-xs text-slate-400">
                  <summary className="cursor-pointer mb-2">Tags ({book.tags.length})</summary>
                  <TagChips tags={book.tags} includeSpecial />
                </details>
              )}
              <div className="flex gap-4 flex-wrap text-sm text-indigo-300 mb-5">
                <Link to={'/studio?book=' + book.id}>Book Studio</Link>
                <button onClick={() => searchModal.open()}>Search chapters</button>
                {!book.is_original && <Link to={'/entities?book=' + book.id}>Glossary</Link>}
              </div>
              <section className="catalog-chapters" ref={chapterTop}>
                <header className="flex flex-wrap items-center justify-between gap-2 mb-3">
                  <h2 className="font-semibold">
                    Chapters {chaptersQuery.data && ' · ' + allChapters.length.toLocaleString()}
                  </h2>
                  {chapterPager}
                </header>
                {book.is_original && (
                  <div className="mb-2">
                    <button
                      className="btn-primary text-xs px-2.5 py-1 flex items-center gap-1"
                      onClick={() => handleNewChapter(book.id)}
                    >
                      <Plus size={12} /> New Chapter
                    </button>
                  </div>
                )}
                {!chaptersQuery.data ? (
                  <Loading query={chaptersQuery} />
                ) : allChapters.length === 0 ? (
                  <p className="text-xs text-slate-500">No chapters yet.</p>
                ) : (
                  <>
                    {/* Selection toolbar */}
                    <div className="flex flex-wrap items-center gap-2 mb-2 text-xs">
                      <button className="btn-ghost px-2 py-1 text-xs" onClick={() => selectAll(book.id)}>
                        Select all {allChapters.length}
                      </button>
                      <button className="btn-ghost px-2 py-1 text-xs" onClick={() => unselectAll(book.id)}>
                        Unselect All
                      </button>
                      <Link
                        to={`/books/${book.id}/api-calls`}
                        className="btn-ghost px-2 py-1 text-xs text-slate-400 hover:text-slate-200 flex items-center gap-1"
                      >
                        <Code size={12} /> API Logs
                      </Link>
                      {selectedCount(book.id) > 0 && (
                        <span className="text-slate-400 ml-1">{selectedCount(book.id)} selected</span>
                      )}
                      {selectedCount(book.id) > 0 && (
                        <div className="flex flex-wrap items-center gap-1 ml-auto">
                          <button
                            className="btn-ghost px-2 py-1 text-xs text-indigo-400 hover:text-indigo-300 disabled:opacity-50"
                            disabled={batchBusy}
                            onClick={() => setBatchPublishFor(book.id)}
                            title="Publish, schedule, or unpublish selected chapters"
                          >
                            <Globe size={12} className="inline mr-1" />
                            Publish
                          </button>
                          <button
                            className="btn-ghost px-2 py-1 text-xs text-emerald-400 hover:text-emerald-300 disabled:opacity-50"
                            disabled={batchBusy}
                            onClick={() => handleBatchProofread(book.id)}
                            title="Mark selected as proofread"
                          >
                            <CheckCircle2 size={12} className="inline mr-1" />
                            Proofread
                          </button>
                          {!book.is_original && (
                            <button
                              className="btn-ghost px-2 py-1 text-xs text-blue-400 hover:text-blue-300 disabled:opacity-50"
                              disabled={batchBusy}
                              onClick={() => handleBatchRequeue(book.id)}
                              title="Requeue selected for retranslation"
                            >
                              <Sparkles size={12} className="inline mr-1" />
                              Requeue
                            </button>
                          )}
                          <button
                            className="btn-ghost px-2 py-1 text-xs text-rose-400 hover:text-rose-300 disabled:opacity-50"
                            disabled={batchBusy}
                            onClick={() => handleBatchDelete(book.id)}
                            title="Delete selected chapters"
                          >
                            <Trash2 size={12} className="inline mr-1" />
                            Delete
                          </button>
                        </div>
                      )}
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="text-xs text-slate-500 border-b border-slate-700">
                            <th className="pb-2 w-8" />
                            <th className="text-left pb-2 font-medium">Ch.</th>
                            <th className="text-left pb-2 font-medium">Title</th>
                            <th className="text-left pb-2 font-medium hidden sm:table-cell">Model</th>
                            <th className="text-left pb-2 font-medium hidden sm:table-cell">Date</th>
                            <th className="pb-2" />
                          </tr>
                        </thead>
                        <tbody>
                          {allChapters.slice((page - 1) * chapterLimit, page * chapterLimit).map((ch) => (
                            <ChapterRow
                              key={ch.chapter}
                              bookId={book.id}
                              isOriginal={!!book.is_original}
                              ch={ch}
                              isChecked={getSelected(book.id).has(ch.chapter)}
                              onToggle={toggleChapter}
                              onRetranslate={handleRetranslateChapter}
                              onDelete={handleDeleteChapter}
                            />
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <footer className="flex justify-end mt-3">{chapterPager}</footer>
                  </>
                )}
              </section>
            </>
          )}
        </>
      )}

      <Suspense fallback={<Loading onClose={pendingModal?.close || (() => setBatchPublishFor(null))} />}>
        {/* Batch publish modal */}
        {batchPublishFor != null && (
          <BatchPublishModal
            bookId={batchPublishFor}
            chapters={[...getSelected(batchPublishFor)]}
            onClose={() => setBatchPublishFor(null)}
            onDone={() => {
              setBatchPublishFor(null)
              unselectAll(batchPublishFor)
              invalidateChapters(batchPublishFor)
            }}
          />
        )}

        {activeModal && !creating && !modalBook && <Loading query={modalQuery} onClose={activeModal.close} />}
        {editBookModal.isOpen && (creating || modalBook) && (
          <BookFormModal
            key={editBookModal.id}
            book={creating ? null : modalBook}
            onClose={editBookModal.close}
            onSaved={saved}
            onCoverChanged={invalidateBooks}
          />
        )}
        {promptModal.isOpen && modalBook && <PromptEditorModal book={modalBook} onClose={promptModal.close} />}
        {modulesModal.isOpen && modalBook && (
          <BookModulesModal book={modalBook} onClose={modulesModal.close} onSaved={saved} />
        )}
        {publishModal.isOpen && modalBook && (
          <WordPressPublishModal book={modalBook} onClose={publishModal.close} />
        )}
        {categoriesModal.isOpen && modalBook && (
          <CategoryManagerModal book={modalBook} onClose={categoriesModal.close} />
        )}
        {reviewModal.isOpen && modalBook && (
          <RetroactiveReviewModal book={modalBook} onClose={reviewModal.close} />
        )}
        {pronounRepairModal.isOpen && modalBook && (
          <PronounRepairBookModal book={modalBook} onClose={pronounRepairModal.close} />
        )}

        {/* Retranslate modal */}
        {retranslateModal.isOpen &&
          (() => {
            const bId = parseInt(retranslateModal.params.book, 10)
            const chNum = parseInt(retranslateModal.params.ch, 10)
            if (!bId || !chNum) return null
            const chObj = (chapters[bId] || []).find((c) => c.chapter === chNum)
            return (
              <RetranslateModal
                bookId={bId}
                chapterNum={chNum}
                chapterTitle={chObj?.title || ''}
                onClose={retranslateModal.close}
              />
            )
          })()}

        {/* Batch retranslate modal */}
        {batchRetranslateModal.isOpen &&
          (() => {
            const bId = parseInt(batchRetranslateModal.id, 10)
            const chs = batchChaptersById[bId] || []
            if (!bId || !chs.length) return null
            return (
              <BatchRetranslateModal
                bookId={bId}
                chapters={chs}
                onClose={batchRetranslateModal.close}
                onDone={() => {
                  unselectAll(bId)
                  batchRetranslateModal.close()
                }}
              />
            )
          })()}

        {sourceModal.isOpen && <SourceModal bookId={parseInt(sourceModal.id, 10)} onClose={sourceModal.close} />}

        {nuModal.isOpen && <NovelUpdatesModal bookId={parseInt(nuModal.id, 10)} onClose={nuModal.close} />}

        {searchModal.isOpen &&
          (searchBooks.data ? (
            <GlobalSearchModal
              books={searchBooks.data.books}
              onClose={searchModal.close}
              initialBookId={expandedBook}
            />
          ) : (
            <Loading query={searchBooks} onClose={searchModal.close} />
          ))}
      </Suspense>
    </div>
  )
}

// One chapter row in the expanded book table. Memoized (with stable parent
// callbacks) so a checkbox toggle only re-renders the affected row instead
// of all ~1,800; cv-auto lets offscreen rows skip layout/paint.
const ChapterRow = memo(function ChapterRow({
  bookId,
  isOriginal,
  ch,
  isChecked,
  onToggle,
  onRetranslate,
  onDelete,
}) {
  return (
    <tr
      className={`cv-auto border-b border-slate-800 last:border-0 ${isChecked ? 'bg-blue-500/10' : !ch.is_proofread ? 'bg-amber-500/5' : ''}`}
    >
      <td className="py-2 w-8 text-center">
        <button
          className="p-0.5 text-slate-500 hover:text-slate-300"
          aria-label={'Select chapter ' + ch.chapter}
          aria-pressed={isChecked}
          onMouseDown={(e) => {
            if (e.shiftKey) e.preventDefault()
          }}
          onClick={(e) => onToggle(bookId, ch.chapter, e.shiftKey)}
        >
          {isChecked ? <CheckSquare size={14} className="text-blue-400" /> : <Square size={14} />}
        </button>
      </td>
      <td className="py-2 text-slate-400 font-mono">
        <span className="inline-flex items-center gap-1">
          {ch.chapter}
          {ch.is_proofread ? (
            <CheckCircle2
              size={11}
              className="text-emerald-500"
              title={`Proofread ${new Date(ch.is_proofread).toLocaleDateString()}`}
            />
          ) : (
            <span className="inline-block w-1.5 h-1.5 rounded-full bg-amber-500/60" title="Not proofread" />
          )}
        </span>
      </td>
      <td className="py-2 text-slate-300 truncate max-w-[240px]">
        <span className="inline-flex items-center gap-1.5">
          <span className="truncate">{ch.title}</span>
          {publishStatus(ch.published_at) === 'draft' && (
            <span
              className="shrink-0 px-1 py-px rounded text-[10px] font-medium bg-amber-500/15 text-amber-300 border border-amber-600/40"
              title="Draft — not visible on the public site"
            >
              draft
            </span>
          )}
          {publishStatus(ch.published_at) === 'scheduled' && (
            <span
              className="shrink-0 px-1 py-px rounded text-[10px] font-medium bg-sky-500/15 text-sky-300 border border-sky-600/40 inline-flex items-center gap-0.5"
              title={`Scheduled for ${new Date(ch.published_at).toLocaleString()}`}
            >
              <Clock size={9} />
              {new Date(ch.published_at).toLocaleDateString([], { month: 'short', day: 'numeric' })}
            </span>
          )}
        </span>
      </td>
      <td className="py-2 text-xs text-slate-500 hidden sm:table-cell">{ch.model || '—'}</td>
      <td className="py-2 text-xs text-slate-500 hidden sm:table-cell">
        {ch.translation_date ? new Date(ch.translation_date).toLocaleDateString() : '—'}
      </td>
      <td className="py-2">
        <div className="flex gap-1 justify-end">
          <Link
            to={`/books/${bookId}/read?chapter=${ch.chapter}`}
            className="btn-ghost p-1"
            title="Read from here"
          >
            <BookOpen size={12} />
          </Link>
          {!isOriginal && (
            <button
              className="btn-ghost p-1"
              title="Retranslate chapter"
              onClick={() => onRetranslate(bookId, ch.chapter)}
            >
              <Sparkles size={12} />
            </button>
          )}
          <Link
            to={`/books/${bookId}/chapters/${ch.chapter}/edit`}
            className="btn-ghost p-1"
            title={isOriginal ? 'Edit (split-pane)' : 'Edit translation'}
          >
            <Edit2 size={12} />
          </Link>
          <Link
            to={`/books/${bookId}/chapters/${ch.chapter}/write`}
            className="btn-ghost p-1"
            title="Open in write editor (WYSIWYG)"
          >
            <PenLine size={12} />
          </Link>
          <button
            className="btn-ghost p-1 hover:text-rose-400"
            title="Delete chapter"
            onClick={() => onDelete(bookId, ch.chapter)}
          >
            <Trash2 size={12} />
          </button>
        </div>
      </td>
    </tr>
  )
})
