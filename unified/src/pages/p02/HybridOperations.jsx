import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { api, jalali, label, number, query, route, scopeLabel, useP02Data } from './api.js'
import { CaseBrowser, State } from './Cases.jsx'
import FieldVisits from './FieldVisits.jsx'
import MorningBrief from './MorningBrief.jsx'
import StockWatch from './StockWatch.jsx'
import SupplyTracking from './SupplyTracking.jsx'
import Tasks from './Tasks.jsx'
import './p02.css'

const tabs = [
  ['overview', 'نمای عملیات'], ['approval', label('approval')], ['order', label('order')],
  ['supply', label('supply')], ['field', label('field')], ['watch', label('watch')],
  ['tasks', 'پیگیری‌ها و وظایف'], ['reminders', 'یادآوری‌ها'],
  ['correspondence', 'مکاتبات'], ['health', 'سلامت منابع و ارزیابی'],
]

export default function HybridOperations() {
  const [params] = useSearchParams()
  const key = params.get('tab')
  const tab = tabs.some(([id]) => id === key) ? key : 'overview'
  const focus = params.get('focus')
  const [revision, bump] = useState(0)
  const config = useP02Data('/config')
  const changed = () => bump((value) => value + 1)
  const selectedCase = params.get('case')
  const candidateEnabled = Boolean(
    config.data &&
    config.data.mode !== 'fixture' &&
    config.data.feeds.includes('approval')
  )

  useEffect(() => {
    if (!candidateEnabled && !config.data?.feeds?.includes('order')) return undefined
    if (!['overview', 'approval', 'order'].includes(tab)) return undefined
    if (selectedCase && (
      !['approval', 'order'].includes(tab) || config.data?.workflow
    )) return undefined

    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        bump(value => value + 1)
      }
    }, 300000)

    return () => window.clearInterval(timer)
  }, [candidateEnabled, config.data, tab, selectedCase])
  return <div dir="rtl" className="p02">
    <header className="p02-head">
      <div>
        <span className="u-crumb">فروش کارآمد · هیبرید</span>
        <h1>کنترل عملیات هیبرید</h1>
        <p className="u-note">شواهد، مسئول پیگیری و اقدام بعدی</p>
      </div>
      {config.data && <span className={'u-btn' + (config.data.mode === 'fixture' ? ' p02-fixture' : '')}>
        {config.data.operational_windows ? 'همگام‌سازی کنترل‌شده' :
          { fixture: 'محیط ارزیابی · فقط دادهٔ ساختگی', live: 'شواهد زنده · خوانش کنترل‌شده', pilot: 'پایلوت محدود' }[config.data.mode]}
      </span>}
    </header>
    <State value={config} />
    {config.data && <>
      <nav className="p02-tabs" aria-label="بخش‌های عملیات هیبرید">
      {tabs.filter(([id]) => (config.data.workflow || !['tasks', 'reminders', 'correspondence'].includes(id)) && (!['field', 'watch'].includes(id) || config.data.mode === 'fixture' || config.data.feeds.includes('order'))).map(([id, title]) => <Link className="u-btn" key={id} to={query(route, {
          tab: id,
          focus: id === 'approval' && candidateEnabled
            ? 'candidate' : null
        })}
          aria-current={id === tab ? 'page' : undefined}>{title}</Link>)}
      </nav>
      {candidateEnabled && ['overview', 'approval'].includes(tab) &&
        <div className="p02-row">
          <button className="u-btn" onClick={changed}>
            به‌روزرسانی نمایش
          </button>
          <small className="u-note">
            به‌روزرسانی خودکار هر ۵ دقیقه (فقط هنگام حضور در این صفحه).
          </small>
        </div>}
      {tab === 'overview' && <Overview config={config.data} revision={revision} />}
      {tab === 'order' && (config.data.mode === 'fixture' || config.data.feeds.includes('order')) &&
        <OrderShortageBanner revision={revision} />}
      {(tab === 'order' || tab === 'approval' || (tab === 'supply' && (config.data.mode === 'fixture' || Boolean(selectedCase)))) &&
        <CaseBrowser key={tab + (focus || '') + (params.get('lifecycle') || '')} tab={tab} focus={focus} initialLifecycle={params.get('lifecycle') || ''} selected={selectedCase} config={config.data} revision={revision} changed={changed} />}
      {tab === 'supply' && config.data.mode !== 'fixture' && !selectedCase &&
        <SupplyTracking config={config.data} revision={revision} />}
      {tab === 'field' && <FieldVisits config={config.data} revision={revision} />}
      {tab === 'watch' && <StockWatch config={config.data} revision={revision} />}
        {config.data.workflow && ['tasks', 'reminders', 'correspondence'].includes(tab) &&
        <Tasks key={tab + focus} tab={tab} focus={focus} selected={params.get('task')} config={config.data} revision={revision} changed={changed} />}
      {tab === 'health' && <Health config={config.data} revision={revision} changed={changed} />}
    </>}
  </div>
}

function OrderShortageBanner({ revision }) {
  const watch = useP02Data('/stock-watch', revision)
  const kpis = watch.data?.shortage?.kpis
  const exp = watch.data?.expiry?.summary
  if (!kpis || (!kpis.shortage_skus && !exp?.near_90d_total && !exp?.expired)) return null
  return <div className="p02-watch-banner" role="status">
    <div>
      <strong>دیده‌بان قبل از فاکتور و انقضا:</strong>{' '}
      {kpis.shortage_skus > 0
        ? `${number(kpis.shortage_skus)} قلم کالا در ${number(kpis.at_risk_orders)} سفارش باز کسری موجودی شعبه دارد (${number(kpis.zero_stock_skus)} قلم موجودی صفر). `
        : ''}
      {exp && (exp.expired || exp.near_90d_total)
        ? `انبار محصول کارخانه: ${number(exp.near_90d_total)} بچ زیر ۹۰ روز انقضا و ${number(exp.expired)} بچ منقضی.`
        : ''}
    </div>
    <Link className="u-btn primary" to={query(route, { tab: 'watch' })}>مشاهده در دیده‌بان کسری و انقضا</Link>
  </div>
}

function Overview({ config, revision }) {
  const report = useP02Data('/overview', revision)
  const cards = [
    ...(config.mode === 'fixture'
      ? [['pending', 'در انتظار تأیید نقش من', 'approval', null]]
      : config.feeds.includes('approval')
        ? [['candidate', 'صف انتظار تأیید', 'approval', null], ['confirmed', 'تأییدشده (آماده فاکتور)', 'approval', null]]
        : []),
    ...(config.mode !== 'fixture' && config.feeds.includes('order')
      ? [
          ['partial_orders', 'سفارش‌های ناقص', 'order', 'partial'],
          ['cross_month', 'انتقال به ماه بعد', 'order', 'cross_month'],
        ]
      : []),
    ['active', label('active'), 'tasks', null], ['mine', label('mine'), 'tasks', null],
    ['today', label('today'), 'tasks', null], ['due', label('due'), 'reminders', null], ['overdue', label('overdue'), 'reminders', null],
  ]
  return <>
    <MorningBrief revision={revision} />
    <State value={report} />
    {report.data && <>
      <div className="p02-overview">
        {cards.map(([metricKey, title, tab, lifecycle]) => <Link className="u-card" key={metricKey} to={query(route, { tab, focus: lifecycle ? null : metricKey, lifecycle })}>
          <span>{title}</span><strong>{report.data.metrics[metricKey] == null ? 'نامشخص' : number(report.data.metrics[metricKey])}</strong>
        </Link>)}
      </div>
      <div className="p02-grid p02-dashboard">
        <section className="u-card">
          <header className="u-card-head"><h2>اقدام‌های اولویت‌دار</h2><Link to={query(route, { tab: 'tasks', focus: 'active' })}>همهٔ پیگیری‌های باز</Link></header>
          {!report.data.queue.length && <p className="u-note">برای شروع، یک سند را باز کنید و اقدام بعدی را ثبت کنید.</p>}
          <ul className="p02-work">{report.data.queue.map((task) => <li key={task.id}>
            <Link to={query(route, { tab: 'tasks', task: task.id })}>{task.next_action}</Link>
            <small className="u-sub">
              {label(task.priority)} · {task.branch_name || scopeLabel(task.scope, config.mode)}
              {task.case_number ? ` · مرجع ${task.case_number}` : ''}
              {task.assignee_name ? ` · ${task.assignee_name}` : ''}
              {' · '}{task.due_at ? jalali(task.due_at, true) : 'بدون موعد'}
            </small>
          </li>)}</ul>
        </section>
        <section className="u-card">
          <h2>نیازمند بررسی شواهد <span className="p02-total">{number(report.data.metrics.investigate)}</span></h2>
          <p className="u-note">شواهد مشاهده‌شده با وضعیت نامشخص، پوشش ناقص یا تازگی ناکافی</p>
          <ul className="p02-work">{report.data.review.map(({ case: entry, freshness }) => <li key={entry.key}>
            <Link to={query(route, { tab: entry.kind, focus: 'investigate', case: entry.key })}>{entry.number}</Link>
            <small className="u-sub">{label(entry.kind)} · {label(freshness)}</small>
          </li>)}</ul>
          <div className="p02-row">{config.feeds.map((tab) => <Link key={tab} to={query(route, { tab, focus: 'investigate' })}>{label(tab)}</Link>)}</div>
        </section>
      </div>
      <div className="p02-grid p02-dashboard">
        <section className="u-card">
          <h2>آخرین تغییرات پیگیری‌ها</h2>
          {!report.data.recent.length && <p className="u-note">هنوز پیگیری‌ای ثبت نشده است.</p>}
          <ul className="p02-work">{report.data.recent.map((task) => <li key={task.id}>
            <Link to={query(route, { tab: 'tasks', task: task.id })}>{task.next_action}</Link>
            <small className="u-sub">{label(task.state)} · {jalali(task.updated_at, true)}</small>
          </li>)}</ul>
        </section>
        <section className="u-card">
          <header className="u-card-head"><h2>آخرین خوانش منابع</h2><Link to={query(route, { tab: 'health' })}>جزئیات سلامت منابع</Link></header>
          {!report.data.feeds.length && <p className="u-note">هنوز وضعیت خوانشی برای این دامنه ثبت نشده است.</p>}
          <ul className="p02-work">{report.data.feeds.map((feed, index) => <li key={index}>
            {label(feed.kind)} · {scopeLabel(feed.scope, config.mode)} · {label(feed.status)}
            <small className="u-sub">آخرین خوانش کامل: {jalali(feed.success_at, true)}</small>
          </li>)}</ul>
        </section>
      </div>
    </>}
  </>
}

function Health({ config, revision, changed }) {
  const report = useP02Data('/health', revision)
  const canRefresh = config.scopes.some((scope) => config.permissions[scope].includes('refresh')) && config.mode !== 'fixture'
  const policyScopes = config.scopes.filter((scope) => config.permissions[scope].includes('policy'))
  return <>
    <section className="u-card">
      <h2>سلامت و پوشش منابع</h2>
      <p className="u-note">این بخش آخرین وضعیت ذخیره‌شده را نمایش می‌دهد.</p>
      <State value={report} />
      {report.data && !report.data.feeds.length && <p className="u-pending">خوانش ثبت‌شده‌ای موجود نیست.</p>}
      {!!report.data?.feeds.length && <div className="p02-table"><table>
        <thead><tr><th>دامنه</th><th>منبع</th><th>وضعیت</th><th>آخرین تلاش</th><th>{config.operational_windows ? 'آخرین دور کامل' : 'آخرین خوانش کامل صفحه'}</th></tr></thead>
        <tbody>{report.data.feeds.map((item, index) => <tr key={item.kind + item.scope + index}>
          <td>{scopeLabel(item.scope, config.mode)}</td><td>{label(item.kind)}</td>
          <td>{label(item.status)}{item.refresh_in_progress ? <small className="u-sub">خوانش در حال اجراست</small> : null}</td>
          <td>{jalali(item.attempt_at, true)}</td><td>{jalali(item.success_at, true)}</td>
        </tr>)}</tbody>
      </table></div>}
    </section>
    {canRefresh && (config.operational_windows
      ? <OperationalRefresh windows={config.operational_windows} changed={changed} />
      : <RefreshControls config={config} changed={changed} remaining={report.data?.manual_remaining} />)}
    {policyScopes.length > 0 && <Policies scopes={policyScopes} workflow={config.workflow} mode={config.mode} />}
    <section className="u-card">
      <h2>بررسی قراردادها</h2>
      <ul>
        <li>برای نقش جاری و نتیجهٔ تأیید، نمونه را با کارتابل رسمی کارآمد تطبیق دهید.</li>
        <li>تاریخ درخواست و فاکتورهای مرتبط را در دوره‌های مستقل بررسی کنید.</li>
        <li>شماره مجوز و حواله را در راهکاران بررسی کنید. دریافت شعبه شاهد مستقل می‌خواهد.</li>
      </ul>
    </section>
  </>
}

function OperationalRefresh({ windows, changed }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  if (!windows.length) return null
  return <section className="u-card">
    <h3>تازه‌سازی بازهٔ مجاز</h3>
    <form className="p02-form" onSubmit={async (event) => {
      event.preventDefault()
      const selected = Number(new FormData(event.currentTarget).get('window'))
      setBusy(true); setMessage(''); setError('')
      try {
        const result = await api('/refresh', { method: 'POST', body: windows[selected] })
        setMessage(`${number(result.count)} مشاهده در این صفحه · ${label(result.cycle_status)}`)
      } catch (e) { setError(e.message) } finally { setBusy(false); changed() }
    }}>
      <label>دامنه و بازه<select name="window">
        {windows.map((win, index) => <option key={JSON.stringify(win)} value={index}>
          {label(win.kind)} · {scopeLabel(win.scope, 'pilot')} · {jalali(win.start)} تا {jalali(win.end)}
        </option>)}
      </select></label>
      <button className="u-btn primary" disabled={busy}>تازه‌سازی شواهد</button>
    </form>
    {message && <p role="status">{message}</p>}
    {error && <p role="alert" className="u-pending err">{error}</p>}
  </section>
}

function RefreshControls({ config, changed, remaining }) {
  const approved = config.controlled_window
  const [kind, setKind] = useState(approved?.kind || config.feeds[0] || 'order')
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const scopes = config.scopes.filter((scope) => scope.startsWith(kind === 'supply' ? 'r:' : 'k:') && config.permissions[scope].includes('refresh'))
  const manual = typeof remaining === 'number'
  return <section className="u-card">
    <h3>خوانش محدود و دستی</h3>
    {manual && <p className="u-note">نوبت باقی‌مانده: {number(remaining)}. بین دو تلاش دست‌کم ۳۰ ثانیه صبر کنید.</p>}
    {!config.feeds.length && <p className="u-pending">هیچ خوانش زنده‌ای فعال نیست.</p>}
    {config.feeds.length > 0 && <form className="p02-form" onChange={() => setResult(null)} onSubmit={async (event) => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      if (!fields.get('scope')) return
      setBusy(true); setError('')
      try {
        const response = await api('/refresh', { method: 'POST', body: {
          kind, scope: fields.get('scope'), start: fields.get('start'), end: fields.get('end'),
          reference: fields.get('reference') || null,
          cursor: event.nativeEvent.submitter?.value === 'continue' ? result?.next_cursor : null,
        } })
        setResult(response); changed()
      } catch (e) { setResult(null); setError(e.message); changed() } finally { setBusy(false) }
    }}>
      <label>نوع خوانش<select value={kind} disabled={Boolean(approved)} onChange={(e) => setKind(e.target.value)}>
        {config.feeds.map((feed) => <option key={feed} value={feed}>{label(feed)}</option>)}
      </select></label>
      <label>دامنه<select key={kind} name="scope" required>{scopes.map((value) => <option key={value} value={value}>{scopeLabel(value, config.mode)}</option>)}</select></label>
      <label>از تاریخ میلادی<input name="start" type="date" required readOnly={Boolean(approved)} defaultValue={approved?.start} /></label>
      <label>تا تاریخ میلادی<input name="end" type="date" required readOnly={Boolean(approved)} defaultValue={approved?.end} /></label>
      {!approved && <label>شناسهٔ بومی (اختیاری)<input className="p02-ltr" name="reference" inputMode="numeric" pattern="[0-9]+" /></label>}
      <button className="u-btn primary" disabled={busy || !scopes.length || remaining === 0 || Boolean(approved && result && !manual)}>{manual ? 'تازه‌سازی شواهد' : approved ? 'خواندن نمونهٔ مجاز' : 'خواندن صفحه نخست'}</button>
      {!approved && result?.next_cursor && <button className="u-btn" value="continue" disabled={busy}>خواندن صفحه بعد</button>}
    </form>}
    {result && <p role="status">{number(result.count)} مشاهده در خوانش · {label(result.coverage)} · {jalali(result.observed_at, true)}</p>}
    {error && <p role="alert" className="u-pending err">{error}</p>}
  </section>
}

function Policies({ scopes, workflow, mode }) {
  const [scope, setScope] = useState(scopes[0])
  const [kind, setKind] = useState('reminders')
  const [version, bump] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const state = useP02Data(query('/policies', { scope }), version)
  const latest = (state.data || []).filter((row) => row.key === kind).reduce((max, row) => Math.max(max, row.version), 0)
  return <section className="u-card">
    <h3>سیاست‌های محلی نسخه‌دار</h3>
    <p className="u-note">سیاست ارزیابی، مرحلهٔ رسمی تأیید یا شرایط قطعی طرح را تعیین نمی‌کند.</p>
    <div className="p02-row">
      <label>دامنه <select value={scope} onChange={(e) => setScope(e.target.value)}>
        {scopes.map((item) => <option value={item} key={item}>{scopeLabel(item, mode)}</option>)}
      </select></label>
      <label>سیاست <select aria-label="سیاست" value={kind} onChange={(e) => setKind(e.target.value)}>
        <option value="reminders">یادآوری</option><option value="promotion">طرح فروش</option><option value="routing">آستانه ارجاع</option>
      </select></label>
    </div>
    <State value={state} />
    {workflow && state.data && <form className="p02-form" key={kind + scope} onSubmit={async (event) => {
      event.preventDefault()
      setBusy(true); setError('')
      const fields = new FormData(event.currentTarget)
      try {
        await api('/policies', { method: 'POST', body: {
          scope, key: kind, version: latest,
          effective_from: fields.get('start'), effective_to: fields.get('end'),
          ...(kind === 'promotion' ? {
            registration_deadline: fields.get('register') || null, invoice_deadline: fields.get('invoice'),
          } : {}),
          ...(kind === 'routing' ? { routing_threshold: fields.get('threshold'), routing_role: fields.get('role') } : {}),
          ...(kind === 'reminders' ? { reminder_hours: Number(fields.get('hours')) } : {}),
        } })
        bump((n) => n + 1)
      } catch (e) { setError(e.message) } finally { setBusy(false) }
    }}>
      <label>شروع اثر (میلادی)<input name="start" type="date" required /></label>
      <label>پایان اثر (میلادی)<input name="end" type="date" required /></label>
      {kind === 'promotion' && <>
        <label>پایان ثبت درخواست (میلادی)<input name="register" type="date" /></label>
        <label>پایان صدور فاکتور (میلادی)<input name="invoice" type="date" required /></label>
      </>}
      {kind === 'routing' && <>
        <label>آستانهٔ پیشنهادی<input name="threshold" type="number" min="1" required /></label>
        <label>نقش پیشنهادی<select name="role"><option value="hybrid">هیبرید</option><option value="finance">مالی</option></select></label>
      </>}
      {kind === 'reminders' && <label>ساعت پیش از موعد<input name="hours" type="number" min="0" max="168" defaultValue="24" required /></label>}
      <button className="u-btn" disabled={busy}>ثبت نسخهٔ بعدی</button>
    </form>}
    {!!state.data?.length && <ul>{state.data.filter((row) => row.key === kind).map((row) => <li key={row.version}>
      نسخهٔ {number(row.version)} · {jalali(row.effective_from)} تا {jalali(row.effective_to)}
      {row.invoice_deadline && ' · مهلت فاکتور ' + jalali(row.invoice_deadline)}
    </li>)}</ul>}
    {error && <p role="alert" className="u-pending err">{error}</p>}
  </section>
}

