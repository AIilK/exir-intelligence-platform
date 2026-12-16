import { useState } from 'react'
import { Link } from 'react-router-dom'

import { api, jalali, label, number, query, route, scopeLabel, tehranInput, toman, useP02Data } from './api.js'
import { Facts, State } from './Cases.jsx'

const noteKinds = {
  coordination: 'هماهنگی', shortage: 'کمبود به گزارش کاربر',
  replacement: 'جایگزینی به گزارش کاربر', reported_outcome: 'نتیجه به گزارش کاربر',
  fulfillment_reason: 'علت عدم تکمیل به گزارش کاربر',
}
const recordedKinds = { ...noteKinds, reason: 'دلیل اولیه', description: 'شرح اولیه', evidence_ref: 'مرجع شاهد هنگام ثبت' }
const auditLabels = {
  task_created: 'ایجاد پیگیری', claim: 'پذیرش مسئولیت', assign: 'تخصیص مسئول', edit: 'ویرایش پیگیری',
  note_added: 'ثبت یادداشت', snooze: 'تعویق', resume: 'ادامهٔ پیگیری', report_action: 'گزارش اقدام',
  close_local: 'خاتمهٔ محلی', reopen: 'بازگشایی', draft_created: 'ایجاد پیش‌نویس',
  draft_regenerated: 'بازسازی پیش‌نویس',
  draft_edit: 'ویرایش پیش‌نویس', draft_review: 'بازبینی پیش‌نویس', draft_reported_sent: 'ثبت گزارش ارسال',
}

const DRAFT_BADGE = {
  sent: ['ارسال‌شده', 'p02-badge-ok'],
  reviewed: ['نامه آماده ارسال', 'p02-badge-info'],
  draft: ['پیش‌نویس', 'p02-badge-warn'],
}

function outlookMailto(body) {
  if (!body) return null
  const lines = body.replace(/\r\n/g, '\n').split('\n')
  let subject = 'مکاتبه پیگیری فروش هیبرید'
  let text = body
  if (lines[0]?.startsWith('موضوع:')) {
    subject = lines[0].slice('موضوع:'.length).trim() || subject
    text = lines.slice(1).join('\n').replace(/^\n+/, '')
  }
  return 'mailto:?subject=' + encodeURIComponent(subject) + '&body=' + encodeURIComponent(text)
}

export default function Tasks({ tab, focus, selected, config, revision, changed }) {
  const [filter, setFilter] = useState('')
  const [focusFilter, setFocusFilter] = useState(focus || '')
  const [scope, setScope] = useState('')
  const [purpose, setPurpose] = useState('')
  const [priority, setPriority] = useState('')
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState(tab === 'tasks' ? 'priority_due' : 'id')
  const [after, setAfter] = useState('')
  const summary = useP02Data('/task-summary', revision)
  const list = useP02Data(query('/tasks', {
    status: filter, scope, after,
    focus: focusFilter,
    purpose, priority, search, sort,
  }), revision)
  const row = useP02Data(selected ? '/tasks/' + encodeURIComponent(selected) : null, revision)
  const scopes = config.scopes || []
  const branchMap = Object.fromEntries((summary.data?.by_branch || []).map((b) => [b.scope, b]))

  return <div className={'p02-grid p02-approval-layout' + (selected ? ' has-detail' : '')}>
    <section className="u-card">
      <h2>{{ tasks: 'پیگیری‌ها و وظایف', reminders: 'یادآوری‌ها', correspondence: 'مکاتبات' }[tab]}</h2>

      {summary.data &&
        <div className="p02-kpi-strip" role="region" aria-label="خلاصه پیگیری‌ها">
          {[
            ['active', 'پیگیری‌های باز', ''],
            ['mine', 'کارهای من', ''],
            ['today', 'کارهای امروز', 'is-warn'],
            ['overdue', 'موعد گذشته', 'is-danger'],
            ['unassigned', 'بدون مسئول', ''],
            ['with_draft', 'دارای پیش‌نویس نامه', ''],
          ].map(([key, title, tone]) => <button key={key} type="button"
            className={`p02-kpi-card ${tone}${focusFilter === key ? ' is-active' : ''}`}
            onClick={() => { setFocusFilter(focusFilter === key ? '' : key); setAfter('') }}>
            <span>{title}</span>
            <strong>{number(summary.data[key])}</strong>
          </button>)}
        </div>}

      <div className="p02-row p02-pill-bar">
        {[
          ['', 'همه'],
          ['active', 'بازها'],
          ['mine', 'کارهای من'],
          ['today', 'کارهای امروز'],
          ['overdue', 'موعد گذشته'],
          ['unassigned', 'بدون مسئول'],
          ['with_draft', 'دارای پیش‌نویس'],
        ].map(([val, title]) => <button key={val || 'all'} type="button"
          className={'u-btn' + (focusFilter === val ? ' primary' : '')}
          onClick={() => { setFocusFilter(val); setAfter('') }}>
          {title}
        </button>)}
      </div>

      {focus && <p className="p02-row"><span>{label(focus)}</span><Link to={query(route, { tab })}>حذف فیلتر</Link></p>}
      {tab === 'reminders' && <Reminders enabled={config.workflow && config.features.REMINDERS} onChanged={changed} />}

      <div className="p02-form">
        <label>وضعیت
          <select value={filter} onChange={(e) => { setFilter(e.target.value); setAfter('') }}>
            <option value="">همه</option>
            {['open', 'snoozed', 'awaiting_evidence', 'closed_local', 'resolved_erp'].map((state) => <option key={state} value={state}>{label(state)}</option>)}
          </select>
        </label>
        <label>شعبه / دامنه
          <select value={scope} onChange={(e) => { setScope(e.target.value); setAfter('') }}>
            <option value="">همهٔ شعب مجاز</option>
            {(summary.data?.by_branch?.length
              ? summary.data.by_branch.map((b) => b.scope)
              : scopes
            ).map((s) => {
              const info = branchMap[s]
              const title = info?.branch_name || scopeLabel(s, config.mode)
              return <option key={s} value={s}>
                {info ? `${title} (${number(info.active)} باز)` : title}
              </option>
            })}
          </select>
        </label>
        <label>موضوع
          <select value={purpose} onChange={(e) => { setPurpose(e.target.value); setAfter('') }}>
            <option value="">همهٔ موضوعات</option>
            {['approval', 'invoice', 'supply', 'promotion', 'exception'].map((p) =>
              <option key={p} value={p}>{label(p)}</option>)}
          </select>
        </label>
        <label>اولویت
          <select value={priority} onChange={(e) => { setPriority(e.target.value); setAfter('') }}>
            <option value="">همه</option>
            <option value="high">با اولویت</option>
            <option value="normal">عادی</option>
          </select>
        </label>
        <label>مرتب‌سازی
          <select value={sort} onChange={(e) => { setSort(e.target.value); setAfter('') }}>
            <option value="priority_due">اولویت و سررسید</option>
            <option value="due_asc">نزدیک‌ترین موعد</option>
            <option value="updated_desc">آخرین تغییر</option>
            <option value="id">شماره سیستم</option>
          </select>
        </label>
      </div>

      <form className="p02-form" onSubmit={(event) => {
        event.preventDefault()
        setSearch(new FormData(event.currentTarget).get('search').trim())
        setAfter('')
      }}>
        <label className="wide">جست‌وجو (اقدام، شماره سند، مشتری، شعبه)
          <input name="search" maxLength={70} defaultValue={search} />
        </label>
        <button className="u-btn">جست‌وجو</button>
      </form>

      <State value={list} />
      {list.data && !list.data.items.length && <p className="u-pending">پیگیری‌ای در این دامنه و وضعیت موجود نیست.</p>}
      {!!list.data?.items.length && <div className="p02-table"><table>
        <thead><tr><th>اقدام بعدی و سند مرتبط</th><th>مسئول و وضعیت</th><th>موعد</th></tr></thead>
        <tbody>{list.data.items.map((task) => {
          const dBadge = DRAFT_BADGE[task.draft_status]
          return <tr data-selected={task.id === selected} key={task.id}>
            <td>
              <Link to={query(route, { tab, focus: focusFilter || null, task: task.id })}>{task.next_action}</Link>
              <div className="p02-badges">
                <span className="p02-badge">{label(task.purpose)}</span>
                {task.case_number && <small className="u-sub">مرجع {task.case_number}</small>}
                <small className="u-sub">{task.branch_name || scopeLabel(task.scope, config.mode)}</small>
              </div>
              {task.customer_name && <small className="u-sub">{task.customer_name}</small>}
            </td>
            <td>
              <strong>{task.assignee_name || (task.assignee ? 'کاربر ' + number(task.assignee) : 'بدون تخصیص')}</strong>
              <div className="p02-badges">
                <span className="p02-badge">{label(task.state)}</span>
                {task.priority === 'high' && <span className="p02-badge p02-badge-danger">{label(task.priority)}</span>}
                {dBadge && <span className={'p02-badge ' + dBadge[1]}>{dBadge[0]}</span>}
              </div>
            </td>
            <td>
              {jalali(task.due_at, true)}
              <div className="p02-badges">
                {task.is_overdue && <span className="p02-badge p02-badge-danger">موعد گذشته</span>}
                {!task.is_overdue && task.is_due_today && <span className="p02-badge p02-badge-warn">امروز</span>}
              </div>
            </td>
          </tr>
        })}</tbody>
      </table></div>}
      <div className="p02-row">
        {after && <button className="u-btn" onClick={() => setAfter('')}>صفحه نخست</button>}
        {list.data?.next_cursor && <button className="u-btn" onClick={() => setAfter(list.data.next_cursor)}>صفحه بعد</button>}
      </div>
    </section>
    <div className={selected ? 'p02-details' : 'p02-details p02-hidden-detail'}>
      {selected && <div className="p02-row">
        <Link className="u-btn" to={query(route, { tab, focus: focusFilter || null })}>
          بستن جزئیات
        </Link>
      </div>}
      <State value={row} />
      {!selected && <section className="u-card p02-empty"><h3>{tab === 'correspondence' ? 'مکاتبه از روی پیگیری' : 'جزئیات پیگیری'}</h3>
        <p>{tab === 'correspondence' ? 'یک پیگیری را باز کنید و برای ایجاد یا بازبینی پیش‌نویس به بخش مکاتبه بروید.' :
          tab === 'reminders' ? 'برای بررسی موعد یا ادامهٔ کار، یک پیگیری را انتخاب کنید.' :
            'برای ثبت کار جدید، نخست درخواست، سفارش یا سند تأمین مرتبط را باز کنید.'}</p>
        <Link to={query(route, { tab: 'order' })}>باز کردن سفارش‌ها</Link>
      </section>}
      {row.data && <TaskDetail key={row.data.task.id} data={row.data} tab={tab} mode={config.mode} changed={changed} />}
    </div>
  </div>
}

function Reminders({ enabled, onChanged }) {
  const [message, set] = useState('')
  const [busy, setBusy] = useState(false)
  return <>
    {!enabled && <p className="u-note">تولید یادآوری فعال نیست.</p>}
    {enabled && <button className="u-btn" disabled={busy} onClick={async () => {
      setBusy(true)
      try {
        const result = await api('/reminders/run', { method: 'POST' })
        set('یادآوری تازه: ' + number(result.created))
        onChanged()
        window.dispatchEvent(new Event('p02-notice-refresh'))
      } catch (e) { set(e.message) } finally { setBusy(false) }
    }}>بررسی یادآوری‌های سررسید</button>}
    {message && <p role="status">{message}</p>}
  </>
}

function TaskDetail({ data, tab, mode, changed }) {
  const { task } = data
  const cs = data.case_summary
  const path = '/tasks/' + task.id
  const [message, setMessage] = useState('')
  const [confirmed, setConfirmed] = useState('')
  const [busy, setBusy] = useState(false)
  const [assigning, setAssigning] = useState(false)
  const assignees = useP02Data(assigning ? path + '/assignees' : null)
  const active = ['open', 'snoozed', 'awaiting_evidence'].includes(task.state)
  const perform = async (action, extras = {}) => {
    setBusy(true); setMessage(''); setConfirmed('')
    try {
      await api(path, { method: 'PATCH', body: { version: task.version, action, ...extras } })
      setAssigning(false); setConfirmed('تغییر پیگیری ثبت شد.'); changed()
    } catch (e) { setMessage(e.message) } finally { setBusy(false) }
  }
  const caseTab = task.case_key.split(':')[0]
  return <>
    <section className="u-card">
      <header className="u-card-head"><h2>{task.next_action}</h2>
        <Link to={query(route, { tab: caseTab, case: task.case_key })}>شواهد سند</Link>
      </header>
      {cs && <div className="p02-task-case-bar">
        <span><strong>مرجع {cs.number}</strong> · {cs.branch_name || scopeLabel(task.scope, mode)} · {jalali(cs.business_date)}</span>
        {cs.customer_name && <span>مشتری: {cs.customer_name}</span>}
        {cs.total != null && <span>مبلغ: {toman(cs.total)}{cs.remaining_amount != null && Number(cs.remaining_amount) > 0 ? ` · باقیمانده: ${toman(cs.remaining_amount)}` : ''}</span>}
      </div>}
      <Facts pairs={[
        ['نوع پیگیری', label(task.purpose)],
        ['دامنه', cs?.branch_name || task.branch_name || scopeLabel(task.scope, mode)],
        ['وضعیت محلی', label(task.state)],
        ['نقش مسئول', label(task.owner_role)],
        ['مسئول', task.assignee_name || (task.assignee ? number(task.assignee) : 'بدون تخصیص')],
        ['ثبت‌کننده', task.created_by_name || (task.created_by ? number(task.created_by) : 'نامشخص')],
        ['اولویت', label(task.priority)], ['موعد', jalali(task.due_at, true)],
        ['تعویق تا', jalali(task.snoozed_until, true)], ['آخرین تغییر', jalali(task.updated_at, true)],
        ['شواهد سند', label(data.observed_document_state)], ['تازگی منبع', label(data.source_freshness)],
      ]} />
      {task.state === 'closed_local' && task.can_change && <form className="p02-form" onSubmit={(event) => {
        event.preventDefault()
        void perform('reopen', { note: new FormData(event.currentTarget).get('reason').trim() })
      }}>
        <label className="wide">دلیل بازگشایی<input name="reason" required maxLength={1000} /></label>
        <button className="u-btn" disabled={busy}>بازگشایی پیگیری</button>
      </form>}
      {active && task.can_change && <>
        <div className="p02-row">
          {!task.assignee && <button className="u-btn" disabled={busy} onClick={() => perform('claim')}>بر عهده می‌گیرم</button>}
          {task.can_assign && <button className="u-btn" disabled={busy} onClick={() => setAssigning(!assigning)}>تخصیص مسئول</button>}
          {task.state === 'snoozed' && <button className="u-btn" disabled={busy} onClick={() => perform('resume')}>ادامهٔ پیگیری</button>}
          <button className="u-btn" disabled={busy} onClick={() => perform('close_local')}>خاتمهٔ پیگیری محلی</button>
        </div>
        {assigning && <>
          <State value={assignees} />
          {!!assignees.data?.length && <form className="p02-form" onSubmit={(event) => {
            event.preventDefault()
            void perform('assign', { assignee: Number(new FormData(event.currentTarget).get('assignee')) })
          }}>
            <label>همکار مجاز<select name="assignee" aria-label="همکار مجاز" required>
              {assignees.data.map((a) => <option key={a.id} value={a.id}>
                {a.name ? `${a.name} (${label(a.role)})` : `${number(a.id)} (${label(a.role)})`}
              </option>)}
            </select></label><button className="u-btn" disabled={busy}>تخصیص</button>
          </form>}
        </>}
        <details><summary>ویرایش اقدام، اولویت و موعد</summary>
          <form className="p02-form" onSubmit={(event) => {
            event.preventDefault()
            const data = new FormData(event.currentTarget)
            const values = { next_action: data.get('action'), priority: data.get('priority') }
            if (data.get('due')) values.due_at = tehranInput(data.get('due'))
            else if (data.get('clear')) values.due_at = null
            void perform('edit', values)
          }}>
            <label className="wide">اقدام بعدی<input name="action" defaultValue={task.next_action} required maxLength={400}/></label>
            <label>اولویت<select name="priority" defaultValue={task.priority}><option value="normal">عادی</option><option value="high">با اولویت</option></select></label>
            <label>موعد جدید (میلادی، وقت تهران)<input name="due" type="datetime-local" /></label>
            <label><input type="checkbox" name="clear" /> پاک کردن موعد فعلی</label>
            <button className="u-btn" disabled={busy}>ویرایش</button>
          </form>
        </details>
        {task.state !== 'snoozed' && <form className="p02-form" onSubmit={(event) => {
          event.preventDefault()
          void perform('snooze', { until: tehranInput(new FormData(event.currentTarget).get('until')) })
        }}>
          <label>تعویق تا (میلادی، وقت تهران)<input name="until" type="datetime-local" required /></label><button className="u-btn" disabled={busy}>تعویق</button>
        </form>}
      </>}
      {active && task.can_change && <form className="p02-form" onSubmit={async (event) => {
        event.preventDefault()
        const form = event.currentTarget
        const fields = new FormData(form)
        const text = fields.get('note')
        if (event.nativeEvent.submitter?.value === 'report') {
          await perform('report_action', { note: text })
          return
        }
        setBusy(true); setMessage(''); setConfirmed('')
        try {
          await api(path + '/notes', { method: 'POST', body: { version: task.version, text, category: fields.get('category') } })
          form.reset()
          setConfirmed('یادداشت ثبت شد.'); changed()
        } catch (e) { setMessage(e.message) } finally { setBusy(false) }
      }}>
        <label>نوع یادداشت<select name="category">
          {Object.entries(noteKinds).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
        </select></label>
        <label className="wide">یادداشت یا گزارش اقدام<textarea name="note" maxLength={1000} rows={2} required /></label>
        <button className="u-btn" disabled={busy}>ثبت یادداشت</button>
        {task.state === 'open' && <button className="u-btn" value="report" disabled={busy}>گزارش اقدام · در انتظار شاهد</button>}
      </form>}
      {message && <p className="u-pending err" role="alert">{message}</p>}
      {confirmed && <p role="status">{confirmed}</p>}
    </section>
    <section className="u-card">
      <h3>یادداشت‌ها و تاریخچه محلی</h3>
      {!data.notes.length && <span className="u-note">یادداشتی ثبت نشده است.</span>}
      {data.notes.map((note) => <p key={note.id}><span>{note.body}</span>
        <small className="u-sub">{recordedKinds[note.category]} · {note.author_name || number(note.author)} · {jalali(note.at, true)}</small>
      </p>)}
      <details><summary>تاریخچهٔ تغییرات</summary><ul>{data.audit.map((event, index) => <li key={event.at + index}>
        {jalali(event.at, true)} · {auditLabels[event.event] || 'رویداد محلی'}
        {event.actor != null && <> · {event.actor_name || ('کاربر ' + number(event.actor))}</>}
      </li>)}</ul></details>
    </section>
    {data.can_draft && <Draft path={path} expanded={tab === 'correspondence'} onDraftChange={changed} />}
  </>
}

function Draft({ path, expanded, onDraftChange }) {
  const [revision, bump] = useState(0)
  const [templateKind, setTemplateKind] = useState('auto')
  const draft = useP02Data(path + '/draft', revision)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [fallback, setFallback] = useState(null)
  const execute = async (method, body, extraQuery = {}) => {
    setBusy(true); setMessage(''); setError(''); setFallback(null)
    try {
      await api(query(path + '/draft', extraQuery), { method, body })
      bump((v) => v + 1)
      if (onDraftChange) onDraftChange()
    }
    catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const row = draft.data
  const mailHref = row?.reviewed_at ? outlookMailto(row.body) : null
  return <details className="u-card" open={expanded || undefined}>
    <summary>پیش‌نویس مکاتبه</summary>
    <State value={draft} />
    <div className="p02-form">
      <label>قالب مکاتبه
        <select aria-label="قالب مکاتبه" value={templateKind} onChange={(e) => setTemplateKind(e.target.value)}>
          <option value="auto">انتخاب خودکار (بر اساس پرونده)</option>
          <option value="excess_approval">درخواست تأیید مازاد / مالی</option>
          <option value="shortage_supply">پیگیری کسری کالا / مجوز کارخانه</option>
          <option value="cross_month_promotion">تمدید طرح فروش / پروموشن ماه بعد</option>
          <option value="standard">قالب عمومی هماهنگی</option>
        </select>
      </label>
      {!row && !draft.loading && !draft.error &&
        <button className="u-btn primary" disabled={busy} onClick={() => execute('POST', undefined, { template_kind: templateKind })}>
          ساخت پیش‌نویس محلی
        </button>}
      {row &&
        <button className="u-btn" disabled={busy} onClick={() => execute('POST', undefined, { template_kind: templateKind, regenerate: 'true' })}>
          بازسازی با قالب جدید
        </button>}
    </div>
    {row && <>
      <p className="u-note">
        نسخهٔ {number(row.revision)} · {row.reviewed_at
          ? `بازبینی شده${row.reviewed_by_name ? ' توسط ' + row.reviewed_by_name : ''}`
          : 'در انتظار بازبینی'}
      </p>
      <form className="p02-form" key={row.revision} onSubmit={(event) => {
        event.preventDefault()
        void execute('PATCH', { version: row.revision, action: 'edit', text: new FormData(event.currentTarget).get('text') })
      }}>
        <label className="wide">متن پیشنهادی<textarea name="text" defaultValue={row.body} rows={9} required maxLength={5000} /></label>
        <button className="u-btn" disabled={busy}>ذخیرهٔ نسخهٔ جدید</button>
      </form>
      <div className="p02-row">
        {!row.reviewed_at && <button className="u-btn primary" disabled={busy} onClick={() => execute('PATCH', { version: row.revision, action: 'review' })}>نسخهٔ ذخیره‌شده را بازبینی کردم</button>}
        {row.reviewed_at && <button className="u-btn" disabled={busy} onClick={async () => {
          try {
            const result = await api(query(path + '/draft/copy', { revision: row.revision }))
            try { await navigator.clipboard.writeText(result.text); setMessage('متن بازبینی‌شده کپی شد.') }
            catch { setFallback(result.text) }
          } catch (e) { setError(e.message) }
        }}>کپی نسخهٔ بازبینی‌شده</button>}
        {mailHref && <a className="u-btn primary" href={mailHref}>باز کردن در Outlook</a>}
        {row.reviewed_at && !row.reported_sent_at && <button className="u-btn" disabled={busy}
          onClick={() => execute('PATCH', { version: row.revision, action: 'reported_sent' })}>ثبت گزارش کاربر از ارسال</button>}
      </div>
      {row.reported_sent_at && <p className="u-note">ارسال به گزارش کاربر · {jalali(row.reported_sent_at, true)}</p>}
    </>}
    {fallback && <textarea readOnly value={fallback} rows={5} aria-label="متن بازبینی‌شده برای کپی" />}
    {message && <p role="status">{message}</p>}
    {error && <p role="alert" className="u-pending err">{error}</p>}
  </details>
}
