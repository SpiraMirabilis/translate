// Unified per-theme Tailwind tokens for all public pages (Library, BookDetail,
// About, NotFound) and all Reader drawers/modals (TOC, Settings, Search, Terms,
// Comments, ReportError, Recommend, FootnotePopover).
// Every secondary/muted foreground meets WCAG AA (>=4.5:1) against its surface.
export const LIBRARY_THEME = {
  light: {
    pageBg: 'bg-stone-50',
    headerBg: 'bg-white/90', headerBorder: 'border-stone-200',
    subtitle: 'text-gray-600', cardBg: 'bg-stone-200',
    placeholderIcon: 'text-white/75', placeholderText: 'text-white/95',
    title: 'text-gray-900', titleHover: 'group-hover:text-indigo-600',
    bodyText: 'text-gray-800',
    author: 'text-gray-600', chapters: 'text-gray-600', meta: 'text-gray-600',
    toggleBg: 'bg-stone-100', toggleActive: 'bg-white text-indigo-600 shadow-sm',
    toggleInactive: 'text-gray-600 hover:text-gray-900',
    chip: 'bg-stone-100 text-gray-700 hover:bg-stone-200 border-transparent',
    chipActive: 'bg-indigo-600 text-white border-indigo-600 hover:bg-indigo-500',
    chipCount: 'text-gray-500',
    searchBg: 'bg-stone-100 focus-within:bg-white', searchText: 'text-gray-900 placeholder:text-gray-500',
    searchBorder: 'border-stone-200 focus-within:border-indigo-500',
    selectBg: 'bg-stone-100 text-gray-800 border-stone-200',
    shelfTitle: 'text-gray-900', shelfMeta: 'text-gray-600',
    shelfFade: 'from-stone-50',
    shelfButton: 'bg-white/95 hover:bg-white text-gray-700 hover:text-indigo-600 border-stone-200 hover:border-indigo-300 shadow-md',
    progressTrack: 'bg-stone-300', progressFill: 'bg-indigo-600',
    divider: 'border-stone-200', skeleton: 'bg-stone-200',
    // Actions & detail surfaces
    btnPrimary: 'bg-indigo-600 hover:bg-indigo-700 text-white',
    btnSecondary: 'bg-stone-200/80 hover:bg-stone-300/80 text-gray-800',
    chapterRow: 'hover:bg-stone-100',
    chapterNum: 'text-gray-500',
    chapterTitle: 'text-gray-800',
    progressHighlight: 'bg-indigo-50 border-l-2 border-indigo-500',
    description: 'text-gray-700',
    sectionTitle: 'text-gray-900',
    link: 'text-indigo-600 hover:text-indigo-700',
    // Drawer & modal tokens
    panelBg: 'bg-white',
    panelSurface: 'bg-stone-50',
    panelBorder: 'border-stone-200',
    hoverBg: 'hover:bg-stone-100',
    activeBg: 'bg-indigo-50 text-indigo-700',
    activeOption: 'border-indigo-500 bg-indigo-50 text-indigo-700',
    hoverTextPrimary: 'hover:text-gray-900',
    modalBg: 'bg-white', modalText: 'text-gray-900', modalBorder: 'border-stone-200',
    inputBg: 'bg-white', inputBorder: 'border-stone-300', inputText: 'text-gray-900 placeholder:text-gray-500',
    labelText: 'text-gray-700', subtleText: 'text-gray-600', turnstileTheme: 'light',
    errorButton: 'bg-stone-100 text-gray-800 hover:bg-stone-200 border-stone-300',
    toastBg: 'bg-white text-gray-900',
  },
  sepia: {
    pageBg: 'bg-amber-50',
    headerBg: 'bg-amber-100/90', headerBorder: 'border-amber-200',
    subtitle: 'text-amber-900/80', cardBg: 'bg-amber-200/50',
    placeholderIcon: 'text-white/75', placeholderText: 'text-white/95',
    title: 'text-amber-950', titleHover: 'group-hover:text-indigo-700',
    bodyText: 'text-amber-950/90',
    author: 'text-amber-900/80', chapters: 'text-amber-900/75', meta: 'text-amber-900/75',
    toggleBg: 'bg-amber-200/60', toggleActive: 'bg-amber-50 text-amber-950 shadow-sm',
    toggleInactive: 'text-amber-900/75 hover:text-amber-950',
    chip: 'bg-amber-200/60 text-amber-950/85 hover:bg-amber-200 border-transparent',
    chipActive: 'bg-amber-900 text-amber-50 border-amber-900 hover:bg-amber-800',
    chipCount: 'text-amber-900/70',
    searchBg: 'bg-amber-200/45 focus-within:bg-amber-50', searchText: 'text-amber-950 placeholder:text-amber-900/55',
    searchBorder: 'border-amber-300/80 focus-within:border-amber-600',
    selectBg: 'bg-amber-200/60 text-amber-950 border-amber-300/80',
    shelfTitle: 'text-amber-950', shelfMeta: 'text-amber-900/75',
    shelfFade: 'from-amber-50',
    shelfButton: 'bg-amber-50/95 hover:bg-amber-100 text-amber-950 hover:text-indigo-700 border-amber-300 hover:border-amber-500 shadow-md',
    progressTrack: 'bg-amber-300/70', progressFill: 'bg-amber-800',
    divider: 'border-amber-200', skeleton: 'bg-amber-200/60',
    btnPrimary: 'bg-indigo-600 hover:bg-indigo-700 text-white',
    btnSecondary: 'bg-amber-200/70 hover:bg-amber-200 text-amber-950',
    chapterRow: 'hover:bg-amber-100/70',
    chapterNum: 'text-amber-900/70',
    chapterTitle: 'text-amber-950',
    progressHighlight: 'bg-amber-200/60 border-l-2 border-amber-700',
    description: 'text-amber-950/90',
    sectionTitle: 'text-amber-950',
    link: 'text-indigo-700 hover:text-indigo-800',
    // Drawer & modal tokens (warm parchment — never stark white!)
    panelBg: 'bg-amber-50',
    panelSurface: 'bg-amber-100/60',
    panelBorder: 'border-amber-200',
    hoverBg: 'hover:bg-amber-200/50',
    activeBg: 'bg-amber-200/70 text-amber-950 font-medium',
    activeOption: 'border-amber-700 bg-amber-200/60 text-amber-950',
    hoverTextPrimary: 'hover:text-amber-950',
    modalBg: 'bg-amber-50', modalText: 'text-amber-950', modalBorder: 'border-amber-200',
    inputBg: 'bg-amber-100/50', inputBorder: 'border-amber-300', inputText: 'text-amber-950 placeholder:text-amber-900/55',
    labelText: 'text-amber-900', subtleText: 'text-amber-900/80', turnstileTheme: 'light',
    errorButton: 'bg-amber-200/70 text-amber-950 hover:bg-amber-200 border-amber-300',
    toastBg: 'bg-amber-50 text-amber-950',
  },
  dark: {
    pageBg: 'bg-slate-900',
    headerBg: 'bg-slate-800/85', headerBorder: 'border-slate-700',
    subtitle: 'text-slate-300', cardBg: 'bg-slate-800',
    placeholderIcon: 'text-white/65', placeholderText: 'text-white/90',
    title: 'text-slate-100', titleHover: 'group-hover:text-indigo-400',
    bodyText: 'text-slate-200',
    author: 'text-slate-300', chapters: 'text-slate-400', meta: 'text-slate-400',
    toggleBg: 'bg-slate-800', toggleActive: 'bg-slate-700 text-slate-100 shadow-sm',
    toggleInactive: 'text-slate-400 hover:text-slate-200',
    chip: 'bg-slate-800 text-slate-200 hover:bg-slate-700 border-transparent',
    chipActive: 'bg-indigo-500 text-white border-indigo-500 hover:bg-indigo-400',
    chipCount: 'text-slate-400',
    searchBg: 'bg-slate-800 focus-within:bg-slate-800', searchText: 'text-slate-100 placeholder:text-slate-400',
    searchBorder: 'border-slate-700 focus-within:border-indigo-400',
    selectBg: 'bg-slate-800 text-slate-200 border-slate-700',
    shelfTitle: 'text-slate-100', shelfMeta: 'text-slate-400',
    shelfFade: 'from-slate-900',
    shelfButton: 'bg-slate-800/95 hover:bg-slate-700 text-slate-200 hover:text-indigo-400 border-slate-700 hover:border-indigo-400/60 shadow-lg shadow-black/40',
    progressTrack: 'bg-slate-700', progressFill: 'bg-indigo-400',
    divider: 'border-slate-800', skeleton: 'bg-slate-800',
    btnPrimary: 'bg-indigo-600 hover:bg-indigo-500 text-white',
    btnSecondary: 'bg-slate-700 hover:bg-slate-600 text-slate-100',
    chapterRow: 'hover:bg-slate-800/60',
    chapterNum: 'text-slate-400',
    chapterTitle: 'text-slate-200',
    progressHighlight: 'bg-slate-800 border-l-2 border-indigo-400',
    description: 'text-slate-300',
    sectionTitle: 'text-slate-100',
    link: 'text-indigo-400 hover:text-indigo-300',
    // Drawer & modal tokens
    panelBg: 'bg-slate-800',
    panelSurface: 'bg-slate-900/50',
    panelBorder: 'border-slate-700',
    hoverBg: 'hover:bg-slate-700',
    activeBg: 'bg-indigo-600/20 text-indigo-300',
    activeOption: 'border-indigo-500 bg-indigo-500/15 text-indigo-300',
    hoverTextPrimary: 'hover:text-slate-100',
    modalBg: 'bg-slate-800', modalText: 'text-slate-100', modalBorder: 'border-slate-700',
    inputBg: 'bg-slate-900', inputBorder: 'border-slate-600', inputText: 'text-slate-100 placeholder:text-slate-400',
    labelText: 'text-slate-300', subtleText: 'text-slate-400', turnstileTheme: 'dark',
    errorButton: 'bg-slate-800 text-slate-200 hover:bg-slate-700 border-slate-700',
    toastBg: 'bg-slate-800 text-slate-100',
  },
}

export function getPublicTheme(themeName) {
  return LIBRARY_THEME[themeName] || LIBRARY_THEME.dark
}

// Deterministic cover stand-in for books without artwork: a hue from the id,
// so three coverless books stop looking like one.
export function placeholderStyle(id, themeName) {
  const h = (Number(id) * 47) % 360
  const [l1, l2] = themeName === 'dark' ? [28, 18] : themeName === 'sepia' ? [42, 30] : [48, 36]
  return { background: `linear-gradient(135deg, hsl(${h} 35% ${l1}%), hsl(${(h + 40) % 360} 40% ${l2}%))` }
}

const STATUS_BY_THEME = {
  dark: {
    completed:       'bg-emerald-500/20 text-emerald-300',
    hiatus:          'bg-amber-500/20 text-amber-300',
    dropped:         'bg-rose-500/20 text-rose-300',
    'ongoing-trial': 'bg-cyan-500/20 text-cyan-300',
  },
  light: {
    completed:       'bg-emerald-100 text-emerald-800',
    hiatus:          'bg-amber-100 text-amber-800',
    dropped:         'bg-rose-100 text-rose-800',
    'ongoing-trial': 'bg-cyan-100 text-cyan-800',
  },
  sepia: {
    completed:       'bg-emerald-200/60 text-emerald-900',
    hiatus:          'bg-amber-200/80 text-amber-950',
    dropped:         'bg-rose-200/60 text-rose-900',
    'ongoing-trial': 'bg-cyan-200/60 text-cyan-900',
  },
}

export function statusChipClass(status, themeName = 'dark') {
  const map = STATUS_BY_THEME[themeName] || STATUS_BY_THEME.dark
  return map[status] || (themeName === 'dark' ? 'bg-slate-700 text-slate-300' : 'bg-stone-200 text-gray-700')
}

export const STATUS_CHIP = STATUS_BY_THEME.dark
