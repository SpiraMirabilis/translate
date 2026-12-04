// Where the Library's landing page lives.
//
// On the public reader process the Library IS the site root: "/" is its one
// canonical URL and the server 301s /library there (two URLs for one page
// was a standing duplicate-canonical conflict in Search Console). The admin
// host keeps /library, since its "/" is the dashboard. Book and chapter pages
// stay under /library/… on both.
//
// On the public reader process the server stamps <html data-reader-host> on
// every HTML page (web/app_factory.py::_public_page), so this is known
// synchronously on frame 0 for /, /library/book/*, /library/read/*, and
// /library/about — before /api/auth/status resolves. App.jsx also refreshes
// the flag from /api/auth/status when it settles.
let publicOnly =
  typeof document !== 'undefined' &&
  (document.documentElement.hasAttribute('data-reader-host') ||
    !!document.getElementById('library-data'))

export function setPublicOnly(value) {
  publicOnly = !!value
}

export function isPublicOnly() {
  return publicOnly
}

/** The Library landing path, with an optional "?query" suffix. */
export function libraryHome(query = '') {
  return (publicOnly ? '/' : '/library') + query
}
