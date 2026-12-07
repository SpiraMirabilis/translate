import { useEffect } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowLeft, BookOpen, Github, Mail, Sun, Moon, Sunset } from 'lucide-react'
import { useReaderPrefs } from '../hooks/useReaderPrefs'
import { useSite } from '../App'
import { getPublicTheme } from '../components/library/theme'
import { libraryHome } from '../lib/libraryHome'
import PublicFooter from '../components/library/PublicFooter'

const REPO_URL = 'https://github.com/SpiraMirabilis/translate'

const THEME_TOGGLE = [
  { id: 'light', icon: Sun,    label: 'Light' },
  { id: 'sepia', icon: Sunset, label: 'Sepia' },
  { id: 'dark',  icon: Moon,   label: 'Dark'  },
]

export default function About() {
  const navigate = useNavigate()
  const { prefs, setPrefs, theme } = useReaderPrefs()
  const { site_name, public_site_name, nu_forum_username, contact_email, abuse_email } = useSite()
  const t = getPublicTheme(prefs.theme)

  useEffect(() => {
    document.title = `About Us — ${public_site_name}`
    return () => { document.title = site_name }
  }, [public_site_name, site_name])

  const h2 = `text-lg font-semibold ${t.title} mt-8 mb-2`
  const p = `${t.bodyText} leading-relaxed`

  return (
    <div className={`min-h-screen ${theme.bg} ${theme.text} transition-colors duration-300`}>
      <a
        href="#about-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-1.5 focus:rounded-md focus:bg-indigo-600 focus:text-white focus:text-sm"
      >
        Skip to main content
      </a>
      <header className={`${t.headerBg} border-b ${t.headerBorder} shadow-sm transition-colors duration-300`}>
        <div className="max-w-3xl mx-auto px-4 sm:px-6 py-4 flex items-center justify-between gap-4">
          <Link to={libraryHome()} className={`inline-flex items-center gap-2 text-sm font-medium ${t.link} transition-colors`}>
            <ArrowLeft size={16} /> Library
          </Link>
          <div className={`flex items-center gap-0.5 ${t.toggleBg} rounded-lg p-1 transition-colors duration-300`} role="group" aria-label="Color theme">
            {THEME_TOGGLE.map(({ id, icon: Icon, label }) => (
              <button key={id} type="button" onClick={() => setPrefs(prev => ({ ...prev, theme: id }))} title={label} aria-label={`${label} theme`} aria-pressed={prefs.theme === id}
                className={`p-2 rounded-md transition-all duration-200 ${prefs.theme === id ? t.toggleActive : t.toggleInactive}`}>
                <Icon size={16} />
              </button>
            ))}
          </div>
        </div>
      </header>

      <main id="about-main" className="max-w-3xl mx-auto px-4 sm:px-6 py-10">
        <div className="flex items-center gap-3">
          <BookOpen size={28} className={`${t.accentText} shrink-0`} />
          <h1 className={`font-serif text-2xl sm:text-3xl font-semibold ${t.title} tracking-tight`}>About Us</h1>
        </div>

        <p className={`${p} mt-6`}>
          {public_site_name} is run by a small team of readers. We translate web novels,
          mostly Chinese, that we find interesting and want to read in English ourselves.
          The catalog follows our tastes rather than any schedule, so if you like what you
          find here, there is a good chance we like the same things.
        </p>

        <h2 className={h2}>How we translate</h2>
        <p className={p}>
          Every translation is produced with a combination of large language models, a
          custom pipeline we built for this work, and human editing:
        </p>
        <ul className={`${p} mt-3 space-y-2 list-disc pl-5`}>
          <li>
            <span className={`font-medium ${t.title}`}>Language models</span> produce the
            first draft of each chapter.
          </li>
          <li>
            <span className={`font-medium ${t.title}`}>The pipeline</span> keeps each book
            consistent: it maintains a glossary of names, places, techniques and titles
            for every novel and feeds it back into each chapter, so a character is called
            the same thing in chapter 900 as in chapter 9.
          </li>
          <li>
            <span className={`font-medium ${t.title}`}>Human editors</span> review the
            output, correct terminology across whole books, and add footnotes where a
            reference would otherwise be lost in translation.
          </li>
        </ul>
        <p className={`${p} mt-3`}>
          No process is perfect. If you spot a wrong name, a mistranslation or a typo,
          please use the Report an Error button in the reader or on the Library page;
          quoting the exact wording helps us find it quickly.
        </p>

        <h2 className={h2}>Open source</h2>
        <p className={p}>
          The translation pipeline and this website are open source.
        </p>
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer"
          className="mt-4 inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 transition-colors">
          <Github size={16} /> SpiraMirabilis/translate on GitHub
        </a>

        <h2 className={h2}>Suggest a novel</h2>
        <p className={p}>
          Know a novel we should pick up? Use{' '}
          <button
            type="button"
            onClick={() => navigate(libraryHome('?modal=recommend'))}
            className="text-indigo-500 hover:underline"
          >
            Recommend a Novel
          </button>.
          We read every suggestion, though we can only take on a few.
        </p>

        {(contact_email || abuse_email || nu_forum_username) && <h2 className={h2}>Contact</h2>}
        <dl className={`${p} space-y-2`}>
          {/* Addresses come from Settings → Email Notifications; blank hides a line. */}
          {contact_email && (
            <div className="flex flex-wrap items-baseline gap-x-2">
              <dt>General questions and feedback:</dt>
              <dd>
                <a href={`mailto:${contact_email}`} className="inline-flex items-center gap-1.5 text-indigo-500 hover:underline">
                  <Mail size={14} /> {contact_email}
                </a>
              </dd>
            </div>
          )}
          {abuse_email && (
            <div className="flex flex-wrap items-baseline gap-x-2">
              <dt>Copyright (DMCA) notices and abuse reports:</dt>
              <dd>
                <a href={`mailto:${abuse_email}`} className="inline-flex items-center gap-1.5 text-indigo-500 hover:underline">
                  <Mail size={14} /> {abuse_email}
                </a>
              </dd>
            </div>
          )}
          {/* NovelUpdates verifies a translation group by this line on its site
              (Settings → NovelUpdates; blank hides it). */}
          {nu_forum_username && (
            <div className="flex flex-wrap items-baseline gap-x-2">
              <dt>NUF username:</dt>
              <dd>{nu_forum_username}</dd>
            </div>
          )}
        </dl>
      </main>

      <PublicFooter t={t} siteName={public_site_name} className="max-w-3xl" />
    </div>
  )
}
