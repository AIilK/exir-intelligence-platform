import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { api, jalali, label, number, query, route, toman } from './api.js'
import './p02.css'

export function useP02Shell(user) {
  const enabled = user?.modules?.includes('hybridOperations')
  const id = enabled ? user.id : null
  const [snapshot, set] = useState(null)
  useEffect(() => {
    if (id == null) return undefined
    let cancelled = false
    let pending = null
    let delay = 30000
    let nextPoll = null
    let rerun = false
    const tick = async () => {
      if (pending || document.hidden || cancelled) return
      clearTimeout(nextPoll)
      pending = new AbortController()
      try {
        const config = await api('/config', { signal: pending.signal })
        delay = 30000
        if (!cancelled) set((prev) => ({ id, config, notices: prev?.id === id ? prev.notices : null }))
        try {
          const notices = await api('/notices', { signal: pending.signal })
          if (!cancelled) set({ id, config, notices })
        } catch (error) {
          if ([401, 403, 404].includes(error.status)) throw error
          if (!cancelled) set({ id, config, notices: null })
          delay = Math.min(delay * 2, 120000)
        }
      } catch {
        if (!cancelled) set({ id, config: null, unavailable: true })
        delay = Math.min(delay === 30000 ? 3000 : delay * 2, 30000)
      } finally {
        pending = null
        if (!cancelled) nextPoll = setTimeout(tick, rerun ? 0 : delay)
        rerun = false
      }
    }
    const refresh = () => {
      rerun = Boolean(pending)
      void tick()
    }
    void tick()
    window.addEventListener('focus', tick)
    document.addEventListener('visibilitychange', tick)
    window.addEventListener('p02-notice-refresh', refresh)
    return () => {
      cancelled = true
      pending?.abort()
      clearTimeout(nextPoll)
      window.removeEventListener('focus', tick)
      document.removeEventListener('visibilitychange', tick)
      window.removeEventListener('p02-notice-refresh', refresh)
    }
  }, [id])
  return snapshot?.id === id ? snapshot : null
}

export default function Notices({ snapshot }) {
  const [opened, setOpened] = useState(false)
  const [error, setError] = useState('')
  const baseline = useRef(null)
  const [announcement, setAnnouncement] = useState('')
  const items = snapshot.notices.items
  const newest = items[0]?.id || 0
  useEffect(() => {
    if (baseline.current == null || newest < baseline.current) {
      baseline.current = newest
      return
    }
    const previous = baseline.current
    baseline.current = newest
    if (newest <= previous || !items.some((item) => item.id > previous && !item.seen_at)) return
    const key = 'exir:p02:alert:' + snapshot.id
    const announce = () => {
      let last = 0
      try {
        last = Number(localStorage.getItem(key) || 0)
        if (newest > last) localStorage.setItem(key, String(newest))
      } catch {
        // A tab can still deduplicate its own observations when storage is disabled.
      }
      if (newest > last) setAnnouncement('اعلان تازه در کنترل عملیات هیبرید')
    }
    if (navigator.locks) void navigator.locks.request(key, announce)
    else announce()
  }, [newest, items, snapshot.id])
  return <div className="p02-bell">
    <button className="u-btn" type="button" onClick={() => setOpened(!opened)} aria-expanded={opened}>
      اعلان هیبرید{' '}
      <span className={snapshot.notices.unread > 0 ? 'p02-badge p02-badge-danger' : 'p02-badge'}>
        {number(snapshot.notices.unread)}
      </span>
    </button>
    <div role="status" className="p02-sr">{announcement}</div>
    {opened && <div className="u-card p02-bell-menu">
      <div className="p02-row" style={{ justifyContent: 'space-between', marginBottom: 6 }}>
        <strong>{snapshot.config.mode === 'fixture' ? 'اعلان‌های آزمایشی' : 'اعلان‌های هیبرید'}</strong>
        {snapshot.notices.unread > 1 && <button className="u-btn" type="button" onClick={async () => {
          try {
            await api('/notices/acknowledge-all', { method: 'POST' })
            window.dispatchEvent(new Event('p02-notice-refresh'))
            setError('')
          } catch (e) { setError(e.message) }
        }}>خواندن همه</button>}
      </div>
      {!items.length && <span>اعلانی وجود ندارد.</span>}
      {items.map((item) => <div key={item.id} className="p02-row p02-notice-item">
        <Link to={query(route, item.task_id ? { tab: 'tasks', task: item.task_id }
          : { tab: 'approval', case: item.case_key })} onClick={() => setOpened(false)}>
          <strong>
            {item.kind === 'candidate_daily' ? 'درخواست منتظر تأیید' : item.kind === 'approval' ? 'اعلان تأیید درخواست' : label(item.kind)}
            {item.case_number ? ` · شماره ${item.case_number}` : ''}
          </strong>
          <small className="u-sub">
            {[item.branch_name, item.customer_name, item.total != null ? toman(item.total) : null, item.stage_name].filter(Boolean).join(' · ') || jalali(item.created_at, true)}
          </small>
        </Link>
        {!item.seen_at && <button className="u-btn" onClick={async () => {
          try {
            await api('/notices/' + item.id + '/acknowledge', { method: 'POST' })
            window.dispatchEvent(new Event('p02-notice-refresh'))
            setError('')
          } catch (e) { setError(e.message) }
        }}>خواندم</button>}
      </div>)}
      {error && <span role="alert">{error}</span>}
    </div>}
  </div>
}

