// Where the Library's landing page lives.
//
// On the public reader process the Library IS the site root: "/" is its one
// canonical URL and the server 301s /library there (two URLs for one page
// was a standing duplicate-canonical conflict in Search Console). The admin
// host keeps /library, since its "/" is the dashboard. Book and chapter pages
// stay under /library/… on both.
//
// App.jsx sets the flag from /api/auth/status before it renders any route,
// so every caller sees the settled value.
let publicOnly = typeof document !== 'undefined' && !!document.getElementById('library-data')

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
