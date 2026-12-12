import { useRef, useState } from 'react'
import {
  Trash2,
  Edit2,
  Ellipsis,
  Loader2,
  ScrollText,
  Sparkles,
  Globe,
  Tags,
  ListChecks,
  Code,
  Boxes,
  RefreshCw,
  Asterisk,
  CloudDownload,
  Radar,
  Newspaper,
  Eye,
  EyeOff,
  MessageCircle,
  MessageCircleOff,
  X,
} from 'lucide-react'

export default function BookActionsMenu({
  book,
  exporting,
  onExport,
  onPublish,
  onCategories,
  onReview,
  onPrompt,
  onEdit,
  onDelete,
  onApiLogs,
  onPronounRepair,
  onModules,
  onInvalidateCache,
  onFootnotes,
  onSource,
  onCheckSource,
  onNovelUpdates,
  onVisibility,
  onComments,
}) {
  const ref = useRef(null)
  const [open, setOpen] = useState(false)
  const run = (fn) => {
    ref.current.close()
    fn()
  }
  const item = (Icon, label, fn, className) => (
    <button className={className} onClick={() => run(fn)}>
      <Icon size={16} />
      {label}
    </button>
  )
  const busy = exporting?.startsWith(book.id + '-')

  return (
    <>
      <button
        className="catalog-icon"
        aria-label={'Actions for ' + book.title}
        title="Book actions"
        aria-haspopup="dialog"
        onClick={() => {
          setOpen(true)
          ref.current.showModal()
        }}
      >
        {busy ? <Loader2 className="animate-spin" size={16} /> : <Ellipsis size={19} />}
      </button>
      <dialog
        className="book-actions"
        ref={ref}
        aria-label={'Actions for ' + book.title}
        onClose={() => setOpen(false)}
        onClick={(e) => {
          if (e.target === ref.current) ref.current.close()
        }}
      >
        {open && (
          <div>
            <header>
              <h2>{book.title}</h2>
              <button aria-label="Close" onClick={() => ref.current.close()}>
                <X size={18} />
              </button>
            </header>
            <section>
              {item(Edit2, 'Edit book', onEdit)}
              {item(book.is_public ? EyeOff : Eye, book.is_public ? 'Make private' : 'Make public', onVisibility)}
              {item(
                book.comments_enabled ? MessageCircleOff : MessageCircle,
                book.comments_enabled ? 'Disable comments' : 'Enable comments',
                onComments,
              )}
              {!book.is_original && item(Asterisk, 'Footnote candidates', onFootnotes)}
            </section>
            {!book.is_original && (
              <>
                <h3>Translation</h3>
                <section>
                  {item(ScrollText, 'System prompt', onPrompt)}
                  {item(Boxes, 'Modules', onModules)}
                  {item(Tags, 'Categories', onCategories)}
                  {item(ListChecks, 'Review entities', onReview)}
                  {item(CloudDownload, 'Source scraping', onSource)}
                  {(book.has_source || book.source_url) && item(Radar, 'Check source now', onCheckSource)}
                  {item(Sparkles, 'Repair pronouns', onPronounRepair)}
                  {item(Code, 'API logs', onApiLogs)}
                </section>
              </>
            )}
            <h3>Publishing</h3>
            <section>
              {item(Globe, 'WordPress', onPublish)}
              {!book.is_original && item(Newspaper, 'NovelUpdates', onNovelUpdates)}
            </section>
            <h3>Export</h3>
            <div className="book-formats">
              {['text', 'markdown', 'html', 'epub', 'azw3'].map((fmt) => (
                <button key={fmt} disabled={!!exporting} onClick={() => run(() => onExport(book.id, fmt))}>
                  {fmt.toUpperCase()}
                </button>
              ))}
            </div>
            <footer>
              {item(RefreshCw, 'Clear EPUB cache', onInvalidateCache)}
              {item(Trash2, 'Delete book', onDelete, 'text-rose-300')}
            </footer>
          </div>
        )}
      </dialog>
    </>
  )
}
