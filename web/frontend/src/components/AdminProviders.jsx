import { Outlet } from 'react-router-dom'
import HarnessDialog from './HarnessDialog'
import WsQueryBridge from './WsQueryBridge'
import { JobsProvider } from '../hooks/useJobs'

/**
 * Admin-only providers (WebSocket query invalidation + background jobs).
 * Lazy-loaded from App.jsx so the public reader bundle never ships them.
 */
export default function AdminProviders() {
  return (
    <>
      <HarnessDialog />
      <WsQueryBridge />
      <JobsProvider>
        <Outlet />
      </JobsProvider>
    </>
  )
}
