import { X, Minus, Plus } from 'lucide-react'
import { getPublicTheme } from './library/theme'
import { FONT_MAP } from '../hooks/useReaderPrefs'

const THEMES = [
  { id: 'light', label: 'Light', bg: 'bg-stone-50',  ring: 'ring-indigo-500 border-stone-300', text: 'text-gray-900'  },
  { id: 'sepia', label: 'Sepia', bg: 'bg-amber-50',  ring: 'ring-amber-600 border-amber-300',  text: 'text-amber-950' },
  { id: 'dark',  label: 'Dark',  bg: 'bg-slate-800', ring: 'ring-indigo-400 border-slate-600', text: 'text-slate-100' },
]

const FONTS = [
  { id: 'serif',   label: 'Literata (Serif)',        sample: FONT_MAP.serif },
  { id: 'georgia', label: 'Georgia (Classic Serif)', sample: FONT_MAP.georgia },
  { id: 'sans',    label: 'Inter (Sans)',            sample: FONT_MAP.sans },
  { id: 'mono',    label: 'JetBrains Mono',          sample: FONT_MAP.mono },
]

const MARGINS = [
  { id: 'narrow', label: 'Narrow' },
  { id: 'medium', label: 'Medium' },
  { id: 'wide',   label: 'Wide'   },
]

export default function ReaderSettings({ open, onClose, prefs, setPrefs, hasSource }) {
  if (!open) return null

  const t = getPublicTheme(prefs.theme)
  const update = (key, value) => setPrefs(p => ({ ...p, [key]: value }))
  const optClass = (active) => active
    ? t.activeOption
    : `${t.panelBorder} ${t.title} hover:border-indigo-400/60`

  return (
    <>
      <div className="fixed inset-0 z-40 bg-black/40" onClick={onClose} />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Reading settings"
        className={`fixed inset-y-0 right-0 z-50 w-80 max-w-[85vw] ${t.panelBg} border-l ${t.panelBorder} flex flex-col shadow-2xl`}
      >
        <div className={`p-4 border-b ${t.panelBorder} flex items-center justify-between`}>
          <h2 className={`font-semibold ${t.title}`}>Reading Settings</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close reading settings"
            className={`${t.subtleText} ${t.hoverTextPrimary} p-1 rounded`}
          >
            <X size={18} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-6">
          {/* Theme */}
          <div>
            <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Theme</span>
            <div className="flex gap-2 mt-2" role="group" aria-label="Color theme">
              {THEMES.map(th => (
                <button
                  key={th.id}
                  type="button"
                  aria-pressed={prefs.theme === th.id}
                  onClick={() => update('theme', th.id)}
                  className={`flex-1 py-3 rounded-lg border text-center text-sm font-medium transition-all
                    ${th.bg} ${th.text}
                    ${prefs.theme === th.id ? `${th.ring} ring-2` : 'border-black/15 opacity-75 hover:opacity-100'}`}
                >
                  {th.label}
                </button>
              ))}
            </div>
          </div>

          {/* Font Size */}
          <div>
            <label htmlFor="reader-font-size" className={`block text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>
              Font Size — {prefs.fontSize}px
            </label>
            <div className="flex items-center gap-3 mt-2">
              <button
                type="button"
                aria-label="Decrease font size"
                onClick={() => update('fontSize', Math.max(12, prefs.fontSize - 1))}
                className={`w-9 h-9 rounded-lg border ${t.panelBorder} flex items-center justify-center ${t.title} ${t.hoverBg}`}
              >
                <Minus size={14} />
              </button>
              <input
                id="reader-font-size"
                type="range"
                min={12} max={32} step={1}
                value={prefs.fontSize}
                onChange={e => update('fontSize', +e.target.value)}
                className="flex-1 accent-indigo-500"
              />
              <button
                type="button"
                aria-label="Increase font size"
                onClick={() => update('fontSize', Math.min(32, prefs.fontSize + 1))}
                className={`w-9 h-9 rounded-lg border ${t.panelBorder} flex items-center justify-center ${t.title} ${t.hoverBg}`}
              >
                <Plus size={14} />
              </button>
            </div>
          </div>

          {/* Font Family */}
          <div>
            <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Font</span>
            <div className="flex flex-col gap-1.5 mt-2">
              {FONTS.map(f => (
                <button
                  key={f.id}
                  type="button"
                  aria-pressed={prefs.fontFamily === f.id}
                  onClick={() => update('fontFamily', f.id)}
                  className={`text-left px-3 py-2.5 rounded-lg border transition-all text-sm ${optClass(prefs.fontFamily === f.id)}`}
                  style={{ fontFamily: f.sample }}
                >
                  {f.label} — The quick brown fox
                </button>
              ))}
            </div>
          </div>

          {/* Line Height */}
          <div>
            <label htmlFor="reader-line-height" className={`block text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>
              Line Spacing — {prefs.lineHeight.toFixed(1)}
            </label>
            <input
              id="reader-line-height"
              type="range"
              min={1.2} max={2.6} step={0.1}
              value={prefs.lineHeight}
              onChange={e => update('lineHeight', +e.target.value)}
              className="w-full mt-2 accent-indigo-500"
            />
            <div className={`flex justify-between text-xs ${t.subtleText} mt-1`}>
              <span>Compact</span>
              <span>Spacious</span>
            </div>
          </div>

          {/* Paragraph Spacing */}
          <div>
            <label htmlFor="reader-para-spacing" className={`block text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>
              Paragraph Spacing — {prefs.paragraphSpacing === 0 ? 'Single' : prefs.paragraphSpacing.toFixed(2)}
            </label>
            <input
              id="reader-para-spacing"
              type="range"
              min={0} max={4} step={0.25}
              value={prefs.paragraphSpacing}
              onChange={e => update('paragraphSpacing', +e.target.value)}
              className="w-full mt-2 accent-indigo-500"
            />
            <div className={`flex justify-between text-xs ${t.subtleText} mt-1`}>
              <span>Single</span>
              <span>Spacious</span>
            </div>
          </div>

          {/* Margins */}
          <div>
            <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Margins</span>
            <div className="flex gap-2 mt-2">
              {MARGINS.map(m => (
                <button
                  key={m.id}
                  type="button"
                  aria-pressed={prefs.margins === m.id}
                  onClick={() => update('margins', m.id)}
                  className={`flex-1 py-2 rounded-lg border text-sm font-medium transition-all ${optClass(prefs.margins === m.id)}`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          {/* Footnote annotations */}
          <div>
            <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Annotations</span>
            <div className="flex gap-2 mt-2">
              {[
                { id: false, label: 'Shown' },
                { id: true,  label: 'Hidden' },
              ].map(opt => (
                <button
                  key={String(opt.id)}
                  type="button"
                  aria-pressed={!!prefs.disableAnnotations === opt.id}
                  onClick={() => update('disableAnnotations', opt.id)}
                  className={`flex-1 py-2 rounded-lg border text-sm font-medium transition-all ${optClass(!!prefs.disableAnnotations === opt.id)}`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <p className={`text-xs ${t.subtleText} mt-1.5`}>
              Hidden removes footnote markers and their notes from the chapter.
            </p>
          </div>

          {/* Glossary term highlights */}
          <div>
            <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Highlight Terms</span>
            <div className="flex gap-2 mt-2">
              {[
                { id: false, label: 'Off' },
                { id: true,  label: 'On'  },
              ].map(opt => (
                <button
                  key={String(opt.id)}
                  type="button"
                  aria-pressed={!!prefs.highlightTerms === opt.id}
                  onClick={() => update('highlightTerms', opt.id)}
                  className={`flex-1 py-2 rounded-lg border text-sm font-medium transition-all ${optClass(!!prefs.highlightTerms === opt.id)}`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <p className={`text-xs ${t.subtleText} mt-1.5`}>
              Underlines glossary terms that carry a note. Hover or tap one for the note
              as it stood at this chapter — nothing from later chapters.
            </p>

            {/* Scope — only meaningful while highlighting is on */}
            {prefs.highlightTerms && (
              <div className="mt-3">
                <div className="flex gap-2">
                  {[
                    { id: true,  label: 'Characters only' },
                    { id: false, label: 'All terms' },
                  ].map(opt => (
                    <button
                      key={String(opt.id)}
                      type="button"
                      aria-pressed={(prefs.highlightCharactersOnly !== false) === opt.id}
                      onClick={() => update('highlightCharactersOnly', opt.id)}
                      className={`flex-1 py-2 rounded-lg border text-sm font-medium transition-all ${optClass((prefs.highlightCharactersOnly !== false) === opt.id)}`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
                <p className={`text-xs ${t.subtleText} mt-1.5`}>
                  Characters are the categories this book tracks a gender for.
                </p>
              </div>
            )}
          </div>

          {/* Reading progress bar */}
          <div>
            <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Progress Bar</span>
            <div className="flex gap-2 mt-2" role="group" aria-label="Reading progress bar">
              {[
                { id: false, label: 'Off' },
                { id: true,  label: 'On'  },
              ].map(opt => (
                <button
                  key={String(opt.id)}
                  type="button"
                  aria-pressed={(prefs.showProgressBar !== false) === opt.id}
                  onClick={() => update('showProgressBar', opt.id)}
                  className={`flex-1 py-2 rounded-lg border text-sm font-medium transition-all ${optClass((prefs.showProgressBar !== false) === opt.id)}`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <p className={`text-xs ${t.subtleText} mt-1.5`}>
              Shows chapter reading progress along the top edge of the screen.
            </p>
          </div>

          {/* Source / Translation toggle */}
          {hasSource && (
            <div>
              <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Content</span>
              <div className="flex gap-2 mt-2">
                {[
                  { id: 'translated', label: 'Translation' },
                  { id: 'source',     label: 'Source' },
                  { id: 'both',       label: 'Both' },
                ].map(opt => (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={(prefs.contentMode || 'translated') === opt.id}
                    onClick={() => update('contentMode', opt.id)}
                    className={`flex-1 py-2 rounded-lg border text-sm font-medium transition-all ${optClass((prefs.contentMode || 'translated') === opt.id)}`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Keyboard shortcuts legend */}
          <div className={`pt-4 border-t ${t.panelBorder}`}>
            <span className={`text-xs font-medium ${t.subtleText} uppercase tracking-wider`}>Shortcuts</span>
            <dl className={`mt-2 space-y-1.5 text-xs ${t.subtleText}`}>
              <div className="flex items-center justify-between">
                <dt>Previous / Next chapter</dt>
                <dd className="flex gap-1">
                  <kbd className={`px-1.5 py-0.5 rounded border ${t.panelBorder} font-mono text-[11px]`}>←</kbd>
                  <kbd className={`px-1.5 py-0.5 rounded border ${t.panelBorder} font-mono text-[11px]`}>→</kbd>
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt>Search book</dt>
                <dd><kbd className={`px-1.5 py-0.5 rounded border ${t.panelBorder} font-mono text-[11px]`}>Ctrl+F</kbd></dd>
              </div>
              <div className="flex items-center justify-between">
                <dt>Close panel</dt>
                <dd><kbd className={`px-1.5 py-0.5 rounded border ${t.panelBorder} font-mono text-[11px]`}>Esc</kbd></dd>
              </div>
            </dl>
          </div>
        </div>
      </div>
    </>
  )
}
