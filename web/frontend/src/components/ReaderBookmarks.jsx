import { useState } from 'react'
import { X, Trash2 } from 'lucide-react'
import { useLocalStorage } from '../hooks/useLocalStorage'
import { readBackup, resolveChapter } from '../lib/readerAnchors'

export default function ReaderBookmarks({ t, bookId, chapters, capture, jump, progress, setProgress, close }) {
  const [bookmarks, setBookmarks] = useLocalStorage('reader-bookmarks', {})
  const [status, setStatus] = useState('')
  const marks = bookmarks[bookId] || []
  function change(items) {
    setBookmarks({ ...bookmarks, [bookId]: items })
  }
  function download() {
    const current = capture()
    const state = { version: 1, bookmarks, progress: current ? { ...progress, [bookId]: current } : progress }
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([JSON.stringify(state)], { type: 'application/json' }))
    link.download = 't9-reading.json'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  async function upload(event) {
    const file = event.target.files[0]
    event.target.value = ''
    if (!file) return
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error()
      const data = readBackup(await file.text())
      const merged = { ...bookmarks }
      for (const [id, entries] of Object.entries(data.bookmarks)) {
        merged[id] = [...new Map([...(merged[id] || []), ...entries].map((m) => [JSON.stringify(m), m])).values()]
      }
      const next = { ...progress, ...data.progress }
      localStorage.setItem('reader-bookmarks', JSON.stringify(merged))
      setBookmarks(merged)
      localStorage.setItem('reader-progress', JSON.stringify(next))
      setProgress(next)
      const saved = data.progress[bookId]
      const n = resolveChapter(saved, chapters)
      if (n != null) jump(n, saved)
      else setStatus('Backup imported.')
    } catch {
      setStatus('Import failed. Check the backup, the 5 MB limit and available browser storage.')
    }
  }
  return (
    <>
      <div className="fixed inset-0 z-40 bg-black/40" onClick={close} />
      <section
        role="dialog"
        aria-modal="true"
        aria-label="Bookmarks"
        className={
          'fixed right-0 inset-y-0 z-50 w-96 max-w-[90vw] shadow-2xl p-5 overflow-y-auto space-y-5 ' +
          t.panelBg +
          ' ' +
          t.title
        }
      >
        <header className="flex items-center justify-between">
          <h2 className="font-semibold">Bookmarks</h2>
          <button onClick={close} aria-label="Close bookmarks">
            <X size={20} />
          </button>
        </header>
        <button
          className="bg-indigo-600 rounded-lg text-white text-sm py-2 w-full"
          onClick={() => {
            const current = capture()
            if (current) change([current, ...marks])
          }}
        >
          Bookmark this position
        </button>
        {!marks.length && <p className={t.subtleText}>No bookmarks in this book yet.</p>}
        {marks.map((mark, i) => {
          const n = resolveChapter(mark, chapters)
          return (
            <div className="flex items-center gap-3 text-sm" key={i}>
              <button
                className="text-left flex-1 disabled:opacity-60"
                disabled={n == null}
                onClick={() => jump(n, mark)}
              >
                Chapter {n ?? mark.chapter} ·{' '}
                {n == null ? 'Unavailable' : Math.round(mark.scrollRatio * 100) + '%'}
                <span className={'block line-clamp-2 ' + t.subtleText}>{mark.anchor?.text}</span>
              </button>
              <button aria-label="Remove bookmark" onClick={() => change(marks.filter((_, j) => j !== i))}>
                <Trash2 size={16} />
              </button>
            </div>
          )
        })}
        <div className={'border-t pt-4 text-sm space-y-3 ' + t.panelBorder}>
          <h3 className="font-semibold">Reading backup</h3>
          <p>
            Keep a local file of all books, positions and short excerpts. Import merges bookmarks and replaces
            progress for books in the file.
          </p>
          <button onClick={download} className="underline mr-5">
            Export JSON
          </button>
          <label className="cursor-pointer underline focus-within:ring">
            Import JSON
            <input className="sr-only" type="file" accept=".json" onChange={upload} />
          </label>
          <p role="status">{status}</p>
        </div>
      </section>
    </>
  )
}
