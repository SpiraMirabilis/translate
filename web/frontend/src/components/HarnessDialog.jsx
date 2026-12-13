import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../services/api'

const seenKey = 't9:harness-offer:v1'

function useHarnesses() {
  return useQuery({
    queryKey: ['harnesses'],
    queryFn: api.harnesses,
    refetchInterval: query => query.state.data?.some(item => item.installing) ? 1500 : false,
  })
}

export function ManageHarnesses() {
  const { data } = useHarnesses()
  if (!data?.length) return null
  return <button className="btn-secondary mb-4" onClick={() =>
    window.dispatchEvent(new CustomEvent('api:missing-harnesses', { detail: [] }))
  }>Manage coding agents</button>
}

function CodexLogin() {
  const [login, setLogin] = useState(null)
  const closed = useRef(false)
  const ticket = useRef(null)
  const timer = useRef(null)
  useEffect(() => {
    closed.current = false
    return () => {
      closed.current = true
      clearTimeout(timer.current)
      if (ticket.current) api.pollCodexLogin(ticket.current, true).catch(() => {})
      ticket.current = null
    }
  }, [])

  async function start() {
    setLogin({ status: 'waiting' })
    try {
      const result = await api.startCodexLogin()
      if (closed.current) {
        await api.pollCodexLogin(result.ticket, true)
        return
      }
      ticket.current = result.ticket
      async function poll() {
        try {
          const state = await api.pollCodexLogin(result.ticket)
          if (ticket.current !== result.ticket) return
          setLogin(state)
          if (state.status === 'waiting') timer.current = setTimeout(poll, 1500)
          else ticket.current = null
        } catch (e) {
          if (!closed.current) {
            api.pollCodexLogin(result.ticket, true).catch(() => {})
            ticket.current = null
            setLogin({ error: e.message })
          }
        }
      }
      poll()
    } catch (e) {
      setLogin({ error: e.message })
    }
  }

  if (login?.status === 'complete') return <p>Signed in to Codex.</p>
  if (login?.status === 'waiting') return login.code ? (
    <div className="space-y-2">
      <p>Only continue if you started this login for this server. Never share the code.</p>
      <a className="underline text-indigo-300" href="https://auth.openai.com/codex/device"
        target="_blank" rel="noreferrer">Open OpenAI sign-in</a> and enter
      <code className="block text-xl tracking-widest select-all">{login.code}</code>
      <p>Waiting for approval. Closing this dialog cancels sign-in.</p>
    </div>
  ) : <p>Requesting a device code…</p>
  return (
    <>
      {login && <p role="alert">{login.error || 'Login failed or expired. Try again or use the terminal command.'}</p>}
      <button className="btn-secondary" onClick={start}>Sign in with Codex</button>
    </>
  )
}

function Tool({ item, refresh }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function install() {
    setBusy(true)
    setError('')
    try {
      await api.installHarness(item.provider)
      await refresh()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="border-t border-slate-700 py-4 space-y-2">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">{item.title}</h3>
        {item.installed ? <span className="text-emerald-300">Installed</span> :
          <button className="btn-primary" disabled={busy || item.installing} onClick={install}>
            {busy || item.installing ? 'Installing…' : 'Install'}
          </button>}
      </div>
      {(error || item.error) && <p role="alert" className="text-red-300">{error || item.error}</p>}
      {item.installed && <>
        {item.provider === 'codex' && <CodexLogin />}
        <p className="text-slate-300">Terminal sign-in (if needed)</p>
        <code className="block break-words select-all">{item.login}</code>
      </>}
    </section>
  )
}

export default function HarnessDialog() {
  const { data, refetch, error } = useHarnesses()
  const [requested, setRequested] = useState(null)
  const dialog = useRef(null)
  const offered = useRef(false)
  useEffect(() => {
    function show(event) {
      setRequested(event.detail)
      refetch()
    }
    window.addEventListener('api:missing-harnesses', show)
    return () => window.removeEventListener('api:missing-harnesses', show)
  }, [refetch])
  useEffect(() => {
    if (offered.current || !data?.some(item => !item.installed)) return
    offered.current = true
    try {
      if (localStorage.getItem(seenKey)) return
      localStorage.setItem(seenKey, '1')
    } catch { /* Storage disabled. Offer once per mount. */ }
    setRequested(previous => previous ?? [])
  }, [data])
  useEffect(() => {
    if (requested) dialog.current.showModal()
  }, [requested])
  if (!requested) return null
  return (
    <dialog ref={dialog} aria-labelledby="agents-title" onClose={() => setRequested(null)}
      className="m-auto rounded-xl bg-slate-900 text-slate-100 p-6 w-[min(32rem,92vw)] backdrop:bg-black/60 text-sm">
      <h2 id="agents-title" className="text-xl font-semibold mb-2">Coding agents</h2>
      <p className="mb-4 text-slate-300">{requested.length
        ? 'Install the required tools, sign in, then retry your request.'
        : 'Choose which tools to download to this container’s data volume. API-key providers work without them. You can return here from Settings → API providers.'}</p>
      {error && <button className="btn-secondary" onClick={() => refetch()}>Retry loading tools</button>}
      {data?.filter(item => !requested.length || requested.includes(item.provider)).map(item =>
        <Tool key={item.provider} item={item} refresh={refetch} />)}
      <div className="flex justify-end">
        <button className="btn-secondary" onClick={() => dialog.current.close()}>Close</button>
      </div>
    </dialog>
  )
}
