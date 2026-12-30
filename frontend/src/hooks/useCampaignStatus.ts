import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { active, type Campaign, type Status } from '../types/campaign'

// Each read owns its timer. A mutation aborts stale reads and never gets retried.
export function useCampaignStatus(id: string) {
  const [campaign, set] = useState<Campaign>()
  const [error, fail] = useState('')
  const [pollError, pollFail] = useState('')
  const [pending, busy] = useState(false)
  const [version, reload] = useState(0)
  const [checking, check] = useState(true)
  useEffect(() => {
    const ctrl = new AbortController()
    const { signal } = ctrl
    api
      .get(id, signal)
      .then((data) => {
        if (!signal.aborted) {
          set(data)
          pollFail('')
        }
      })
      .catch((e) => {
        if (!signal.aborted) pollFail(e.message)
      })
      .finally(() => {
        if (!signal.aborted) check(false)
      })
    return () => ctrl.abort()
  }, [id, version])
  const running = !!campaign && active(campaign)
  useEffect(() => {
    if (!running || pending || checking) return
    const ctrl = new AbortController()
    let timer: number
    async function poll() {
      try {
        const next = await api.status(id, ctrl.signal)
        if (ctrl.signal.aborted) return
        set((c) => c && { ...c, ...next })
        pollFail('')
        if (!active(next)) return
      } catch (e) {
        if (ctrl.signal.aborted) return
        pollFail((e as Error).message)
      }
      timer = window.setTimeout(poll, 4000)
    }
    timer = window.setTimeout(poll, 4000)
    return () => {
      ctrl.abort()
      clearTimeout(timer)
    }
  }, [id, running, pending, checking, version])
  function refresh() {
    fail('')
    pollFail('')
    check(true)
    reload((n) => n + 1)
  }
  async function act(operation: () => Promise<Status>) {
    if (pending || checking) return
    busy(true)
    fail('')
    pollFail('')
    try {
      const next = await operation()
      set((c) => c && { ...c, ...next })
    } catch (e) {
      fail((e as Error).message)
      // A failed response can mask an accepted write. Re-read the stored state.
      check(true)
      reload((n) => n + 1)
    } finally {
      busy(false)
    }
  }
  return { campaign, pending: pending || checking, error: error || pollError, refresh, act }
}
