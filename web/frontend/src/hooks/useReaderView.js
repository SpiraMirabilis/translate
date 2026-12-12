import { useEffect, useRef } from 'react'
import { publicApi } from '../services/api'

const VIEW_DWELL_MS = 3000

export function useReaderView(enabled, bookId, currentNum, renderedNum) {
  const beaconedRef = useRef(new Map())
  useEffect(() => {
    if (!enabled || currentNum == null || renderedNum !== currentNum) return
    const key = bookId + '/' + currentNum
    // Match ViewLogger's 30-minute window. A permanent set lost later
    // rereads in long-lived tabs. Don't count time spent in background.
    let timer
    let active = true
    const send = async (retry = false) => {
      if (!active || document.visibilityState !== 'visible') return
      const last = beaconedRef.current.get(key)
      if (last != null && Date.now() - last < 1800000) return
      try {
        await publicApi.recordChapterView(bookId, currentNum)
        beaconedRef.current.set(key, Date.now())
      } catch (error) {
        if (active && !retry && (!error.status || error.status >= 500)) {
          timer = setTimeout(() => send(true), 6000)
        }
      }
    }
    const arm = () => {
      clearTimeout(timer)
      if (document.visibilityState === 'visible') timer = setTimeout(send, VIEW_DWELL_MS)
    }
    document.addEventListener('visibilitychange', arm)
    arm()
    return () => {
      active = false
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', arm)
    }
  }, [enabled, bookId, currentNum, renderedNum])
}
