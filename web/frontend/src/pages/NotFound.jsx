import { Link } from 'react-router-dom'
import { useReaderPrefs } from '../hooks/useReaderPrefs'
import { getPublicTheme } from '../components/library/theme'
import { libraryHome } from '../lib/libraryHome'

// Mirror of web/frontend/public/404.html (Apache ErrorDocument 404).
// Theme-aware in the SPA so Light and Sepia readers get a cohesive surface.
export default function NotFound({ publicLibrary = false }) {
  const { prefs, theme } = useReaderPrefs()
  const t = getPublicTheme(prefs.theme)
  const homeTo = publicLibrary ? libraryHome() : '/'
  const homeLabel = publicLibrary ? 'Library' : 'Dashboard'

  return (
    <div className={`min-h-screen ${theme.bg} ${theme.text} flex items-center justify-center p-4 transition-colors duration-300`}>
      <div className={`w-full max-w-2xl ${t.panelBg} border ${t.panelBorder} rounded-xl overflow-hidden shadow-xl`}>
        <img
          src="/404.png"
          alt="A cultivator searches an old library for a missing scroll."
          className="w-full h-auto block"
        />
        <div className="p-6 sm:p-8 text-center">
          <p className={`${t.bodyText} mb-6`}>
            This scroll seems to have gone missing from the archives.
          </p>
          <Link
            to={homeTo}
            className="inline-block px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-sm font-medium transition-colors"
          >
            Return to the {homeLabel}
          </Link>
        </div>
      </div>
    </div>
  )
}
