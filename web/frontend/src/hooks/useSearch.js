import { useState, useCallback, useRef, useMemo } from 'react'
import { api } from '../services/api'

function searchPattern(query, isRegex) {
  return new RegExp(isRegex ? query : query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi')
}

/**
 * Compute matches within a single chapter's text (client-side).
 * Returns array of { line, col, length, field }.
 */
function computeMatches(query, translatedText, untranslatedLines, scope, isRegex) {
  if (!query) return []
  const results = []

  let re
  try { re = searchPattern(query, isRegex) }
  catch { return [] }

  for (const [field, lines] of [['untranslated', untranslatedLines], ['translated', translatedText.split('\n')]]) {
    if (scope !== 'both' && scope !== field) continue
    lines.forEach((line, i) => {
      for (const m of line.matchAll(re)) {
        results.push({ line: i, col: m.index, length: m[0].length, field })
      }
    })
  }
  return results
}

// Navigate in a flat match list, return new index
function advanceIndex(current, length, delta) {
  if (length === 0) return 0
  return (current + delta + length) % length
}

export function useSearch() {
  const [isOpen, setIsOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [replaceText, setReplaceText] = useState('')
  const [scope, setScope] = useState('translated')
  const [isRegex, setIsRegex] = useState(false)
  const [isBookWide, setIsBookWide] = useState(false)

  const [chapterMatches, setChapterMatches] = useState([])
  const [currentMatchIndex, setCurrentMatchIndex] = useState(0)

  const [bookResults, setBookResults] = useState(null)
  const [bookMatchOrder, setBookMatchOrder] = useState([])
  const [bookCurrentIndex, setBookCurrentIndex] = useState(0)
  const [bookSearchLoading, setBookSearchLoading] = useState(false)

  const searchInputRef = useRef(null)
  const replaceInputRef = useRef(null)

  // Refs for synchronous access in callbacks (avoid stale closures)
  const bookMatchOrderRef = useRef(bookMatchOrder)
  bookMatchOrderRef.current = bookMatchOrder
  const bookCurrentIndexRef = useRef(0)
  bookCurrentIndexRef.current = bookCurrentIndex

  // Replaceable counts exclude source-only hits (replace never touches source).
  const replaceableBookCount = useMemo(() => {
    if (!isBookWide || bookMatchOrder.length === 0) {
      return chapterMatches.filter((m) => m.field === 'translated').length
    }
    return bookMatchOrder.filter((m) => m.field === 'translated').length
  }, [isBookWide, bookMatchOrder, chapterMatches])

  const totalMatches = isBookWide
    ? (bookMatchOrder.length > 0 ? bookMatchOrder.length : chapterMatches.length)
    : chapterMatches.length

  const currentIndex = isBookWide
    ? (bookMatchOrder.length > 0 ? bookCurrentIndex : currentMatchIndex)
    : currentMatchIndex

  const activeMatch = useMemo(() => {
    if (isBookWide) {
      if (bookMatchOrder.length > 0) {
        return bookMatchOrder[bookCurrentIndex] || null
      }
      if (chapterMatches.length === 0) return null
      return chapterMatches[currentMatchIndex] || null
    }
    if (chapterMatches.length === 0) return null
    return chapterMatches[currentMatchIndex] || null
  }, [isBookWide, bookMatchOrder, bookCurrentIndex, chapterMatches, currentMatchIndex])

  const updateChapterMatches = useCallback(function doUpdate(q, translatedText, untranslatedLines, sc, re) {
    const found = computeMatches(q, translatedText, untranslatedLines, sc, re)
    setChapterMatches(found)
    setCurrentMatchIndex(function clamp(cur) {
      return found.length > 0 ? Math.min(cur, found.length - 1) : 0
    })
  }, [])

  const searchSeqRef = useRef(0)

  const searchBook = useCallback(async function doSearch(bookId, q, sc, re) {
    const seq = ++searchSeqRef.current
    if (!q) {
      setBookSearchLoading(false)
      setBookResults(null)
      setBookMatchOrder([])
      bookMatchOrderRef.current = []
      setBookCurrentIndex(0)
      bookCurrentIndexRef.current = 0
      return
    }
    setBookSearchLoading(true)
    try {
      const res = await api.searchBook(parseInt(bookId), {
        query: q, scope: sc, is_regex: re
      })
      // Ignore stale responses from an earlier query.
      if (seq !== searchSeqRef.current) return
      setBookResults(res)
      const flat = []
      for (const ch of (res.results || [])) {
        for (let i = 0; i < ch.matches.length; i++) {
          flat.push({ chapterNum: ch.chapter_number, matchIdx: i, ...ch.matches[i] })
        }
      }
      setBookMatchOrder(flat)
      bookMatchOrderRef.current = flat
      setBookCurrentIndex(0)
      bookCurrentIndexRef.current = 0
    } catch (err) {
      if (seq !== searchSeqRef.current) return
      console.error('Book search error:', err)
      setBookResults(null)
      setBookMatchOrder([])
      bookMatchOrderRef.current = []
    } finally {
      if (seq === searchSeqRef.current) setBookSearchLoading(false)
    }
  }, [])

  const nextMatch = useCallback(function goNext(currentChapterNum) {
    if (!isBookWide) {
      if (chapterMatches.length === 0) return null
      setCurrentMatchIndex(function inc(c) { return (c + 1) % chapterMatches.length })
      return null
    }
    var matchList = bookMatchOrderRef.current
    if (matchList.length === 0) {
      // Book search still loading — use chapter matches
      if (chapterMatches.length > 0) {
        setCurrentMatchIndex(function inc(c) { return (c + 1) % chapterMatches.length })
      }
      return null
    }
    var nextIdx = advanceIndex(bookCurrentIndexRef.current, matchList.length, 1)
    setBookCurrentIndex(nextIdx)
    bookCurrentIndexRef.current = nextIdx
    var target = matchList[nextIdx]
    if (target && target.chapterNum !== currentChapterNum) {
      return { navigateTo: target.chapterNum }
    }
    return null
  }, [isBookWide, chapterMatches])

  const prevMatch = useCallback(function goPrev(currentChapterNum) {
    if (!isBookWide) {
      if (chapterMatches.length === 0) return null
      setCurrentMatchIndex(function dec(c) { return (c - 1 + chapterMatches.length) % chapterMatches.length })
      return null
    }
    var matchList = bookMatchOrderRef.current
    if (matchList.length === 0) {
      if (chapterMatches.length > 0) {
        setCurrentMatchIndex(function dec(c) { return (c - 1 + chapterMatches.length) % chapterMatches.length })
      }
      return null
    }
    var prevIdx = advanceIndex(bookCurrentIndexRef.current, matchList.length, -1)
    setBookCurrentIndex(prevIdx)
    bookCurrentIndexRef.current = prevIdx
    var target = matchList[prevIdx]
    if (target && target.chapterNum !== currentChapterNum) {
      return { navigateTo: target.chapterNum }
    }
    return null
  }, [isBookWide, chapterMatches])

  const replaceCurrentMatch = useCallback(function doReplace(txt, matchObj, currentChapterNum) {
    if (!matchObj || matchObj.field !== 'translated') return txt
    // Book-wide active match may point at another chapter — refuse to edit
    // the current buffer with foreign offsets.
    if (matchObj.chapterNum != null && currentChapterNum != null
        && matchObj.chapterNum !== currentChapterNum) {
      return txt
    }
    const lines = txt.split('\n')
    const line = lines[matchObj.line]
    if (!query || line == null) return txt
    // Validate the span in the current buffer, including lookaround context.
    try {
      const re = searchPattern(query, isRegex)
      const single = new RegExp(re.source, 'iy')
      single.lastIndex = matchObj.col
      const hit = single.exec(line)
      if (!hit || hit[0].length !== matchObj.length) return txt
      single.lastIndex = matchObj.col
      lines[matchObj.line] = line.replace(single, isRegex ? replaceText : () => replaceText)
      return lines.join('\n')
    } catch { return txt }
  }, [replaceText, isRegex, query])

  const replaceAllInChapter = useCallback(function doReplaceAll(txt) {
    if (!query) return txt
    try {
      const re = searchPattern(query, isRegex)
      return txt.split('\n').map(line =>
        line.replace(re, isRegex ? replaceText : () => replaceText)
      ).join('\n')
    } catch { return txt }
  }, [query, replaceText, isRegex])

  const open = useCallback(function doOpen(opts) {
    var focusReplace = opts && opts.focusReplace
    setIsOpen(true)
    setTimeout(function focusInput() {
      if (focusReplace && replaceInputRef.current) {
        replaceInputRef.current.focus()
      } else if (searchInputRef.current) {
        searchInputRef.current.select()
        searchInputRef.current.focus()
      }
    }, 50)
  }, [])

  const close = useCallback(function doClose() {
    ++searchSeqRef.current
    setBookSearchLoading(false)
    setIsOpen(false)
    setQuery('')
    setReplaceText('')
    setChapterMatches([])
    setCurrentMatchIndex(0)
    setBookResults(null)
    setBookMatchOrder([])
    bookMatchOrderRef.current = []
    setBookCurrentIndex(0)
    bookCurrentIndexRef.current = 0
  }, [])

  // Only re-pin the book index when navigation landed us on a chapter that
  // the current index is *not* already pointing at. Otherwise Prev to the
  // last match of ch N gets clobbered back to the first match of ch N.
  const syncBookIndexToChapter = useCallback(function doSync(chapterNum) {
    var list = bookMatchOrderRef.current
    if (!list.length) return
    var cur = bookCurrentIndexRef.current
    if (list[cur] && list[cur].chapterNum === chapterNum) return
    var idx = list.findIndex(function findCh(m) { return m.chapterNum === chapterNum })
    if (idx >= 0) {
      setBookCurrentIndex(idx)
      bookCurrentIndexRef.current = idx
    }
  }, [])

  return {
    isOpen, query, setQuery, replaceText, setReplaceText,
    scope, setScope, isRegex, setIsRegex,
    isBookWide, setIsBookWide,
    chapterMatches, currentMatchIndex, setCurrentMatchIndex,
    bookResults, bookMatchOrder, bookCurrentIndex, setBookCurrentIndex,
    bookSearchLoading,
    totalMatches, currentIndex, activeMatch, replaceableBookCount,
    updateChapterMatches, searchBook,
    nextMatch, prevMatch,
    replaceCurrentMatch, replaceAllInChapter,
    open, close,
    searchInputRef, replaceInputRef,
    syncBookIndexToChapter,
  }
}
