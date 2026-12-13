import { useState, useEffect, lazy, Suspense } from 'react'
import { api } from '../services/api'
import { isNoCache, setNoCache } from '../services/cacheBust'
import { useTransientFlag } from '../hooks/useTransientFlag'
import { Check, Eye, EyeOff, Loader2, RefreshCw, Download, X, FileJson } from 'lucide-react'
const JsonCodeMirror = lazy(() => import('../components/JsonCodeMirror'))

export default function Settings() {
  const [providers, setProviders] = useState([])
  const [settings, setSettings] = useState(null)
  const [loading, setLoading] = useState(true)
  const [saved, flashSaved] = useTransientFlag(2000)
  const [error, setError] = useState(null)

  useEffect(() => {
    Promise.all([api.listProviders(), api.getSettings()])
      .then(([pd, sd]) => {
        setProviders(pd.providers || [])
        setSettings(sd)
      })
      .catch(e => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  // Refetch providers after a key is saved so has_key / Test-button state
  // updates without a full page reload.
  const refreshProviders = () => {
    api.listProviders()
      .then(pd => setProviders(pd.providers || []))
      .catch(e => setError(e.message))
  }

  const handleSaveSettings = async () => {
    try {
      await api.updateSettings(settings)
      flashSaved()
    } catch (e) {
      setError(e.message)
    }
  }

  const handleExportDb = async () => {
    try {
      const blob = await api.exportDb()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = 'entities.json'; a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(e.message)
    }
  }

  if (loading) return (
    <div className="p-6 flex items-center gap-2 text-slate-400">
      <Loader2 size={14} className="animate-spin" /> Loading…
    </div>
  )

  return (
    <div className="p-6 max-w-3xl mx-auto space-y-8">
      <h1 className="text-lg font-semibold text-slate-200">Settings</h1>

      {error && (
        <div className="card p-3 border-rose-800 bg-rose-950/40 text-rose-400 text-sm flex items-center justify-between">
          {error}
          <button onClick={() => setError(null)}><X size={14} /></button>
        </div>
      )}

      {/* API Providers */}
      <section>
        <h2 className="text-sm font-semibold text-slate-300 mb-3">API Providers</h2>
        <div className="space-y-3">
          {providers.map(p => (
            <ProviderCard key={p.name} provider={p} onKeySaved={refreshProviders} />
          ))}
        </div>
      </section>

      {/* Site Branding */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Site Branding</h2>
          <div className="card p-4 space-y-4">
            <div>
              <label className="label">Site name</label>
              <input
                className="input text-sm"
                value={settings.site_name || ''}
                onChange={e => setSettings(s => ({ ...s, site_name: e.target.value }))}
                placeholder="T9"
              />
              <p className="text-xs text-slate-500 mt-1">Shown in the admin sidebar, login page, and EPUB intro. FastAPI title updates after a service restart.</p>
            </div>
            <div>
              <label className="label">Public site name</label>
              <input
                className="input text-sm"
                value={settings.public_site_name || ''}
                onChange={e => setSettings(s => ({ ...s, public_site_name: e.target.value }))}
                placeholder="Boonnovels"
              />
              <p className="text-xs text-slate-500 mt-1">Shown on the public reader (Library, book pages, RSS feed).</p>
            </div>
            <div>
              <label className="label">Library page title</label>
              <input
                className="input text-sm"
                value={settings.library_title || ''}
                onChange={e => setSettings(s => ({ ...s, library_title: e.target.value }))}
                placeholder={`${settings.public_site_name || 'Boonnovels'} — Translated Web Novels, Free to Read Online`}
              />
              <p className="text-xs text-slate-500 mt-1">The browser/search-result title of the reader&apos;s front page. Blank uses the placeholder. Aim for about 50–60 characters.</p>
            </div>
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                {saved ? <Check size={13} /> : <Check size={13} />}
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Model settings */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Default Models</h2>
          <div className="card p-4 space-y-4">
            <div>
              <label className="label">Translation model</label>
              <input
                className="input font-mono text-sm"
                value={settings.translation_model || ''}
                onChange={e => setSettings(s => ({ ...s, translation_model: e.target.value }))}
                placeholder="e.g. claude:claude-sonnet-4-6"
              />
              <p className="text-xs text-slate-500 mt-1">Format: provider:model-name</p>
            </div>
            <div>
              <label className="label">Advice model</label>
              <input
                className="input font-mono text-sm"
                value={settings.advice_model || ''}
                onChange={e => setSettings(s => ({ ...s, advice_model: e.target.value }))}
                placeholder="e.g. oai:o3-mini"
              />
            </div>
            <div>
              <label className="label">Pronoun repair model</label>
              <input
                className="input font-mono text-sm"
                value={settings.pronoun_repair_model || ''}
                onChange={e => setSettings(s => ({ ...s, pronoun_repair_model: e.target.value }))}
                placeholder="e.g. claude:claude-haiku-4-5"
              />
              <p className="text-xs text-slate-500 mt-1">Small classifier used to fix wrong-gender pronouns after entity gender changes. A fast/cheap model is recommended (default: claude:claude-haiku-4-5).</p>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.debug_mode || false}
                onChange={e => setSettings(s => ({ ...s, debug_mode: e.target.checked }))}
              />
              Debug mode
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.public_library !== false}
                onChange={e => setSettings(s => ({ ...s, public_library: e.target.checked }))}
              />
              Public library
              <span className="text-xs text-slate-500 font-normal">— allow unauthenticated access to the reader and library pages</span>
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.error_reports_enabled !== false}
                onChange={e => setSettings(s => ({ ...s, error_reports_enabled: e.target.checked }))}
              />
              Reader error reports
              <span className="text-xs text-slate-500 font-normal">— let readers report translation errors from the reader and book pages</span>
            </label>
            <div>
              <label className="label">Geoblocked countries</label>
              <input
                className="input font-mono text-sm"
                value={settings.geoblock_countries ?? ''}
                onChange={e => setSettings(s => ({ ...s, geoblock_countries: e.target.value }))}
                placeholder="e.g. CN, RU (blank = off)"
              />
              <p className="text-xs text-slate-500 mt-1">Two-letter ISO country codes, as Cloudflare reports them (<code>T1</code> = Tor). Visitors from these countries see only the message below on the public reader; the admin site is never blocked. Best effort — VPNs get through.</p>
            </div>
            <div>
              <label className="label">Geoblock message</label>
              <textarea
                className="input text-sm"
                rows={2}
                value={settings.geoblock_message ?? ''}
                onChange={e => setSettings(s => ({ ...s, geoblock_message: e.target.value }))}
                placeholder="This site isn't available in your region."
              />
              <p className="text-xs text-slate-500 mt-1">Markdown, one paragraph or heading per line: <code># Heading</code>, <code>[text](mailto:you@example.com)</code>, <code>![alt](/image.png)</code>, <code>*italic*</code>, <code>**bold**</code>. Bare email addresses and URLs link themselves; images the message shows stay loadable for blocked visitors. Placeholders: <code>%contact_email%</code>, <code>%abuse_email%</code>, <code>%site_name%</code>, <code>%site_url%</code>.</p>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.disable_content_cache || false}
                onChange={e => setSettings(s => ({ ...s, disable_content_cache: e.target.checked }))}
              />
              Disable server-side caching of chapter/text content
              <span className="text-xs text-slate-500 font-normal">— readers see chapter corrections immediately; turn off again to restore caching</span>
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.disable_media_cache || false}
                onChange={e => setSettings(s => ({ ...s, disable_media_cache: e.target.checked }))}
              />
              Disable server-side caching of media (covers, illustrations, EPUBs)
              <span className="text-xs text-slate-500 font-normal">— rarely needed; high-byte items that seldom change</span>
            </label>
            <div>
              <label className="label">JSON fix timeout (seconds)</label>
              <input
                className="input text-sm"
                type="number"
                min="0"
                value={settings.json_fix_timeout_seconds ?? 300}
                onChange={e => setSettings(s => ({ ...s, json_fix_timeout_seconds: parseInt(e.target.value || '0', 10) }))}
                placeholder="300"
              />
              <p className="text-xs text-slate-500 mt-1">How long the JSON Fix modal waits for manual input before defaulting to &quot;Retry Chunk&quot; so unattended jobs don&apos;t hang. 0 = wait forever.</p>
            </div>
            <div>
              <label className="label">Max concurrent translations</label>
              <input
                className="input text-sm"
                type="number"
                min="1"
                value={settings.max_concurrent_translations ?? 3}
                onChange={e => setSettings(s => ({ ...s, max_concurrent_translations: parseInt(e.target.value || '1', 10) }))}
                placeholder="3"
              />
              <p className="text-xs text-slate-500 mt-1">How many books may translate at the same time. Chapters within a book always run in order — the entity glossary is built as it goes — but different books share nothing. Raise with care: each extra job is another database connection and another concurrent API stream.</p>
            </div>
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                {saved ? <Check size={13} /> : <Check size={13} />}
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Entity notes */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Entity Notes</h2>
          <div className="card p-4 space-y-4">
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.entity_note_updates !== false}
                onChange={e => setSettings(s => ({ ...s, entity_note_updates: e.target.checked }))}
              />
              Let the translation model revise notes and correct gender on existing entities
              <span className="text-xs text-slate-500 font-normal">— rare by instruction, capped at 5 entities per chapter; every change is revertible from the Entities page</span>
            </label>
          </div>
        </section>
      )}

      {/* Footnote candidates */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Footnote Candidates</h2>
          <div className="card p-4 space-y-4">
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.footnote_inline_scan !== false}
                onChange={e => setSettings(s => ({ ...s, footnote_inline_scan: e.target.checked }))}
              />
              Allow collecting footnote candidates during translation
              <span className="text-xs text-slate-500 font-normal">— which books do this is set per book, in the Footnote Candidate Scanner module; turning this off sends them all back to a separate scan pass</span>
            </label>
          </div>
        </section>
      )}

      {/* Translation safeguards */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Translation Safeguards</h2>
          <div className="card p-4 space-y-4">
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.repetition_guard === true}
                onChange={e => setSettings(s => ({ ...s, repetition_guard: e.target.checked }))}
              />
              Abort a streamed translation that looks like a repetition loop
              <span className="text-xs text-slate-500 font-normal">— built for a DeepSeek generation that looped on a phrase until it hit the output cap. It can only abort a stream, never repair one, so a false positive burns the retry budget and fails the chapter with truncated JSON. Leave off unless a model starts looping.</span>
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.json_auto_repair !== false}
                onChange={e => setSettings(s => ({ ...s, json_auto_repair: e.target.checked }))}
              />
              Repair malformed chunk JSON automatically
              <span className="text-xs text-slate-500 font-normal">— for a response that is complete but not valid JSON (an unescaped quote inside a line is the usual cause). A repair is used only when its text is character-for-character identical to the raw output; anything else goes straight to a retry. A truncated stream is always retried and never repaired, whatever this switch says.</span>
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.chapter_conflict_gap_slide !== false}
                onChange={e => setSettings(s => ({ ...s, chapter_conflict_gap_slide: e.target.checked }))}
              />
              Slide a mislabelled conflicting chapter into place
              <span className="text-xs text-slate-500 font-normal">— two cases, both renumbered without asking. Gap: an incoming chapter claims a number already saved (say 300), 301 is neither saved nor queued, and the next queued chapter is 302, so it becomes 301. Sequence: a new chapter (no retranslation reason) claims an older number (say 290) right after the run saved 297, and 298 is free, so it becomes 298. Runs after Jev triage; a chapter Jev calls an author&apos;s note is never slid, and one sharing most of its lines with the stored chapter (a revised repost) still opens the conflict panel.</span>
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.claude_code_mcp_tools === true}
                onChange={e => setSettings(s => ({ ...s, claude_code_mcp_tools: e.target.checked }))}
              />
              Let CLI translation and advice models use research tools
              <span className="text-xs text-slate-500 font-normal">— read-only T9 MCP tools (glossary, note history, other chapters) for translation and glossary advice. This is the default for books whose &quot;Research tools&quot; module is on Auto; setting a book to On or Off under Modules overrides it. Supported by the claudecode, codex, and agy providers. Every lookup is logged to logs/mcp_usage.log.</span>
            </label>
          </div>
        </section>
      )}

      {/* WordPress */}
      <WordPressSection />

      {/* Email Notifications */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Email Notifications</h2>
          <div className="card p-4 space-y-4">
            <p className="text-xs text-slate-500">
              Used for reply-notification emails. Leave the sender address blank to disable outgoing email.
            </p>
            <div>
              <label className="label">Delivery backend (EMAIL_BACKEND)</label>
              <select
                className="input text-sm"
                value={settings.email_backend || 'ses'}
                onChange={e => setSettings(s => ({ ...s, email_backend: e.target.value }))}
              >
                <option value="ses">Amazon SES</option>
                <option value="postfix">Local Postfix</option>
              </select>
              <p className="text-xs text-slate-500 mt-1">SES credentials (SES_ACCESS_KEY_ID / SES_SECRET_ACCESS_KEY / SES_REGION) are configured in .env. SES falls back to Postfix automatically if unconfigured.</p>
            </div>
            <div>
              <label className="label">Sender address (EMAIL_FROM)</label>
              <input
                className="input text-sm"
                value={settings.email_from || ''}
                onChange={e => setSettings(s => ({ ...s, email_from: e.target.value }))}
                placeholder="editor@yourdomain.com"
              />
              <p className="text-xs text-slate-500 mt-1">Must be a verified SES identity (or a domain Postfix is authorized to send from). Notifications won&apos;t deliver if this is unset.</p>
            </div>
            <div>
              <label className="label">Site base URL (SITE_BASE_URL)</label>
              <input
                className="input text-sm"
                value={settings.site_base_url || ''}
                onChange={e => setSettings(s => ({ ...s, site_base_url: e.target.value }))}
                placeholder="https://reader.yourdomain.com"
              />
              <p className="text-xs text-slate-500 mt-1">Public base URL of the reader site. Used to build absolute links to chapters and unsubscribe endpoints in outgoing emails.</p>
            </div>
            <div>
              <label className="label">Previous reader site (after a domain move)</label>
              <input
                className="input text-sm"
                value={settings.previous_site_url || ''}
                onChange={e => setSettings(s => ({ ...s, previous_site_url: e.target.value }))}
                placeholder="https://reader.olddomain.com"
              />
              <p className="text-xs text-slate-500 mt-1">The reader&apos;s old origin. While set, the Library offers readers with no saved progress a link to bring their reading progress, reader settings and comment name over from that domain (its vhost must proxy <code>/transfer</code> to the public app). Leave blank when no move is in progress.</p>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="label">Public contact address</label>
                <input
                  className="input text-sm"
                  value={settings.contact_email || ''}
                  onChange={e => setSettings(s => ({ ...s, contact_email: e.target.value }))}
                  placeholder="editor@yourdomain.com"
                />
              </div>
              <div>
                <label className="label">Copyright / abuse address</label>
                <input
                  className="input text-sm"
                  value={settings.abuse_email || ''}
                  onChange={e => setSettings(s => ({ ...s, abuse_email: e.target.value }))}
                  placeholder="abuse@yourdomain.com"
                />
              </div>
            </div>
            <p className="text-xs text-slate-500 -mt-2">Shown on the public About page (general questions; DMCA notices and abuse reports). Blank hides that line.</p>
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                <Check size={13} />
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Grammar & Polish (write editor) */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Grammar & Polish</h2>
          <div className="card p-4 space-y-4">
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.grammar_check_enabled || false}
                onChange={e => setSettings(s => ({ ...s, grammar_check_enabled: e.target.checked }))}
              />
              Enable grammar & spell check in the write editor
              <span className="text-xs text-slate-500 font-normal">— needs the local LanguageTool service (deploy/languagetool.service)</span>
            </label>
            <div>
              <label className="label">LanguageTool server URL</label>
              <input
                className="input font-mono text-sm"
                value={settings.languagetool_url || ''}
                onChange={e => setSettings(s => ({ ...s, languagetool_url: e.target.value }))}
                placeholder="http://127.0.0.1:8081"
              />
            </div>
            <div>
              <label className="label">English variant</label>
              <select
                className="input text-sm"
                value={settings.grammar_language || 'en-US'}
                onChange={e => setSettings(s => ({ ...s, grammar_language: e.target.value }))}
              >
                <option value="en-US">American (en-US) — color, realize</option>
                <option value="en-GB">British (en-GB) — colour; accepts both -ise and -ize</option>
                <option value="en-AU">Australian (en-AU) — colour, realise (-ize flagged)</option>
                <option value="en-NZ">New Zealand (en-NZ) — colour, realise (-ize flagged)</option>
                <option value="en-CA">Canadian (en-CA)</option>
                <option value="en-ZA">South African (en-ZA)</option>
              </select>
              <p className="text-xs text-slate-500 mt-1">Controls which spellings the checker flags. For strict -ise (realise/organise) pick Australian or New Zealand — British accepts Oxford -ize too. The polish model follows this choice.</p>
            </div>
            <div>
              <label className="label">Polish model</label>
              <input
                className="input font-mono text-sm"
                value={settings.polish_model || ''}
                onChange={e => setSettings(s => ({ ...s, polish_model: e.target.value }))}
                placeholder="e.g. claude:claude-sonnet-4-6"
              />
              <p className="text-xs text-slate-500 mt-1">Used by the ✦ polish button for the LLM line-editing pass. A strong model (Sonnet/Opus) is worth it here.</p>
            </div>
            <div>
              <label className="label">Error report auto-fix model</label>
              <input
                className="input font-mono text-sm"
                value={settings.error_report_fix_model || ''}
                onChange={e => setSettings(s => ({ ...s, error_report_fix_model: e.target.value }))}
                placeholder="e.g. claudecode:claude-opus-5-5"
              />
              <p className="text-xs text-slate-500 mt-1">Used by Auto-fix on the Error Reports page. It reads the whole chapter (source and translation) and proposes edits and footnotes for you to review — use the strongest model you have.</p>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.error_report_fix_research ?? true}
                onChange={e => setSettings(s => ({ ...s, error_report_fix_research: e.target.checked }))}
              />
              Let auto-fix research the book (claudecode / codex models)
            </label>
            <p className="text-xs text-slate-500 -mt-2">Attaches the read-only research server: the full glossary, earlier chapters, earlier renderings. Lookups never go past the reported chapter. Other providers ignore this.</p>
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                <Check size={13} />
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Comment Moderation */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Comment Moderation</h2>
          <div className="card p-4 space-y-4">
            <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.comment_automod_enabled || false}
                onChange={e => setSettings(s => ({ ...s, comment_automod_enabled: e.target.checked }))}
              />
              Enable AI auto-moderation of new comments
              <span className="text-xs text-slate-500 font-normal">— flags spam / abuse asynchronously after submission</span>
            </label>
            <div>
              <label className="label">Auto-moderation model</label>
              <input
                className="input font-mono text-sm"
                value={settings.comment_automod_model || ''}
                onChange={e => setSettings(s => ({ ...s, comment_automod_model: e.target.value }))}
                placeholder="e.g. claude:claude-haiku-4-5, or jev"
              />
              <p className="text-xs text-slate-500 mt-1">
                A fast/cheap model is recommended since every new comment is scanned.
                <code className="mx-1">jev</code>(or <code>jev:&lt;model&gt;</code>) uses the Jev classifier below instead — much cheaper, needs a TypeSafe key.
                <code className="mx-1">openai:decisions</code>uses OpenAI&apos;s Decisions API the same way, on the OpenAI key.
              </p>
            </div>
            {/^(jev(:|$)|(openai|oai):decisions$)/i.test((settings.comment_automod_model || '').trim()) && (
              <div className="max-w-xs">
                <label className="label">Jev confidence threshold</label>
                <input
                  type="number" min="0.5" max="1" step="0.01"
                  className="input text-sm"
                  value={settings.comment_automod_jev_confidence ?? 0.9}
                  onChange={e => setSettings(s => ({ ...s, comment_automod_jev_confidence: parseFloat(e.target.value) }))}
                />
                <p className="text-xs text-slate-500 mt-1">Below this, the comment stays pending as &quot;unsure&quot; for you to review.</p>
              </div>
            )}
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                <Check size={13} />
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Jev classification */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Jev Classification (TypeSafe / OpenAI Decisions)</h2>
          <div className="card p-4 space-y-4">
            <p className="text-xs text-slate-500">
              Cheap, fast classification — never translation. Used to triage chapter conflicts:
              when one side is confidently nothing but an author&apos;s note or ad and the other is story,
              the conflict resolves itself; otherwise the conflict panel shows Jev&apos;s verdict. Also
              filters unit-converter false positives (&quot;Elder Jin&quot;, &quot;Li Village&quot;): the run&apos;s cleaning
              model, if one is set, only sees the matches Jev is unsure of.
            </p>
            <JevKeyRow
              hasKey={settings.has_typesafe_key}
              openai={/^(openai|oai):/i.test((settings.jev_model || '').trim())}
              hasOpenaiKey={settings.has_openai_key}
              onSaved={() => setSettings(s => ({ ...s, has_typesafe_key: true }))}
            />
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <div>
                <label className="label">Model</label>
                <input
                  className="input font-mono text-sm"
                  value={settings.jev_model || ''}
                  onChange={e => setSettings(s => ({ ...s, jev_model: e.target.value }))}
                  placeholder="jev-latest"
                />
                <p className="text-xs text-slate-500 mt-1">
                  <code>openai:decisions</code> uses OpenAI&apos;s Decisions API (gpt-6-luna) instead.
                </p>
              </div>
              <div>
                <label className="label">Chapter conflicts</label>
                <select
                  className="input text-sm"
                  value={settings.jev_chapter_conflict || 'auto'}
                  onChange={e => setSettings(s => ({ ...s, jev_chapter_conflict: e.target.value }))}
                >
                  <option value="auto">Auto-resolve when confident</option>
                  <option value="suggest">Suggest only (show in panel)</option>
                  <option value="off">Off</option>
                </select>
              </div>
              <div>
                <label className="label">Confidence threshold</label>
                <input
                  type="number" min="0.5" max="1" step="0.01"
                  className="input text-sm"
                  value={settings.jev_conflict_confidence ?? 0.9}
                  onChange={e => setSettings(s => ({ ...s, jev_conflict_confidence: parseFloat(e.target.value) }))}
                />
              </div>
              <div>
                <label className="label">Unit converter filter</label>
                <select
                  className="input text-sm"
                  value={settings.jev_unit_filter === false ? 'off' : 'on'}
                  onChange={e => setSettings(s => ({ ...s, jev_unit_filter: e.target.value === 'on' }))}
                >
                  <option value="on">On</option>
                  <option value="off">Off (cleaning model only)</option>
                </select>
              </div>
              <div>
                <label className="label">Unit filter confidence</label>
                <input
                  type="number" min="0.5" max="1" step="0.01"
                  className="input text-sm"
                  value={settings.jev_unit_confidence ?? 0.9}
                  onChange={e => setSettings(s => ({ ...s, jev_unit_confidence: parseFloat(e.target.value) }))}
                />
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                <Check size={13} />
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Automated scraping */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Scraping</h2>
          <div className="card p-4 space-y-4">
            <p className="text-xs text-slate-500">
              Raw chapters are scraped by the home-server scraper and queued by <code>t9-scraper.service</code>.
              Which books are checked, and whether they auto-translate, is set per book
              (Books → Actions → Source Scraping, or the <a href="/scraping" className="text-indigo-400 hover:text-indigo-300">Scraping</a> page).
            </p>
            <ScraperTokenRow
              hasToken={settings.has_scraper_token}
              onSaved={() => setSettings(s => ({ ...s, has_scraper_token: true }))}
            />
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <div className="sm:col-span-3">
                <label className="label">Scraper URL</label>
                <input
                  className="input font-mono text-sm"
                  value={settings.scraper_url || ''}
                  onChange={e => setSettings(s => ({ ...s, scraper_url: e.target.value }))}
                  placeholder="http://127.0.0.1:8787"
                />
              </div>
              <div className="sm:col-span-3">
                <label className="label">noVNC URL <span className="text-slate-500 font-normal">(fallback — the scraper reports its own with each blocked job)</span></label>
                <input
                  className="input font-mono text-sm"
                  value={settings.scraper_vnc_url || ''}
                  onChange={e => setSettings(s => ({ ...s, scraper_vnc_url: e.target.value }))}
                  placeholder="http://localhost:6080/vnc.html"
                />
              </div>
              <div className="sm:col-span-3">
                <label className="label">
                  Blocked-job callback URL{' '}
                  <span className="text-slate-500 font-normal">
                    (this site&apos;s /api/scraper-notify; SCRAPER_NOTIFY_SECRET — {settings.has_scraper_notify_secret ? 'set' : 'not set'})
                  </span>
                </label>
                <input
                  className="input font-mono text-sm"
                  value={settings.scrape_notify_url || ''}
                  onChange={e => setSettings(s => ({ ...s, scrape_notify_url: e.target.value }))}
                  placeholder="https://t9.example.com/api/scraper-notify"
                />
                <p className="text-xs text-slate-500 mt-1">
                  Each job tells the scraper to POST its “stuck on a Cloudflare challenge” notice here, signed with
                  the shared secret; it shows up red in the activity log. Blank, or no secret in .env, = no callback.
                </p>
              </div>
              <div>
                <label className="label">Browser engine</label>
                <select
                  className="input text-sm"
                  value={settings.scrape_engine || ''}
                  onChange={e => setSettings(s => ({ ...s, scrape_engine: e.target.value }))}
                >
                  <option value="">Scraper default (Patchright)</option>
                  <option value="patchright">Patchright</option>
                  <option value="extension">Chrome extension (xvfb)</option>
                </select>
                <p className="text-xs text-slate-500 mt-1">Sent with every job; switch if one draws fewer Cloudflare challenges.</p>
              </div>
              <div>
                <label className="label">TOC check hours (server time, UTC)</label>
                <input
                  type="text"
                  className="input text-sm"
                  placeholder="5,13,21"
                  value={settings.scrape_sweep_hours ?? '5,13,21'}
                  onChange={e => setSettings(s => ({ ...s, scrape_sweep_hours: e.target.value }))}
                />
                <p className="text-xs text-slate-500 mt-1">Comma-separated hours, 0-23. Every scraped book&apos;s TOC is checked once per slot.</p>
              </div>
              <div>
                <label className="label">Chapters per scrape job</label>
                <input
                  type="number" min="1" max="500"
                  className="input text-sm"
                  value={settings.scrape_chunk_size ?? 50}
                  onChange={e => setSettings(s => ({ ...s, scrape_chunk_size: parseInt(e.target.value, 10) }))}
                />
                <p className="text-xs text-slate-500 mt-1">Long backfills run in chunks of this size, so TOC checks can slip in between.</p>
              </div>
              <div>
                <label className="label">Auto-translate model</label>
                <input
                  className="input font-mono text-sm"
                  value={settings.scrape_translation_model || ''}
                  onChange={e => setSettings(s => ({ ...s, scrape_translation_model: e.target.value }))}
                  placeholder="claudecode:claude-opus-5-5"
                />
                <p className="text-xs text-slate-500 mt-1">What auto-translate starts use, unless a book overrides it in Source Scraping.</p>
              </div>
              <div>
                <label className="label">Default auto-translate gap</label>
                <input
                  type="number" min="0"
                  className="input text-sm"
                  value={settings.scrape_default_gap ?? 10}
                  onChange={e => setSettings(s => ({ ...s, scrape_default_gap: parseInt(e.target.value, 10) }))}
                />
                <p className="text-xs text-slate-500 mt-1">An auto book only starts translating when its newest queued chapter is at most this far ahead of its newest translated one.</p>
              </div>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-300">
              <input
                type="checkbox"
                checked={settings.scrape_enabled !== false}
                onChange={e => setSettings(s => ({ ...s, scrape_enabled: e.target.checked }))}
              />
              Scraping enabled (off pauses the worker for every book)
            </label>
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                <Check size={13} />
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* NovelUpdates posting */}
      {settings && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">NovelUpdates</h2>
          <div className="card p-4 space-y-4">
            <p className="text-xs text-slate-500">
              Newly published chapters are posted to NovelUpdates through the scraper&apos;s logged-in browser, by the
              NU lane in <code>t9-scraper.service</code>. Which books post, and from which chapter, is set per book
              (Books → Actions → NovelUpdates, or the <a href="/novelupdates" className="text-indigo-400 hover:text-indigo-300">NovelUpdates</a> page).
              The NU login itself lives on the scraper.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
              {[
                ['nu_release_spacing_seconds', 'Seconds between releases', 60, 'Pause between two posts to one series.'],
                ['nu_approval_wait_hours', 'Approval wait (hours)', 20, 'After a first release, start checking our group page this much later.'],
                ['nu_group_sync_hours', 'Group sync every (hours)', 4, 'How often to re-read the group page while a series awaits approval.'],
                ['nu_approval_timeout_hours', 'Approval alert after (hours)', 72, 'Alert when a series still isn’t approved this long after its first release.'],
                ['nu_batch_size', 'Releases per job', 50, 'An active series’ due chapters go out as one batch job of up to this many (max 50); other books’ jobs interleave between batches.'],
              ].map(([key, label, dflt, help]) => (
                <div key={key}>
                  <label className="label">{label}</label>
                  <input
                    type="number" min="0"
                    className="input text-sm"
                    value={settings[key] ?? dflt}
                    onChange={e => setSettings(s => ({ ...s, [key]: parseInt(e.target.value, 10) }))}
                  />
                  <p className="text-xs text-slate-500 mt-1">{help}</p>
                </div>
              ))}
            </div>
            <div>
              <p className="text-xs text-slate-400 mb-2">
                <strong className="text-slate-300">Backlog rate limit.</strong> NovelUpdates approves new chapters by itself
                but sends old ones to its manual queue, so old chapters (outside the book feed&apos;s newest N) are capped;
                new chapters are never held back.
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-5 gap-4">
                {[
                  ['nu_backlog_limit', 'Per book', 150, 'Backlog releases per book per window. 0 = no limit.'],
                  ['nu_backlog_window_hours', 'Window (hours)', 8, 'Rolling window for both limits.'],
                  ['nu_backlog_limit_all', 'All books', 0, 'Across every book per window. 0 = no limit.'],
                  ['nu_feed_window_book', 'Book feed size', 100, 'Chapters NU sees in a book’s feed; anything older is backlog.'],
                  ['nu_feed_window_site', 'Site feed size', 0, 'Also require a place in the site-wide feed’s newest N. 0 = ignore it.'],
                ].map(([key, label, dflt, help]) => (
                  <div key={key}>
                    <label className="label">{label}</label>
                    <input
                      type="number" min="0"
                      className="input text-sm"
                      value={settings[key] ?? dflt}
                      onChange={e => setSettings(s => ({ ...s, [key]: parseInt(e.target.value, 10) }))}
                    />
                    <p className="text-xs text-slate-500 mt-1">{help}</p>
                  </div>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="label">Alert email</label>
                <input
                  type="email"
                  className="input text-sm"
                  placeholder={settings.email_from || 'editor@…'}
                  value={settings.nu_alert_email ?? ''}
                  onChange={e => setSettings(s => ({ ...s, nu_alert_email: e.target.value }))}
                />
                <p className="text-xs text-slate-500 mt-1">Where “check NU”, refusals and overdue approvals are emailed. Blank = the address mail is sent from.</p>
              </div>
              <div>
                <label className="label">ntfy topic URL</label>
                <input
                  className="input text-sm"
                  placeholder="https://ntfy.sh/your-topic"
                  value={settings.nu_ntfy_url ?? ''}
                  onChange={e => setSettings(s => ({ ...s, nu_ntfy_url: e.target.value }))}
                />
                <p className="text-xs text-slate-500 mt-1">
                  The same alerts as a push. Blank = none. A token, if the topic needs one, goes in <code>.env</code> as
                  NU_NTFY_TOKEN{settings.has_nu_ntfy_token ? ' (set)' : ''}.
                </p>
              </div>
            </div>
            <div>
              <label className="label">NovelUpdates Forum (NUF) username</label>
              <input
                className="input text-sm max-w-xs"
                placeholder="Shown on the public About page"
                value={settings.nu_forum_username ?? ''}
                onChange={e => setSettings(s => ({ ...s, nu_forum_username: e.target.value }))}
              />
              <p className="text-xs text-slate-500 mt-1">
                NovelUpdates verifies a translation group by a &ldquo;NUF username: …&rdquo; line on its site; the About
                page shows one when this is set, and nothing when it&apos;s blank.
              </p>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-300">
              <input
                type="checkbox"
                checked={!!settings.nu_enabled}
                onChange={e => setSettings(s => ({ ...s, nu_enabled: e.target.checked }))}
              />
              NovelUpdates posting enabled (off stops the NU lane for every book)
            </label>
            <div className="flex items-center gap-2">
              <button className="btn-primary flex items-center gap-1.5" onClick={handleSaveSettings}>
                <Check size={13} />
                {saved ? 'Saved!' : 'Save Settings'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Unit Conversions */}
      <UnitsSection />

      {/* Developer */}
      <DeveloperSection />

      {/* Sitemap */}
      <SitemapSection />

      {/* Database */}
      <section>
        <h2 className="text-sm font-semibold text-slate-300 mb-3">Database</h2>
        <div className="card p-4">
          <p className="text-sm text-slate-400 mb-3">Export all entities as JSON for backup or migration.</p>
          <button className="btn-secondary flex items-center gap-1.5" onClick={handleExportDb}>
            <Download size={13} /> Export entities.json
          </button>
        </div>
      </section>
    </div>
  )
}



function ScraperTokenRow({ hasToken, onSaved }) {
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(null)   // 'save' | 'test'
  const [result, setResult] = useState(null)   // { ok, text }

  const save = async () => {
    setBusy('save'); setResult(null)
    try {
      await api.setScraperToken(token)
      setToken('')
      onSaved()
      setResult({ ok: true, text: 'Token saved to .env' })
    } catch (e) {
      setResult({ ok: false, text: e.message })
    } finally { setBusy(null) }
  }

  // Tests the *saved* URL and token.
  const test = async () => {
    setBusy('test'); setResult(null)
    try {
      const r = await api.testScraper()
      const h = r.response || {}
      setResult({ ok: true, text: `Reachable${h.engine ? ` — engine ${h.engine}` : ''}` })
    } catch (e) {
      setResult({ ok: false, text: e.message })
    } finally { setBusy(null) }
  }

  return (
    <div>
      <label className="label">
        Scraper token <span className="text-slate-500 font-normal">(SCRAPER_TOKEN — {hasToken ? 'set' : 'not set'})</span>
      </label>
      <div className="flex items-center gap-2">
        <input
          type="password"
          className="input font-mono text-sm flex-1"
          value={token}
          onChange={e => setToken(e.target.value)}
          placeholder={hasToken ? '••••••••  (enter a new token to replace)' : 'SCRAPER_TOKEN'}
        />
        <button className="btn-secondary" disabled={!token.trim() || busy} onClick={save}>
          {busy === 'save' ? 'Saving…' : 'Save token'}
        </button>
        <button className="btn-secondary" disabled={!hasToken || busy} onClick={test}>
          {busy === 'test' ? 'Testing…' : 'Test'}
        </button>
      </div>
      {result && (
        <p className={`text-xs mt-1 ${result.ok ? 'text-emerald-400' : 'text-red-400'}`}>{result.text}</p>
      )}
    </div>
  )
}

function JevKeyRow({ hasKey, openai, hasOpenaiKey, onSaved }) {
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(null)   // 'save' | 'test'
  const [result, setResult] = useState(null)   // { ok, text }

  const save = async () => {
    setBusy('save'); setResult(null)
    try {
      await api.setTypesafeKey({ api_key: key })
      setKey('')
      onSaved()
      setResult({ ok: true, text: 'Key saved to .env' })
    } catch (e) {
      setResult({ ok: false, text: e.message })
    } finally { setBusy(null) }
  }

  const test = async () => {
    setBusy('test'); setResult(null)
    try {
      const r = await api.testTypesafe()
      setResult({ ok: true, text: r.response })
    } catch (e) {
      setResult({ ok: false, text: e.message })
    } finally { setBusy(null) }
  }

  // On the OpenAI backend the key is the OpenAI provider card's OPENAI_KEY;
  // Test runs against the *saved* model, so save settings before testing.
  if (openai) {
    return (
      <div>
        <label className="label">
          API key <span className="text-slate-500 font-normal">(OPENAI_KEY, set on the OpenAI provider card — {hasOpenaiKey ? 'set' : 'not set'})</span>
        </label>
        <div className="flex items-center gap-2">
          <button className="btn-secondary" disabled={!hasOpenaiKey || busy} onClick={test}>
            {busy === 'test' ? 'Testing…' : 'Test'}
          </button>
          <span className="text-xs text-slate-500">Tests the saved model — save settings first.</span>
        </div>
        {result && (
          <p className={`text-xs mt-1 ${result.ok ? 'text-emerald-400' : 'text-red-400'}`}>{result.text}</p>
        )}
      </div>
    )
  }

  return (
    <div>
      <label className="label">
        API key <span className="text-slate-500 font-normal">(TYPESAFE_KEY — {hasKey ? 'set' : 'not set'})</span>
      </label>
      <div className="flex items-center gap-2">
        <input
          type="password"
          className="input font-mono text-sm flex-1"
          value={key}
          onChange={e => setKey(e.target.value)}
          placeholder={hasKey ? '••••••••  (enter a new key to replace)' : 'TYPESAFE_KEY'}
        />
        <button className="btn-secondary" disabled={!key.trim() || busy} onClick={save}>
          {busy === 'save' ? 'Saving…' : 'Save key'}
        </button>
        <button className="btn-secondary" disabled={!hasKey || busy} onClick={test}>
          {busy === 'test' ? 'Testing…' : 'Test'}
        </button>
      </div>
      {result && (
        <p className={`text-xs mt-1 ${result.ok ? 'text-emerald-400' : 'text-red-400'}`}>{result.text}</p>
      )}
    </div>
  )
}


function SitemapSection() {
  // The sitemap is a static file on disk (SITEMAP_DIR), rebuilt by cron and
  // served straight from /sitemap.xml — nothing here is on the crawl path.
  // This card reports what is currently published and can force a rebuild.
  const [status, setStatus] = useState(null)
  const [busy, setBusy] = useState(null)   // 'check' | 'publish' | 'download'
  const [error, setError] = useState(null)
  const [published, flashPublished] = useTransientFlag(3000)

  const check = async (refresh = true) => {
    setBusy('check'); setError(null)
    try {
      setStatus(await api.sitemapStatus(refresh))
    } catch (e) {
      setError(e.message); setStatus(null)
    } finally {
      setBusy(null)
    }
  }

  const publish = async () => {
    setBusy('publish'); setError(null)
    try {
      const res = await api.sitemapPublish()
      setStatus(s => (s ? { ...s, published: res.published, url_count: res.url_count } : s))
      flashPublished()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(null)
    }
  }

  const download = async (kind) => {
    setBusy('download'); setError(null)
    try {
      const blob = kind === 'zip' ? await api.sitemapZip() : await api.sitemapXml()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = kind === 'zip' ? 'sitemap.zip' : 'sitemap.xml'; a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(null)
    }
  }

  const size = (n) => n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.round(n / 1024)} KB`
  const when = (epochSeconds) => epochSeconds ? new Date(epochSeconds * 1000).toLocaleString() : null
  const pub = status?.published

  return (
    <section>
      <h2 className="text-sm font-semibold text-slate-300 mb-3">Sitemap</h2>
      <div className="card p-4 space-y-3">
        <p className="text-sm text-slate-400">
          Google-compliant XML sitemap of the public reader — the library, every public
          book page, and every published chapter. A cron job rebuilds it twice a day and
          the public site serves the file straight from disk; generating one walks every
          chapter row, so no crawler ever triggers a build.
        </p>
        <p className="text-xs text-slate-500">
          URLs are built from <code className="text-slate-400">SITE_BASE_URL</code> (.env).
          Drafts and not-yet-due scheduled chapters are left out, so nothing is advertised
          before a reader can open it.
        </p>

        {error && <div className="text-sm text-rose-400">{error}</div>}

        {status && (
          <div className="text-sm text-slate-300 space-y-1">
            <div>
              <span className="text-slate-500">Published:</span>{' '}
              {pub?.exists ? (
                <>
                  {pub.url
                    ? <a className="text-sky-400 hover:underline" href={pub.url} target="_blank" rel="noreferrer">{pub.url}</a>
                    : <code className="text-slate-300">sitemap.xml</code>}
                  <span className="text-slate-500"> — rebuilt {when(pub.modified_at)}</span>
                </>
              ) : (
                <span className="text-amber-400">nothing on disk yet — publish once to create it</span>
              )}
            </div>
            <div>
              <span className="text-slate-500">URLs now:</span> {status.url_count.toLocaleString()}
              {' · '}
              <span className="text-slate-500">Size:</span> {size(status.total_bytes)}
              {' · '}
              <span className="text-slate-500">Files:</span> {status.files.length}
            </div>
            {status.index && (
              <div className="text-xs text-slate-400">
                <code className="text-slate-300">sitemap.xml</code> is a sitemap index over{' '}
                {status.files.length - 1} child file{status.files.length - 1 === 1 ? '' : 's'} (
                {status.files.slice(1).map(f => f.name).join(', ')}) — submit only{' '}
                <code className="text-slate-300">sitemap.xml</code> in Google Search Console.
              </div>
            )}
          </div>
        )}

        <div className="flex items-center gap-2 flex-wrap">
          <button className="btn-secondary flex items-center gap-1.5" onClick={() => check(true)} disabled={!!busy}>
            {busy === 'check' ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
            {status ? 'Recheck' : 'Check'}
          </button>
          <button className="btn-primary flex items-center gap-1.5" onClick={publish} disabled={!!busy}>
            {busy === 'publish' ? <Loader2 size={13} className="animate-spin" />
              : published ? <Check size={13} /> : <RefreshCw size={13} />}
            {published ? 'Published!' : 'Rebuild & publish now'}
          </button>
          <button className="btn-secondary flex items-center gap-1.5" onClick={() => download('xml')} disabled={!!busy}>
            <Download size={13} /> sitemap.xml
          </button>
          {status?.index && (
            <button className="btn-secondary flex items-center gap-1.5" onClick={() => download('zip')} disabled={!!busy}>
              <Download size={13} /> sitemap.zip ({status.files.length} files)
            </button>
          )}
        </div>
        <p className="text-xs text-slate-500">
          Building walks every chapter row — expect a few seconds on a large catalog.
        </p>
      </div>
    </section>
  )
}

function DeveloperSection() {
  // Frontend-only, localStorage-backed toggle — applies instantly (no service
  // restart) and only to this browser. See services/cacheBust.js.
  const [noCache, setNoCacheState] = useState(isNoCache())

  const toggle = (on) => {
    setNoCache(on)
    setNoCacheState(on)
  }

  return (
    <section>
      <h2 className="text-sm font-semibold text-slate-300 mb-3">Developer</h2>
      <div className="card p-4 space-y-4">
        <label className="flex items-center gap-2 text-sm text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={noCache}
            onChange={e => toggle(e.target.checked)}
          />
          Disable caching of API calls &amp; assets
          <span className="text-xs text-slate-500 font-normal">— see book/chapter/cover edits immediately</span>
        </label>
        <p className="text-xs text-slate-500">
          Sends every API request with <code className="text-slate-400">cache: no-store</code> and busts cover /
          illustration image URLs so the browser refetches them on reload. This setting lives in your browser only
          (not the server) and takes effect immediately — leave it off in normal use to keep things snappy.
        </p>
      </div>
    </section>
  )
}

function UnitsSection() {
  const [open, setOpen] = useState(false)
  const [content, setContent] = useState('')
  const [original, setOriginal] = useState('')
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saved, flashSaved] = useTransientFlag(2000)
  const [error, setError] = useState(null)
  const [validationError, setValidationError] = useState('')

  const load = async () => {
    setLoading(true); setError(null)
    try {
      const res = await api.getUnits()
      // Pretty-print for editing
      const pretty = JSON.stringify(JSON.parse(res.content), null, 2)
      setContent(pretty)
      setOriginal(pretty)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  const handleOpen = () => {
    setOpen(true)
    load()
  }

  // Validate on every edit
  useEffect(() => {
    if (!open) return
    try {
      JSON.parse(content)
      setValidationError('')
    } catch (e) {
      setValidationError(e.message)
    }
  }, [content, open])

  const handleSave = async () => {
    setSaving(true); setError(null)
    try {
      await api.updateUnits({ content })
      setOriginal(content)
      flashSaved()
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  const dirty = content !== original

  return (
    <section>
      <h2 className="text-sm font-semibold text-slate-300 mb-3">Unit Conversions</h2>
      <div className="card p-4">
        {!open ? (
          <>
            <p className="text-sm text-slate-400 mb-3">
              Configure how Chinese measurement units are converted in translated text.
            </p>
            <button className="btn-secondary flex items-center gap-1.5" onClick={handleOpen}>
              <FileJson size={13} /> Edit units.json
            </button>
          </>
        ) : (
          <div className="space-y-3">
            <p className="text-xs text-slate-500">
              Each entry maps a unit name to its metric value, unit type, and action (<code className="text-slate-400">annotate</code> adds a parenthetical, <code className="text-slate-400">replace</code> substitutes it). Optional <code className="text-slate-400">numeral</code>: <code className="text-slate-400">arabic</code> (default) or <code className="text-slate-400">english</code> for word numerals.
            </p>
            {loading ? (
              <div className="flex items-center gap-2 text-slate-400 text-sm py-4">
                <Loader2 size={14} className="animate-spin" /> Loading...
              </div>
            ) : (
              <>
                <div className="rounded-lg overflow-hidden border border-slate-700">
                  <Suspense fallback={<div className="p-4 text-slate-400 text-sm">Loading editor…</div>}>
                    <JsonCodeMirror
                      value={content}
                      onChange={(val) => setContent(val)}
                      minHeight="200px"
                      maxHeight="450px"
                    />
                  </Suspense>
                </div>
                {validationError && (
                  <div className="flex items-center gap-2 text-xs">
                    <X size={14} className="text-rose-400" />
                    <span className="text-rose-400">{validationError}</span>
                  </div>
                )}
                {error && <p className="text-rose-400 text-xs">{error}</p>}
                <div className="flex items-center gap-2">
                  <button
                    className="btn-primary flex items-center gap-1.5"
                    onClick={handleSave}
                    disabled={saving || !dirty || !!validationError}
                  >
                    {saving ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />}
                    {saved ? 'Saved!' : 'Save'}
                  </button>
                  <button className="btn-secondary" onClick={() => setOpen(false)}>Close</button>
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </section>
  )
}

function ProviderCard({ provider, onKeySaved }) {
  const [key, setKey] = useState('')
  const [showKey, setShowKey] = useState(false)
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testResult, setTestResult] = useState(null)
  const [error, setError] = useState(null)

  const handleSaveKey = async () => {
    if (!key.trim()) return
    setSaving(true); setError(null)
    try {
      await api.setApiKey(provider.name, { api_key: key })
      setKey('')
      if (onKeySaved) onKeySaved()
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  const handleTest = async () => {
    setTesting(true); setTestResult(null); setError(null)
    try {
      const r = await api.testProvider(provider.name)
      setTestResult({ ok: true, msg: r.response })
    } catch (e) {
      setTestResult({ ok: false, msg: e.message })
    } finally {
      setTesting(false)
    }
  }

  const cliAuth = !provider.api_key_env

  return (
    <div className="card p-4 space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="font-medium text-slate-200 capitalize">{provider.name}</span>
          <span className={cliAuth || provider.has_key ? 'badge-emerald' : 'badge-slate'}>
            {cliAuth ? 'CLI auth' : provider.has_key ? 'Key set' : 'No key'}
          </span>
        </div>
        <button
          className="btn-secondary text-xs flex items-center gap-1"
          onClick={handleTest}
          disabled={testing || (!cliAuth && !provider.has_key)}
        >
          {testing ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />}
          Test
        </button>
      </div>

      <div className="text-xs text-slate-500">
        Default: <span className="font-mono text-slate-400">{provider.default_model}</span>
        {provider.api_key_env && <>{' · '}{provider.api_key_env}</>}
      </div>

      {testResult && (
        <div className={`text-xs rounded px-2 py-1 ${testResult.ok ? 'bg-emerald-950 text-emerald-300' : 'bg-rose-950 text-rose-300'}`}>
          {testResult.ok ? `OK: ${testResult.msg}` : `Failed: ${testResult.msg}`}
        </div>
      )}

      {!cliAuth && (
        <div className="flex gap-2">
          <div className="relative flex-1">
            <input
              type={showKey ? 'text' : 'password'}
              className="input pr-8 text-sm font-mono"
              placeholder={`Enter ${provider.api_key_env}…`}
              value={key}
              onChange={e => setKey(e.target.value)}
            />
            <button
              className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              onClick={() => setShowKey(v => !v)}
            >
              {showKey ? <EyeOff size={13} /> : <Eye size={13} />}
            </button>
          </div>
          <button
            className="btn-secondary flex items-center gap-1 shrink-0"
            onClick={handleSaveKey}
            disabled={saving || !key.trim()}
          >
            {saving ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
            Set
          </button>
        </div>
      )}

      {error && <p className="text-rose-400 text-xs">{error}</p>}
    </div>
  )
}

function WordPressSection() {
  const [wp, setWp] = useState({ wp_url: '', wp_username: '', wp_app_password: '' })
  const [showPw, setShowPw] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState(null)
  const [error, setError] = useState(null)
  const [saved, flashSaved] = useTransientFlag(2000)

  useEffect(() => {
    api.wpGetSettings()
      .then(d => {
        setWp({ wp_url: d.wp_url || '', wp_username: d.wp_username || '', wp_app_password: '' })
        setLoaded(true)
      })
      .catch(e => setError(e.message))
  }, [])

  const handleSave = async () => {
    setSaving(true); setError(null)
    try {
      const body = { wp_url: wp.wp_url, wp_username: wp.wp_username }
      if (wp.wp_app_password) body.wp_app_password = wp.wp_app_password
      await api.wpUpdateSettings(body)
      flashSaved()
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  const handleTest = async () => {
    setTesting(true); setTestResult(null); setError(null)
    try {
      const r = await api.wpTestConnection()
      setTestResult({ ok: true, msg: `Connected to "${r.site_name}"` })
    } catch (e) {
      setTestResult({ ok: false, msg: e.message })
    } finally {
      setTesting(false)
    }
  }

  if (!loaded) return null

  return (
    <section>
      <h2 className="text-sm font-semibold text-slate-300 mb-3">WordPress / Fictioneer</h2>
      <div className="card p-4 space-y-3">
        <p className="text-xs text-slate-500">
          Connect to a WordPress site with the Fictioneer theme to publish books and chapters.
          Use an <a href="https://make.wordpress.org/core/2020/11/05/application-passwords-integration-guide/" target="_blank" rel="noopener noreferrer" className="text-blue-400 hover:underline">Application Password</a> for authentication.
        </p>
        <div>
          <label className="label">WordPress Site URL</label>
          <input
            className="input text-sm"
            value={wp.wp_url}
            onChange={e => setWp(s => ({ ...s, wp_url: e.target.value }))}
            placeholder="https://your-site.com"
          />
        </div>
        <div>
          <label className="label">Username</label>
          <input
            className="input text-sm"
            value={wp.wp_username}
            onChange={e => setWp(s => ({ ...s, wp_username: e.target.value }))}
            placeholder="admin"
          />
        </div>
        <div>
          <label className="label">Application Password</label>
          <div className="relative">
            <input
              type={showPw ? 'text' : 'password'}
              className="input pr-8 text-sm font-mono"
              value={wp.wp_app_password}
              onChange={e => setWp(s => ({ ...s, wp_app_password: e.target.value }))}
              placeholder="xxxx xxxx xxxx xxxx xxxx xxxx"
            />
            <button
              className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              onClick={() => setShowPw(v => !v)}
            >
              {showPw ? <EyeOff size={13} /> : <Eye size={13} />}
            </button>
          </div>
        </div>

        {testResult && (
          <div className={`text-xs rounded px-2 py-1 ${testResult.ok ? 'bg-emerald-950 text-emerald-300' : 'bg-rose-950 text-rose-300'}`}>
            {testResult.ok ? testResult.msg : `Failed: ${testResult.msg}`}
          </div>
        )}

        {error && <p className="text-rose-400 text-xs">{error}</p>}

        <div className="flex items-center gap-2">
          <button className="btn-primary flex items-center gap-1.5" onClick={handleSave} disabled={saving}>
            {saving ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />}
            {saved ? 'Saved!' : 'Save'}
          </button>
          <button
            className="btn-secondary flex items-center gap-1"
            onClick={handleTest}
            disabled={testing}
          >
            {testing ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />}
            Test Connection
          </button>
        </div>
      </div>
    </section>
  )
}
