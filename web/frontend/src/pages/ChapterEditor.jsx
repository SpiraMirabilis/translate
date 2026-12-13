/**
 * ChapterEditor — split-pane translation editor for a single chapter.
 * Left: read-only Chinese source text with line highlighting, dictionary lookup,
 *       inline retranslation annotations, and entity highlighting.
 * Right: editable English translation with synchronized scrolling and
 *        inline entity highlighting.
 * Reached via /books/:bookId/chapters/:chapterNum/edit
 */
import { useLayoutEffect, useState, useEffect, useRef, useCallback, useMemo } from 'react'
import { useParams, useNavigate, useSearchParams, Link } from 'react-router-dom'
import { api } from '../services/api'
import { bustUrl } from '../services/cacheBust'
import { ArrowLeft, ChevronLeft, ChevronRight, Save, Loader2, Check, AlertCircle, X, Languages, Globe, Search, Pencil, Sparkles, MoreHorizontal, SlidersHorizontal, BookOpen, CheckCircle2, ChevronDown } from 'lucide-react'
import { isolateHistory } from '@codemirror/commands'
import { FormatButtons, ToolPanel, Glossary, ConflictReview, SplitHandle } from '../components/editor/EditorTools'
import '../components/editor/editor.css'
import { renderSegment, splitSegments } from '../lib/chapterMarkdown'
import { trimEmptyLines, buildMatcher } from '../lib/editorHighlights'
import LineDictionary from '../components/editor/LineDictionary'
import DictModal from '../components/editor/DictModal'
import RetranslateModal from '../components/editor/RetranslateModal'
import PronounRepairModal from '../components/editor/PronounRepairModal'
import SelectionToolbar from '../components/editor/SelectionToolbar'
import HighlightedChineseLine from '../components/editor/HighlightedChineseLine'
import TranslationEditor from '../components/editor/TranslationEditor'
import { EditorView } from '@codemirror/view'
import { useSearch } from '../hooks/useSearch'
import SearchBar from '../components/SearchBar'
import EntityFormModal from '../components/EntityFormModal'
import { useUrlModal } from '../hooks/useUrlState'
import { useLocalStorage } from '../hooks/useLocalStorage'
import { useTransientFlag } from '../hooks/useTransientFlag'
import { useUnsavedGuard } from '../hooks/useUnsavedGuard'
import PublishMenu from '../components/PublishMenu'


// ── Main Component ───────────────────────────────────────────────────
export default function ChapterEditor() {
  const { bookId, chapterNum } = useParams()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()

  const [chapter, setChapter] = useState(null)
  const [book, setBook] = useState(null)
  const [text, setText] = useState('')
  const [untranslatedLines, setUntranslatedLines] = useState([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [saved, flashSaved, clearSaved] = useTransientFlag(3000)
  const [error, setError] = useState(null)
  const [baseline, setBaseline] = useState(null)
  // Optimistic lock for concurrent saves (mirrors WriteEditor).
  const [translationDate, setTranslationDate] = useState(null)
  // Local draft recovery — while dirty, the edited text+title is autosaved to
  // localStorage (debounced); on mount a differing draft is offered
  // back via a restore banner. Survives session expiry, crashes, and
  // accidental navigation.
  const draftKey = `chapterDraft:${bookId}:${chapterNum}`
  const [draftOffer, setDraftOffer] = useState(null) // { text, title, savedAt } or null
  const [publishedAt, setPublishedAt] = useState(null) // chapter publish state (null = draft)
  const [activeLine, setActiveLine] = useState(0)
  const [providers, setProviders] = useState(null)
  const [entities, setEntities] = useState([])
  const [showEntities, setShowEntities] = useLocalStorage('editor.showEntities', true)
  const [showSource, setShowSource] = useLocalStorage('editor.showSource', true)
  const [showPreview, setShowPreview] = useState(false)
  const [split, setSplit] = useLocalStorage('editor.split', 42)
  const [size, setSize] = useLocalStorage('editor.size', 16)
  const [mono, setMono] = useLocalStorage('editor.mono', false)
  const [linked, setLinked] = useState(true)
  const [mobile, setMobile] = useState(() => window.innerWidth < 768)
  const [panel, setPanel] = useState(null)
  const closePanel = useCallback(() => setPanel(null), [])
  const [formatPosition, setFormatPosition] = useState(null)
  const [conflict, setConflict] = useState(false)
  const [remote, setRemote] = useState(null)
  const [localDraft, setLocalDraft] = useState(null)
  const sourceClick = useRef(null)
  useEffect(() => () => clearTimeout(sourceClick.current), [draftKey])
  const previewRef = useRef(null)
  const previewWasOpen = useRef(false)
  useEffect(() => {
    const resize = () => setMobile(window.innerWidth < 768)
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [])
  const [proofreadAt, setProofreadAt] = useState(null) // raw timestamp (or null) — tooltip needs the real date
  const [chapterList, setChapterList] = useState([])
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState('')
  const [editingChapterNum, setEditingChapterNum] = useState(false)
  const [chapterNumDraft, setChapterNumDraft] = useState('')
  const [renumberError, setRenumberError] = useState(null)

  // WordPress publish state
  const [wpPublishing, setWpPublishing] = useState(false)
  const [wpStatus, setWpStatus] = useState(null) // null | 'new' | 'published' | 'changed'
  const [wpMessage, flashWpMessage, clearWpMessage] = useTransientFlag(5000) // { type: 'success'|'error', text }

  // Dictionary state
  const [dictionaryLine, setDictionaryLine] = useState(null)
  const [dictQuery, setDictQuery] = useState(null)
  const [dictData, setDictData] = useState(null)
  const [dictLoading, setDictLoading] = useState(false)
  const [dictError, setDictError] = useState(null)
  const [dictPos, setDictPos] = useState(null)
  const [selToolbar, setSelToolbar] = useState(null)

  const [pronounRepairOpen, setPronounRepairOpen] = useState(false)
  // Retranslation state — URL flag + local payload (text+lineIndex can't live
  // in the URL because partial selections aren't reconstructable from indices)
  const { open: showRetranslate, close: hideRetranslate, isOpen: retranslating } = useUrlModal('retranslate')
  const [retranslatePayload, setRetranslatePayload] = useState(null) // { text, lineIndex }
  const retranslateModal = retranslating ? retranslatePayload : null
  const openRetranslateModal = useCallback((payload) => {
    setRetranslatePayload(payload)
    showRetranslate()
  }, [showRetranslate])
  const closeRetranslateModal = useCallback(() => {
    setRetranslatePayload(null)
    hideRetranslate()
  }, [hideRetranslate])


  // Entity edit modal — id in URL, entity object looked up from `entities`
  const entityModalUrl = useUrlModal('editEntity', { idKey: 'ent' })
  const editingEntity = entityModalUrl.isOpen
    ? entities.find(e => String(e.id) === entityModalUrl.id) || null
    : null

  // Search
  const search = useSearch()

  // Replace-all undo state
  const [undoInfo, flashUndoInfo, clearUndoInfo] = useTransientFlag(15000) // { type: 'local'|'book', prevText?, count }

  const editorRef = useRef(null)
  const chineseRef = useRef(null)
  const lineRefs = useRef([])
  const pendingSelection = useRef(null)
  const textLines = useMemo(() => text.split('\n'), [text])

  // Build matchers from entities
  const emptyMatcher = useMemo(() => ({ lookup: new Map(), regex: null, list: [] }), [])
  const chineseMatcher = useMemo(
    () => buildMatcher(entities, 'untranslated'),
    [entities]
  )
  const englishMatcher = useMemo(
    () => showEntities ? buildMatcher(entities, 'translation') : emptyMatcher,
    [entities, showEntities, emptyMatcher]
  )

  useEffect(() => {
    // Reset per-chapter state: this component instance is reused across
    // prev/next navigation. Without these, the previous chapter's dirty
    // flag re-arms the nav blocker and the draft-autosave timer can
    // persist the OLD chapter's text under the NEW chapter's draft key —
    // whose "restore" would corrupt the new chapter.
    let cancelled = false
    setDraftOffer(null)
    setLoading(true)
    setError(null)
    setBaseline(null)
    setActiveLine(0)
    setShowPreview(false)
    setLinked(true)
    setPanel(null)
    setRemote(null)
    setConflict(false)
    setEditingTitle(false)
    setEditingChapterNum(false)
    setPronounRepairOpen(false)
    setRetranslatePayload(null)
    setFormatPosition(null)
    setSelToolbar(null)
    setDictQuery(null)
    setDictionaryLine(null)
    setLocalDraft(null)
    setChapter(null)
    setWpStatus(null)
    setTranslationDate(null)
    clearUndoInfo()
    Promise.all([
      api.getChapter(parseInt(bookId), parseInt(chapterNum)),
      api.getBook(parseInt(bookId)),
      api.listProviders(),
      api.listEntities({ book_id: parseInt(bookId), include_global: true }),
      api.listChapters(parseInt(bookId)),
    ])
      .then(([ch, bk, prov, ents, chaps]) => {
        if (cancelled) return
        setChapter(ch)
        setBook(bk)
        setProviders(prov.providers || [])
        setEntities(ents.entities || [])
        setChapterList((chaps.chapters || []).map(c => c.chapter).sort((a, b) => a - b))
        setProofreadAt(ch.is_proofread || null)
        setPublishedAt(ch.published_at || null)
        setTranslationDate(ch.translation_date || null)
        const content = Array.isArray(ch.content) ? ch.content : []
        const loadedText = trimEmptyLines(content).join('\n')
        setBaseline({ draftKey, text: loadedText, title: ch.title })
        setText(loadedText)
        const untrans = Array.isArray(ch.untranslated) ? ch.untranslated : []
        setUntranslatedLines(trimEmptyLines(untrans))

        // Server timestamps are local times. Compare opaque versions, never clocks.
        try {
          const raw = localStorage.getItem(`chapterDraft:${bookId}:${chapterNum}`)
          if (raw) {
            const d = JSON.parse(raw)
            const differs = d.text !== loadedText || (d.title != null && d.title !== ch.title)
            if (differs && typeof d.text === 'string') {
              setDraftOffer({ ...d, raw, diverged: d.conflict || d.baseVersion !== ch.translation_date })
            } else {
              localStorage.removeItem(`chapterDraft:${bookId}:${chapterNum}`)
            }
          }
        } catch { /* corrupt draft — ignore */ }
      })
      .catch(e => { if (!cancelled) setError(e.message) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [bookId, chapterNum, clearUndoInfo, draftKey])

  // Fetch WP publish status for this chapter
  const [wpConfigured, setWpConfigured] = useState(false)
  const [wpStoryPublished, setWpStoryPublished] = useState(false)
  useEffect(() => {
    api.wpGetSettings()
      .then(s => {
        if (!s.wp_url || !s.wp_username || !s.has_password) return
        setWpConfigured(true)
        return api.wpBookStatus(parseInt(bookId))
      })
      .then(status => {
        if (!status) return
        setWpStoryPublished(!!status.story_published)
        const ch = (status.chapters || []).find(c => c.chapter_number === parseInt(chapterNum))
        setWpStatus(ch ? ch.status : (status.story_published ? 'new' : null))
      })
      .catch(() => {})
  }, [bookId, chapterNum])

  // Open search bar from URL params (e.g. from global search modal)
  var searchParamsApplied = useRef(false)
  useEffect(() => {
    const line = Number(searchParams.get('line'))
    if (loading || line < 1 || !Number.isInteger(line)) return
    const view = editorRef.current
    if (!view) return
    const target = view.state.doc.line(Math.min(line, view.state.doc.lines))
    view.dispatch({ selection: { anchor: target.from, head: target.to }, effects: EditorView.scrollIntoView(target.from, { y: 'center' }) })
    view.focus()
    const next = new URLSearchParams(searchParams)
    next.delete('line')
    setSearchParams(next, { replace: true })
  }, [loading, searchParams, setSearchParams, textLines])

  useEffect(function applyUrlSearch() {
    if (loading || searchParamsApplied.current) return
    var q = searchParams.get('search')
    if (!q) return
    searchParamsApplied.current = true
    var sc = searchParams.get('searchScope') || 'translated'
    var regex = searchParams.get('searchRegex') === '1'
    var bookWide = searchParams.get('searchBook') === '1'
    // Clear the URL params so they don't re-trigger
    setSearchParams({}, { replace: true })
    // Open search with the params
    search.setQuery(q)
    search.setScope(sc)
    search.setIsRegex(regex)
    search.setIsBookWide(bookWide)
    search.open()
  }, [loading, searchParams, setSearchParams, search])

  // Unsaved-changes guard: beforeunload + in-app navigation blocker.
  const titleValue = editingTitle ? titleDraft.trim() || `Chapter ${chapterNum}` : chapter?.title
  const hasChanges = baseline?.draftKey === draftKey &&
    (text !== baseline.text || (titleValue ?? null) !== (baseline.title ?? null))
  useUnsavedGuard(hasChanges)

  // Draft autosave — while dirty, persist edited text + title (debounced 2s)
  // so session expiry or an accidental exit can be recovered.
  const chapterTitle = titleValue ?? null
  const writing = useRef(false)
  const current = useRef(null)
  current.current = { draftKey, text, chapterTitle, dirty: hasChanges, query: search.query,
    replacement: search.replaceText, regex: search.isRegex, bookWide: search.isBookWide, scope: search.scope }
  search.busy = saving
  useEffect(() => {
    // `!loading` guard: during chapter navigation the draftKey has already
    // changed while `text` still holds the previous chapter — arming the
    // timer in that window would save the wrong chapter's draft.
    if (loading || draftOffer || baseline?.draftKey !== draftKey) return
    if (!hasChanges) {
      // Undo or Escape can return to the saved version without issuing a save.
      if (localDraft?.draftKey === draftKey) {
        try {
          if (localStorage.getItem(draftKey) === localDraft.raw) localStorage.removeItem(draftKey)
        } catch { /* Storage may be disabled. */ }
        setLocalDraft(null)
      }
      return
    }
    if (conflict && localDraft?.text === text && localDraft.chapterTitle === chapterTitle) return
    if (localDraft?.text === text && localDraft.chapterTitle === chapterTitle &&
        localDraft.version === translationDate && localDraft.draftKey === draftKey) return
    const timer = setTimeout(() => {
      try {
        const raw = JSON.stringify({
          text,
          title: chapterTitle,
          baseVersion: conflict ? null : translationDate,
          conflict,
          savedAt: Date.now(),
        })
        localStorage.setItem(draftKey, raw)
        setLocalDraft({ draftKey, text, chapterTitle, raw, version: translationDate })
      } catch { setLocalDraft(null) }
    }, 2000)
    return () => clearTimeout(timer)
  }, [hasChanges, loading, text, chapterTitle, draftKey, translationDate, draftOffer, baseline, localDraft, conflict])

  const restoreDraft = useCallback(() => {
    if (!draftOffer) return
    if (hasChanges && !window.confirm('Replace the current changes with the recovered draft?')) return
    if (draftOffer.diverged) setConflict(true)
    setLocalDraft({ draftKey, text: draftOffer.text, chapterTitle: draftOffer.title,
      version: draftOffer.baseVersion, raw: draftOffer.raw })
    setText(draftOffer.text)
    if (draftOffer.title != null) {
      setChapter(prev => (prev ? { ...prev, title: draftOffer.title } : prev))
    }
    clearSaved()
    setDraftOffer(null)
  }, [draftOffer, clearSaved, draftKey, hasChanges])

  const discardDraft = useCallback(() => {
    try {
      const raw = draftOffer?.raw ?? localDraft?.raw
      if (raw && localStorage.getItem(draftKey) === raw) localStorage.removeItem(draftKey)
    } catch { /* Storage may be disabled. */ }
    setDraftOffer(null)
  }, [draftKey, draftOffer, localDraft])

  const { searchBook, updateChapterMatches, syncBookIndexToChapter } = search
  const searchDebounceRef = useRef(null)
  const prevIsBookWide = useRef(search.isBookWide)

  useEffect(() => {
    if (!search.isOpen || !search.query) {
      searchBook(bookId, '')
      updateChapterMatches('', '', [], 'both', false)
      return
    }

    // Always compute local chapter matches instantly
    updateChapterMatches(search.query, text, untranslatedLines, search.scope, search.isRegex)

    // Book-wide search: fire immediately when toggling on, debounce for query changes
    if (search.isBookWide) {
      const justToggledOn = !prevIsBookWide.current
      clearTimeout(searchDebounceRef.current)
      if (justToggledOn) {
        // Immediate search when toggling book-wide on
        searchBook(bookId, search.query, search.scope, search.isRegex)
      } else {
        searchDebounceRef.current = setTimeout(() => {
          searchBook(bookId, search.query, search.scope, search.isRegex)
        }, 300)
      }
    }

    prevIsBookWide.current = search.isBookWide
    return () => clearTimeout(searchDebounceRef.current)
  }, [search.isOpen, search.query, search.scope, search.isRegex, search.isBookWide, text, untranslatedLines, bookId, searchBook, updateChapterMatches])

  // After navigating to a new chapter in book-wide mode, sync the book index
  useEffect(() => {
    if (search.isOpen && search.isBookWide && search.bookMatchOrder.length > 0) {
      syncBookIndexToChapter(parseInt(chapterNum))
    }
  }, [chapterNum, search.bookMatchOrder, search.isOpen, search.isBookWide, syncBookIndexToChapter])

  // Unsaved-changes confirmation is handled by the useBlocker guard above.
  const goToChapter = useCallback((num) => {
    navigate(`/books/${bookId}/chapters/${num}/edit`)
  }, [navigate, bookId])

  // Search handlers
  const handleSearchNext = useCallback(() => {
    const result = search.nextMatch(parseInt(chapterNum))
    if (result?.navigateTo) goToChapter(result.navigateTo)
  }, [search, chapterNum, goToChapter])

  const handleSearchPrev = useCallback(() => {
    const result = search.prevMatch(parseInt(chapterNum))
    if (result?.navigateTo) goToChapter(result.navigateTo)
  }, [search, chapterNum, goToChapter])

  // Book search reports Python code-point offsets. Use the corresponding
  // local match for JS string edits and highlighting (UTF-16, trimmed lines).
  const currentChapterActiveMatch = useMemo(() => {
    const match = search.activeMatch
    if (match?.chapterNum == null) return match
    if (match.chapterNum !== parseInt(chapterNum) || search.bookSearchLoading) return null
    const local = search.chapterMatches[match.matchIdx]
    return local?.field === match.field ? local : null
  }, [search.activeMatch, search.chapterMatches, search.bookSearchLoading, chapterNum])

  const handleSearchReplace = useCallback(() => {
    const match = currentChapterActiveMatch
    if (!match || match.field !== 'translated') return
    const newText = search.replaceCurrentMatch(text, match, parseInt(chapterNum))
    if (newText === text) return
    setText(newText)
    clearSaved()
    // Advance to next match
    setTimeout(() => handleSearchNext(), 10)
  }, [search, currentChapterActiveMatch, text, handleSearchNext, clearSaved, chapterNum])

  // Publish callers must also stop when newer edits are still unsaved.
  const handleSave = async () => {
    if (writing.current || loading || conflict || draftOffer) return false
    if (editingTitle) commitTitle()
    writing.current = true
    setSaving(true)
    setError(null)
    try {
      const payload = { content: textLines, title: chapterTitle }
      if (translationDate) {
        payload.expected_translation_date = translationDate
      }
      const res = await api.updateChapter(parseInt(bookId), parseInt(chapterNum), payload)
      if (current.current.draftKey !== draftKey) return false
      if (res?.translation_date) setTranslationDate(res.translation_date)
      setBaseline({ draftKey, text, title: chapterTitle })
      if (current.current.text !== text || current.current.chapterTitle !== chapterTitle) return false
      flashSaved()
      return true
    } catch (e) {
      if (current.current.draftKey !== draftKey) return false
      if (e.status === 409) {
        setConflict(true)
      } else {
        setError(e.message)
      }
      return false
    } finally {
      writing.current = false
      setSaving(false)
    }
  }

  // The open chapter participates in the same server transaction as the rest.
  async function updateBook(operationId) {
    if (writing.current || loading) return
    if (hasChanges || editingTitle || conflict || draftOffer) {
      setError('Save your changes before replacing or undoing across the book.')
      return
    }
    writing.current = true
    setSaving(true)
    setError(null)
    const id = parseInt(bookId)
    try {
      if (operationId) {
        await api.undoReplace(id, operationId)
        if (current.current.draftKey !== draftKey) return
        clearUndoInfo()
      } else {
        const { query, replaceText, isRegex, scope } = search
        // Convert editor $1 groups to the server's Python replacement syntax.
        const replacement = isRegex
          ? replaceText.replace(/\\|\$(\$|&|[1-9]\d?)/g, (_, group) => {
              if (!group) return '\\\\'
              if (group === '$') return '$'
              return '\\g<' + (group === '&' ? '0' : group) + '>'
            })
          : replaceText
        const body = { query, replacement, is_regex: isRegex }
        const plan = await api.previewReplace(id, body)
        const latest = current.current
        if (latest.draftKey !== draftKey || !latest.bookWide || query !== latest.query ||
            replaceText !== latest.replacement || isRegex !== latest.regex || scope !== latest.scope) return
        if (latest.dirty) {
          setError('Save your changes and preview the replacement again.')
          return
        }
        if (!plan.affected_chapters) {
          setError('No matches in translated text or titles.')
          return
        }
        if (!plan.plan_id) throw new Error('Missing replacement preview. Reload and try again.')
        const chapters = plan.chapters || []
        const risks = chapters.flatMap(c => c.orphan_risk.map(a => 'Ch. ' + c.chapter + ' · ' + a))
        const titles = chapters.filter(c => c.title_change).map(c => 'Ch. ' + c.chapter + ' · ' + c.title_change.join(' → '))
        const sample = list => list.slice(0, 5).join('\n') + (list.length > 5 ? '\n…' : '')
        const details = [
          chapters.length && 'Chapters ' + chapters.slice(0, 20).map(c => c.chapter).join(', ') + (chapters.length > 20 ? '…' : ''),
          titles.length && sample(titles),
          risks.length && risks.length + ' footnotes may lose their anchors\n' + sample(risks),
          ...(plan.samples || []).slice(0, 2).map(s => s.before.slice(0, 120) + ' → ' + s.after.slice(0, 120)),
        ].filter(Boolean).join('\n\n')
        if (!window.confirm('Replace ' + plan.total_replacements + ' body matches and ' +
          plan.title_replacements + ' title matches across ' + plan.affected_chapters + ' chapters?\n\n' + details)) return
        const result = await api.replaceInBook(id, { ...body, plan_id: plan.plan_id })
        if (current.current.draftKey !== draftKey) return
        clearUndoInfo()
        if (result.can_undo && result.operation_id) {
          flashUndoInfo({ type: 'book', operationId: result.operation_id,
            count: result.total_replacements + result.title_replacements })
        }
      }
      const ch = await api.getChapter(id, parseInt(chapterNum))
      if (current.current.draftKey !== draftKey) return
      if (current.current.dirty) {
        setConflict(true)
        return
      }
      setChapter(ch)
      const updatedText = trimEmptyLines(ch.content || []).join('\n')
      setText(updatedText)
      setBaseline({ draftKey, text: updatedText, title: ch.title })
      setUntranslatedLines(trimEmptyLines(ch.untranslated || []))
      setTranslationDate(ch.translation_date)
      clearSaved()
    } catch (err) {
      if (current.current.draftKey === draftKey) setError(err.message)
    } finally {
      writing.current = false
      setSaving(false)
    }
  }

  function handleUndo() {
    if (!undoInfo || writing.current) return
    if (undoInfo.type === 'book') return updateBook(undoInfo.operationId)
    if (text !== undoInfo.after) {
      setError('Text changed after replacement. Undo cancelled.')
      return
    }
    setText(undoInfo.prevText)
    clearSaved()
    clearUndoInfo()
  }

  function handleSearchReplaceAll() {
    if (!search.query || search.scope === 'untranslated' || writing.current) return
    if (search.isBookWide) return updateBook()
    const after = search.replaceAllInChapter(text)
    if (after !== text) {
      setText(after)
      clearSaved()
      flashUndoInfo({ type: 'local', prevText: text, after, count: search.replaceableBookCount })
    }
  }

  const handleSearchClose = useCallback(() => {
    search.close()
  }, [search])

  // Expose to SearchBar so Replace is disabled when the active match is
  // in another chapter or in source text.
  search.canReplaceActive = !!(
    currentChapterActiveMatch && currentChapterActiveMatch.field === 'translated'
  )

  const hasSource = untranslatedLines.length > 0
  const comparing = hasSource && (showSource || (search.isOpen && currentChapterActiveMatch?.field === 'untranslated'))
  const previewing = showPreview && !search.isOpen
  const paired = mobile && linked && comparing

  // Keep CodeMirror mounted and measured behind Preview, including its scroll
  // anchor, selection and undo stack. Search temporarily reveals the editor.
  useLayoutEffect(() => {
    const view = editorRef.current
    if (!view || loading) return
    if (previewing && previewRef.current) {
      const el = previewRef.current
      const ratio = view.scrollDOM.scrollTop / Math.max(1, view.scrollDOM.scrollHeight - view.scrollDOM.clientHeight)
      el.scrollTop = ratio * (el.scrollHeight - el.clientHeight)
    } else if (previewWasOpen.current && !search.isOpen) {
      view.requestMeasure()
      view.focus()
    }
    previewWasOpen.current = previewing
  }, [previewing, loading, search.isOpen])

  // Scroll to active search match (only if it's in the current chapter)
  useEffect(() => {
    if (!currentChapterActiveMatch || !search.isOpen) return
    const match = currentChapterActiveMatch

    if (match.field === 'untranslated') {
      const lineEl = lineRefs.current[match.line]
      if (lineEl) lineEl.scrollIntoView({ block: 'center', behavior: 'smooth' })
    } else if (match.field === 'translated') {
      const view = editorRef.current
      if (!view || match.line >= view.state.doc.lines) return
      const line = view.state.doc.line(match.line + 1)
      view.dispatch({ effects: EditorView.scrollIntoView(Math.min(line.to, line.from + match.col), { y: 'center' }) })
    }
  }, [currentChapterActiveMatch, search.isOpen, comparing])

  // Compute search matches for highlighting in the current chapter view
  const chineseSearchMatches = useMemo(() => {
    if (!search.isOpen || !search.query) return {}
    const byLine = {}
    for (const m of search.chapterMatches) {
      if (m.field !== 'untranslated') continue
      if (!byLine[m.line]) byLine[m.line] = []
      byLine[m.line].push(m)
    }
    return byLine
  }, [search.isOpen, search.query, search.chapterMatches])

  const translatedSearchMatches = useMemo(() => {
    if (!search.isOpen || !search.query) return {}
    const byLine = {}
    for (const m of search.chapterMatches) {
      if (m.field !== 'translated') continue
      if (!byLine[m.line]) byLine[m.line] = []
      byLine[m.line].push(m)
    }
    return byLine
  }, [search.isOpen, search.query, search.chapterMatches])

  const handleChange = (value) => {
    setText(value)
    clearSaved()
  }

  // Wrap/prefix the current selection with Markdown syntax.
  const applyFormat = useCallback((kind) => {
    const view = editorRef.current
    if (!view) return
    const value = view.state.doc.toString()
    const { from: start, to: end } = view.state.selection.main
    const selected = value.slice(start, end)
    let newValue, selStart, selEnd

    const wrap = (marker, placeholder) => {
      const inner = selected || placeholder
      newValue = value.slice(0, start) + marker + inner + marker + value.slice(end)
      selStart = start + marker.length
      selEnd = selStart + inner.length
    }
    const linePrefix = (prefix) => {
      const ls = value.lastIndexOf('\n', start - 1) + 1
      newValue = value.slice(0, ls) + prefix + value.slice(ls)
      selStart = start + prefix.length
      selEnd = end + prefix.length
    }

    switch (kind) {
      case 'bold': wrap('**', 'bold text'); break
      case 'italic': wrap('*', 'italic text'); break
      case 'code': wrap('`', 'code'); break
      case 'link': {
        const inner = selected || 'text'
        newValue = value.slice(0, start) + `[${inner}](url)` + value.slice(end)
        selStart = start + inner.length + 3   // position of 'url'
        selEnd = selStart + 3
        break
      }
      case 'h2': linePrefix('## '); break
      case 'quote': linePrefix('> '); break
      case 'list': linePrefix('- '); break
      case 'hr': {
        const before = value.slice(0, start)
        const lead = before && !before.endsWith('\n\n') ? '\n\n' : ''
        const insert = `${lead}---\n\n`
        newValue = before + insert + value.slice(end)
        selStart = selEnd = before.length + insert.length
        break
      }
      default: return
    }

    view.dispatch({
      changes: { from: 0, to: value.length, insert: newValue },
      selection: { anchor: selStart, head: selEnd }, scrollIntoView: true,
    })
    view.focus()
  }, [])

  // Illustration URL for the preview pane — prefer the CDN URL on the payload,
  // else the admin serve route (mirrors Reader.illustrationSrc).
  const previewIllustrationSrc = (id) =>
    bustUrl(chapter?.illustrations?.[id] || `/api/books/${bookId}/illustration/${id}`)

  const toggleProofread = async () => {
    try {
      const res = await api.setProofread(parseInt(bookId), parseInt(chapterNum), !proofreadAt)
      setProofreadAt(res.is_proofread || null)
    } catch (e) {
      setError(e.message)
    }
  }

  const handleWpPublish = async () => {
    if (hasChanges) {
      if (!confirm('You have unsaved changes. Save and publish?')) return
      if (!(await handleSave())) return  // save failed — don't push stale content
    }
    setWpPublishing(true)
    clearWpMessage()
    try {
      const res = await api.wpPublishChapter(parseInt(bookId), parseInt(chapterNum))
      const actionText = res.action === 'created' ? 'Published' : res.action === 'updated' ? 'Updated' : 'Already up to date'
      flashWpMessage({ type: 'success', text: actionText })
      setWpStatus('published')
    } catch (e) {
      flashWpMessage({ type: 'error', text: e.message }, 8000)
    } finally {
      setWpPublishing(false)
    }
  }

  function commitTitle() {
    if (titleValue !== chapter?.title) {
      setChapter(prev => ({ ...prev, title: titleValue }))
      clearSaved()
    }
    setEditingTitle(false)
  }

  function focusLine(index) {
    const view = editorRef.current
    if (!view || index >= view.state.doc.lines) return
    view.dispatch({ selection: { anchor: view.state.doc.line(index + 1).from }, scrollIntoView: true })
    view.focus()
  }

  async function reviewConflict() {
    try {
      const ch = await api.getChapter(Number(bookId), Number(chapterNum))
      if (current.current.draftKey === draftKey) setRemote({ ...ch, content: ch.content || [] })
    } catch (e) { setError(e.message) }
  }

  function resolveConflict(keepLocal) {
    setChapter(keepLocal ? { ...remote, title: chapterTitle } : remote)
    setTranslationDate(remote.translation_date)
    setUntranslatedLines(trimEmptyLines(remote.untranslated || []))
    setPublishedAt(remote.published_at || null)
    setProofreadAt(remote.is_proofread || null)
    if (!keepLocal) {
      setText(trimEmptyLines(remote.content).join('\n'))
      discardDraft()
    }
    setBaseline({ draftKey, text: trimEmptyLines(remote.content).join('\n'), title: remote.title })
    setConflict(false)
    setRemote(null)
    setError(null)
  }

  async function startRepair() {
    closePanel()
    if (hasChanges && (!window.confirm('Save your changes before checking pronouns?') || !(await handleSave()))) return
    if (current.current.draftKey === draftKey) setPronounRepairOpen(true)
  }

  function applyRepair(diff) {
    setPronounRepairOpen(false)
    const view = editorRef.current
    if (!view || diff.chapter_number !== Number(chapterNum)) return
    const before = trimEmptyLines(diff.before)
    const aligned = before.join('\n') === view.state.doc.toString()
    if (!aligned && diff.before.join('\n') !== view.state.doc.toString()) {
      setConflict(true)
      return
    }
    const offset = aligned ? diff.before.findIndex(line => line.trim()) : 0
    const changes = diff.changed_indices.map(i => {
      const line = view.state.doc.line(i - offset + 1)
      return { from: line.from, to: line.to, insert: diff.after[i] }
    })
    view.dispatch({ changes, annotations: isolateHistory.of('full') })
    view.focus()
  }

  useEffect(() => {
    function shortcut(e) {
      if (e.defaultPrevented || e.isComposing || !(e.ctrlKey || e.metaKey) || e.altKey) return
      const key = e.key.toLowerCase()
      if (!['s', 'f', 'h'].includes(key) || e.shiftKey) return
      if (key === 's') e.preventDefault()
      if (loading || !chapter || editingEntity || retranslateModal || pronounRepairOpen || remote ||
          dictionaryLine != null || dictQuery || document.querySelector('[data-esc-guard], [aria-modal="true"]')) return
      e.preventDefault()
      closePanel()
      if (key === 's') {
        if (hasChanges) handleSave()
      } else search.open({ focusReplace: key === 'h' })
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  })

  // ── Dictionary lookup ────────────────────────────────────────────
  const doLookup = useCallback(async (queryText, pos) => {
    const q = queryText.trim()
    if (!q) return
    setDictQuery(q)
    setDictData(null)
    setDictError(null)
    setDictLoading(true)
    setDictPos(pos)
    setSelToolbar(null)
    try {
      const result = await api.dictLookup(q)
      setDictData(result)
    } catch (e) {
      setDictError(e.message)
    } finally {
      setDictLoading(false)
    }
  }, [])

  const closeDictModal = useCallback(() => {
    setDictQuery(null)
    setDictData(null)
    setDictError(null)
    setDictPos(null)
  }, [])

  // ── Chinese panel selection handling ──────────────────────────────
  const getLineIndexFromSelection = useCallback(() => {
    const sel = window.getSelection()
    if (!sel?.rangeCount) return null
    let node = sel.anchorNode
    while (node && node !== chineseRef.current) {
      if (node.dataset?.lineIdx !== undefined) return parseInt(node.dataset.lineIdx)
      node = node.parentElement
    }
    return null
  }, [])

  const handleChineseMouseUp = useCallback(() => {
    const sel = window.getSelection()
    const selectedText = sel?.toString().trim()
    if (!selectedText) {
      setSelToolbar(null)
      return
    }
    if (!/[\u4e00-\u9fff\u3400-\u4dbf]/.test(selectedText)) {
      setSelToolbar(null)
      return
    }
    const range = sel.getRangeAt(0)
    const rect = range.getBoundingClientRect()
    const lineIdx = getLineIndexFromSelection()
    pendingSelection.current = { text: selectedText, x: rect.left, y: rect.bottom, lineIndex: lineIdx }
    setSelToolbar({
      x: rect.left + rect.width / 2 - 80,
      y: rect.top,
    })
  }, [getLineIndexFromSelection])

  const handleChineseDblClick = useCallback(() => {
    clearTimeout(sourceClick.current)
    const sel = window.getSelection()
    const selectedText = sel?.toString().trim()
    if (!selectedText || !/[\u4e00-\u9fff\u3400-\u4dbf]/.test(selectedText)) return
    const rect = sel.getRangeAt(0).getBoundingClientRect()
    doLookup(selectedText, { x: rect.left, y: rect.bottom })
  }, [doLookup])

  const handleToolbarLookup = useCallback(() => {
    if (!pendingSelection.current) return
    const { text: selText, x, y } = pendingSelection.current
    doLookup(selText, { x, y })
  }, [doLookup])

  // ── Retranslation ────────────────────────────────────────────────
  const handleToolbarRetranslate = useCallback(() => {
    if (!pendingSelection.current) return
    const { text: selText, lineIndex } = pendingSelection.current
    setSelToolbar(null)
    openRetranslateModal({ text: selText, lineIndex })
  }, [openRetranslateModal])

  const handleRetranslateLine = useCallback((lineIndex) => {
    const line = untranslatedLines[lineIndex]
    if (!line) return
    openRetranslateModal({ text: line, lineIndex, target: textLines[lineIndex] })
  }, [openRetranslateModal, untranslatedLines, textLines])

  function applySuggestion(result) {
    const { lineIndex, target } = retranslateModal
    const view = editorRef.current
    closeRetranslateModal()
    if (target === undefined || !view || lineIndex >= view.state.doc.lines ||
        view.state.doc.line(lineIndex + 1).text !== target) {
      setError('The target line changed. Check the translation and try again.')
      return
    }
    const line = view.state.doc.line(lineIndex + 1)
    view.dispatch({ changes: { from: line.from, to: line.to, insert: result },
      selection: { anchor: line.from }, scrollIntoView: true, annotations: isolateHistory.of('full') })
    view.focus()
  }

  // ── Entity editing ───────────────────────────────────────────────
  const { open: openEntity, close: closeEntity } = entityModalUrl
  const handleEntityClick = useCallback((matcherEntity) => {
    // Find the full entity record (with id) from our loaded entities list
    const full = entities.find(e =>
      e.untranslated === matcherEntity.untranslated && e.category === matcherEntity.category
    )
    if (full) openEntity(full.id)
  }, [openEntity, entities])

  const handleEntitySaved = useCallback(() => {
    closeEntity()
    // Reload entities to reflect changes
    api.listEntities({ book_id: parseInt(bookId), include_global: true })
      .then(res => setEntities(res.entities || []))
      .catch(() => {})
  }, [closeEntity, bookId])

  const lineCount = textLines.length
  const wordCount = text.trim() ? text.trim().split(/\s+/).length : 0


  // Prev / next chapter navigation
  const chapterIdx = chapterList.indexOf(parseInt(chapterNum))
  const prevChapter = chapterIdx > 0 ? chapterList[chapterIdx - 1] : null
  const nextChapter = chapterIdx >= 0 && chapterIdx < chapterList.length - 1 ? chapterList[chapterIdx + 1] : null

  const commitChapterNumber = async () => {
    const parsed = parseInt(chapterNumDraft, 10)
    const current = parseInt(chapterNum, 10)
    if (!Number.isFinite(parsed) || parsed < 1) {
      setRenumberError('Chapter number must be a positive integer.')
      return
    }
    if (parsed === current) {
      setEditingChapterNum(false)
      setRenumberError(null)
      return
    }
    if (hasChanges || draftOffer || conflict) {
      setRenumberError('Save your changes before renumbering.')
      return
    }
    try {
      await api.renumberChapter(parseInt(bookId), current, parsed)
      setEditingChapterNum(false)
      setRenumberError(null)
      navigate(`/books/${bookId}/chapters/${parsed}/edit`)
    } catch (e) {
      setRenumberError(e.message || 'Failed to renumber chapter.')
    }
  }

  // Entities first discovered in this chapter
  const chapterNum_int = parseInt(chapterNum)
  const newInChapter = useMemo(
    () => entities.filter(e => e.origin_chapter === chapterNum_int && e.book_id === parseInt(bookId)),
    [entities, chapterNum_int, bookId]
  )

  if (loading) {
    return (
      <div className="h-full flex items-center justify-center text-slate-400">
        <Loader2 size={18} className="animate-spin mr-2" /> Loading chapter...
      </div>
    )
  }

  if (error && !chapter) {
    return (
      <div className="h-full flex items-center justify-center">
        <div className="card p-6 text-center max-w-sm">
          <AlertCircle size={24} className="text-rose-400 mx-auto mb-3" />
          <p className="text-slate-300 text-sm">{error}</p>
          <Link to="/books" className="btn-secondary mt-4 inline-block text-sm">Back to Books</Link>
        </div>
      </div>
    )
  }

  const backedUp = localDraft?.draftKey === draftKey && localDraft.text === text && localDraft.chapterTitle === chapterTitle
  const status = conflict ? 'Conflict' : saving ? 'Saving…' : draftOffer ? 'Draft found'
    : hasChanges ? backedUp ? 'Draft on this device' : 'Unsaved' : 'Saved'
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘S' : 'Ctrl+S'
  const mismatch = hasSource && lineCount !== untranslatedLines.length
  const toggle = name => setPanel(prev => prev === name ? null : name)
  const format = kind => { setFormatPosition(null); closePanel(); applyFormat(kind) }
  const canPublish = !saving && !draftOffer && !conflict
  const changeMode = (source, preview = false) => {
    if (search.isOpen) search.close()
    setShowPreview(preview)
    if (!preview && hasSource) setShowSource(source)
    setSelToolbar(null)
    setFormatPosition(null)
    closePanel()
  }

  return (
    <div className="chapter-workspace" style={{
      '--split': split + '%', '--prose-size': size + 'px',
      '--prose-font': mono ? 'ui-monospace, monospace' : 'Inter, system-ui, sans-serif',
    }}>
      <header className="chapter-head">
        <Link to="/books" aria-label="Back to books" className="p-1 text-slate-400 hover:text-white"><ArrowLeft size={17} /></Link>
        <span className="book-name truncate" title={book?.title}>{book?.title}</span>
        <button className="prev-next" aria-label="Previous chapter" disabled={prevChapter == null}
          onClick={() => goToChapter(prevChapter)}><ChevronLeft size={16} /></button>
        <button className="prev-next" aria-label="Next chapter" disabled={nextChapter == null}
          onClick={() => goToChapter(nextChapter)}><ChevronRight size={16} /></button>
        <button data-editor-tool aria-label="Chapter navigation" aria-expanded={panel === 'Chapter'}
          onClick={() => toggle('Chapter')}>{chapterNum} <ChevronDown size={12} /></button>
        <div className="title-slot">
          {editingTitle ? <input autoFocus aria-label="Chapter title" className="input" value={titleDraft}
            onChange={e => setTitleDraft(e.target.value)} onBlur={commitTitle}
            onKeyDown={e => {
              if (e.nativeEvent.isComposing) return
              if (e.key === 'Enter') commitTitle()
              if (e.key === 'Escape') setEditingTitle(false)
            }} /> :
            <button title="Click to edit chapter title" onClick={() => {
              setTitleDraft(chapter?.title || '')
              setEditingTitle(true)
            }}><span className="truncate">{chapter?.title && chapter.title !== `Chapter ${chapterNum}` ? `"${chapter.title}"` : 'No title'}</span>
              <Pencil className="wide-only text-slate-400" size={12} /></button>}
        </div>
        <span role="status" className="save-state">{saved && !hasChanges && <Check className="inline" size={13} />} {status}</span>
        <button className="btn-primary flex items-center gap-2" title={`Save (${shortcut})`}
          disabled={!hasChanges || !canPublish} onClick={() => handleSave()}>
          {saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} className="wide-only" />} Save
        </button>
        <PublishMenu key={draftKey} bookId={Number(bookId)} chapterNum={Number(chapterNum)}
          publishedAt={publishedAt} onChanged={setPublishedAt}
          beforePublish={async () => canPublish && (!hasChanges || await handleSave())}>
          {wpConfigured && <button className="btn-secondary flex gap-2 text-xs w-full"
            disabled={wpPublishing || !wpStoryPublished || !canPublish} onClick={handleWpPublish}>
            <Globe size={14} />{wpPublishing ? 'Publishing…' : !wpStoryPublished ? 'Publish book to WordPress first'
              : wpStatus === 'changed' ? 'Update WordPress' : wpStatus === 'published' ? 'Republish to WordPress' : 'Publish to WordPress'}
          </button>}
          {!canPublish && <p className="text-amber-300 text-xs">Finish saving or resolve your draft first.</p>}
        </PublishMenu>
      </header>
      <div className="chapter-tools">
        <div className="chapter-modes" role="group" aria-label="Editor view">
          {hasSource && <button aria-pressed={!!comparing && !previewing} onClick={() => changeMode(true)}>Compare</button>}
          <button title={comparing ? 'Hide Chinese source' : 'Translation only'} aria-pressed={!comparing && !previewing}
            onClick={() => changeMode(false)}>Translation</button>
          <button title="Toggle rendered Markdown preview" aria-pressed={previewing}
            onClick={() => changeMode(showSource, !previewing)}>Preview</button>
        </div>
        <div className="flex-1" />
        {!previewing && <button data-editor-tool aria-label="Format Markdown" aria-expanded={panel === 'Format'}
          onClick={() => toggle('Format')}><MoreHorizontal size={16} /><span className="tool-label">Format</span></button>}
        <button aria-label="Find" title="Search & Replace (Ctrl+F)" aria-pressed={search.isOpen}
          onClick={() => search.isOpen ? search.close() : search.open()}><Search size={15} /><span className="tool-label">Find</span></button>
        <button data-editor-tool aria-label="Review" aria-expanded={panel === 'Review'} onClick={() => toggle('Review')}>
          <CheckCircle2 className={proofreadAt ? 'text-emerald-300' : ''} size={15} /><span className="tool-label">Review</span></button>
        <button data-editor-tool aria-label="Display settings" aria-expanded={panel === 'Display'} onClick={() => toggle('Display')}>
          <SlidersHorizontal size={15} /><span className="tool-label">Aa</span></button>
        {panel && <ToolPanel title={panel} close={closePanel}>
          {panel === 'Chapter' && <>
            <p className="text-slate-400 p-2 break-words">{book?.title}</p>
            <select className="input" aria-label="Jump to chapter" value={chapterNum}
              onChange={e => { closePanel(); goToChapter(Number(e.target.value)) }}>
              {chapterList.map(n => <option key={n} value={n}>Chapter {n}</option>)}
            </select>
            <button disabled={prevChapter == null} onClick={() => goToChapter(prevChapter)}>Previous chapter</button>
            <button disabled={nextChapter == null} onClick={() => goToChapter(nextChapter)}>Next chapter</button>
            <hr />
            {editingChapterNum ? <form onSubmit={e => { e.preventDefault(); commitChapterNumber() }}>
              <input type="number" min="1" required className="input" aria-label="New chapter number"
                value={chapterNumDraft} onChange={e => setChapterNumDraft(e.target.value)} />
              {renumberError && <p className="text-rose-300">{renumberError}</p>}
              <button>Confirm renumbering</button>
            </form> : <button onClick={() => {
              setChapterNumDraft(chapterNum); setRenumberError(null); setEditingChapterNum(true)
            }}>Change chapter number</button>}
          </>}
          {panel === 'Format' && <FormatButtons apply={format} />}
          {panel === 'Display' && <>
            <label>Text size <input type="range" min="14" max="24" value={size}
              onChange={e => setSize(Number(e.target.value))} />{size}px</label>
            <label><input type="checkbox" checked={mono} onChange={e => setMono(e.target.checked)} />Monospace</label>
            {hasSource && <>
              {!mobile && <label>Source width <input type="range" min="28" max="65" value={split}
                onChange={e => setSplit(Number(e.target.value))} />{split}%</label>}
              <label><input type="checkbox" checked={linked} onChange={e => setLinked(e.target.checked)} />Align lines and scroll together</label>
            </>}
          </>}
          {panel === 'Review' && <>
            <button onClick={toggleProofread} title={proofreadAt ? new Date(proofreadAt).toLocaleString() : undefined}>
              <CheckCircle2 size={15} />{proofreadAt ? 'Clear proofread status' : 'Mark as proofread'}</button>
            <button onClick={startRepair} disabled={!canPublish || previewing}><Sparkles size={15} />Repair pronouns</button>
            {comparing && !previewing && untranslatedLines[activeLine] && <>
              <button onClick={() => { closePanel(); setSelToolbar(null); setDictionaryLine(activeLine) }}>
                <BookOpen size={15} /> Break down source line {activeLine + 1}</button>
              <button onClick={() => { closePanel(); handleRetranslateLine(activeLine) }}>
                <Languages size={15} /> Retranslate line {activeLine + 1}</button>
            </>}
            <hr />
            <label><input type="checkbox" checked={showEntities} onChange={e => setShowEntities(e.target.checked)} />
              Underline glossary terms</label>
            <Glossary entities={entities} fresh={newInChapter} open={id => { closePanel(); openEntity(id) }} />
          </>}
        </ToolPanel>}
      </div>
      {error && <div role="alert" className="bg-rose-950 text-rose-200 text-sm px-4 py-2 flex justify-between">
        {error}<button aria-label="Dismiss error" onClick={() => setError(null)}><X size={16} /></button></div>}
      {wpMessage && <p role="status" className="p-2 text-sm">{wpMessage.text}</p>}
      {conflict && <div role="alert" className="text-amber-200 bg-amber-950 px-4 py-2 text-sm">
        The saved chapter changed. <button className="underline" onClick={reviewConflict}>Compare versions</button>
      </div>}
      {remote && <ConflictReview localTitle={chapterTitle} localText={text} remote={remote}
        accept={resolveConflict} close={() => setRemote(null)} />}

      {/* Unsaved-draft restore banner */}
      {draftOffer && (
        <div className="flex items-center gap-3 px-5 py-2 bg-amber-950/40 border-b border-amber-900/60 text-xs shrink-0">
          <AlertCircle size={14} className="text-amber-400 shrink-0" />
          <span className="text-amber-300 flex-1 min-w-0 truncate">
            Unsaved draft from {new Date(draftOffer.savedAt).toLocaleString()} found for this chapter.
            {draftOffer.diverged && " The saved chapter may have changed since this draft."}
          </span>
          <button
            className="px-2.5 py-1 rounded border border-amber-700 text-amber-200 hover:bg-amber-900/50 shrink-0"
            onClick={restoreDraft}
          >
            Restore
          </button>
          <button
            className="px-2.5 py-1 rounded border border-slate-700 text-slate-400 hover:bg-slate-800 shrink-0"
            onClick={discardDraft}
          >
            Discard
          </button>
        </div>
      )}

      {/* Search bar */}
      <SearchBar
        search={search}
        onNext={handleSearchNext}
        onPrev={handleSearchPrev}
        onReplace={handleSearchReplace}
        onReplaceAll={handleSearchReplaceAll}
        onClose={handleSearchClose}
      />

      <div className="flex-1 relative min-h-0 overflow-hidden">
        <div className={`chapter-panes ${!comparing ? 'solo' : paired ? 'paired' : mobile ? 'stacked' : ''}`}
          style={{ visibility: previewing ? 'hidden' : 'visible' }}>
          {comparing && <div className="source-pane">
            <div className="pane-label">
              Chinese source <small>{untranslatedLines.length} lines</small>
              {newInChapter.length > 0 && <button data-editor-tool className="ml-auto text-indigo-300"
                onClick={() => toggle('Review')}>{newInChapter.length} new</button>}
            </div>
            <div ref={chineseRef} onMouseUp={handleChineseMouseUp} onTouchEnd={() => setTimeout(handleChineseMouseUp, 50)}
              onDoubleClick={handleChineseDblClick} onScroll={() => setSelToolbar(null)}
              className="source-scroll" aria-label="Chinese source">
              {untranslatedLines.map((line, i) => (
                <div key={i} data-line-idx={i} ref={el => { lineRefs.current[i] = el }}
                  className={`source-row ${i === activeLine ? 'active' : ''}`}>
                  <button tabIndex={i === activeLine ? 0 : -1} disabled={i >= lineCount}
                    aria-label={`Focus translation line ${i + 1}`} onClick={() => focusLine(i)}>{i + 1}</button>
                  <span data-source-text="" lang="zh" onClick={() => {
                    clearTimeout(sourceClick.current)
                    if (window.getSelection()?.isCollapsed) {
                      sourceClick.current = setTimeout(() => {
                        if (window.getSelection()?.isCollapsed) focusLine(i)
                      }, 300)
                    }
                  }}>
                    <HighlightedChineseLine line={line} matcher={showEntities ? chineseMatcher : emptyMatcher} onEntityClick={handleEntityClick}
                      searchMatches={chineseSearchMatches[i]}
                      activeMatch={currentChapterActiveMatch?.field === 'untranslated' && currentChapterActiveMatch.line === i ? currentChapterActiveMatch : null} />
                  </span>
                  <button title="Retranslate this line" aria-label={`Retranslate line ${i + 1}`}
                    tabIndex={i === activeLine ? 0 : -1} disabled={!line}
                    onClick={() => handleRetranslateLine(i)}><Languages size={15} /></button>
                </div>
              ))}
            </div>
          </div>}
          {comparing && !mobile && <SplitHandle split={split} setSplit={setSplit} />}
          <div className="translation-pane">
            {comparing && <div className="pane-label">English translation <small>Editable</small>
              <button className="ml-auto text-indigo-200" onClick={() => setLinked(!linked)}>
                {linked ? 'Linked' : 'Independent'}</button>
            </div>}
            <TranslationEditor editorRef={editorRef} sourceRef={chineseRef}
              sourceLines={comparing && linked ? untranslatedLines : null} paired={paired} mono={mono} size={size}
              value={text} onChange={handleChange} onLine={setActiveLine} onSelection={setFormatPosition}
              matcher={englishMatcher} matches={translatedSearchMatches} active={currentChapterActiveMatch} />
          </div>
        </div>
        {previewing && <div ref={previewRef} tabIndex={0} aria-label="Chapter preview" className="absolute inset-0 overflow-y-auto">
          <div className="chapter-markdown max-w-2xl mx-auto p-6 text-slate-200 leading-relaxed"
            style={{ fontSize: size + 'px', fontFamily: 'var(--prose-font)' }}>
            {splitSegments(textLines).map((seg, i) => seg.type === 'img' ? (
              <img key={i} src={previewIllustrationSrc(seg.id)} alt="" loading="lazy" className="max-w-full mx-auto my-5" />
            ) : <div key={i} dangerouslySetInnerHTML={{ __html: renderSegment(seg) }} />)}
          </div>
        </div>}
        {formatPosition && !previewing && <div className="format-popup" style={{
          left: Math.max(4, Math.min(formatPosition.x - 65, window.innerWidth - 145)),
          top: Math.max(4, formatPosition.y - 42),
        }}><FormatButtons compact apply={format} /></div>}
        {/* Selection toolbar (floating) */}
        <SelectionToolbar
          position={selToolbar}
          onLookup={handleToolbarLookup}
          onRetranslate={handleToolbarRetranslate}
        />

        {/* Dictionary popup (floating) */}
        {dictQuery && (
          <DictModal
            query={dictQuery}
            data={dictData}
            loading={dictLoading}
            error={dictError}
            position={dictPos}
            onClose={closeDictModal}
          />
        )}
      </div>

      <footer className="chapter-status">
        <span>{previewing ? 'Preview' : `Line ${activeLine + 1} of ${lineCount}`}</span>
        <span className="wide-only">· {wordCount.toLocaleString()} words</span>
        {mismatch && comparing && !previewing && <button className="text-amber-300" onClick={() => setLinked(!linked)}
          title="The line counts differ. Check the target before applying suggestions.">
          {untranslatedLines.length} source · {linked ? 'Unlink' : 'Link'}</button>}
        <div className="flex-1" />
        <span className="wide-only truncate">{chapter?.model}</span>
        <span className="narrow-only" role="status">{status}</span>
      </footer>

      {dictionaryLine != null && <LineDictionary source={untranslatedLines[dictionaryLine]}
        translation={textLines[dictionaryLine]} line={dictionaryLine + 1}
        matcher={chineseMatcher} close={() => setDictionaryLine(null)} />}

      {/* Retranslation modal */}
      {retranslateModal && (
        <RetranslateModal
          chineseText={retranslateModal.text}
          lineIndex={retranslateModal.lineIndex}
          allLines={untranslatedLines}
          bookId={bookId}
          providers={providers}
          target={retranslateModal.target}
          onApply={applySuggestion}
          onClose={closeRetranslateModal}
        />
      )}

      {editingEntity && (
        <EntityFormModal
          entity={editingEntity}
          onClose={closeEntity}
          onSaved={handleEntitySaved}
        />
      )}

      {pronounRepairOpen && (
        <PronounRepairModal
          bookId={parseInt(bookId)}
          chapterNumber={parseInt(chapterNum)}
          onResult={applyRepair}
          onClose={() => setPronounRepairOpen(false)}
        />
      )}

      {/* Replace-all undo toast */}
      {undoInfo && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-50
                        bg-slate-800 border border-slate-600 rounded-lg shadow-xl
                        px-4 py-3 flex items-center gap-3 text-sm text-slate-200">
          <span>
            Replaced {undoInfo.count} match{undoInfo.count !== 1 ? 'es' : ''}
            {undoInfo.type === 'book' ? ' across book' : ''}
          </span>
          <button
            className="px-3 py-1 rounded bg-indigo-600 hover:bg-indigo-500
                       text-white font-medium transition-colors"
            onClick={handleUndo}
          >
            Undo
          </button>
          <button
            className="text-slate-500 hover:text-slate-300 transition-colors"
            onClick={() => clearUndoInfo()}
          >
            <X size={14} />
          </button>
        </div>
      )}
    </div>
  )
}
