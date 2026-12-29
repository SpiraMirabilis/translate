import ModelField from '../components/ModelField'
import { ManageHarnesses } from '../components/HarnessDialog'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { BookOpen, Check, Download, Eye, EyeOff, Globe, Languages, Loader2, Plug, RefreshCw, Search, Server, X } from 'lucide-react'
import { api } from '../services/api'
import { isNoCache, setNoCache } from '../services/cacheBust'
import { useTransientFlag } from '../hooks/useTransientFlag'
import UnitSettings from './UnitSettings'
import './Settings.css'

const groups = [
  ['Site', Globe, [
    ['branding', 'Branding', 'site name library title contact email abuse copyright'],
    ['access', 'Reader access', 'public library error reports geoblock countries message'],
    ['email', 'Email & domains', 'notifications sender SES Postfix base URL previous transfer'],
    ['comments', 'Comments', 'moderation spam abuse Jev confidence'],
  ]],
  ['Translation', Languages, [
    ['models', 'Default models', 'pronoun repair advice concurrent jobs JSON timeout reasoning effort'],
    ['rules', 'Safeguards & tools', 'entity notes gender footnotes repetition JSON repair conflict research MCP'],
    ['grammar', 'Grammar & polish', 'LanguageTool spelling English error report auto-fix research editor'],
    ['jev', 'Jev classification', 'TypeSafe OpenAI Decisions key conflicts unit filter confidence'],
    ['units', 'Unit conversions', 'measurements units.json metric'],
  ]],
  ['Integrations', Plug, [
    ['providers', 'API providers', 'keys credentials CLI auth test'],
    ['scraping', 'Scraping', 'token scraper noVNC browser callback TOC hours auto-translate'],
    ['novelupdates', 'NovelUpdates', 'posting releases approval backlog ntfy alerts forum'],
    ['wordpress', 'WordPress', 'Fictioneer password'],
  ]],
  ['System', Server, [
    ['developer', 'Developer', 'debug cache caching media content'],
    ['sitemap', 'Sitemap', 'publish XML Google'],
    ['database', 'Database', 'export entities backup JSON'],
  ]],
]

function SettingsNav({ active, drafts, providers }) {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const group = groups.find(([, , pages]) => pages.some(([id]) => id === active))
  const results = groups.flatMap(([, , pages]) => pages).filter(([id, title, tags]) =>
    [title, tags, id === 'providers' ? providers.map(p => p.name).join(' ') : '']
      .join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  const link = ([id, title]) => (
    <Link key={id} to={'?section=' + id} aria-current={id === active ? 'page' : undefined}
      onClick={() => setQuery('')}>
      {title}{drafts[id] && <span aria-label="Unsaved changes" className="text-amber-300"> •</span>}
    </Link>
  )

  return (
    <header>
      <div className="flex items-center justify-between gap-4 mb-5">
        <h1 className="shrink-0 text-2xl font-semibold tracking-tight">Settings</h1>
        <div className="relative min-w-0 w-64" onBlur={e => {
          if (!e.currentTarget.contains(e.relatedTarget)) setQuery('')
        }} onKeyDown={e => { if (e.key === 'Escape') setQuery('') }}>
          <Search size={16} className="absolute left-3 top-3 text-slate-400" />
          <input aria-label="Find settings" placeholder="Find settings" className="input pl-9"
            type="search" value={query} onChange={e => setQuery(e.target.value)} />
          {query.trim() && <div className="settings-results card">
            {results.length ? results.map(link) : <p className="p-2">No matching sections</p>}
          </div>}
        </div>
      </div>
      <nav aria-label="Settings categories" className="settings-groups">
        {groups.map(([title, Icon, pages]) => (
          <Link key={title} to={'?section=' + pages[0][0]} aria-current={title === group[0] ? 'true' : undefined}>
            <Icon size={17} />{title}
            {pages.some(([id]) => drafts[id]) && <span className="text-amber-300">•</span>}
          </Link>
        ))}
      </nav>
      <nav aria-label="Settings sections" className="settings-sections">{group[2].map(link)}</nav>
      <select className="input mt-3 sm:hidden" aria-label="Settings section" value={active}
        onChange={e => navigate('?section=' + e.target.value)}>
        {groups.map(([title, , pages]) => (
          <optgroup key={title} label={title}>
            {pages.map(([id, label]) => (
              <option key={id} value={id}>{label}{drafts[id] ? ' •' : ''}</option>
            ))}
          </optgroup>
        ))}
      </select>
    </header>
  )
}

function BrandingPreview({ settings }) {
  const name = settings.public_site_name || 'Boonnovels'
  return (
    <div className="brand-preview">
      <svg viewBox="0 0 400 130" aria-hidden="true">
        <circle cx="282" cy="58" r="39" fill="#ffe2bb" />
        <path fill="#998fdc" d="M0 130L97 75 146 89 221 50 285 92 364 42 400 72V130Z"/>
        <path fill="#625fae" d="M0 130L127 90 149 94 192 74 260 105 315 69 339 77 400 47V130Z"/>
        <path fill="#373e82" d="M0 130L76 93 153 109 204 95 256 114 350 70 400 87V130Z"/>
        <path fill="#222954" d="M0 130L129 110 209 125 296 103 326 108 400 76V130Z"/>
      </svg>
      <div className="relative">
        <span className="desk-label text-indigo-200">Public library</span>
        <div className="flex items-center gap-2 my-1 text-xl font-semibold"><BookOpen size={21} className="shrink-0"/>{name}</div>
        <p className="text-sm text-indigo-100">{settings.library_title || name + ' — Translated Web Novels, Free to Read Online'}</p>
      </div>
    </div>
  )
}

export default function Settings() {
  const [params] = useSearchParams()
  const active = groups.flatMap(([, , pages]) => pages).find(([id]) => id === params.get('section'))?.[0] || 'branding'
  const [providers, setProviders] = useState([])
  const [original, setOriginal] = useState(null)
  const [drafts, setDrafts] = useState({})
  const [saving, setSaving] = useState(null)
  const [saved, flashSaved, clearSaved] = useTransientFlag(2000)
  const [error, setError] = useState(null)
  const [visited, setVisited] = useState({})
  const Panel = panels[active]

  useEffect(() => {
    api.getSettings().then(setOriginal).catch(e => setError(e.message))
    refreshProviders()
  }, [])

  useEffect(() => {
    setVisited(previous => ({ ...previous, [active]: true }))
    document.querySelector('.admin-shell main')?.scrollTo(0, 0)
  }, [active])

  function refreshProviders() {
    api.listProviders().then(pd => setProviders(pd.providers || [])).catch(e => setError(e.message))
  }

  function edit(key, value) {
    clearSaved()
    const patch = { ...drafts[active], [key]: value }
    if (value === original[key] && value !== null) delete patch[key]
    setDrafts(prev => ({ ...prev, [active]: Object.keys(patch).length ? patch : null }))
  }

  function discard() {
    setDrafts(prev => ({ ...prev, [active]: null }))
  }

  async function save() {
    const patch = drafts[active]
    if (Object.values(patch).includes(null)) {
      setError('Fill in all numeric values before saving.')
      return
    }
    setSaving(active)
    setError(null)
    try {
      await api.updateSettings(patch)
      setOriginal(prev => ({ ...prev, ...patch }))
      discard()
      flashSaved(active)
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(null)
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

  return (
    <div className="settings-page">
      <SettingsNav active={active} drafts={drafts} providers={providers} />
      {error && (
        <div role="alert" className="sticky top-12 md:top-0 z-10 rounded-lg p-3 bg-rose-950 text-rose-200 text-sm flex justify-between">
          {error}
          <button aria-label="Dismiss error" onClick={() => setError(null)}><X size={16} /></button>
        </div>
      )}
      {!original && !error && <p>Loading settings…</p>}
      {original && Panel && (
        <fieldset disabled={saving === active} className="min-w-0 space-y-5">
          <Panel providers={providers} settings={{ ...original, ...drafts[active] }} edit={edit} setOriginal={setOriginal} />
        </fieldset>
      )}
      {active === 'developer' && <DeveloperSection />}
      <div hidden={active !== 'providers'}>
        <h2 className="mb-3">API providers</h2>
        <ManageHarnesses />
        <div className="grid lg:grid-cols-2 gap-4">
          {providers.map(p => <ProviderCard key={p.name} provider={p} onKeySaved={refreshProviders} />)}
        </div>
      </div>
      {visited.units && <div hidden={active !== 'units'}><UnitSettings /></div>}
      {visited.wordpress && <div hidden={active !== 'wordpress'}><WordPressSection /></div>}
      {visited.sitemap && <div hidden={active !== 'sitemap'}><SitemapSection /></div>}
      {active === 'database' && (
        <section>
          <h2 className="text-sm font-semibold text-slate-300 mb-3">Database</h2>
          <div className="card p-4">
            <p className="text-sm text-slate-400 mb-3">Export all entities as JSON for backup or migration.</p>
            <button className="btn-secondary flex items-center gap-1.5" onClick={handleExportDb}>
              <Download size={13} /> Export entities.json
            </button>
          </div>
        </section>
      )}
      {(drafts[active] || saved === active) && (
        <div className="settings-save">
          {drafts[active] ? <>
            <span className="mr-auto text-sm text-slate-300">Unsaved changes</span>
            <button className="btn-ghost" disabled={!!saving} onClick={discard}>Discard</button>
            <button className="btn-primary" disabled={!!saving} onClick={save}>
              {saving === active ? 'Saving…' : 'Save changes'}
            </button>
          </> : <span role="status" className="text-emerald-300">Changes saved</span>}
        </div>
      )}
    </div>
  )
}

const panels = {
  branding: BrandingPanel,
  access: AccessPanel,
  email: EmailPanel,
  comments: CommentsPanel,
  models: ModelsPanel,
  rules: RulesPanel,
  grammar: GrammarPanel,
  jev: JevPanel,
  scraping: ScrapingPanel,
  novelupdates: NovelUpdatesPanel,
  developer: DeveloperPanel,
}

function BrandingPanel({ settings, edit }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>Site branding</h2>
        <BrandingPreview settings={settings} />
        <div className="grid sm:grid-cols-2 gap-4">
          <div>
            <label className="label" htmlFor="site_name">Site name</label>
            <input id="site_name"
              className="input text-sm"
              value={settings.site_name || ''}
              onChange={e => edit('site_name', e.target.value)}
              placeholder="T9"
            />
            <p className="text-xs text-slate-500 mt-1">Shown in the admin sidebar, login page, and EPUB intro. FastAPI title updates after a service restart.</p>
          </div>
          <div>
            <label className="label" htmlFor="public_site_name">Public site name</label>
            <input id="public_site_name"
              className="input text-sm"
              value={settings.public_site_name || ''}
              onChange={e => edit('public_site_name', e.target.value)}
              placeholder="Boonnovels"
            />
            <p className="text-xs text-slate-500 mt-1">Shown on the public reader (Library, book pages, RSS feed).</p>
          </div>
        </div>
        <div>
          <label className="label" htmlFor="library_title">Library page title</label>
          <input id="library_title"
            className="input text-sm"
            value={settings.library_title || ''}
            onChange={e => edit('library_title', e.target.value)}
            placeholder={`${settings.public_site_name || 'Boonnovels'} — Translated Web Novels, Free to Read Online`}
          />
          <p className="text-xs text-slate-500 mt-1">Appears in browser tabs and search results. Leave blank to use the suggested title.</p>
        </div>
      </section>
      <section className="card settings-panel">
        <h2>Public contacts</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="contact_email">Public contact address</label>
            <input id="contact_email"
              className="input text-sm"
              value={settings.contact_email || ''}
              onChange={e => edit('contact_email', e.target.value)}
              placeholder="editor@yourdomain.com"
            />
          </div>
          <div>
            <label className="label" htmlFor="abuse_email">Copyright / abuse address</label>
            <input id="abuse_email"
              className="input text-sm"
              value={settings.abuse_email || ''}
              onChange={e => edit('abuse_email', e.target.value)}
              placeholder="abuse@yourdomain.com"
            />
          </div>
        </div>
        <p className="text-xs text-slate-500 -mt-2">Leave an address blank to hide it from the public About page.</p>
      </section>
    </>
  )
}

function AccessPanel({ settings, edit }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>Reader access</h2>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.public_library !== false}
            onChange={e => edit('public_library', e.target.checked)}
          />
          Public library
          <span>Allow visitors to read without signing in.</span>
        </label>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.error_reports_enabled !== false}
            onChange={e => edit('error_reports_enabled', e.target.checked)}
          />
          Reader error reports
          <span>Let readers report translation errors from book and chapter pages.</span>
        </label>
      </section>
      <section className="card settings-panel">
        <h2>Regional restrictions</h2>
        <div>
          <label className="label" htmlFor="geoblock_countries">Geoblocked countries</label>
          <input id="geoblock_countries"
            className="input font-mono text-sm"
            value={settings.geoblock_countries ?? ''}
            onChange={e => edit('geoblock_countries', e.target.value)}
            placeholder="e.g. CN, RU (blank = off)"
          />
          <p className="text-xs text-slate-500 mt-1">Two-letter ISO country codes, as Cloudflare reports them (<code>T1</code> = Tor). Visitors from these countries see only the message below on the public reader; the admin site is never blocked. Best effort — VPNs get through.</p>
        </div>
        <div>
          <label className="label" htmlFor="geoblock_message">Geoblock message</label>
          <textarea id="geoblock_message"
            className="input text-sm"
            rows={2}
            value={settings.geoblock_message ?? ''}
            onChange={e => edit('geoblock_message', e.target.value)}
            placeholder="This site isn't available in your region."
          />
          <p className="text-xs text-slate-500 mt-1">Markdown, one paragraph or heading per line: <code># Heading</code>, <code>[text](mailto:you@example.com)</code>, <code>![alt](/image.png)</code>, <code>*italic*</code>, <code>**bold**</code>. Bare email addresses and URLs link themselves; images the message shows stay loadable for blocked visitors. Placeholders: <code>%contact_email%</code>, <code>%abuse_email%</code>, <code>%site_name%</code>, <code>%site_url%</code>.</p>
        </div>
      </section>
    </>
  )
}

function EmailPanel({ settings, edit }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>Email notifications</h2>
        <p className="text-xs text-slate-500">
          Used for reply-notification emails. Leave the sender address blank to disable outgoing email.
        </p>
        <div>
          <label className="label" htmlFor="email_backend">Delivery backend (EMAIL_BACKEND)</label>
          <select id="email_backend"
            className="input text-sm"
            value={settings.email_backend || 'ses'}
            onChange={e => edit('email_backend', e.target.value)}
          >
            <option value="ses">Amazon SES</option>
            <option value="postfix">Local Postfix</option>
          </select>
          <p className="text-xs text-slate-500 mt-1">SES credentials (SES_ACCESS_KEY_ID / SES_SECRET_ACCESS_KEY / SES_REGION) are configured in .env. SES falls back to Postfix automatically if unconfigured.</p>
        </div>
        <div>
          <label className="label" htmlFor="email_from">Sender address (EMAIL_FROM)</label>
          <input id="email_from"
            className="input text-sm"
            value={settings.email_from || ''}
            onChange={e => edit('email_from', e.target.value)}
            placeholder="editor@yourdomain.com"
          />
          <p className="text-xs text-slate-500 mt-1">Must be a verified SES identity (or a domain Postfix is authorized to send from). Notifications won&apos;t deliver if this is unset.</p>
        </div>
      </section>
      <section className="card settings-panel">
        <h2>Reader domains</h2>
        <div>
          <label className="label" htmlFor="site_base_url">Site base URL (SITE_BASE_URL)</label>
          <input id="site_base_url"
            className="input text-sm"
            value={settings.site_base_url || ''}
            onChange={e => edit('site_base_url', e.target.value)}
            placeholder="https://reader.yourdomain.com"
          />
          <p className="text-xs text-slate-500 mt-1">Public base URL of the reader site. Used to build absolute links to chapters and unsubscribe endpoints in outgoing emails.</p>
        </div>
        <div>
          <label className="label" htmlFor="previous_site_url">Previous reader site (after a domain move)</label>
          <input id="previous_site_url"
            className="input text-sm"
            value={settings.previous_site_url || ''}
            onChange={e => edit('previous_site_url', e.target.value)}
            placeholder="https://reader.olddomain.com"
          />
          <p className="text-xs text-slate-500 mt-1">The reader&apos;s old origin. While set, the Library offers readers with no saved progress a link to bring their reading progress, reader settings and comment name over from that domain (its vhost must proxy <code>/transfer</code> to the public app). Leave blank when no move is in progress.</p>
        </div>
      </section>
    </>
  )
}

function CommentsPanel({ providers, settings, edit }) {
  return (
    <section className="card settings-panel">
      <h2>Comment moderation</h2>
      <label className="settings-toggle">
        <input
          type="checkbox"
          checked={settings.comment_automod_enabled || false}
          onChange={e => edit('comment_automod_enabled', e.target.checked)}
        />
        Enable AI auto-moderation of new comments
        <span>Flag spam and abuse after submission.</span>
      </label>
      <div>
        <label className="label" htmlFor="comment_automod_model">Auto-moderation model</label>
        <ModelField providers={providers} label="Auto-moderation" id="comment_automod_model"
          className="input font-mono text-sm"
          value={settings.comment_automod_model || ''}
          onChange={v => edit('comment_automod_model', v)}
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
          <label className="label" htmlFor="comment_automod_jev_confidence">Jev confidence threshold</label>
          <input id="comment_automod_jev_confidence"
            type="number" min="0.5" max="1" step="0.01"
            className="input text-sm"
            value={settings.comment_automod_jev_confidence === null ? '' : settings.comment_automod_jev_confidence ?? 0.9}
            onChange={e => edit('comment_automod_jev_confidence', e.target.value === '' ? null : e.target.valueAsNumber)}
          />
          <p className="text-xs text-slate-500 mt-1">Below this, the comment stays pending as &quot;unsure&quot; for you to review.</p>
        </div>
      )}
    </section>
  )
}

function ModelsPanel({ providers, settings, edit }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>Default models</h2>
        <div>
          <label className="label" htmlFor="translation_model">Translation model</label>
          <ModelField providers={providers} label="Translation" id="translation_model"
            className="input font-mono text-sm"
            value={settings.translation_model || ''}
            onChange={v => edit('translation_model', v)}
            placeholder="e.g. claude:claude-sonnet-4-6"
          />
          <p className="text-xs text-slate-500 mt-1">Format: provider:model-name</p>
        </div>
        <div>
          <label className="label" htmlFor="advice_model">Advice model</label>
          <ModelField providers={providers} label="Advice" id="advice_model"
            className="input font-mono text-sm"
            value={settings.advice_model || ''}
            onChange={v => edit('advice_model', v)}
            placeholder="e.g. oai:o3-mini"
          />
        </div>
        <div>
          <label className="label" htmlFor="pronoun_repair_model">Pronoun repair model</label>
          <ModelField providers={providers} label="Pronoun repair" id="pronoun_repair_model"
            className="input font-mono text-sm"
            value={settings.pronoun_repair_model || ''}
            onChange={v => edit('pronoun_repair_model', v)}
            placeholder="e.g. claude:claude-haiku-4-5"
          />
          <p className="text-xs text-slate-500 mt-1">Small classifier used to fix wrong-gender pronouns after entity gender changes. A fast/cheap model is recommended (default: claude:claude-haiku-4-5).</p>
        </div>
      </section>
      <section className="card settings-panel">
        <h2>Translation jobs</h2>
        <div>
          <label className="label" htmlFor="json_fix_timeout_seconds">JSON fix timeout (seconds)</label>
          <input id="json_fix_timeout_seconds"
            className="input text-sm"
            type="number"
            min="0"
            value={settings.json_fix_timeout_seconds === null ? '' : settings.json_fix_timeout_seconds ?? 300}
            onChange={e => edit('json_fix_timeout_seconds', e.target.value === '' ? null : e.target.valueAsNumber)}
            placeholder="300"
          />
          <p className="text-xs text-slate-500 mt-1">How long the JSON Fix modal waits for manual input before defaulting to &quot;Retry Chunk&quot; so unattended jobs don&apos;t hang. 0 = wait forever.</p>
        </div>
        <div>
          <label className="label" htmlFor="max_concurrent_translations">Max concurrent translations</label>
          <input id="max_concurrent_translations"
            className="input text-sm"
            type="number"
            min="1"
            value={settings.max_concurrent_translations === null ? '' : settings.max_concurrent_translations ?? 3}
            onChange={e => edit('max_concurrent_translations', e.target.value === '' ? null : e.target.valueAsNumber)}
            placeholder="3"
          />
          <p className="text-xs text-slate-500 mt-1">How many books may translate at the same time. Chapters within a book always run in order — the entity glossary is built as it goes — but different books share nothing. Raise with care: each extra job is another database connection and another concurrent API stream.</p>
        </div>
      </section>
    </>
  )
}

function RulesPanel({ settings, edit }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>Entity notes & footnotes</h2>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.entity_note_updates !== false}
            onChange={e => edit('entity_note_updates', e.target.checked)}
          />
          Let the translation model revise notes and correct gender on existing entities
          <span>The model can update up to five entities per chapter. Undo changes on the Entities page.</span>
        </label>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.footnote_inline_scan !== false}
            onChange={e => edit('footnote_inline_scan', e.target.checked)}
          />
          Allow collecting footnote candidates during translation
          <span>Enable this per book in the Footnote Candidate Scanner module. Turning it off moves all scans to a separate pass.</span>
        </label>
      </section>
      <section className="card settings-panel">
        <h2>Translation safeguards</h2>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.repetition_guard === true}
            onChange={e => edit('repetition_guard', e.target.checked)}
          />
          Abort a streamed translation that looks like a repetition loop
          <span>Leave off unless a model starts looping. A false positive can exhaust retries and fail the chapter.</span>
        </label>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.json_auto_repair !== false}
            onChange={e => edit('json_auto_repair', e.target.checked)}
          />
          Repair malformed chunk JSON automatically
          <span>Only complete responses qualify. If the repair changes the text or the stream ends early, the job retries.</span>
        </label>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.chapter_conflict_gap_slide !== false}
            onChange={e => edit('chapter_conflict_gap_slide', e.target.checked)}
          />
          Slide a mislabelled chapter into place
          <span>Automatically renumber a new queued chapter whose label skips ahead when the next chapter is missing and the item queued after it fits. After Jev triage, also fill a single gap or assign the next free number when a new chapter repeats an older number. Author notes and likely revisions are excluded.</span>
        </label>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.claude_code_mcp_tools === true}
            onChange={e => edit('claude_code_mcp_tools', e.target.checked)}
          />
          Let CLI translation and advice models use research tools
          <span>Give claudecode, codex and agy read-only access to glossary entries, note history and other chapters. Each book can override this in Modules. Lookups are logged in logs/mcp_usage.log.</span>
        </label>
      </section>
    </>
  )
}

function GrammarPanel({ providers, settings, edit }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>Grammar & spell check</h2>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.grammar_check_enabled || false}
            onChange={e => edit('grammar_check_enabled', e.target.checked)}
          />
          Enable grammar & spell check in the write editor
          <span>Requires the local LanguageTool service (deploy/languagetool.service).</span>
        </label>
        <div>
          <label className="label" htmlFor="languagetool_url">LanguageTool server URL</label>
          <input id="languagetool_url"
            className="input font-mono text-sm"
            value={settings.languagetool_url || ''}
            onChange={e => edit('languagetool_url', e.target.value)}
            placeholder="http://127.0.0.1:8081"
          />
        </div>
        <div>
          <label className="label" htmlFor="grammar_language">English variant</label>
          <select id="grammar_language"
            className="input text-sm"
            value={settings.grammar_language || 'en-US'}
            onChange={e => edit('grammar_language', e.target.value)}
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
      </section>
      <section className="card settings-panel">
        <h2>Polish & error reports</h2>
        <div>
          <label className="label" htmlFor="polish_model">Polish model</label>
          <ModelField providers={providers} label="Polish" id="polish_model"
            className="input font-mono text-sm"
            value={settings.polish_model || ''}
            onChange={v => edit('polish_model', v)}
            placeholder="e.g. claude:claude-sonnet-4-6"
          />
          <p className="text-xs text-slate-500 mt-1">Used by the ✦ polish button for the LLM line-editing pass. A strong model (Sonnet/Opus) is worth it here.</p>
        </div>
        <div>
          <label className="label" htmlFor="error_report_fix_model">Error report auto-fix model</label>
          <ModelField providers={providers} label="Auto-fix" id="error_report_fix_model"
            className="input font-mono text-sm"
            value={settings.error_report_fix_model || ''}
            onChange={v => edit('error_report_fix_model', v)}
            placeholder="e.g. claudecode:claude-opus-5-5"
          />
          <p className="text-xs text-slate-500 mt-1">Used by Auto-fix on the Error Reports page. It reads the whole chapter (source and translation) and proposes edits and footnotes for you to review — use the strongest model you have.</p>
        </div>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.error_report_fix_research ?? true}
            onChange={e => edit('error_report_fix_research', e.target.checked)}
          />
          Let auto-fix research the book (claudecode / codex models)
        </label>
        <p className="text-xs text-slate-500 -mt-2">Attaches the read-only research server: the full glossary, earlier chapters, earlier renderings. Lookups never go past the reported chapter. Other providers ignore this.</p>
      </section>
    </>
  )
}

function JevPanel({ settings, edit, setOriginal }) {
  return (
    <section className="card settings-panel">
      <h2>Jev classification</h2>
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
        onSaved={() => setOriginal(s => ({ ...s, has_typesafe_key: true }))}
      />
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div>
          <label className="label" htmlFor="jev_model">Model</label>
          <input id="jev_model"
            className="input font-mono text-sm"
            value={settings.jev_model || ''}
            onChange={e => edit('jev_model', e.target.value)}
            placeholder="jev-latest"
          />
          <p className="text-xs text-slate-500 mt-1">
            <code>openai:decisions</code> uses OpenAI&apos;s Decisions API (gpt-6-luna) instead.
          </p>
        </div>
        <div>
          <label className="label" htmlFor="jev_chapter_conflict">Chapter conflicts</label>
          <select id="jev_chapter_conflict"
            className="input text-sm"
            value={settings.jev_chapter_conflict || 'auto'}
            onChange={e => edit('jev_chapter_conflict', e.target.value)}
          >
            <option value="auto">Auto-resolve when confident</option>
            <option value="suggest">Suggest only (show in panel)</option>
            <option value="off">Off</option>
          </select>
        </div>
        <div>
          <label className="label" htmlFor="jev_conflict_confidence">Confidence threshold</label>
          <input id="jev_conflict_confidence"
            type="number" min="0.5" max="1" step="0.01"
            className="input text-sm"
            value={settings.jev_conflict_confidence === null ? '' : settings.jev_conflict_confidence ?? 0.9}
            onChange={e => edit('jev_conflict_confidence', e.target.value === '' ? null : e.target.valueAsNumber)}
          />
        </div>
        <div>
          <label className="label" htmlFor="jev_unit_filter">Unit converter filter</label>
          <select id="jev_unit_filter"
            className="input text-sm"
            value={settings.jev_unit_filter === false ? 'off' : 'on'}
            onChange={e => edit('jev_unit_filter', e.target.value === 'on')}
          >
            <option value="on">On</option>
            <option value="off">Off (cleaning model only)</option>
          </select>
        </div>
        <div>
          <label className="label" htmlFor="jev_unit_confidence">Unit filter confidence</label>
          <input id="jev_unit_confidence"
            type="number" min="0.5" max="1" step="0.01"
            className="input text-sm"
            value={settings.jev_unit_confidence === null ? '' : settings.jev_unit_confidence ?? 0.9}
            onChange={e => edit('jev_unit_confidence', e.target.value === '' ? null : e.target.valueAsNumber)}
          />
        </div>
      </div>
    </section>
  )
}

function ScrapingPanel({ providers, settings, edit, setOriginal }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>Scraping</h2>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={settings.scrape_enabled !== false}
            onChange={e => edit('scrape_enabled', e.target.checked)}
          />
          Scraping enabled (off pauses the worker for every book)
        </label>
        <p className="text-xs text-slate-500">
          Raw chapters are scraped by the home-server scraper and queued by <code>t9-scraper.service</code>.
          Which books are checked, and whether they auto-translate, is set per book
          (Books → Actions → Source Scraping, or the <a href="/scraping" className="text-indigo-400 hover:text-indigo-300">Scraping</a> page).
        </p>
        <ScraperTokenRow
          hasToken={settings.has_scraper_token}
          onSaved={() => setOriginal(s => ({ ...s, has_scraper_token: true }))}
        />
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div className="sm:col-span-3">
            <label className="label" htmlFor="scraper_url">Scraper URL</label>
            <input id="scraper_url"
              className="input font-mono text-sm"
              value={settings.scraper_url || ''}
              onChange={e => edit('scraper_url', e.target.value)}
              placeholder="http://127.0.0.1:8787"
            />
          </div>
          <div className="sm:col-span-3">
            <label className="label" htmlFor="scraper_vnc_url">noVNC URL <span className="text-slate-500 font-normal">(fallback — the scraper reports its own with each blocked job)</span></label>
            <input id="scraper_vnc_url"
              className="input font-mono text-sm"
              value={settings.scraper_vnc_url || ''}
              onChange={e => edit('scraper_vnc_url', e.target.value)}
              placeholder="http://localhost:6080/vnc.html"
            />
          </div>
          <div className="sm:col-span-3">
            <label className="label" htmlFor="scrape_notify_url">
              Blocked-job callback URL{' '}
              <span className="text-slate-500 font-normal">
                (this site&apos;s /api/scraper-notify; SCRAPER_NOTIFY_SECRET — {settings.has_scraper_notify_secret ? 'set' : 'not set'})
              </span>
            </label>
            <input id="scrape_notify_url"
              className="input font-mono text-sm"
              value={settings.scrape_notify_url || ''}
              onChange={e => edit('scrape_notify_url', e.target.value)}
              placeholder="https://t9.example.com/api/scraper-notify"
            />
            <p className="text-xs text-slate-500 mt-1">
              Each job tells the scraper to POST its “stuck on a Cloudflare challenge” notice here, signed with
              the shared secret; it shows up red in the activity log. Blank, or no secret in .env, = no callback.
            </p>
          </div>
        </div>
      </section>
      <section className="card settings-panel">
        <h2>Schedule & translation</h2>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div>
            <label className="label" htmlFor="scrape_engine">Browser engine</label>
            <select id="scrape_engine"
              className="input text-sm"
              value={settings.scrape_engine || ''}
              onChange={e => edit('scrape_engine', e.target.value)}
            >
              <option value="">Scraper default (Patchright)</option>
              <option value="patchright">Patchright</option>
              <option value="extension">Chrome extension (xvfb)</option>
            </select>
            <p className="text-xs text-slate-500 mt-1">Sent with every job; switch if one draws fewer Cloudflare challenges.</p>
          </div>
          <div>
            <label className="label" htmlFor="scrape_sweep_hours">TOC check hours (server time, UTC)</label>
            <input id="scrape_sweep_hours"
              type="text"
              className="input text-sm"
              placeholder="5,13,21"
              value={settings.scrape_sweep_hours ?? '5,13,21'}
              onChange={e => edit('scrape_sweep_hours', e.target.value)}
            />
            <p className="text-xs text-slate-500 mt-1">Comma-separated hours, 0-23. Every scraped book&apos;s TOC is checked once per slot.</p>
          </div>
          <div>
            <label className="label" htmlFor="scrape_chunk_size">Chapters per scrape job</label>
            <input id="scrape_chunk_size"
              type="number" min="1" max="500"
              className="input text-sm"
              value={settings.scrape_chunk_size === null ? '' : settings.scrape_chunk_size ?? 50}
              onChange={e => edit('scrape_chunk_size', e.target.value === '' ? null : e.target.valueAsNumber)}
            />
            <p className="text-xs text-slate-500 mt-1">Long backfills run in chunks of this size, so TOC checks can slip in between.</p>
          </div>
          <div>
            <label className="label" htmlFor="scrape_translation_model">Auto-translate model</label>
            <ModelField providers={providers} label="Auto-translate" id="scrape_translation_model"
              className="input font-mono text-sm"
              value={settings.scrape_translation_model || ''}
              onChange={v => edit('scrape_translation_model', v)}
              placeholder="claudecode:claude-opus-5-5"
            />
            <p className="text-xs text-slate-500 mt-1">What auto-translate starts use, unless a book overrides it in Source Scraping.</p>
          </div>
          <div>
            <label className="label" htmlFor="scrape_default_gap">Default auto-translate gap</label>
            <input id="scrape_default_gap"
              type="number" min="0"
              className="input text-sm"
              value={settings.scrape_default_gap === null ? '' : settings.scrape_default_gap ?? 10}
              onChange={e => edit('scrape_default_gap', e.target.value === '' ? null : e.target.valueAsNumber)}
            />
            <p className="text-xs text-slate-500 mt-1">An auto book only starts translating when its newest queued chapter is at most this far ahead of its newest translated one.</p>
          </div>
        </div>
      </section>
      <section className="card settings-panel">
        <h2>Gap checker</h2>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={!!settings.gap_check_enabled}
            onChange={e => edit('gap_check_enabled', e.target.checked)}
          />
          Audit linked books for missing and placeholder chapters
        </label>
        <p className="text-xs text-slate-500">
          When on, the scrape worker audits each linked book every few days and after every scraped batch: missing
          chapter numbers, chapters the source lists but we don&apos;t hold, and placeholders (an author&apos;s notice or
          a site&apos;s error page saved as the chapter). For a placeholder it re-reads the source, then looks for the
          chapter on other sites. Nothing is replaced on its own; findings show in each book&apos;s Source Scraping
          dialog. Auto-translate waits on a queued placeholder. When off, “Audit now” in that dialog still works.
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {[
            ['gap_audit_days', 'Audit every (days)', 7, 'How often each linked book is audited, besides after every scrape.', 1],
            ['gap_tiny_min_chars', 'Placeholder: under (chars)', 300, 'A chapter shorter than this, or than the ratio below, is checked.', 1],
            ['gap_tiny_ratio', 'Placeholder: under (× median)', 0.3, 'Share of the book’s median chapter length.', 0.05],
            ['gap_recheck_hours', 'Re-read the source after (hours)', 24, 'An author’s placeholder is first re-read from the book’s own source this much later (error pages at once).', 1],
            ['gap_alt_min_ratio', 'Replacement at least (× ours)', 3, 'Text from another site must be this many times longer than the placeholder.', 0.5],
            ['gap_search_retry_days', 'Search other sites every (days)', 7, 'At most one automatic title search per book in this time.', 1],
          ].map(([key, label, dflt, help, step]) => (
            <div key={key}>
              <label className="label" htmlFor={key}>{label}</label>
              <input id={key}
                type="number" min="0" step={step}
                className="input text-sm"
                value={settings[key] === null ? '' : settings[key] ?? dflt}
                onChange={e => edit(key, e.target.value === '' ? null : e.target.valueAsNumber)}
              />
              <p className="text-xs text-slate-500 mt-1">{help}</p>
            </div>
          ))}
        </div>
      </section>
    </>
  )
}

function NovelUpdatesPanel({ settings, edit }) {
  return (
    <>
      <section className="card settings-panel">
        <h2>NovelUpdates</h2>
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={!!settings.nu_enabled}
            onChange={e => edit('nu_enabled', e.target.checked)}
          />
          NovelUpdates posting enabled (off stops the NU lane for every book)
        </label>
        <p className="text-xs text-slate-500">
          Newly published chapters are posted to NovelUpdates through the scraper&apos;s logged-in browser, by the
          NU lane in <code>t9-scraper.service</code>. Which books post, and from which chapter, is set per book
          (Books → Actions → NovelUpdates, or the <a href="/novelupdates" className="text-indigo-400 hover:text-indigo-300">NovelUpdates</a> page).
          The NU login itself lives on the scraper.
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {[
            ['nu_release_spacing_seconds', 'Seconds between releases', 60, 'Pause between two posts to one series.'],
            ['nu_approval_wait_hours', 'Approval wait (hours)', 20, 'After a first release, start checking our group page this much later.'],
            ['nu_group_sync_hours', 'Group sync every (hours)', 4, 'How often to re-read the group page while a series awaits approval.'],
            ['nu_approval_timeout_hours', 'Approval alert after (hours)', 72, 'Alert when a series still isn’t approved this long after its first release.'],
            ['nu_batch_size', 'Releases per job', 50, 'An active series’ due chapters go out as one batch job of up to this many (max 50); other books’ jobs interleave between batches.'],
          ].map(([key, label, dflt, help]) => (
            <div key={key}>
              <label className="label" htmlFor={key}>{label}</label>
              <input id={key}
                type="number" min="0"
                className="input text-sm"
                value={settings[key] === null ? '' : settings[key] ?? dflt}
                onChange={e => edit(key, e.target.value === '' ? null : e.target.valueAsNumber)}
              />
              <p className="text-xs text-slate-500 mt-1">{help}</p>
            </div>
          ))}
        </div>
      </section>
      <section className="card settings-panel">
        <h2>Backlog limits</h2>
        <div>
          <p className="text-xs text-slate-400 mb-2">
            <strong className="text-slate-300">Backlog rate limit.</strong> NovelUpdates approves new chapters by itself
            but sends old ones to its manual queue, so old chapters (outside the book feed&apos;s newest N) are capped;
            new chapters are never held back.
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {[
              ['nu_backlog_limit', 'Per book', 150, 'Backlog releases per book per window. 0 = no limit.'],
              ['nu_backlog_window_hours', 'Window (hours)', 8, 'Rolling window for both limits.'],
              ['nu_backlog_limit_all', 'All books', 0, 'Across every book per window. 0 = no limit.'],
              ['nu_feed_window_book', 'Book feed size', 100, 'Chapters NU sees in a book’s feed; anything older is backlog.'],
              ['nu_feed_window_site', 'Site feed size', 0, 'Also require a place in the site-wide feed’s newest N. 0 = ignore it.'],
            ].map(([key, label, dflt, help]) => (
              <div key={key}>
                <label className="label" htmlFor={key}>{label}</label>
                <input id={key}
                  type="number" min="0"
                  className="input text-sm"
                  value={settings[key] === null ? '' : settings[key] ?? dflt}
                  onChange={e => edit(key, e.target.value === '' ? null : e.target.valueAsNumber)}
                />
                <p className="text-xs text-slate-500 mt-1">{help}</p>
              </div>
            ))}
          </div>
        </div>
      </section>
      <section className="card settings-panel">
        <h2>Alerts & account</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label className="label" htmlFor="nu_alert_email">Alert email</label>
            <input id="nu_alert_email"
              type="email"
              className="input text-sm"
              placeholder={settings.email_from || 'editor@…'}
              value={settings.nu_alert_email ?? ''}
              onChange={e => edit('nu_alert_email', e.target.value)}
            />
            <p className="text-xs text-slate-500 mt-1">Where “check NU”, refusals and overdue approvals are emailed. Blank = the address mail is sent from.</p>
          </div>
          <div>
            <label className="label" htmlFor="nu_ntfy_url">ntfy topic URL</label>
            <input id="nu_ntfy_url"
              className="input text-sm"
              placeholder="https://ntfy.sh/your-topic"
              value={settings.nu_ntfy_url ?? ''}
              onChange={e => edit('nu_ntfy_url', e.target.value)}
            />
            <p className="text-xs text-slate-500 mt-1">
              The same alerts as a push. Blank = none. A token, if the topic needs one, goes in <code>.env</code> as
              NU_NTFY_TOKEN{settings.has_nu_ntfy_token ? ' (set)' : ''}.
            </p>
          </div>
        </div>
        <div>
          <label className="label" htmlFor="nu_forum_username">NovelUpdates Forum (NUF) username</label>
          <input id="nu_forum_username"
            className="input text-sm max-w-xs"
            placeholder="Shown on the public About page"
            value={settings.nu_forum_username ?? ''}
            onChange={e => edit('nu_forum_username', e.target.value)}
          />
          <p className="text-xs text-slate-500 mt-1">
            NovelUpdates verifies a translation group by a &ldquo;NUF username: …&rdquo; line on its site; the About
            page shows one when this is set, and nothing when it&apos;s blank.
          </p>
        </div>
      </section>
    </>
  )
}

function DeveloperPanel({ settings, edit }) {
  return (
    <section className="card settings-panel">
      <h2>Server diagnostics & caching</h2>
      <label className="settings-toggle">
        <input
          type="checkbox"
          checked={settings.debug_mode || false}
          onChange={e => edit('debug_mode', e.target.checked)}
        />
        Debug mode
      </label>
      <label className="settings-toggle">
        <input
          type="checkbox"
          checked={settings.disable_content_cache || false}
          onChange={e => edit('disable_content_cache', e.target.checked)}
        />
        Disable server-side caching of chapter/text content
        <span>Show chapter corrections immediately. Turn off again to restore caching.</span>
      </label>
      <label className="settings-toggle">
        <input
          type="checkbox"
          checked={settings.disable_media_cache || false}
          onChange={e => edit('disable_media_cache', e.target.checked)}
        />
        Disable server-side caching of media (covers, illustrations, EPUBs)
        <span>Covers, illustrations and EPUBs can be large. Leave caching on for normal use.</span>
      </label>
    </section>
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
      <label className="label" htmlFor="scraper_token">
        Scraper token <span className="text-slate-500 font-normal">(SCRAPER_TOKEN — {hasToken ? 'set' : 'not set'})</span>
      </label>
      <div className="flex items-center gap-2 flex-wrap">
        <input id="scraper_token"
          type="password"
          className="input font-mono text-sm flex-1 basis-40"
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
        <p className="label">
          API key <span className="text-slate-500 font-normal">(OPENAI_KEY, set on the OpenAI provider card — {hasOpenaiKey ? 'set' : 'not set'})</span>
        </p>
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
      <label className="label" htmlFor="typesafe_key">
        API key <span className="text-slate-500 font-normal">(TYPESAFE_KEY — {hasKey ? 'set' : 'not set'})</span>
      </label>
      <div className="flex items-center gap-2 flex-wrap">
        <input id="typesafe_key"
          type="password"
          className="input font-mono text-sm flex-1 basis-40"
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
      <h2 className="text-sm font-semibold text-slate-300 mb-3">This browser</h2>
      <div className="card p-4 space-y-4">
        <label className="settings-toggle">
          <input
            type="checkbox"
            checked={noCache}
            onChange={e => toggle(e.target.checked)}
          />
          Disable caching of API calls &amp; assets
          <span>See edits to books, chapters and covers immediately.</span>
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
              aria-label={provider.name + ' API key'}
              type={showKey ? 'text' : 'password'}
              className="input pr-8 text-sm font-mono"
              placeholder={`Enter ${provider.api_key_env}…`}
              value={key}
              onChange={e => setKey(e.target.value)}
            />
            <button
              className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              aria-label={showKey ? "Hide API key" : "Show API key"}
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

  if (!loaded) return <p role="status">{error || "Loading WordPress…"}</p>

  return (
    <section>
      <h2 className="text-sm font-semibold text-slate-300 mb-3">WordPress / Fictioneer</h2>
      <div className="card p-4 space-y-3">
        <p className="text-xs text-slate-500">
          Connect to a WordPress site with the Fictioneer theme to publish books and chapters.
          Use an <a href="https://make.wordpress.org/core/2020/11/05/application-passwords-integration-guide/" target="_blank" rel="noopener noreferrer" className="text-blue-400 hover:underline">Application Password</a> for authentication.
        </p>
        <div>
          <label className="label" htmlFor="wp_url">WordPress Site URL</label>
          <input id="wp_url"
            className="input text-sm"
            value={wp.wp_url}
            onChange={e => setWp(s => ({ ...s, wp_url: e.target.value }))}
            placeholder="https://your-site.com"
          />
        </div>
        <div>
          <label className="label" htmlFor="wp_username">Username</label>
          <input id="wp_username"
            className="input text-sm"
            value={wp.wp_username}
            onChange={e => setWp(s => ({ ...s, wp_username: e.target.value }))}
            placeholder="admin"
          />
        </div>
        <div>
          <label className="label" htmlFor="wp_app_password">Application Password</label>
          <div className="relative">
            <input id="wp_app_password"
              type={showPw ? 'text' : 'password'}
              className="input pr-8 text-sm font-mono"
              value={wp.wp_app_password}
              onChange={e => setWp(s => ({ ...s, wp_app_password: e.target.value }))}
              placeholder="xxxx xxxx xxxx xxxx xxxx xxxx"
            />
            <button
              className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              aria-label={showPw ? "Hide password" : "Show password"}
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
