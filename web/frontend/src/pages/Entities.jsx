import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { rankBooks } from '../lib/bookMatch'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../services/api'
import {
  Search, Plus, Trash2, Edit2, AlertTriangle,
  X, ChevronDown, ChevronUp, ChevronsUpDown, Loader2,
  BookOpen, Globe2, ChevronRight, ChevronLeft, FolderInput, ArrowRightLeft, Download,
  History, Undo2, StickyNote
} from 'lucide-react'
import { DEFAULT_CATEGORIES, catBadgeProps } from '../utils/categories'
import DeleteEntityModal from '../components/DeleteEntityModal'
import EntityFormModal from '../components/EntityFormModal'
import { useUrlModal } from '../hooks/useUrlState'
import { useDebouncedValue } from '../hooks/useDebouncedValue'
import BookPicker from '../components/BookPicker'

const PAGE = 50

/**
 * Parse origin_chapter filter expression.
 * Supports: ">N", ">=N", "<N", "<=N", "N-M", "N"
 * Returns null if input is empty or unparseable.
 */
function parseOriginChapterFilter(raw) {
  const s = (raw || '').trim()
  if (!s) return null
  let m
  if ((m = s.match(/^>=\s*(\d+)$/))) return { type: 'gte', value: parseInt(m[1]) }
  if ((m = s.match(/^<=\s*(\d+)$/))) return { type: 'lte', value: parseInt(m[1]) }
  if ((m = s.match(/^>\s*(\d+)$/)))  return { type: 'gt',  value: parseInt(m[1]) }
  if ((m = s.match(/^<\s*(\d+)$/)))  return { type: 'lt',  value: parseInt(m[1]) }
  if ((m = s.match(/^(\d+)\s*-\s*(\d+)$/))) {
    const a = parseInt(m[1]), b = parseInt(m[2])
    return { type: 'range', min: Math.min(a, b), max: Math.max(a, b) }
  }
  if ((m = s.match(/^(\d+)$/))) return { type: 'eq', value: parseInt(m[1]) }
  return null
}

function chapterParams(f) {
  if (!f) return {}
  switch (f.type) {
    case 'gt': return { origin_min: f.value + 1 }
    case 'gte': return { origin_min: f.value }
    case 'lt': return { origin_max: f.value - 1 }
    case 'lte': return { origin_max: f.value }
    case 'range': return { origin_min: f.min, origin_max: f.max }
    default: return { origin_chapter: f.value }
  }
}

function Directory({ books, count, choose }) {
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(24)
  const [order, setOrder] = useState('recent')
  const matches = [...rankBooks(books, query)]
  if (order === 'terms') matches.sort((a, b) => b.entries - a.entries)
  if (order === 'title') matches.sort((a, b) => a.title.localeCompare(b.title))
  const recent = (localStorage.getItem('t9.recentGlossaries') || '').split(',').map(id =>
    books.find(b => String(b.id) === id)).filter(Boolean)
  return <>
    <div className="flex flex-wrap gap-3 items-center mb-6">
      <label className="desk-find grow"><Search size={17} />
        <input autoFocus placeholder="Find a book by title or ID" value={query}
          onChange={e => { setQuery(e.target.value); setLimit(24) }}
          onKeyDown={e => { if (e.key === 'Enter' && matches.length) choose(matches[0].id) }} />
      </label>
      <button className="desk-pill" onClick={() => choose('global')}><Globe2 size={15}/> Global <b>{count}</b></button>
      <button className="desk-pill" onClick={() => choose('all')}><Search size={15}/> Search all books</button>
    </div>
    {recent.length > 0 && !query && <div className="mb-6 flex flex-wrap gap-2 items-center">
      <span className="desk-label mr-2">Recent</span>
      {recent.map(b => <button key={b.id} className="desk-pill truncate max-w-52" onClick={() => choose(b.id)}>{b.title}</button>)}
    </div>}
    <div className="flex items-center justify-between mb-3">
      <h2 className="desk-label">Book glossaries · {matches.length}</h2>
      <select aria-label="Order books" value={order} onChange={e => setOrder(e.target.value)} className="bg-transparent text-sm text-slate-300">
        <option value="recent">Recently updated</option><option value="title">Title A–Z</option><option value="terms">Most entries</option>
      </select>
    </div>
    <div className="desk-grid">
      {matches.slice(0, limit).map(b => <button key={b.id} onClick={() => choose(b.id)}>
        <span className="desk-book" data-tone={b.id % 5}><BookOpen size={18}/><small>{b.source_language}</small></span>
        <span className="min-w-0 grow"><strong className="line-clamp-2" title={b.title}>{b.title}</strong>
          <small>#{b.id} · {b.entries.toLocaleString()} {b.entries === 1 ? 'entry' : 'entries'}</small></span>
        <ChevronRight size={16} className="shrink-0 text-slate-500"/>
      </button>)}
    </div>
    {!matches.length && <p className="desk-empty">No matching books. Try the book ID or part of its title.</p>}
    {matches.length > limit && <button className="btn-secondary my-5" onClick={() => setLimit(limit + 24)}>Show more books</button>}
  </>
}

export default function Entities() {
  const queryClient = useQueryClient()

  // Filter/search state lives in the URL as query params so the view is
  // shareable. Replace mode — avoids polluting history with every keystroke.
  const [params, setParams] = useSearchParams()
  const search = params.get('search') || ''
  const scope = params.get('book') || (search ? 'all' : '')
  const bookIds = /^\d+(,\d+)*$/.test(scope) ? [...new Set(scope.split(','))] : []
  const filterBook = bookIds.length ? bookIds.join(',') : scope
  const multiple = bookIds.length > 1
  const showBook = multiple || filterBook === 'all'
  const filterCat = params.get('cat') || ''
  const filterChapter = params.get('chapter') || ''
  const sort = !showBook && params.get('sort') === 'book' ? 'category' : params.get('sort') || 'category'
  const descending = params.get('dir') === 'desc'
  const noted = params.has('noted')
  const page = Math.max(1, parseInt(params.get('page')) || 1)
  const debouncedSearch = useDebouncedValue(search.trim(), 250)
  const debouncedChapter = useDebouncedValue(filterChapter, 250)
  const filter = changes => {
    const next = new URLSearchParams(params)
    next.delete('page')
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    setParams(next, { replace: true })
  }
  function choose(id) {
    setParams(id ? { book: String(id) } : {})
    setSelected(new Set())
    setDuplicates(null)
  }
  useEffect(() => {
    if (!/^\d+$/.test(filterBook)) return
    const recent = (localStorage.getItem('t9.recentGlossaries') || '').split(',').filter(Boolean)
    localStorage.setItem('t9.recentGlossaries', [...new Set([filterBook, ...recent])].slice(0, 4).join(','))
  }, [filterBook])

  // Modals — URL-driven so the back button closes them
  const addModal = useUrlModal('add', {
    paramKeys: ['category', 'untranslated', 'translation', 'book_id'],
  })
  const editEntityModal = useUrlModal('editEntity', { idKey: 'ent' })
  const duplicatesModal = useUrlModal('duplicates')
  const batchModal = useUrlModal('batch', { idKey: 'op' })
  const deleteModal = useUrlModal('delete')

  const prefillEntity = useMemo(() => {
    if (!addModal.isOpen) return null
    const p = /^\d+$/.test(filterBook) ? { book_id: Number(filterBook) } : {}
    if (filterCat) p.category = filterCat
    if (addModal.params.category) p.category = addModal.params.category
    if (addModal.params.untranslated) p.untranslated = addModal.params.untranslated
    if (addModal.params.translation) p.translation = addModal.params.translation
    if (addModal.params.book_id) p.book_id = parseInt(addModal.params.book_id, 10)
    return Object.keys(p).length ? p : null
  }, [addModal.isOpen, addModal.params, filterBook, filterCat])

  const [duplicates, setDuplicates] = useState(null)
  const [dupLoading, setDupLoading] = useState(false)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(new Set())
  // Local payload for the delete modal (list of entities can't live in URL)
  const [pendingDeletePayload, setPendingDeletePayload] = useState(null)
  const pendingDelete = deleteModal.isOpen ? pendingDeletePayload : null
  const searchRef = useRef(null)

  const toggleSelect = useCallback((id) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }, [])

  const clearSelection = useCallback(() => setSelected(new Set()), [])

  // Auto-focus search on mount
  useEffect(() => { searchRef.current?.focus() }, [])

  const chapterFilter = useMemo(
    () => parseOriginChapterFilter(debouncedChapter),
    [debouncedChapter]
  )
  const chapterFilterInvalid = debouncedChapter.trim() !== '' && chapterFilter === null

  const directory = useQuery({ queryKey: ['entities', 'directory'], queryFn: api.glossaryDirectory })
  const books = directory.data?.books || []
  const bookNames = new Map(books.map(b => [b.id, b.title]))
  const book = books.find(b => String(b.id) === filterBook)
  const selectedBooksAvailable = bookIds.length > 0 && bookIds.every(id => bookNames.has(Number(id)))
  const all = filterBook === 'all'
  const global = filterBook === 'global'
  const ready = !!(selectedBooksAvailable || global || (all && debouncedSearch)) && !chapterFilterInvalid
  const request = {
    book_id: global ? 'global' : multiple ? bookIds.map(Number) : book?.id, category: filterCat, search: debouncedSearch,
    ...chapterParams(chapterFilter), sort, descending, noted,
  }
  const entitiesQuery = useQuery({
    queryKey: ['entities', request, page],
    queryFn: () => api.listEntities({ ...request, limit: PAGE, offset: (page - 1) * PAGE, facets: true }),
    enabled: ready,
  })
  const loading = ready && entitiesQuery.isPending
  const entities = ready ? entitiesQuery.data?.entities || [] : []
  const total = ready ? entitiesQuery.data?.total || 0 : 0
  const invalidateEntities = () => queryClient.invalidateQueries({ queryKey: ['entities'] })
  const editQuery = useQuery({
    queryKey: ['entities', 'edit', editEntityModal.id],
    queryFn: () => api.listEntities({ entity_id: editEntityModal.id, limit: 1 }),
    enabled: editEntityModal.isOpen && !!editEntityModal.id,
  })
  const editingEntity = editEntityModal.isOpen ? editQuery.data?.entities[0] : null
  const bookCatsQuery = useQuery({
    queryKey: ['book-categories', filterBook],
    queryFn: () => api.getBookCategories(book.id),
    enabled: !!book,
  })
  const activeCategories = bookCatsQuery.data?.categories || DEFAULT_CATEGORIES

  // Clear the selection whenever the visible result set changes shape
  useEffect(() => {
    clearSelection()
  }, [filterBook, filterCat, debouncedSearch, chapterFilter, clearSelection, page, noted, sort, descending])

  const openDeleteModal = (payload) => {
    setPendingDeletePayload(payload)
    deleteModal.open()
  }
  const closeDeleteModal = () => {
    setPendingDeletePayload(null)
    deleteModal.close()
  }

  const handleDelete = (id) => {
    const ent = entities.find(e => e.id === id)
    if (ent) openDeleteModal({ entities: [ent], mode: 'single' })
  }

  const handleBatchDelete = () => {
    const ents = entities.filter(e => selected.has(e.id))
    if (ents.length) openDeleteModal({ entities: ents, mode: 'batch' })
  }

  const confirmDelete = async (decase) => {
    if (!pendingDelete) return
    const { entities: ents, mode } = pendingDelete
    closeDeleteModal()
    try {
      if (decase) {
        // Group by book_id and decase each unique translation per book
        const seen = new Set()
        for (const e of ents) {
          if (!e.book_id || !e.translation || !/^[A-Z]/.test(e.translation)) continue
          const key = `${e.book_id}::${e.translation}`
          if (seen.has(key)) continue
          seen.add(key)
          await api.decaseEntity({ translation: e.translation, book_id: e.book_id })
        }
      }
      if (mode === 'single') {
        await api.deleteEntity(ents[0].id)
      } else {
        await api.batchEntities({ ids: ents.map(e => e.id), action: 'delete' })
        clearSelection()
      }
      invalidateEntities()
    } catch (e) { setError(e.message) }
  }

  const handleBatchAction = async (action, params) => {
    try {
      await api.batchEntities({ ids: [...selected], action, ...params })
      clearSelection()
      batchModal.close()
      invalidateEntities()
    } catch (e) { setError(e.message) }
  }

  const handleExportJson = async () => {
    let rows
    try {
      rows = (await api.listEntities(request)).entities
    } catch (e) { setError(e.message); return }
    const grouped = Object.create(null)
    for (const e of rows) {
      if (!grouped[e.category]) grouped[e.category] = Object.create(null)
      const data = {
        translation: e.translation || '',
        last_chapter: e.last_chapter || '',
        origin_chapter: e.origin_chapter || '',
      }
      if (e.incorrect_translation) data.incorrect_translation = e.incorrect_translation
      if (e.gender) data.gender = e.gender
      if (e.book_id) data.book_id = e.book_id
      if (e.note) data.note = e.note
      grouped[e.category][e.untranslated] = data
    }
    let fname = 'entities'
    if (filterBook === 'global') fname += '-global'
    else if (filterBook) {
      const b = books.find(b => String(b.id) === String(filterBook))
      fname += b ? `-book${b.id}` : `-book${filterBook}`
    }
    if (filterCat) fname += `-${filterCat}`
    fname += '.json'
    const blob = new Blob([JSON.stringify(grouped, null, 4)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url; a.download = fname; a.click()
    URL.revokeObjectURL(url)
  }

  const fetchDuplicates = useCallback(async () => {
    if (multiple || filterBook === 'all') return false
    const params = {}
    if (filterBook === 'global') params.scope = 'global'
    else if (filterBook) params.book_id = filterBook
    setDupLoading(true)
    setError(null)
    try {
      const d = await api.getDuplicates(Object.keys(params).length ? params : undefined)
      setDuplicates(d)
      return true
    } catch (e) {
      setError(`Duplicates check failed: ${e.message}`)
      return false
    } finally {
      setDupLoading(false)
    }
  }, [filterBook, multiple])

  const handleCheckDuplicates = async () => {
    if (await fetchDuplicates()) duplicatesModal.open()
  }

  // The duplicates modal is URL-driven (?modal=duplicates) but its data is
  // local state — on a refresh/deep-link the URL says "open" with nothing
  // fetched. Re-run the check so the view doesn't silently desync.
  useEffect(() => {
    if (duplicatesModal.isOpen && duplicates === null && !dupLoading) fetchDuplicates()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [duplicatesModal.isOpen])

  const cols = [{key: 'category', label: 'Category'}, ...BASE_SORT_COLS.slice(0, 2),
    ...(showBook ? [{key: 'book', label: 'Book'}] : []), GENDER_COL, ...BASE_SORT_COLS.slice(2)]
  const paging = <div className="flex items-center gap-3 text-xs text-slate-400">
    <span aria-live="polite">{total ? ((page - 1) * PAGE + 1).toLocaleString() + '–' + Math.min(page * PAGE, total).toLocaleString() + ' of ' + total.toLocaleString() : '0 entries'}</span>
    <button className="desk-pill" aria-label="Previous page" disabled={page <= 1} onClick={() => filter({page: page - 1})}><ChevronLeft size={14}/></button>
    <button className="desk-pill" aria-label="Next page" disabled={page * PAGE >= total} onClick={() => filter({page: page + 1})}><ChevronRight size={14}/></button>
  </div>

  return (
    <div className="desk-page">
      <div className="desk-label mb-2">Library <span className="mx-1">/</span>
        <button className="hover:text-white" onClick={() => choose('')}>Entities</button>
      </div>
      <div className="flex items-center justify-between mb-6 flex-wrap gap-4">
        <div><h1 className="desk-title">{book?.title || (multiple ? `${bookIds.length} books` : global ? 'Global entities' : all ? 'Search all books' : 'Entities')}</h1>
          {!filterBook && <p className="mt-2 text-sm text-slate-400">Choose a book to browse names, translations and notes.</p>}
        </div>
        <div className="flex gap-2 flex-wrap">
          {(book || global) && <>
          <button
            className="btn-secondary flex items-center gap-1.5 text-xs disabled:opacity-50"
            onClick={handleExportJson}
            disabled={entities.length === 0 || all}
            title="Export currently filtered entities as JSON"
          >
            <Download size={13} /> Export JSON
          </button>
          <button
            className="btn-secondary flex items-center gap-1.5 text-xs disabled:opacity-50"
            onClick={handleCheckDuplicates}
            disabled={dupLoading || !ready || all}
          >
            {dupLoading ? <Loader2 size={13} className="animate-spin" /> : <AlertTriangle size={13} />}
            {dupLoading ? 'Checking…' : 'Check Duplicates'}
          </button>
          </>}
          <button className="btn-primary flex items-center gap-1.5" onClick={() => addModal.open()}>
            <Plus size={14} /> Add Entity
          </button>
        </div>
      </div>

      {(error || entitiesQuery.error || directory.error || editQuery.error) && (
        <p role="alert" className="text-rose-400 mb-4">{error || entitiesQuery.error?.message || directory.error?.message || editQuery.error?.message}</p>
      )}
      {!filterBook && (directory.isPending ? <Loader2 className="animate-spin"/> :
        <Directory books={books} count={directory.data?.global_count || 0} choose={choose}/>)}
      {filterBook && <>
      <div className="desk-filters">
        <BookPicker className="w-full sm:w-60" books={books} value={filterBook} onChange={id => id ? filter({book: id}) : choose('')}
          extraOptions={[
            ...(multiple ? [{value: filterBook, label: `${bookIds.length} books selected`}] : []),
            { value: '', label: 'Book directory' }, {value: 'all', label: 'Search all books'}, {value: 'global', label: 'Global entities'}]}/>
        {bookIds.length > 0 && bookIds.length < books.length &&
          <BookPicker className="w-full sm:w-44" placeholder="Add book…" value=""
            books={books.filter(b => !bookIds.includes(String(b.id)))}
            onChange={id => filter({book: [...bookIds, id].join(',')})}/>}
        <label className="desk-find grow"><Search size={16}/><input ref={searchRef} autoFocus type="search"
          placeholder="Find a name, translation or note" value={search} onChange={e => filter({search:e.target.value})}/>
          {search && <button aria-label="Clear search" onClick={() => filter({search:''})}><X size={15}/></button>}</label>
        <select aria-label="Category" className="input !w-auto max-w-full" value={filterCat} onChange={e => filter({cat:e.target.value})}>
          <option value="">All categories</option>
          {[...new Set([...activeCategories, filterCat])].filter(Boolean).map(c => <option key={c}>{c}</option>)}
        </select>
        <input className="input !w-36" placeholder="Origin ch. 5-15" aria-label="Origin chapter" title="Examples: >5, <=10, 5-15, 7"
          value={filterChapter} onChange={e => filter({chapter:e.target.value})}/>
        <button className="desk-pill" aria-pressed={noted} onClick={() => filter({noted: noted ? '' : '1'})}><StickyNote size={14}/> With notes</button>
      </div>
      {multiple && <div className="flex flex-wrap gap-2 mb-4">
        {bookIds.map(id => <button key={id} className="desk-pill"
          aria-label={`Remove ${bookNames.get(Number(id)) || '#' + id}`}
          onClick={() => filter({book: bookIds.filter(other => other !== id).join(',')})}>
          {bookNames.get(Number(id)) || '#' + id} <X size={14}/>
        </button>)}
      </div>}
      {book && <div className="flex items-center gap-4 flex-wrap text-sm text-indigo-300 my-4">
        <Link to={'/studio?book=' + book.id}>Book studio →</Link>
        <Link to={'/books/' + book.id}>Chapters</Link>
        <span className="text-slate-400">{book.entries.toLocaleString()} entries in this book</span>
      </div>}
      {book && <NoteChangesPanel bookId={book.id}/>}
      {ready && !loading && <div className="flex items-center justify-between flex-wrap gap-3 mb-3">
        <div className="flex flex-wrap gap-2">
          {Object.entries(entitiesQuery.data?.categories || {}).map(([cat,n]) =>
            <button key={cat} onClick={() => filter({cat:filterCat ? '' : cat})} className="desk-pill" aria-pressed={filterCat === cat}>{cat} <b>{n}</b></button>)}
        </div>{paging}
      </div>}
      {/* Batch action bar */}
      {selected.size > 0 && (
        <div className="flex items-center gap-3 mb-4 px-4 py-2.5 rounded-lg bg-indigo-950/40 border border-indigo-800/50 flex-wrap">
          <span className="text-xs text-indigo-300 font-medium">{selected.size} selected</span>
          <div className="flex gap-2 flex-wrap">
            <button className="btn-secondary flex items-center gap-1.5 text-xs !py-1" onClick={() => batchModal.open('move_category')}>
              <ArrowRightLeft size={12} /> Move Category
            </button>
            <button className="btn-secondary flex items-center gap-1.5 text-xs !py-1" onClick={() => batchModal.open('change_book')}>
              <FolderInput size={12} /> Change Book
            </button>
            <button className="btn-secondary flex items-center gap-1.5 text-xs !py-1 hover:!text-rose-400 hover:!border-rose-800" onClick={handleBatchDelete}>
              <Trash2 size={12} /> Delete
            </button>
          </div>
          <button className="ml-auto text-xs text-slate-500 hover:text-slate-300" onClick={clearSelection}>Clear</button>
        </div>
      )}

      {!ready ? <div className="desk-empty">{chapterFilterInvalid ? 'Use a chapter number, range (5-15) or comparison (>5).' :
        all ? 'Enter a search term to look across book and global glossaries.' : directory.isPending ? 'Loading books…' : 'Choose an available book.'}</div>
        : loading ? <Loader2 className="animate-spin"/> : !entities.length ?
          <div className="desk-empty">No entries here. <button className="text-indigo-300" onClick={() => choose(filterBook)}>Reset filters</button></div>
        : <div className="desk-table"><table><thead><tr>
          <th><input type="checkbox" aria-label="Select this page" checked={entities.every(e => selected.has(e.id))}
            onChange={e => setSelected(new Set(e.target.checked ? entities.map(e => e.id) : []))}/></th>
          {cols.map(c => <th key={c.key}><button onClick={() => filter({sort:c.key, dir:sort === c.key && !descending ? 'desc' : ''})}>
            {c.label}<SortIcon col={c.key} sortCol={sort} sortDir={descending ? 'desc' : 'asc'}/></button></th>)}
          <th>Actions</th>
        </tr></thead><tbody>
          {entities.map(e => <tr key={e.id} data-selected={selected.has(e.id)}>
            <td><input type="checkbox" aria-label={'Select ' + e.untranslated} checked={selected.has(e.id)} onChange={() => toggleSelect(e.id)}/></td>
            <td><span {...catBadgeProps(e.category)}>{e.category}</span>
            </td>
            <td><button className="text-left hover:text-indigo-300" onClick={() => editEntityModal.open(e.id)}>{e.untranslated}</button></td>
            <td>{e.translation}{e.note && <details><summary>Note</summary>{e.note}</details>}</td>
            {showBook && <td className="desk-owner">
              <button className="text-left text-indigo-300 hover:underline"
                onClick={() => filter({book: e.book_id ?? 'global'})}>
                {e.book_id == null ? 'Global' : <>{bookNames.get(e.book_id) || 'Book'} <span className="text-slate-400">#{e.book_id}</span></>}
              </button>
            </td>}
            <td>{e.gender || '—'}</td><td>{e.origin_chapter ?? '—'}</td><td>{e.last_chapter ?? '—'}</td>
            <td><div className="flex">
              <button className="btn-ghost p-2" aria-label={'Edit ' + e.untranslated} onClick={() => editEntityModal.open(e.id)}><Edit2 size={14}/></button>
              <button className="btn-ghost p-2 hover:text-rose-400" aria-label={'Delete ' + e.untranslated} onClick={() => handleDelete(e.id)}><Trash2 size={14}/></button>
            </div></td>
          </tr>)}
        </tbody></table></div>}
      {total > PAGE && <div className="flex justify-end mt-4">{paging}</div>}
      </>}

      {/* Modals */}
      {(addModal.isOpen || editingEntity) && (
        <EntityFormModal
          entity={editingEntity || prefillEntity}
          books={books}
          categories={activeCategories}
          onClose={() => { (addModal.isOpen ? addModal : editEntityModal).close() }}
          onSaved={() => { (addModal.isOpen ? addModal : editEntityModal).close(); invalidateEntities() }}
        />
      )}

      {duplicatesModal.isOpen && duplicates && (
        <DuplicatesModal
          duplicates={duplicates}
          books={books}
          onClose={duplicatesModal.close}
          onResolved={invalidateEntities}
        />
      )}

      {batchModal.isOpen && batchModal.id === 'move_category' && (
        <BatchCategoryModal
          count={selected.size}
          categories={activeCategories}
          onClose={batchModal.close}
          onConfirm={(category) => handleBatchAction('move_category', { category })}
        />
      )}

      {batchModal.isOpen && batchModal.id === 'change_book' && (
        <BatchBookModal
          count={selected.size}
          books={books}
          onClose={batchModal.close}
          onConfirm={(book_id) => handleBatchAction('change_book', { book_id })}
        />
      )}

      {pendingDelete && (
        <DeleteEntityModal
          entities={pendingDelete.entities}
          onConfirm={confirmDelete}
          onCancel={closeDeleteModal}
        />
      )}
    </div>
  )
}

const BASE_SORT_COLS = [
  { key: 'untranslated', label: 'Untranslated' },
  { key: 'translation',  label: 'Translation' },
  { key: 'origin_chapter', label: 'Origin Ch.' },
  { key: 'last_chapter', label: 'Last Ch.' },
]

const GENDER_COL = { key: 'gender', label: 'Gender' }

/**
 * NoteChangesPanel
 *
 * Notes are the translator's standing memory and gender decides its pronouns,
 * and the translation model may revise either on entities it already knows.
 * With entity review on you approve each change as it happens; with review off
 * they apply unattended — this is where they get looked at afterwards. Both
 * feeds are shown on one timeline because they arrive on one channel, and both
 * are snapshots, so Revert puts the previous value back (and is itself
 * recorded).
 */
function NoteChangesPanel({ bookId }) {
  const [open, setOpen] = useState(false)
  const [revisions, setRevisions] = useState([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [reverting, setReverting] = useState(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const params = { limit: 50 }
      if (bookId) params.book_id = bookId
      // Two tables, one timeline: the model revises a note and corrects a gender
      // through the same channel, often in the same breath.
      // A first note on an entity that had none isn't a change to review, so
      // the server drops those before the limit applies.
      const [notes, genders] = await Promise.all([
        api.listNoteRevisions({ ...params, exclude_creations: true }),
        api.listGenderRevisions(params),
      ])
      const merged = [
        ...(notes.revisions || []).map(r => ({ ...r, kind: 'note' })),
        ...(genders.revisions || []).map(r => ({ ...r, kind: 'gender' })),
      ].sort((a, b) => (b.created_at || '').localeCompare(a.created_at || ''))
      setRevisions(merged.slice(0, 50))
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [bookId])

  useEffect(() => { if (open) load() }, [open, load])

  const handleRevert = async (rev) => {
    setReverting(`${rev.kind}:${rev.id}`)
    try {
      if (rev.kind === 'gender') await api.revertGenderRevision(rev.id)
      else await api.revertNoteRevision(rev.id)
      await load()
    } catch (e) {
      alert(`Revert failed: ${e.message}`)
    } finally {
      setReverting(null)
    }
  }

  const authorBadge = (author) => {
    const styles = {
      model: 'bg-indigo-950/60 text-indigo-300',
      human: 'bg-emerald-950/60 text-emerald-300',
      script: 'bg-slate-800 text-slate-400',
    }
    return `text-[10px] px-1.5 py-0.5 rounded ${styles[author] || styles.script}`
  }

  return (
    <div className="card overflow-hidden mb-4">
      <button
        className="w-full flex items-center justify-between px-4 py-3 hover:bg-slate-750"
        onClick={() => setOpen(v => !v)}
      >
        <div className="flex items-center gap-2">
          <History size={14} className="text-slate-500" />
          <span className="text-sm text-slate-300">Recent note &amp; gender changes</span>
          {open && revisions.length > 0 && (
            <span className="text-xs text-slate-500">{revisions.length}</span>
          )}
        </div>
        <ChevronDown size={14} className={`text-slate-500 transition-transform ${open ? '' : '-rotate-90'}`} />
      </button>

      {open && (
        <div className="border-t border-slate-700 px-4 py-3">
          {loading && <p className="text-xs text-slate-500">Loading…</p>}
          {error && <p className="text-xs text-rose-400">{error}</p>}
          {!loading && !error && revisions.length === 0 && (
            <p className="text-xs text-slate-500">No note or gender changes recorded yet.</p>
          )}
          <div className="space-y-2">
            {revisions.map(rev => (
              <div key={`${rev.kind}:${rev.id}`} className="rounded border border-slate-800 bg-slate-900/40 px-3 py-2">
                <div className="flex items-center gap-2 flex-wrap">
                  {rev.kind === 'gender'
                    ? <span className="text-[13px] leading-none text-indigo-300" title="Gender change">⚥</span>
                    : <StickyNote size={11} className="text-amber-500/60" />}
                  <span className="text-sm font-mono text-slate-200">{rev.untranslated}</span>
                  {rev.translation && <span className="text-xs text-slate-400">→ {rev.translation}</span>}
                  <span className={authorBadge(rev.author)}>{rev.author}</span>
                  {rev.chapter_number ? (
                    <span className="text-[11px] text-slate-500">ch{rev.chapter_number}</span>
                  ) : null}
                  {rev.kind === 'gender' && (
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                      gender
                    </span>
                  )}
                  {rev.shrink && (
                    <span className="text-[11px] text-amber-400 flex items-center gap-1"
                          title="Much shorter than the note it replaced">
                      <AlertTriangle size={10} /> shorter
                    </span>
                  )}
                  <span className="text-[11px] text-slate-600 ml-auto">
                    {(rev.created_at || '').replace('T', ' ').slice(0, 16)}
                  </span>
                  {rev.is_current && (
                    <button
                      className="text-xs text-slate-500 hover:text-slate-200 flex items-center gap-1"
                      onClick={() => handleRevert(rev)}
                      disabled={reverting === `${rev.kind}:${rev.id}`}
                      title={rev.kind === 'gender'
                        ? 'Restore the gender this change replaced'
                        : 'Restore the note this change replaced'}
                    >
                      <Undo2 size={12} /> Revert
                    </button>
                  )}
                </div>
                <p className="text-xs text-slate-500 mt-1">
                  <span className="text-slate-600">was:</span>{' '}
                  {rev.kind === 'gender'
                    ? (rev.previous_gender || '(unset)')
                    : (rev.previous_note || '(none)')}
                </p>
                <p className="text-xs text-slate-300">
                  <span className="text-slate-600">now:</span>{' '}
                  {rev.kind === 'gender'
                    ? (rev.new_gender || '(unset)')
                    : (rev.new_note || '(none)')}
                </p>
                {rev.reason && <p className="text-[11px] text-slate-500 mt-1 italic">{rev.reason}</p>}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function SortIcon({ col, sortCol, sortDir }) {
  if (sortCol !== col) return <ChevronsUpDown size={11} className="text-slate-600 ml-1 inline-block" />
  return sortDir === 'asc'
    ? <ChevronUp size={11} className="text-indigo-400 ml-1 inline-block" />
    : <ChevronDown size={11} className="text-indigo-400 ml-1 inline-block" />
}

function BatchCategoryModal({ count, categories, onClose, onConfirm }) {
  const [category, setCategory] = useState(categories[0] || '')

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="card w-full max-w-sm p-6 space-y-4 shadow-2xl">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold text-slate-200">Move {count} entities to category</h2>
          <button className="btn-ghost p-1" onClick={onClose}><X size={16} /></button>
        </div>
        <div>
          <label className="label">Target category</label>
          <select className="input" value={category} onChange={e => setCategory(e.target.value)}>
            {categories.map(c => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>
        <div className="flex justify-end gap-2">
          <button className="btn-secondary" onClick={onClose}>Cancel</button>
          <button className="btn-primary flex items-center gap-1.5" onClick={() => onConfirm(category)}>
            <ArrowRightLeft size={13} /> Move
          </button>
        </div>
      </div>
    </div>
  )
}

function BatchBookModal({ count, books, onClose, onConfirm }) {
  const [bookId, setBookId] = useState('')

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="card w-full max-w-sm p-6 space-y-4 shadow-2xl">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold text-slate-200">Move {count} entities to book</h2>
          <button className="btn-ghost p-1" onClick={onClose}><X size={16} /></button>
        </div>
        <div>
          <label className="label">Target book</label>
          <BookPicker
            books={books}
            value={bookId}
            onChange={setBookId}
            extraOptions={[{ value: '', label: 'Global (no book)' }]}
          />
        </div>
        <div className="flex justify-end gap-2">
          <button className="btn-secondary" onClick={onClose}>Cancel</button>
          <button className="btn-primary flex items-center gap-1.5" onClick={() => onConfirm(bookId ? parseInt(bookId) : null)}>
            <FolderInput size={13} /> Move
          </button>
        </div>
      </div>
    </div>
  )
}

function DuplicatesModal({ duplicates, books, onClose, onResolved }) {
  const [dupUntranslated, setDupUntranslated] = useState(duplicates.duplicate_untranslated || [])
  const [dupTranslations] = useState(duplicates.duplicate_translations || [])
  const scrollRef = useRef(null)
  const nextItemRef = useRef(null)

  const total = dupUntranslated.length + dupTranslations.length

  const bookName = (bookId) => {
    if (bookId == null) return 'Global Entities'
    const b = books.find(b => b.id === bookId)
    return b ? `Book ${b.id}: ${b.title}` : `Book ${bookId}`
  }

  const groupByBook = (items) => {
    const groups = {}
    for (const item of items) {
      const key = item.book_id ?? 'global'
      if (!groups[key]) groups[key] = { book_id: item.book_id, items: [] }
      groups[key].items.push(item)
    }
    return Object.values(groups)
  }

  const handleUntranslatedResolved = (untranslated, bookId) => {
    setDupUntranslated(prev => prev.filter(d => !(d.untranslated === untranslated && d.book_id === bookId)))
    onResolved()
    // After state update, scroll to the next item
    setTimeout(() => nextItemRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50)
  }

  const untranslatedByBook = groupByBook(dupUntranslated)
  const translationsByBook = groupByBook(dupTranslations)

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="card w-full max-w-2xl max-h-[80vh] flex flex-col shadow-2xl">
        <div className="flex items-center justify-between px-5 py-3 border-b border-slate-700">
          <h2 className="font-semibold text-slate-200">
            Duplicates {total === 0 ? '— None found' : `(${total} groups)`}
          </h2>
          <button className="btn-ghost p-1" onClick={onClose}><X size={16} /></button>
        </div>

        <div ref={scrollRef} className="overflow-y-auto flex-1 p-5 space-y-6">
          {total === 0 && (
            <p className="text-emerald-400 text-sm">No duplicates found. Database is clean.</p>
          )}

          {dupUntranslated.length > 0 && (
            <div>
              <h3 className="text-sm font-medium text-slate-300 mb-3">Same Chinese, different categories</h3>
              <div className="space-y-4">
                {untranslatedByBook.map(group => (
                  <div key={group.book_id ?? 'global'}>
                    <p className="text-xs font-medium text-indigo-400 mb-2">{bookName(group.book_id)}</p>
                    <div className="space-y-3">
                      {group.items.map((dup, i) => (
                        <DupUntranslatedItem
                          key={dup.untranslated}
                          ref={i === 0 ? nextItemRef : undefined}
                          dup={dup}
                          onResolved={() => handleUntranslatedResolved(dup.untranslated, dup.book_id)}
                        />
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {dupTranslations.length > 0 && (
            <div>
              <h3 className="text-sm font-medium text-slate-300 mb-3">Same English, different Chinese</h3>
              <div className="space-y-4">
                {translationsByBook.map(group => (
                  <div key={group.book_id ?? 'global'}>
                    <p className="text-xs font-medium text-indigo-400 mb-2">{bookName(group.book_id)}</p>
                    <div className="space-y-2">
                      {group.items.map(dup => (
                        <div key={dup.translation} className="card p-3">
                          <p className="text-sm font-medium text-slate-200 mb-2">&quot;{dup.translation}&quot;</p>
                          <div className="space-y-1">
                            {dup.instances.map(inst => (
                              <div key={inst.id} className="flex items-center gap-2 text-xs text-slate-400">
                                <span {...catBadgeProps(inst.category)}>{inst.category}</span>
                                <span className="font-mono">{inst.untranslated}</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

const DupUntranslatedItem = React.forwardRef(function DupUntranslatedItem({ dup, onResolved }, ref) {
  const [resolving, setResolving] = useState(false)
  const [resolved, setResolved] = useState(false)
  const [showDeleteModal, setShowDeleteModal] = useState(false)

  const handleKeep = async (category) => {
    setResolving(true)
    try {
      await api.resolveDuplicate({ untranslated: dup.untranslated, action: 'keep_one', keep_category: category, book_id: dup.book_id ?? null })
      setResolved(true)
      setTimeout(() => onResolved(), 300)
    } catch (e) {
      alert(e.message)
      setResolving(false)
    }
  }

  const handleDeleteAll = async (decase) => {
    setShowDeleteModal(false)
    setResolving(true)
    try {
      if (decase) {
        const seen = new Set()
        for (const inst of dup.instances) {
          if (!inst.book_id || !inst.translation || !/^[A-Z]/.test(inst.translation)) continue
          const key = `${inst.book_id}::${inst.translation}`
          if (seen.has(key)) continue
          seen.add(key)
          await api.decaseEntity({ translation: inst.translation, book_id: inst.book_id })
        }
      }
      await api.resolveDuplicate({ untranslated: dup.untranslated, action: 'delete_all', book_id: dup.book_id ?? null })
      setResolved(true)
      setTimeout(() => onResolved(), 300)
    } catch (e) {
      alert(e.message)
      setResolving(false)
    }
  }

  if (resolved) {
    return (
      <div ref={ref} className="card p-3 opacity-40 transition-opacity duration-300">
        <p className="text-sm text-emerald-400">Resolved: {dup.untranslated}</p>
      </div>
    )
  }

  return (
    <div ref={ref} className="card p-3">
      <div className="flex items-center justify-between mb-2">
        <p className="text-sm font-mono text-slate-200">{dup.untranslated}</p>
        <button
          className="text-xs btn-ghost hover:text-rose-400 flex items-center gap-1"
          onClick={() => setShowDeleteModal(true)}
          disabled={resolving}
          title="Delete all instances of this entity"
        >
          <Trash2 size={11} /> {dup.instances.length <= 2 ? 'Delete both' : 'Delete all'}
        </button>
      </div>
      <div className="space-y-1.5">
        {dup.instances.map(inst => (
          <div key={inst.id} className="flex items-center gap-2">
            <span {...catBadgeProps(inst.category)}>{inst.category}</span>
            <span className="text-sm text-slate-300 flex-1">{inst.translation}</span>
            <button
              className="text-xs btn-secondary"
              onClick={() => handleKeep(inst.category)}
              disabled={resolving}
            >
              Keep this
            </button>
          </div>
        ))}
      </div>
      {showDeleteModal && (
        <DeleteEntityModal
          entities={dup.instances}
          onConfirm={handleDeleteAll}
          onCancel={() => setShowDeleteModal(false)}
        />
      )}
    </div>
  )
})
