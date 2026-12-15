import { isNoCache } from './cacheBust'

const BASE = ''  // same origin via Vite proxy

async function request(method, path, body, isFormData = false, extraHeaders = undefined) {
  const opts = {
    method,
    credentials: 'same-origin',
    headers: {
      ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
      ...(extraHeaders || {}),
    },
    body: body ? (isFormData ? body : JSON.stringify(body)) : undefined,
  }
  if (method === 'POST' && path.endsWith('/view')) opts.keepalive = true
  let url = BASE + path
  if (isNoCache()) {
    opts.cache = 'no-store'
    if (method === 'GET') {
      url += (url.includes('?') ? '&' : '?') + '_nc=' + Date.now()
    }
  }
  const res = await fetch(url, opts)
  // 401 = session expired/invalid. Tell the app shell to swap in the login
  // screen in place (no page reload — unsaved editor work stays recoverable)
  // and fail this call. Skipped for auth endpoints (401 is a normal outcome
  // there) and public endpoints (they legitimately 401 when the public
  // library is toggled off).
  if (res.status === 401 && !path.startsWith('/api/auth/') && !path.startsWith('/api/public/')) {
    window.dispatchEvent(new CustomEvent('api:unauthorized'))
    throw new Error('Session expired — please log in again')
  }
  if (!res.ok) {
    let msg
    try { msg = (await res.json()).detail } catch { msg = res.statusText }
    if (msg?.missing_harnesses) {
      window.dispatchEvent(new CustomEvent('api:missing-harnesses', { detail: msg.missing_harnesses }))
    }
    const err = new Error((typeof msg === 'string' && msg) || msg?.message || `HTTP ${res.status}`)
    err.status = res.status
    err.detail = msg
    throw err
  }
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) return res.json()
  return res.blob()
}

const get  = (path)        => request('GET',    path)
const post = (path, body)  => request('POST',   path, body)
const put  = (path, body)  => request('PUT',    path, body)
const del  = (path)        => request('DELETE', path)
const postForm = (path, formData) => request('POST', path, formData, true)

// ------------------------------------------------------------------
// Translation
// ------------------------------------------------------------------
export const api = {
  harnesses: () => get('/api/harnesses'),
  startCodexLogin: () => post("/api/harnesses/codex/login", {}),
  pollCodexLogin: (ticket, cancel = false) => post("/api/harnesses/codex/login/status", { ticket, cancel }),
  installHarness: (name) => post('/api/harnesses/' + name, {}),
  studio: (path, data) => data === undefined ? get('/api/studio/' + path) : post('/api/studio/' + path, data),
  // Translation
  // Every control call carries the book it refers to, since several books can
  // be translating at once. Omitting book_id still works (the backend falls
  // back to the only job parked on that prompt) but is never what we want.
  translate:     (body)  => post('/api/translate', body),
  submitReview:  (body)  => post('/api/translate/submit-review', body),
  skipReview:    (bookId) => post('/api/translate/skip-review', { book_id: bookId ?? null }),
  submitJsonFix: (body)  => post('/api/translate/submit-json-fix', body),
  resolveChapterConflict: (body) => post('/api/translate/resolve-chapter-conflict', body),
  // Target a single run. Explicit null selects a legacy bookless job.
  cancelJob:     (bookId, jobId) => post('/api/translate/cancel', { book_id: bookId ?? null, job_id: jobId }),
  getJobStatus:  ()      => get('/api/translate/status'),
  listJobs:      ()      => get('/api/translate/jobs'),
  // Starts waiting for a free slot (the start queue).
  removePendingStart:   (id)           => del(`/api/translate/pending/${id}`),
  setPendingPriority:   (id, priority) => put(`/api/translate/pending/${id}/priority`, { priority }),

  // Books
  listBooks:     ()           => get('/api/books'),
  bookCatalog: (params) => get('/api/books/catalog?' + new URLSearchParams(params)),
  // id + title only for book pickers.
  listBooksMinimal: ()        => get('/api/books/minimal'),
  createBook:    (body)       => post('/api/books', body),
  getBook:       (id)         => get(`/api/books/${id}`),
  updateBook:    (id, body)   => put(`/api/books/${id}`, body),
  deleteBook:    (id)         => del(`/api/books/${id}`),
  exportBook:    (id, format) => get(`/api/books/${id}/export?format=${format}`),
  invalidateEpubCache: (id)   => post(`/api/books/${id}/invalidate-epub-cache`, {}),
  uploadCover:   (id, formData) => postForm(`/api/books/${id}/cover`, formData),
  deleteCover:   (id)         => del(`/api/books/${id}/cover`),

  // Search & Replace
  searchBook:      (bookId, body) => post(`/api/books/${bookId}/search`, body),
  previewReplace:  (bookId, body) => post(`/api/books/${bookId}/replace/preview`, body),
  replaceInBook:   (bookId, body) => post(`/api/books/${bookId}/replace`, body),
  undoReplace:     (bookId, operationId) => post(`/api/books/${bookId}/undo-replace?operation_id=${encodeURIComponent(operationId)}`, {}),

  // Chapters
  listChapters:        (bookId)       => get(`/api/books/${bookId}/chapters`),
  getChapter:          (bookId, num)  => get(`/api/books/${bookId}/chapters/${num}`),
  getChaptersBatch:    (bookId, nums) => get(`/api/books/${bookId}/chapters/batch?nums=${nums.join(',')}`),
  getChapterTerms:     (bookId, num)  => get(`/api/books/${bookId}/chapters/${num}/terms`),
  updateChapter:       (bookId, num, body) => put(`/api/books/${bookId}/chapters/${num}`, body),
  createChapter:       (bookId, body = {}) => post(`/api/books/${bookId}/chapters`, body),

  // Chapter revisions (write editor)
  listRevisions:       (bookId, num)         => get(`/api/books/${bookId}/chapters/${num}/revisions`),
  getRevision:         (bookId, num, revId)  => get(`/api/books/${bookId}/chapters/${num}/revisions/${revId}`),
  restoreRevision:     (bookId, num, revId)  => post(`/api/books/${bookId}/chapters/${num}/revisions/${revId}/restore`, {}),
  renumberChapter:     (bookId, num, newNum) => post(`/api/books/${bookId}/chapters/${num}/renumber`, { new_chapter_number: newNum }),
  deleteChapter:       (bookId, num)  => del(`/api/books/${bookId}/chapters/${num}`),
  setProofread:        (bookId, num, isProofread) => put(`/api/books/${bookId}/chapters/${num}/proofread`, { is_proofread: isProofread }),
  publishChapter:      (bookId, num, publishedAt) => put(`/api/books/${bookId}/chapters/${num}/publish`, { published_at: publishedAt }),
  batchPublish:        (bookId, body) => post(`/api/books/${bookId}/chapters/batch-publish`, body),
  batchDeleteChapters: (bookId, chapters) => post(`/api/books/${bookId}/chapters/batch-delete`, { chapters }),
  batchProofread:      (bookId, chapters, isProofread) => post(`/api/books/${bookId}/chapters/batch-proofread`, { chapters, is_proofread: isProofread }),
  batchRequeue:        (bookId, chapters, retranslationReason = null) => post(`/api/books/${bookId}/chapters/batch-requeue`, { chapters, retranslation_reason: retranslationReason }),
  listChapterGenderedEntities: (bookId, num) => get(`/api/books/${bookId}/chapters/${num}/gendered-entities`),
  pronounRepairChapter: (bookId, num, entityId) => post(`/api/books/${bookId}/chapters/${num}/pronoun-repair`, { entity_id: entityId }),
  previewPronounRepair: (bookId, num, entityId) => post(`/api/books/${bookId}/chapters/${num}/pronoun-repair/preview`, { entity_id: entityId }),

  // Genres
  listGenres:    ()              => get('/api/books/genres'),

  // Per-book modules
  getModules:    (bookId)       => get(`/api/books/modules${bookId != null ? `?book_id=${bookId}` : ''}`),
  setModuleSettings: (bookId, moduleId, settings) => put(`/api/books/${bookId}/modules/${moduleId}/settings`, { settings }),
  getModuleTask: (bookId)       => get(`/api/books/${bookId}/module-task`),

  // Prompt templates
  getDefaultPrompt: ()           => get('/api/books/default-prompt'),
  getPrompt:     (bookId)       => get(`/api/books/${bookId}/prompt`),
  setPrompt:     (bookId, body) => put(`/api/books/${bookId}/prompt`, body),
  resetPrompt:   (bookId)       => del(`/api/books/${bookId}/prompt`),

  // Per-book categories
  getBookCategories:   (bookId)       => get(`/api/books/${bookId}/categories`),
  setBookCategories:   (bookId, body) => put(`/api/books/${bookId}/categories`, body),
  resetBookCategories: (bookId)       => del(`/api/books/${bookId}/categories`),
  getCategoryEntityCounts: (bookId)   => get(`/api/books/${bookId}/categories/entity-counts`),

  // All tags used across the library (for autocomplete)
  getAllTags:    ()                   => get('/api/books/tags'),

  // Entities
  glossaryDirectory: () => get('/api/entities/directory'),
  listEntities:   (params = {}) => {
    const q = new URLSearchParams()
    for (const key of ['limit', 'offset', 'origin_min', 'origin_max', 'entity_id', 'noted', 'sort', 'descending', 'facets']) {
      if (params[key] != null) q.set(key, params[key])
    }
    if (params.book_id === 'global' || params.global_only) q.set('global_only', 'true')
    else if (params.book_id != null) {
      for (const id of [params.book_id].flat()) q.append('book_id', id)
      if (params.include_global) q.set('include_global', 'true')
    }
    if (params.category)             q.set('category', params.category)
    if (params.search)               q.set('search',   params.search)
    if (params.origin_chapter != null) q.set('origin_chapter', params.origin_chapter)
    return get(`/api/entities${q.toString() ? '?' + q : ''}`)
  },
  createEntity:     (body)       => post('/api/entities', body),
  updateEntity:     (id, body)   => put(`/api/entities/${id}`, body),
  deleteEntity:     (id)         => del(`/api/entities/${id}`),
  getDuplicates:    (params)     => get('/api/entities/duplicates' + (params ? '?' + new URLSearchParams(params) : '')),
  resolveDuplicate: (body)       => post('/api/entities/resolve-duplicate', body),
  getOriginChapters: (bookId)    => get(`/api/entities/origin-chapters?book_id=${bookId}`),
  getEntityContext: (id)         => get(`/api/entities/${id}/context`),
  getAdvice:        (body)       => post('/api/entities/advice', body),
  propagateChange:  (body)       => post('/api/entities/propagate', body),
  batchEntities:    (body)       => post('/api/entities/batch', body),
  decaseEntity:     (body)       => post('/api/entities/decase', body),
  listNoteRevisions: (params)    => get('/api/entities/note-revisions?' + new URLSearchParams(params)),
  revertNoteRevision: (id)       => post(`/api/entities/note-revisions/${id}/revert`, {}),
  listGenderRevisions: (params)  => get('/api/entities/gender-revisions?' + new URLSearchParams(params)),
  revertGenderRevision: (id)     => post(`/api/entities/gender-revisions/${id}/revert`, {}),

  // Queue
  listQueue:        (bookId)     => get(`/api/queue${bookId != null ? '?book_id=' + bookId : ''}`),
  removeQueueItem:  (id)         => del(`/api/queue/${id}`),
  releaseQueueItem: (id)         => post(`/api/queue/${id}/release`, {}),
  setQueueInstructions: (id, instructions) => put(`/api/queue/${id}/instructions`, { instructions }),
  clearQueue:       (bookId)     => del(`/api/queue${bookId != null ? '?book_id=' + bookId : ''}`),
  addToQueue:       (body)       => post('/api/queue/add', body),
  uploadToQueue:    (formData)   => postForm('/api/queue/upload', formData),
  uploadBatch:      (formData)   => postForm('/api/queue/upload-batch', formData),
  uploadEpub:       (formData)   => postForm('/api/queue/upload-epub', formData),
  uploadFb2:        (formData)   => postForm('/api/queue/upload-fb2', formData),
  uploadJson:       (formData)   => postForm('/api/queue/upload-json', formData),
  processNext:      (body = {})  => post('/api/queue/process-next', body),
  processAllBooks:  (body = {})  => post('/api/queue/process-all', body),
  stopAutoProcess:  (bookId, jobId) => post('/api/queue/stop-auto', { book_id: bookId ?? null, job_id: jobId }),

  // Site info (public, unauthenticated)
  getSiteInfo:      ()           => get('/api/public/site_info'),

  // Grammar / polish (write editor)
  grammarStatus:     ()     => get('/api/grammar/status'),
  grammarCheck:      (body) => post('/api/grammar/check', body),
  grammarPolish:     (body) => post('/api/grammar/polish', body),
  grammarPolishJob:  (id)   => get(`/api/grammar/polish/jobs/${id}`),
  grammarPolishLatest: (bookId, chapterNumber) =>
    get(`/api/grammar/polish/latest?book_id=${bookId}&chapter_number=${chapterNumber}`),
  resolvePolishSuggestion: (id, status) =>
    put(`/api/grammar/polish/suggestions/${id}`, { status }),
  dismissPolishJob:  (id)   => post(`/api/grammar/polish/jobs/${id}/dismiss-open`, {}),
  addDictionaryWord: (body) => post('/api/grammar/dictionary', body),

  // Settings
  getSettings:      ()           => get('/api/settings'),
  updateSettings:   (body)       => put('/api/settings', body),
  listProviders:    ()           => get('/api/settings/providers'),
  setApiKey:        (name, body) => post(`/api/settings/providers/${name}/key`, body),
  testProvider:     (name)       => post(`/api/settings/providers/${name}/test`, {}),
  setTypesafeKey:   (body)       => post('/api/settings/typesafe-key', body),
  testTypesafe:     ()           => post('/api/settings/typesafe-test', {}),
  exportDb:         ()           => get('/api/settings/db/export-json'),

  // Sitemap (admin-only — the public process has no such route, so a crawler
  // can never set off a full catalog walk). refresh=true skips the 5-minute
  // server-side cache; the download that follows a status call reuses it.
  sitemapStatus:    (refresh)    => get(`/api/sitemap/status${refresh ? '?refresh=true' : ''}`),
  sitemapPublish:   ()           => post('/api/sitemap/publish', {}),
  sitemapXml:       ()           => get('/api/sitemap.xml'),
  sitemapZip:       ()           => get('/api/sitemap.zip'),
  getUnits:         ()           => get('/api/settings/units'),
  updateUnits:      (body)       => put('/api/settings/units', body),

  // Activity log
  getActivityLog:    ()  => get('/api/activity-log'),
  clearActivityLog:  ()  => del('/api/activity-log'),

  // API call logs
  listApiCallSessions: ({ bookId, chapterNumber, before } = {}) => {
    const q = new URLSearchParams()
    if (bookId != null) q.set('book_id', bookId)
    if (chapterNumber != null) q.set('chapter_number', chapterNumber)
    if (before != null) q.set('before', before)
    const qs = q.toString()
    return get(`/api/api-calls${qs ? '?' + qs : ''}`)
  },
  getApiCallSession: (sessionId) => get(`/api/api-calls/session/${encodeURIComponent(sessionId)}`),
  getApiCall:      (id)       => get(`/api/api-calls/detail/${id}`),
  updateApiCall:   (id, body) => put(`/api/api-calls/detail/${id}`, body),

  // Dictionary
  dictLine:         (text)       => post('/api/dict/line', { text }),
  dictLookup:       (q)          => get(`/api/dict/lookup?q=${encodeURIComponent(q)}`),
  retranslate:      (body)       => post('/api/dict/retranslate', body),

  // WordPress
  wpGetSettings:    ()               => get('/api/wordpress/settings'),
  wpUpdateSettings: (body)           => put('/api/wordpress/settings', body),
  wpTestConnection: ()               => post('/api/wordpress/test', {}),
  wpBookStatus:     (bookId)         => get(`/api/wordpress/books/${bookId}/status`),
  wpPublish:        (bookId, body)   => post(`/api/wordpress/books/${bookId}/publish`, body),
  wpCancelPublish:  (bookId)         => post(`/api/wordpress/books/${bookId}/cancel`, {}),
  wpPublishChapter: (bookId, num, body = {}) => post(`/api/wordpress/books/${bookId}/chapters/${num}/publish`, body),

  // Footnote candidates (review GUI; "applied" rows were auto-placed by the
  // translation pass, and reject/edit/place act on the chapter's footnotes)
  listFootnoteCandidateBooks: () => get('/api/footnote-candidates/books'),
  listFootnoteCandidates: (bookId, status) =>
    get(`/api/books/${bookId}/footnote-candidates${status ? '?status=' + status : ''}`),
  updateFootnoteCandidate: (id, body) => put(`/api/footnote-candidates/${id}`, body),
  batchFootnoteCandidates: (bookId, ids, status) =>
    post(`/api/books/${bookId}/footnote-candidates/batch`, { ids, status }),
  footnoteContext: id => get(`/api/footnote-candidates/${id}/context`),
  placeFootnoteCandidate: (id) => post(`/api/footnote-candidates/${id}/place`, {}),

  // Recommendations
  listRecommendations: (status) => get(`/api/recommendations${status ? '?status=' + status : ''}`),
  countRecommendations: (status) => get(`/api/recommendations/count${status ? '?status=' + status : ''}`),
  updateRecommendation: (id, body) => put(`/api/recommendations/${id}`, body),
  emailRecommendation: (id, message) => post(`/api/recommendations/${id}/email`, { message }),
  deleteRecommendation: (id) => del(`/api/recommendations/${id}`),
  listReplies: (id) => get(`/api/recommendations/${id}/replies`),
  markRepliesRead: (id) => post(`/api/recommendations/${id}/replies/read`, {}),
  listRecommendationEmails: (id) => get(`/api/recommendations/${id}/emails`),
  countUnreadReplies: () => get('/api/recommendations/replies/unread_count'),
  listUnmatchedReplies: () => get('/api/recommendations/replies/unmatched'),

  // Error reports (reader-submitted translation errors)
  listErrorReports:  (status) => get(`/api/error-reports${status ? '?status=' + status : ''}`),
  countErrorReports: (status) => get(`/api/error-reports/count${status ? '?status=' + status : ''}`),
  updateErrorReport: (id, body) => put(`/api/error-reports/${id}`, body),
  deleteErrorReport: (id) => del(`/api/error-reports/${id}`),
  getErrorReport:    (id) => get(`/api/error-reports/${id}`),
  autofixErrorReport: (id) => post(`/api/error-reports/${id}/autofix`, {}),
  applyErrorReportFix: (id, body) => post(`/api/error-reports/${id}/autofix/apply`, body),

  // Automated scraping (scrape_worker.py owns the lane; these queue work for it)
  scrapeOverview:     () => get('/api/scrape/overview'),
  scrapeCount:        () => get('/api/scrape/count'),
  getBookScrape:      (bookId) => get(`/api/books/${bookId}/scrape`),
  updateBookScrape:   (bookId, body) => put(`/api/books/${bookId}/scrape`, body),
  scrapeCheck:        (bookId, catchup = false) => post(`/api/books/${bookId}/scrape/check`, { catchup }),
  scrapeCheckNow:     (bookId) => post(`/api/books/${bookId}/scrape/check`, { like_daily: true }),
  scrapeLink:         (bookId, index, chapterNumber) => post(`/api/books/${bookId}/scrape/link`, { index, chapter_number: chapterNumber ?? null }),
  scrapeBackfill:     (bookId, fromIndex, toIndex) => post(`/api/books/${bookId}/scrape/backfill`, { from_index: fromIndex, to_index: toIndex ?? null }),
  refreshScrapeSites: () => post('/api/scrape/sites/refresh', {}),
  pauseScraping:      () => post('/api/scrape/pause', {}),
  resumeScraping:     () => post('/api/scrape/resume', {}),
  resolveUnplaced:    (bookId, itemId, action, chapterNumber) =>
    post(`/api/books/${bookId}/scrape/unplaced/${itemId}`, { action, chapter_number: chapterNumber ?? null }),
  // Gap checker + alternate sources (gap_check.py / alt_sources.py)
  getBookGaps:        (bookId) => get(`/api/books/${bookId}/gaps`),
  runGapAudit:        (bookId) => post(`/api/books/${bookId}/gaps/audit`, {}),
  actOnGap:           (bookId, findingId, action) => post(`/api/books/${bookId}/gaps/${findingId}`, { action }),
  replaceAllGaps:     (bookId) => post(`/api/books/${bookId}/gaps/replace-all`, {}),
  getAllGaps:         ({ statuses = 'open,ready', kinds = '' } = {}) =>
                        get(`/api/gaps?statuses=${encodeURIComponent(statuses)}&kinds=${encodeURIComponent(kinds)}`),
  gapsCount:          () => get('/api/gaps/count'),
  getGapRanges:       (bookId) => get(`/api/books/${bookId}/gaps/ranges`),
  fillGapRange:       (bookId, first, last, sourceId) =>
                        post(`/api/books/${bookId}/gaps/fill`, { first, last, source_id: sourceId ?? null }),
  shiftGapRun:        (bookId, first, last) => post(`/api/books/${bookId}/gaps/shift`, { first, last }),
  searchSources:      (bookId) => post(`/api/books/${bookId}/sources/search`, {}),
  addSource:          (bookId, url) => post(`/api/books/${bookId}/sources`, { action: 'confirm', url }),
  actOnSource:        (bookId, sourceId, action) => post(`/api/books/${bookId}/sources/${sourceId}`, { action }),
  cancelScrapeTask:   (taskId) => post(`/api/scrape/tasks/${taskId}/cancel`, {}),
  retryScrapeTask:    (taskId) => post(`/api/scrape/tasks/${taskId}/retry`, {}),
  setScraperToken:    (token) => post('/api/settings/scraper-token', { api_key: token }),
  testScraper:        () => post('/api/settings/scraper-test', {}),

  // NovelUpdates posting (the NU lane runs in scrape_worker.py; these record decisions for it)
  nuOverview:        () => get('/api/nu/overview'),
  nuCount:           () => get('/api/nu/count'),
  nuFindAll:         () => post('/api/nu/find-all', {}),
  nuSync:            () => post('/api/nu/sync', {}),
  nuRefreshVocab:    () => post('/api/nu/vocabulary/refresh', {}),
  nuClearHold:       () => post('/api/nu/hold/clear', {}),
  nuCancelTask:      (taskId) => post(`/api/nu/tasks/${taskId}/cancel`, {}),
  nuRetryTask:       (taskId) => post(`/api/nu/tasks/${taskId}/retry`, {}),
  getBookNu:         (bookId) => get(`/api/books/${bookId}/nu`),
  updateBookNu:      (bookId, body) => put(`/api/books/${bookId}/nu`, body),
  nuSearch:          (bookId) => post(`/api/books/${bookId}/nu/search`, {}),
  nuPick:            (bookId, body) => post(`/api/books/${bookId}/nu/pick`, body),
  nuSaveDraft:       (bookId, draft) => put(`/api/books/${bookId}/nu/draft`, draft),
  nuResetDraft:      (bookId) => post(`/api/books/${bookId}/nu/draft/reset`, {}),
  nuDraftDryRun:     (bookId) => post(`/api/books/${bookId}/nu/draft/dry-run`, {}),
  nuDraftSubmit:     (bookId) => post(`/api/books/${bookId}/nu/draft/submit`, {}),
  nuFirstRelease:    (bookId, chapter, label) => post(`/api/books/${bookId}/nu/first-release`, { chapter, label: label || null }),
  nuResolveRelease:  (bookId, chapter, action) => post(`/api/books/${bookId}/nu/releases/${chapter}/resolve`, { action }),
  nuReleaseDryRun:   (bookId, chapter) => post(`/api/books/${bookId}/nu/releases/${chapter}/dry-run`, {}),
  nuReleaseSearch:   (bookId) => post(`/api/books/${bookId}/nu/release-search`, {}),
  nuAddNames:        (bookId) => post(`/api/books/${bookId}/nu/names`, {}),
  nuPostFirstRelease: (bookId, chapter) => post(`/api/books/${bookId}/nu/first-release/post`, { chapter }),

  // Comments (admin moderation)
  moderators: () => get('/api/comments/moderators'),
  createModerator: body => post('/api/comments/moderators', body),
  changeModerator: (id, body) => put(`/api/comments/moderators/${id}`, body),
  moderateTopic: (id, body) => put(`/api/comments/topics/${id}`, body),
  relocateReply: (id, postId, body) => post(`/api/comments/topics/${id}/relocate/${postId}`, body),
  listComments:    (params = {}) => {
    const q = new URLSearchParams()
    if (params.discussions) q.set('discussions', 'true')
    if (params.status)         q.set('status', params.status)
    if (params.book_id != null)         q.set('book_id', params.book_id)
    if (params.chapter_number != null)  q.set('chapter_number', params.chapter_number)
    if (params.limit != null)  q.set('limit', params.limit)
    if (params.offset != null) q.set('offset', params.offset)
    return get(`/api/comments${q.toString() ? '?' + q : ''}`)
  },
  countCommentsAdmin: (status = 'pending') => get(`/api/comments/count?status=${encodeURIComponent(status)}`),
  getCommentAdmin:    (id)        => get(`/api/comments/${id}`),
  updateCommentAdmin: (id, body)  => put(`/api/comments/${id}`, body),
  deleteCommentAdmin: (id, soft = true) => del(`/api/comments/${id}?soft=${soft ? 'true' : 'false'}`),
  rerunAutomod:       (id)        => post(`/api/comments/${id}/automod-rerun`, {}),

  // Comment bans (uuid/email/ip)
  listCommentBans:  ()      => get('/api/comments/bans/list'),
  createCommentBan: (body)  => post('/api/comments/bans', body),
  removeCommentBan: (id)    => del(`/api/comments/bans/${id}`),

  // Per-book comments toggle
  setBookCommentsEnabled: (bookId, enabled) => put(`/api/comments/book/${bookId}/comments_enabled`, { enabled }),

  // Reader stats
  readerOverview: (duration, bookId) =>
    get('/api/reader-stats/overview?' + new URLSearchParams({duration, ...(bookId ? {book_id: bookId} : {})})),
  getReaderStats: (duration, groupBy = 'ip', bookId) =>
    get('/api/reader-stats?' + new URLSearchParams({duration, group_by:groupBy, ...(bookId ? {book_id: bookId} : {})})),
  getReaderStatsIpInfo: (ips) => post('/api/reader-stats/ip-info', { ips }),

  // Auth
  authStatus:       ()           => get('/api/auth/status'),
  login:            (body)       => post('/api/auth/login', body),
  logout:           ()           => post('/api/auth/logout', {}),
}

// ------------------------------------------------------------------
// Public (unauthenticated) API — the /api/public/* endpoints used by the
// Library / BookDetail / Reader pages. These bypass the 401 session-expiry
// handling in request() (see above): public endpoints legitimately return
// 401 when the public library is toggled off, and that must not kick the
// SPA to the login screen.
// ------------------------------------------------------------------
export const publicApi = {
  listBooks:        (sort)         => get(`/api/public/books${sort ? `?sort=${encodeURIComponent(sort)}` : ''}`),
  // NovelUpdates' genre/tag vocabulary — the Library's filter chips. 404 until
  // the NU lane's first vocabulary fetch.
  getNuTags:        ()             => get('/api/public/nu-tags.json'),
  getBook:          (id)           => get(`/api/public/books/${id}`),
  listChapters:     (bookId)       => get(`/api/public/books/${bookId}/chapters?include_ids=true`),
  getChapter:       (bookId, num)  => get(`/api/public/books/${bookId}/chapters/${num}`),
  getChaptersBatch: (bookId, nums) => get(`/api/public/books/${bookId}/chapters/batch?nums=${nums.join(',')}`),
  // The chapter's glossary — entities the chapter actually mentions, with the
  // note each carried at that point in the book.
  getChapterTerms:  (bookId, num)  => get(`/api/public/books/${bookId}/chapters/${num}/terms`),
  // Fired by the Reader after a dwell, NOT on fetch — prefetched chapters and
  // cache hits must not count as views. See record_chapter_view in public.py.
  recordChapterView: (bookId, num) => post(`/api/public/books/${bookId}/chapters/${num}/view`),
  // A visit to the book page — beaconed by BookDetail, because the book JSON
  // is edge-cached and usually arrives inlined, so no GET reaches us.
  recordBookView:   (bookId)       => post(`/api/public/books/${bookId}/view`),
  searchBook:       (bookId, body) => post(`/api/public/books/${bookId}/search`, body),
  // Is the current AZW3 already in the CDN (fast) or generated on demand (slow)?
  getAzw3Status:    (bookId)       => get(`/api/public/books/${bookId}/azw3/status`),

  // Reader-submitted error reports. `enabled` gates the entry points so the
  // reader doesn't offer a form the server will refuse.
  submitErrorReport: (body) => post('/api/public/error-reports', body),
  getErrorReportsEnabled: () => get('/api/public/error-reports/enabled'),

  // Comment count for a chapter. The optional commenter UUID header lets the
  // API include the caller's own pending comments in the count.
  getChapterCommentCount: (bookId, num, commenterUuid) =>
    request('GET', `/api/public/comments/chapter/${bookId}/${num}/count`, undefined, false,
            commenterUuid ? { 'X-Commenter-UUID': commenterUuid } : undefined),
}
