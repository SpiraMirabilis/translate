import { useEffect, useRef, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  ArrowDownWideNarrow,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Edit2,
  Eye,
  EyeOff,
  Loader2,
  MessageCircleOff,
  Plus,
  Search,
  TextSearch,
  X,
} from 'lucide-react'
import { api } from '../../services/api'
import { bustUrl } from '../../services/cacheBust'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import './catalog.css'

const scopes = { all: 'All books', public: 'Public', private: 'Private', originals: 'Originals' }
const statuses = {
  ongoing: 'Ongoing',
  'ongoing-trial': 'Trial',
  completed: 'Completed',
  hiatus: 'Hiatus',
  dropped: 'Dropped',
}
const languages = { zh: 'Chinese', ja: 'Japanese', ko: 'Korean', ru: 'Russian', en: 'English' }
const defaults = { scope: 'all', search: '', language: '', status: '', sort: 'title', page: 1, limit: 20 }
const storageKey = 'books.catalog.v1'

function initialFilters() {
  try {
    return {
      ...defaults,
      search: sessionStorage.getItem('books.filter') || '',
      ...JSON.parse(sessionStorage.getItem(storageKey)),
    }
  } catch {
    return defaults
  }
}

export function BookCover({ book }) {
  const src = book.cover_thumb_url || (book.cover_image && '/api/books/' + book.id + '/cover/thumb')
  const [failed, setFailed] = useState(null)
  return (
    <span className="catalog-cover" aria-hidden="true" style={{ '--hue': (book.id * 137) % 360 }}>
      {src && src !== failed ? (
        <img src={bustUrl(src)} alt="" loading="lazy" decoding="async" onError={() => setFailed(src)} />
      ) : (
        <span>{book.title.trim().slice(0, 1)}</span>
      )}
    </span>
  )
}

export function BookStatus({ book }) {
  const status = book.status || 'ongoing'
  return (
    <span className="catalog-status" data-status={status}>
      {statuses[status] || status}
    </span>
  )
}

export function Pager({ total, page, limit, onPage }) {
  const pages = Math.ceil(total / limit)
  if (pages < 2) return null
  return (
    <nav className="catalog-pages" aria-label="Pagination">
      <span>
        {((page - 1) * limit + 1).toLocaleString()}–{Math.min(total, page * limit).toLocaleString()} of{' '}
        {total.toLocaleString()}
      </span>
      <button
        className="catalog-icon"
        aria-label="Previous page"
        disabled={page === 1}
        onClick={() => onPage(page - 1)}
      >
        <ChevronLeft size={16} />
      </button>
      <select aria-label="Page" value={page} onChange={(e) => onPage(Number(e.target.value))}>
        {Array.from({ length: pages }, (_, i) => (
          <option key={i} value={i + 1}>
            Page {i + 1}
          </option>
        ))}
      </select>
      <button
        className="catalog-icon"
        aria-label="Next page"
        disabled={page === pages}
        onClick={() => onPage(page + 1)}
      >
        <ChevronRight size={16} />
      </button>
    </nav>
  )
}

export default function BookCatalog({ onCreate, onSearch, onEdit, actions }) {
  const top = useRef(null)
  const [filters, setFilters] = useState(initialFilters)
  const search = useDebouncedValue(filters.search, 180)
  const params = { ...filters, search }
  const query = useQuery({
    queryKey: ['books', 'catalog', params],
    queryFn: () => api.bookCatalog(params),
    placeholderData: keepPreviousData,
  })
  const catalog = query.data
  const busy = query.isFetching || search !== filters.search
  useEffect(() => {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(filters))
    } catch {
      /* storage disabled */
    }
  }, [filters])
  const change = (patch) => setFilters((old) => ({ ...old, page: 1, ...patch }))
  const pageTo = (page) => {
    change({ page })
    top.current?.scrollIntoView?.({ block: 'start' })
  }
  const reset = () => change({ ...defaults, sort: filters.sort })
  const filtered = filters.search || filters.language || filters.status || filters.scope !== 'all'
  const pager = catalog && (
    <Pager total={catalog.total} page={catalog.page} limit={filters.limit} onPage={pageTo} />
  )

  return (
    <div ref={top} className="catalog">
      <header className="catalog-header">
        <h1 className="desk-title">Books</h1>
        <button
          className="catalog-secondary"
          onClick={onSearch}
          title="Search chapter text (Ctrl+F)"
          aria-label="Search chapters"
        >
          <TextSearch size={17} />
          <span>Search chapters</span>
        </button>
        <button className="btn-primary" onClick={onCreate}>
          <Plus size={17} /> New book
        </button>
      </header>
      <div className="catalog-scopes">
        {Object.entries(scopes).map(([id, label]) => (
          <button key={id} aria-pressed={filters.scope === id} onClick={() => change({ scope: id })}>
            {label}
            <span>{catalog?.counts[id] ?? '–'}</span>
          </button>
        ))}
      </div>
      <div className="catalog-tools">
        <div className="catalog-search">
          {busy ? <Loader2 size={17} className="animate-spin" /> : <Search size={17} />}
          <input
            value={filters.search}
            placeholder="Title, author, tag or ID"
            aria-label="Find a book"
            onChange={(e) => change({ search: e.target.value })}
            onKeyDown={(e) => {
              if (e.key === 'Escape') change({ search: '' })
            }}
          />
          {filters.search && (
            <button aria-label="Clear search" onClick={() => change({ search: '' })}>
              <X size={16} />
            </button>
          )}
        </div>
        <select
          aria-label="Book status"
          value={filters.status}
          onChange={(e) => change({ status: e.target.value })}
        >
          <option value="">All statuses</option>
          {Object.entries(statuses).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
        <select
          aria-label="Source language"
          value={filters.language}
          onChange={(e) => change({ language: e.target.value })}
        >
          <option value="">All languages</option>
          {catalog?.languages.map((code) => (
            <option key={code} value={code}>
              {languages[code] || code}
            </option>
          ))}
        </select>
        <label className="catalog-sort">
          <ArrowDownWideNarrow size={16} />
          <select aria-label="Sort books" value={filters.sort} onChange={(e) => change({ sort: e.target.value })}>
            <option value="title">Title A–Z</option>
            <option value="modified">Last modified</option>
            <option value="created">Newest added</option>
            <option value="chapters">Most chapters</option>
          </select>
        </label>
      </div>
      <div className="catalog-results">
        <span role="status">
          {catalog
            ? catalog.total.toLocaleString() + (catalog.total === 1 ? ' book' : ' books')
            : query.isPending
              ? 'Loading books…'
              : ''}
          {filtered && <button onClick={reset}>Clear filters</button>}
        </span>
        {pager}
      </div>
      {query.error && (
        <div role="alert" className="desk-empty">
          {query.error.message}{' '}
          <button className="btn-secondary" onClick={() => query.refetch()}>
            Retry
          </button>
        </div>
      )}
      {catalog?.total === 0 && (
        <div className="desk-empty">
          {catalog.counts.all ? 'No books match these filters.' : 'Create your first book to get started.'}
        </div>
      )}
      {catalog?.total > 0 && (
        <div className="catalog-list" aria-busy={busy}>
          <div className="catalog-line catalog-columns" aria-hidden="true">
            <span>Book</span>
            <span>Chapters</span>
            <span>Status</span>
            <span>Visibility</span>
            <span />
          </div>
          {catalog.books.map((book) => (
            <article className="catalog-line catalog-row" key={book.id}>
              <Link className="catalog-title" to={'/books/' + book.id}>
                <BookCover book={book} />
                <span>
                  <strong>{book.title}</strong>
                  <small>
                    <span>#{book.id}</span>
                    {book.author && <span>{book.author}</span>}
                    <span>
                      {book.is_original ? 'Original' : languages[book.source_language] || book.source_language}
                    </span>
                  </small>
                </span>
              </Link>
              <div className="catalog-progress">
                <Link to={'/books/' + book.id} title="Manage chapters">
                  {book.chapter_count.toLocaleString()}
                  {book.total_source_chapters > 0 && <span> / {book.total_source_chapters.toLocaleString()}</span>}
                  <span className="catalog-mobile"> ch.</span>
                </Link>
                {book.total_source_chapters > 0 && (
                  <progress
                    aria-label="Chapter progress"
                    value={book.chapter_count}
                    max={book.total_source_chapters}
                  />
                )}
              </div>
              <BookStatus book={book} />
              <span className="catalog-visibility">
                {book.is_public ? (
                  <>
                    <Eye size={15} />
                    Public
                  </>
                ) : (
                  <>
                    <EyeOff size={15} />
                    Private
                  </>
                )}
                {!book.comments_enabled && <MessageCircleOff size={13} aria-label="Comments disabled" />}
              </span>
              <div className="catalog-buttons">
                <Link
                  className="catalog-icon"
                  to={'/books/' + book.id + '/read'}
                  title="Read"
                  aria-label={'Read ' + book.title}
                >
                  <BookOpen size={16} />
                </Link>
                <button
                  className="catalog-icon"
                  onClick={() => onEdit(book.id)}
                  title="Edit book"
                  aria-label={'Edit ' + book.title}
                >
                  <Edit2 size={15} />
                </button>
                {actions(book)}
              </div>
            </article>
          ))}
        </div>
      )}
      {pager && <footer>{pager}</footer>}
    </div>
  )
}
