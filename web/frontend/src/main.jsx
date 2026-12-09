import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import './fonts.css'
import './index.css'
import { consumeTransferFragment } from './lib/siteTransfer'

// Before the first render: a reader arriving from the old domain's /transfer
// page brings their localStorage along in the URL fragment (lib/siteTransfer.js).
consumeTransferFragment()

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
)

// Tell the pre-render fallback watchdog (see index.html) that the SPA mounted,
// and remove the fallback banner if a slow load caused it to appear first.
// Removing #ssr happens in App's layout effect once React has actually
// committed into #root, so crawlers and slow connections never see a blank
// gap if mounting fails or is still in progress.
window.__APP_RENDERED = true
const fb = document.getElementById('spa-fallback')
if (fb) fb.style.display = 'none'
