import { useEffect } from 'react'
import { useLocalStorage } from './useLocalStorage'

const DEFAULTS = {
  fontSize: 18,
  fontFamily: 'serif',
  theme: 'dark',
  lineHeight: 1.8,
  // Gap between paragraphs, in rem. 2 is the long-standing reader default;
  // 0 drops the blank line entirely (single-spaced, book-style).
  paragraphSpacing: 2,
  margins: 'medium',
  disableAnnotations: false,
  // Glossary term highlights: on by default, scoped to characters — the
  // category set most readers lose track of. Only terms carrying a note are
  // marked, so the prose stays clean.
  highlightTerms: true,
  highlightCharactersOnly: true,
  // 2px reading progress bar pinned to the top viewport edge.
  showProgressBar: true,
}

// Responsive horizontal padding lets the Margins setting visibly take effect on
// phones as well as wide desktop viewports.
const MARGIN_CLASS = {
  narrow: 'max-w-4xl px-3 sm:px-6',
  medium: 'max-w-2xl px-5 sm:px-8',
  wide:   'max-w-lg px-8 sm:px-10',
}

const THEME_CLASSES = {
  dark:  { bg: 'bg-slate-900',  text: 'text-slate-200',   accent: 'border-slate-700' },
  light: { bg: 'bg-stone-50',   text: 'text-gray-900',    accent: 'border-stone-200' },
  sepia: { bg: 'bg-amber-50',   text: 'text-amber-950',   accent: 'border-amber-200' },
}

const THEME_META_COLOR = {
  dark:  '#0f172a',
  light: '#fafaf9',
  sepia: '#fffbeb',
}

export const FONT_MAP = {
  serif: '"Literata", Georgia, "Times New Roman", serif',
  // The reader's serif before Literata became the default (2026-11-30) —
  // kept as an option for readers who preferred it.
  georgia: 'Georgia, "Times New Roman", serif',
  sans:  '"Inter", system-ui, -apple-system, sans-serif',
  mono:  '"JetBrains Mono", "Fira Code", monospace',
}

// The reader theme is written onto <html>/<body> (data-theme, the `dark` class,
// inline backgrounds) so the page behind the reader matches it. The admin app
// shares that document and is always dark, so when the last component using
// the theme unmounts, the document goes back to the shell's own state.
// Counted rather than reset per unmount: Reader and its settings modal both
// use this hook, and closing the modal must not strip the open Reader's theme.
let documentThemeUsers = 0

function resetDocumentTheme() {
  const el = document.documentElement
  el.removeAttribute('data-theme')
  el.classList.add('dark')
  el.style.removeProperty('color-scheme')
  el.style.removeProperty('background-color')
  if (document.body) document.body.style.removeProperty('background-color')
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) meta.setAttribute('content', THEME_META_COLOR.dark)
}

export function useReaderPrefs() {
  const [prefs, setPrefs] = useLocalStorage('reader-prefs', DEFAULTS)

  const merged = { ...DEFAULTS, ...prefs }
  const themeKey = THEME_CLASSES[merged.theme] ? merged.theme : 'dark'
  const theme = THEME_CLASSES[themeKey]

  useEffect(() => {
    if (typeof document === 'undefined') return
    const el = document.documentElement
    const bgHex = THEME_META_COLOR[themeKey]
    documentThemeUsers += 1
    el.setAttribute('data-theme', themeKey)
    el.classList.toggle('dark', themeKey === 'dark')
    el.style.colorScheme = themeKey === 'dark' ? 'dark' : 'light'
    el.style.backgroundColor = bgHex
    if (document.body) {
      document.body.style.backgroundColor = bgHex
    }
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', bgHex)
    return () => {
      documentThemeUsers -= 1
      if (documentThemeUsers === 0) resetDocumentTheme()
    }
  }, [themeKey])

  const contentStyle = {
    fontSize: `${merged.fontSize}px`,
    lineHeight: merged.lineHeight,
    '--para-gap': `${merged.paragraphSpacing}rem`,
    '--para-indent': merged.paragraphSpacing === 0 ? '1.5em' : '0',
    fontFamily: FONT_MAP[merged.fontFamily] || FONT_MAP.serif,
  }

  const marginClass = MARGIN_CLASS[merged.margins] || MARGIN_CLASS.medium

  return { prefs: { ...merged, theme: themeKey }, setPrefs, theme, contentStyle, marginClass, DEFAULTS }
}
