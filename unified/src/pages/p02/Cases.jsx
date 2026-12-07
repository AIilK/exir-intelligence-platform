import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { api, jalali, label, number, query, rial, route, scopeLabel, tehranInput, toman, useP02Data } from './api.js'

export function State({ value }) {
  if (value.loading) return <p className="u-pending" role="status">در حال بارگذاری…</p>
  if (value.error) return <p className="u-pending err" role="alert">{value.error.message}</p>
  return null
}

export function Facts({ pairs }) {
  return <dl className="p02-facts">{pairs.map(([title, value]) => (
    <div key={title}><dt>{title}</dt><dd>{value ?? 'نامشخص'}</dd></div>
  ))}</dl>
}

function MoneyValue({ value }) {
  if (value == null || value === '') return 'نامشخص'
  return <>
    <span>{toman(value)}</span>
    <small className="u-sub p02-ltr-inline">{rial(value)}</small>
  </>
}

function ageMinutesAt(start, observed) {
  if (!start || !observed) return null
  const naive = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?$/
  const from = new Date(naive.test(start) ? start + '+03:30' : start)
  const until = new Date(observed)
  const minutes = Math.floor((until.getTime() - from.getTime()) / 60000)
  return Number.isFinite(minutes) && minutes >= 0 ? minutes : null
}

function ageBadge(minutes) {
  if (minutes == null) return null
  if (minutes < 1440) return <span className="p02-badge p02-badge-info">جدید</span>
  if (minutes >= 2880) return <span className="p02-badge p02-badge-warn">معطل</span>
  return null
}

function approvalObservation(entry, freshness) {
  const snapshot = entry.approval_snapshot
  if (!snapshot) return label(entry.state)

  if (freshness !== 'fresh' || entry.coverage !== 'complete') {
    return 'نیازمند خوانش به‌روز'
  }

  if (entry.raw_status === 1) return 'فاکتورشده'
  if (entry.raw_status === 2) return 'باطل‌شده'

  if (entry.raw_status === 0) {
    if (snapshot.confirmed_in_view) {
      return 'تأیید کامل شده · آماده فاکتور'
    }

    if (snapshot.routing_candidate) {
      return 'در انتظار: ' + snapshot.routing_candidate.name
    }

    return 'نیازمند بررسی دستی مسیر تأیید'
  }

  return label(entry.state)
}

function elapsedAtObservation(start, observed) {
  const minutes = ageMinutesAt(start, observed)
  if (minutes == null) return 'نامشخص'

  const days = Math.floor(minutes / 1440)
  const hours = Math.floor((minutes % 1440) / 60)
  const remainder = minutes % 60

  return `${number(days)} روز، ${number(hours)} ساعت، ${number(remainder)} دقیقه`
}

const ORDER_BADGE_CLASS = {
  partial: 'p02-badge-warn',
  awaiting_invoice: 'p02-badge-info',
  pending_approval: 'p02-badge-warn',
  uninvoiced: 'p02-badge-danger',
  invoiced: 'p02-badge-ok',
  cancelled: 'p02-badge-danger',
  unknown: 'p02-badge',
}

const COMPARE_STATUS_META = {
  shortage: ['کسری', 'p02-badge-warn'],
  unbilled: ['فاکتورنشده', 'p02-badge-danger'],
  overfill: ['بیش از درخواست', 'p02-badge-info'],
  invoice_only: ['فقط در فاکتور', 'p02-badge-info'],
  matched: ['تکمیل', 'p02-badge-ok'],
  pending_permit: ['در انتظار مجوز', 'p02-badge-warn'],
  permitted_not_issued: ['مجوز صادرشده · بدون حواله', 'p02-badge-info'],
  partial_issued: ['خروج ناقص', 'p02-badge-warn'],
  fully_issued: ['خروج کامل', 'p02-badge-ok'],
}

function formatAgeHours(hours) {
  if (hours == null) return 'نامشخص'
  const days = Math.floor(hours / 24)
  const rem = hours % 24
  return days > 0 ? `${number(days)} روز و ${number(rem)} ساعت` : `${number(rem)} ساعت`
}

function OrderLifecycleFacts({ detail, entry }) {
  const st = detail.order_status
  const snap = entry.order_snapshot
  const comparison = detail.order_comparison || []
  if (!st && !snap) return null
  const pct = st?.fill_rate_pct
  const barTone = pct == null ? '' : pct >= 100 ? 'is-complete' : pct > 0 ? 'is-partial' : 'is-empty'

  return <section className="u-card">
    <h3>چرخه عمر سفارش، تطبیق اقلام و موجودی انبار شعبه</h3>
    {st && <div className="p02-decision-strip" role="region" aria-label="خلاصه تکمیل سفارش">
      <div className={'p02-check ' + (st.lifecycle === 'invoiced' ? 'is-ok' : st.lifecycle === 'partial' || st.lifecycle === 'uninvoiced' ? 'is-danger' : 'is-info')}>
        <strong>وضعیت تکمیل سفارش</strong>
        <span>{label(st.lifecycle)}{pct != null ? ` (${number(pct)}٪)` : ''}</span>
      </div>
      <div className={'p02-check ' + (Number(st.remaining_amount || 0) > 0 ? 'is-danger' : 'is-ok')}>
        <strong>مبلغ باقیمانده تا تکمیل</strong>
        <span>{st.remaining_amount != null ? toman(st.remaining_amount) : 'نامشخص'}</span>
      </div>
      <div className={'p02-check ' + (st.stock_shortage_items_count > 0 ? 'is-danger' : st.shortage_items_count > 0 ? 'is-info' : 'is-ok')}>
        <strong>موجودی انبار و علت احتمالی</strong>
        <span>{st.probable_cause}</span>
      </div>
    </div>}

    {pct != null && <div className="p02-progress" title={`درصد تأمین مبلغی: ${number(pct)}٪`}>
      <div className={`p02-progress-fill ${barTone}`} style={{ width: `${pct}%` }} />
    </div>}

    {snap && <Facts pairs={[
      ['لاین فروش', snap.line_name],
      ['نحوه پرداخت', snap.payment_type],
      ['فروشنده (ویزیتور)', snap.visitor_name ? `${snap.visitor_name}${snap.visitor_code ? ' (' + snap.visitor_code + ')' : ''}` : null],
      ['توضیحات درخواست', snap.description],
      ['مبلغ درخواست', <MoneyValue key="rt" value={snap.request_total} />],
      ['جمع فاکتورشده', <MoneyValue key="it" value={snap.invoiced_total} />],
      ['باقیمانده مبلغی', <MoneyValue key="rm" value={snap.remaining_amount} />],
      ['عمر سفارش', formatAgeHours(st?.age_hours)],
    ]} />}

    {comparison.length > 0 && <details open>
      <summary>مقایسه اقلام درخواست، فاکتور و موجودی فعلی انبار شعبه ({number(comparison.length)} کالا)</summary>
      <div className="p02-table"><table>
        <thead><tr>
          <th>کالا</th>
          <th>درخواستی</th>
          <th>فاکتورشده</th>
          <th>کسری / باقیمانده</th>
          <th>مبلغ باقیمانده (تومان)</th>
          <th>موجودی فعلی شعبه</th>
          <th>وضعیت قلم</th>
        </tr></thead>
        <tbody>{comparison.map((row) => {
          const isShort = row.status === 'shortage' || row.status === 'unbilled'
          const [statusText, badgeCls] = COMPARE_STATUS_META[row.status] || [label(row.status), '']
          return <tr key={row.product} className={isShort ? 'p02-row-shortage' : ''}>
            <td>
              {row.product_name || ('کالا ' + number(row.product))}
              {row.product_code && <small className="u-sub p02-ltr-inline">{row.product_code}</small>}
              {(row.has_bonus_line || row.repeated_in_request) && <div className="p02-badges">
                {row.has_bonus_line && <span className="p02-badge p02-badge-info">جایزه</span>}
                {row.repeated_in_request && <span className="p02-badge p02-badge-warn">ردیف تکراری</span>}
              </div>}
            </td>
            <td>{number(row.requested_qty)}</td>
            <td>{number(row.invoiced_qty)}</td>
            <td><strong>{number(row.remaining_qty)}</strong></td>
            <td>{toman(row.remaining_amount)}</td>
            <td>
              {row.branch_stock != null ? number(row.branch_stock) : 'نامشخص'}
              {row.stock_covers_remaining === false && <small className="u-sub">کسری در انبار شعبه</small>}
              {row.stock_covers_remaining === true && <small className="u-sub">موجودی در شعبه کافی است</small>}
            </td>
            <td><span className={'p02-badge ' + badgeCls}>{statusText}</span></td>
          </tr>
        })}</tbody>
      </table></div>
      <p className="u-note">
        موجودی فعلی شعبه از انبارهای قابل فروش سال مالی جاری کارآمد (بدون انبار ضایعات/مغایرت) خوانده شده و وضعیت لحظه‌ای است؛ بستن رسمی سفارش همچنان تابع کارآمد است.
      </p>
    </details>}

    {entry.evidence.some((e) => e.kind === 'invoice') && <details open>
      <summary>فاکتورهای صادرشده از این درخواست ({number(entry.evidence.filter((e) => e.kind === 'invoice').length)})</summary>
      <div className="p02-table"><table>
        <thead><tr><th>شماره فاکتور</th><th>تاریخ فاکتور</th><th>مبلغ کل (تومان)</th></tr></thead>
        <tbody>{entry.evidence.filter((e) => e.kind === 'invoice').map((inv) => <tr key={inv.ref}>
          <td>{inv.number || inv.ref}</td>
          <td>{jalali(inv.date)}</td>
          <td>{inv.total != null ? toman(inv.total) : 'نامشخص'}</td>
        </tr>)}</tbody>
      </table></div>
    </details>}
  </section>
}

function SupplyLifecycleFacts({ detail, entry }) {
  const st = detail.supply_status
  const comparison = detail.supply_comparison || []
  if (!st && !entry.supply_snapshot) return null
  return <section className="u-card">
    <h3>جزئیات سفارش شعبه به کارخانه، مجوز و حواله خروج (راهکاران)</h3>
    {st && <div className="p02-decision-strip" role="region" aria-label="خلاصه تأمین کارخانه">
      <div className="p02-check is-info">
        <strong>وضعیت سفارش در راهکاران</strong>
        <span>{st.state_label || label(entry.state)}</span>
      </div>
      <div className="p02-check is-info">
        <strong>مجوزها و حواله‌های خروج</strong>
        <span>{`${number(st.permit_count)} مجوز · ${number(st.voucher_count)} حواله خروج`}</span>
      </div>
      {st.fill_rate_pct != null && <div className={'p02-check ' + (st.fill_rate_pct >= 100 ? 'is-ok' : 'is-warn')}>
        <strong>میزان خروج قطعی انبار</strong>
        <span>{`${number(st.fill_rate_pct)}٪ (${number(st.unissued_items_count)} قلم باقیمانده)`}</span>
      </div>}
    </div>}
    {st?.customer_name && <Facts pairs={[
      ['نام مشتری در راهکاران (شعبه/برند)', st.customer_name],
      ['وضعیت ERP راهکاران', st.state_label],
    ]} />}
    {comparison.length > 0 && <details open>
      <summary>اقلام سفارش کارخانه، مجوز و حواله خروج ({number(comparison.length)} کالا)</summary>
      <div className="p02-table"><table>
        <thead><tr>
          <th>کالا</th>
          <th>واحد</th>
          <th>مقدار سفارش</th>
          <th>مقدار مجوز</th>
          <th>حواله خروج قطعی</th>
          <th>باقیمانده</th>
          <th>وضعیت</th>
        </tr></thead>
        <tbody>{comparison.map((row) => {
          const [statusText, badgeCls] = COMPARE_STATUS_META[row.status] || [label(row.status), '']
          return <tr key={row.product} className={Number(row.remaining_qty) > 0 ? 'p02-row-shortage' : ''}>
            <td>
              {row.product_name || ('کالا ' + number(row.product))}
              {row.product_code && <small className="u-sub p02-ltr-inline">{row.product_code}</small>}
            </td>
            <td>{row.unit || 'عدد'}</td>
            <td>{number(row.ordered_qty)}</td>
            <td>{number(row.permitted_qty)}</td>
            <td>{number(row.issued_qty)}</td>
            <td><strong>{number(row.remaining_qty)}</strong></td>
            <td><span className={'p02-badge ' + badgeCls}>{statusText}</span></td>
          </tr>
        })}</tbody>
      </table></div>
    </details>}
  </section>
}

function ApprovalFacts({ entry, freshness }) {
  const snapshot = entry.approval_snapshot
  if (!snapshot) return null

  const candidate = snapshot.routing_candidate
  const financial = entry.request_finance
  const customerFinance = entry.customer_finance
  const totalToman = Math.round(Number(snapshot.total || 0) / 10)
  const retCount = customerFinance?.total_returned_count ?? customerFinance?.branch_returned_count
  const retAmount = customerFinance?.total_returned_amount ?? customerFinance?.branch_returned_amount
  const ledgerBal = customerFinance?.ledger_balance_rial != null ? Number(customerFinance.ledger_balance_rial) : null
  const ledgerUnder60m = ledgerBal != null ? ledgerBal < 600_000_000 : null

  const confirmations = entry.evidence.filter(
    event => event.kind === 'confirmation'
  )

  return <section className="u-card">
    <h3>ارزیابی تصمیم‌یار و اطلاعات مالی کارآمد</h3>
    {entry.customer && <div className="p02-decision-strip" role="region" aria-label="خلاصه معیارهای تأیید">
      <div className={'p02-check ' + (retCount == null ? 'is-unknown' : retCount === 0 ? 'is-ok' : 'is-danger')}>
        <strong>چک برگشتی باز</strong>
        <span>{retCount == null ? 'نامشخص (نیازمند بررسی)' : retCount === 0 ? 'ندارد (سالم)' : `${number(retCount)} فقره · ${toman(retAmount)}`}</span>
      </div>
      <div className={'p02-check ' + (ledgerUnder60m == null ? 'is-unknown' : ledgerUnder60m ? 'is-ok' : 'is-danger')}>
        <strong>وضعیت سقف بدهی ۶۰ میلیون تومان</strong>
        <span>{ledgerUnder60m == null
          ? 'مانده دفتر کل در دسترس نیست'
          : ledgerUnder60m
            ? `زیر ۶۰ میلیون (${toman(ledgerBal)})`
            : `بالای ۶۰ میلیون (${toman(ledgerBal)})`}</span>
      </div>
      <div className="p02-check is-info">
        <strong>محدوده مبلغ درخواست</strong>
        <span>{totalToman >= 200_000_000 ? 'بالای ۲۰۰ میلیون (هیبرید + مالی مرکزی)' : totalToman >= 100_000_000 ? 'بالای ۱۰۰ میلیون (کارشناس مرکزی)' : 'زیر ۱۰۰ میلیون (روال شعبه)'}</span>
      </div>
    </div>}
    <p className="u-note">
      این شاخص‌ها کمکی هستند و هیچ رد یا تأیید خودکاری صادر نمی‌شود؛ تأیید نهایی همچنان در نرم‌افزار کارآمد انجام می‌شود.
    </p>

    <Facts pairs={[
      ['لاین فروش', snapshot.line_name],
      ['نحوه پرداخت', snapshot.payment_type],
      ['فروشنده (ویزیتور)', snapshot.visitor_name ? `${snapshot.visitor_name}${snapshot.visitor_code ? ' (' + snapshot.visitor_code + ')' : ''}` : null],
      ['توضیحات درخواست', snapshot.description],
      ['مبلغ ناخالص', <MoneyValue key="g" value={snapshot.gross} />],
      ['تخفیف', <MoneyValue key="d" value={snapshot.discount} />],
      ['ارزش افزوده', <MoneyValue key="v" value={snapshot.vat} />],
      ['مبلغ کل درخواست', <MoneyValue key="t" value={snapshot.total} />],
      ['زمان تأیید ثبت‌شده سند', jalali(snapshot.last_confirmation_at, true)],
      ['عمر درخواست در زمان آخرین خوانش', elapsedAtObservation(entry.created_at, entry.observed_at)],
      ['زمان سپری‌شده از آخرین تأیید', elapsedAtObservation(snapshot.last_confirmation_at, entry.observed_at)],
    ]} />

    {entry.customer && <>
      <h3>وضعیت حساب و چک‌های مشتری</h3>

      <Facts pairs={[
        ['مجموع بدهی کل (دفتر کل کارآمد)',
          ledgerBal != null ? <MoneyValue key="lb" value={ledgerBal} /> : 'در دسترس نیست'],

        ['اعتبار ثبت‌شده مشتری',
          customerFinance?.credit != null
            ? <MoneyValue key="cr" value={customerFinance.credit} /> : 'نامشخص'],

        ['چک در جریان وصول',
          customerFinance?.in_collection_count != null
            ? `${number(customerFinance.in_collection_count)} فقره · ${toman(customerFinance.in_collection_amount)}`
            : 'نامشخص'],

        ['کل چک برگشتی باز مشتری',
          customerFinance?.total_returned_count != null
            ? `${number(customerFinance.total_returned_count)} فقره · ${toman(customerFinance.total_returned_amount)}`
            : 'نامشخص'],

        ['چک برگشتی باز در همین شعبه',
          customerFinance?.branch_returned_count != null
            ? `${number(customerFinance.branch_returned_count)} فقره · ${toman(customerFinance.branch_returned_amount)}`
            : 'نامشخص'],

        ['سایر درخواست‌های تأییدشده فاکتورنشده',
          customerFinance?.open_approved_count != null
            ? `${number(customerFinance.open_approved_count)} مورد · ${toman(customerFinance.open_approved_amount)}`
            : 'نامشخص'],
      ]} />

      {retCount > 0 &&
        <p className="u-pending err" role="status">
          هشدار: چک برگشتی تسویه‌نشده برای این مشتری مشاهده شده است.
        </p>}

      <p className="u-note">
        مجموع بدهی کل از گردش دفتر کل سال مالی جاری کارآمد (اسناد قطعی + موقت، معین‌های ۱۳۱۳/۱۳۱۹/۱۳۲۰) محاسبه شده و چک‌های تضمینی در جمع چک‌ها لحاظ نشده‌اند.
      </p>
    </>}

    {financial && <>
      <h3>اطلاعات مالی همین درخواست</h3>
      <Facts pairs={[
        ['مبلغ سند', <MoneyValue key="dt" value={financial.document_total} />],
        ['پرداخت ثبت‌شده', <MoneyValue key="pd" value={financial.paid} />],
        ['مانده مالی درخواست', <MoneyValue key="rm" value={financial.remain} />],
      ]} />
    </>}

    {candidate && freshness === 'fresh' && <>
      <h3>مرحله جاری و افراد مسئول</h3>
      <Facts pairs={[
        ['مرحله پیشنهادی', candidate.name],
        ['اولویت گردش', number(candidate.priority)],
        ['تعداد کاربران مجاز مرحله', number(candidate.configured_users)],
        ['کاربران مسئول این مرحله',
          candidate.user_refs?.length
            ? candidate.user_refs.map(ref =>
                candidate.user_names?.[ref] || ('شناسه ' + number(ref))
              ).join('، ')
            : 'نامشخص یا خارج از سطح دسترسی'],
      ]} />
    </>}

    <h3>تنظیمات و وضعیت مراحل تأیید شعبه</h3>

    <div className="p02-table"><table>
      <thead><tr>
        <th>مرحله</th>
        <th>اولویت</th>
        <th>آستانه مبلغ ERP</th>
        <th>وضعیت</th>
      </tr></thead>
      <tbody>{snapshot.flows.filter(flow => flow.active).map(flow => {
        const confirmation = confirmations.find(
          event => event.number === String(flow.id) && event.timestamp
        )
        const isCurrent = candidate && candidate.flow_id === flow.id

        return <tr key={flow.id}>
          <td>{flow.name}</td>
          <td>{number(flow.priority)}</td>
          <td>{Number(flow.limit_price) < 0
            ? 'همه مبالغ'
            : toman(flow.limit_price)}</td>
          <td>{confirmation
            ? <span className="p02-badge p02-badge-ok">تأیید شده {confirmation.actor_name ? `(${confirmation.actor_name})` : ''} · {jalali(confirmation.timestamp, true)}</span>
            : isCurrent
              ? <span className="p02-badge p02-badge-warn">در نوبت بررسی فعلی</span>
              : <span className="u-sub">رکورد تأیید مشاهده نشده</span>}</td>
        </tr>
      })}</tbody>
    </table></div>

    <p className="u-note">
      کارتابل رسمی کارآمد مرجع نهایی و محل ثبت تأیید است.
    </p>
  </section>
}

export function CaseBrowser({ tab, focus, initialLifecycle = '', selected, config, revision, changed }) {
  const [scope, setScope] = useState('')
  const [after, setAfter] = useState('')
  const [search, setSearch] = useState('')
  const liveApproval = tab === 'approval' && config.mode !== 'fixture'
  const liveOrder = tab === 'order' && config.mode !== 'fixture'
  const liveSupply = tab === 'supply' && config.mode !== 'fixture'
  const [minAmount, setMinAmount] = useState('')
  const [stage, setStage] = useState('')
  const [aging, setAging] = useState('')
  const [risk, setRisk] = useState('')
  const [lifecycle, setLifecycle] = useState(liveOrder ? initialLifecycle : '')
  const [sort, setSort] = useState(
    liveApproval && focus === 'candidate'
      ? 'oldest'
      : liveOrder
        ? 'remaining_desc'
        : 'id'
  )
  const summary = useP02Data(liveApproval && config.feeds.includes('approval') ? '/approval-summary' : null, revision)
  const orderSummary = useP02Data(liveOrder && config.feeds.includes('order') ? '/order-summary' : null, revision)
  const items = useP02Data(query('/cases', {
    kind: tab, scope, after, focus, search,
    min_amount: liveApproval ? minAmount : '',
    stage: liveApproval ? stage : '',
    aging: liveApproval ? aging : '',
    risk: liveApproval ? risk : '',
    lifecycle: liveOrder ? lifecycle : '',
    sort: (liveApproval || liveOrder) ? sort : 'id',
  }), revision)
  const detail = useP02Data(selected ? '/cases/' + encodeURIComponent(selected) : null, revision)
  const scopes = config.scopes.filter((entry) => entry.startsWith(tab === 'supply' ? 'r:' : 'k:'))
  const branchMap = Object.fromEntries((summary.data?.by_branch || []).map((b) => [b.scope, b]))
  const orderBranchMap = Object.fromEntries((orderSummary.data?.by_branch || []).map((b) => [b.scope, b]))
  const wideWorkbench = liveApproval || liveOrder || liveSupply

  return <div className={
    wideWorkbench
      ? 'p02-grid p02-approval-layout' + (selected ? ' has-detail' : '')
      : 'p02-grid'
  }>
    <section className="u-card" aria-label={label(tab)}>
      <h2>{label(tab)}</h2>

      {liveApproval && summary.data?.enabled &&
        <div className="p02-kpi-strip" role="region" aria-label="خلاصه صف تأیید">
          <button type="button" className={'p02-kpi-card' + (!minAmount && !aging && !risk ? ' is-active' : '')}
            onClick={() => { setMinAmount(''); setAging(''); setRisk(''); setAfter('') }}>
            <span>صف انتظار تأیید</span>
            <strong>{number(summary.data.total_pending)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card' + (minAmount === '1000000000' ? ' is-active' : '')}
            onClick={() => { setMinAmount(minAmount === '1000000000' ? '' : '1000000000'); setAfter('') }}>
            <span>بالای ۱۰۰ میلیون</span>
            <strong>{number(summary.data.over_100m)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card' + (minAmount === '2000000000' ? ' is-active' : '')}
            onClick={() => { setMinAmount(minAmount === '2000000000' ? '' : '2000000000'); setAfter('') }}>
            <span>بالای ۲۰۰ میلیون</span>
            <strong>{number(summary.data.over_200m)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card' + (aging === 'new' ? ' is-active' : '')}
            onClick={() => { setAging(aging === 'new' ? '' : 'new'); setAfter('') }}>
            <span>جدید (۲۴ س)</span>
            <strong>{number(summary.data.new_24h)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card is-warn' + (aging === 'overdue' ? ' is-active' : '')}
            onClick={() => { setAging(aging === 'overdue' ? '' : 'overdue'); setAfter('') }}>
            <span>معطل (+۴۸ س)</span>
            <strong>{number(summary.data.overdue_48h)}</strong>
          </button>
          {summary.data.flagged_risk != null &&
            <button type="button" className={'p02-kpi-card is-danger' + (risk === 'flagged' ? ' is-active' : '')}
              onClick={() => { setRisk(risk === 'flagged' ? '' : 'flagged'); setAfter('') }}>
              <span>هشدار چک/بدهی</span>
              <strong>{number(summary.data.flagged_risk)}</strong>
            </button>}
        </div>}

      {liveOrder && orderSummary.data?.enabled &&
        <div className="p02-kpi-strip" role="region" aria-label="خلاصه وضعیت سفارش‌ها">
          <button type="button" className={'p02-kpi-card' + (!lifecycle ? ' is-active' : '')}
            onClick={() => { setLifecycle(''); setAfter('') }}>
            <span>کل سفارش‌های مشاهده‌شده</span>
            <strong>{number(orderSummary.data.total_orders)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card is-warn' + (lifecycle === 'partial' ? ' is-active' : '')}
            onClick={() => { setLifecycle(lifecycle === 'partial' ? '' : 'partial'); setAfter('') }}>
            <span>سفارش ناقص (دارای کسری)</span>
            <strong>{number(orderSummary.data.partial_orders)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card' + (lifecycle === 'awaiting_invoice' ? ' is-active' : '')}
            onClick={() => { setLifecycle(lifecycle === 'awaiting_invoice' ? '' : 'awaiting_invoice'); setAfter('') }}>
            <span>تأییدشده · آماده فاکتور</span>
            <strong>{number(orderSummary.data.awaiting_invoice)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card' + (lifecycle === 'cross_month' ? ' is-active' : '')}
            onClick={() => { setLifecycle(lifecycle === 'cross_month' ? '' : 'cross_month'); setAfter('') }}>
            <span>انتقال به ماه بعد</span>
            <strong>{number(orderSummary.data.cross_month)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card is-danger' + (lifecycle === 'long_open' ? ' is-active' : '')}
            onClick={() => { setLifecycle(lifecycle === 'long_open' ? '' : 'long_open'); setAfter('') }}>
            <span>باز طولانی (+۷۲ س)</span>
            <strong>{number(orderSummary.data.long_open)}</strong>
          </button>
          <button type="button" className={'p02-kpi-card is-danger' + (lifecycle === 'incomplete_all' ? ' is-active' : '')}
            onClick={() => { setLifecycle(lifecycle === 'incomplete_all' ? '' : 'incomplete_all'); setAfter('') }}>
            <span>مبلغ باقیمانده باز</span>
            <strong>{toman(orderSummary.data.total_remaining_rial)}</strong>
          </button>
        </div>}

      {liveOrder && config.feeds.includes('order') &&
        <div className="p02-row p02-pill-bar">
          {[
            ['', 'همه سفارش‌ها'],
            ['incomplete_all', 'همه ناقص و باز'],
            ['partial', 'سفارش ناقص'],
            ['awaiting_invoice', 'آماده فاکتور'],
            ['cross_month', 'انتقال به ماه بعد'],
            ['invoiced', 'تکمیل‌شده'],
          ].map(([val, title]) => <button key={val || 'all'} type="button"
            className={'u-btn' + (lifecycle === val ? ' primary' : '')}
            onClick={() => { setLifecycle(val); setAfter('') }}>
            {title}
          </button>)}
        </div>}

      {liveApproval && config.feeds.includes('approval') &&
        <div className="p02-row p02-pill-bar">
          <Link className={'u-btn' + (focus === 'candidate' && !minAmount && !aging && !risk ? ' primary' : '')}
            to={query(route, { tab, focus: 'candidate' })}
            onClick={() => { setMinAmount(''); setAging(''); setRisk(''); setAfter('') }}>
            صف انتظار تأیید
          </Link>
          <button type="button"
            className={'u-btn' + (minAmount === '1000000000' ? ' primary' : '')}
            onClick={() => { setMinAmount(minAmount === '1000000000' ? '' : '1000000000'); setAfter('') }}>
            بالای ۱۰۰ میلیون
          </button>
          <button type="button"
            className={'u-btn' + (minAmount === '2000000000' ? ' primary' : '')}
            onClick={() => { setMinAmount(minAmount === '2000000000' ? '' : '2000000000'); setAfter('') }}>
            بالای ۲۰۰ میلیون
          </button>
          <Link className={'u-btn' + (focus === 'confirmed' ? ' primary' : '')}
            to={query(route, { tab, focus: 'confirmed' })}
            onClick={() => { setMinAmount(''); setAging(''); setRisk(''); setAfter('') }}>
            تأییدشده (آماده فاکتور)
          </Link>
          <Link className={'u-btn' + (!focus && !minAmount && !aging && !risk ? ' primary' : '')}
            to={query(route, { tab })}
            onClick={() => { setMinAmount(''); setStage(''); setAging(''); setRisk(''); setAfter('') }}>
            همه سوابق
          </Link>
        </div>}

      {focus && !liveApproval && <p className="p02-row">
        <span>{focus === 'pending' ? 'در انتظار تأیید نقش من' : label(focus)}</span>
        <Link to={query(route, { tab })}>حذف فیلتر</Link>
      </p>}

      <div className="p02-form">
        <label>شعبه / دامنه
          <select value={scope} onChange={(e) => { setScope(e.target.value); setAfter('') }}>
            <option value="">همهٔ شعب مجاز</option>
            {(liveApproval && summary.data?.by_branch?.length
              ? summary.data.by_branch.map((b) => b.scope)
              : liveOrder && orderSummary.data?.by_branch?.length
                ? orderSummary.data.by_branch.map((b) => b.scope)
                : scopes
            ).map((value) => {
              if (liveOrder) {
                const oinfo = orderBranchMap[value]
                const title = oinfo?.branch_name || scopeLabel(value, config.mode)
                return <option key={value} value={value}>
                  {oinfo ? `${title} (${number(oinfo.partial + oinfo.awaiting_invoice)} ناقص/باز · ${number(oinfo.total)})` : title}
                </option>
              }
              const info = branchMap[value]
              const title = info?.branch_name || scopeLabel(value, config.mode)
              return <option key={value} value={value}>
                {info ? `${title} (${number(info.count)})` : title}
              </option>
            })}
          </select>
        </label>
        {liveOrder && <>
          <label>وضعیت سفارش
            <select value={lifecycle} onChange={(e) => { setLifecycle(e.target.value); setAfter('') }}>
              <option value="">همهٔ وضعیت‌ها</option>
              <option value="incomplete_all">همه سفارش‌های ناقص و باز</option>
              <option value="partial">سفارش ناقص (دارای کسری)</option>
              <option value="awaiting_invoice">تأییدشده · آماده فاکتور</option>
              <option value="pending_approval">در انتظار تأیید</option>
              <option value="cross_month">انتقال به ماه بعد</option>
              <option value="long_open">باز طولانی (+۷۲ ساعت)</option>
              <option value="invoiced">تکمیل‌شده (فاکتورشده)</option>
              <option value="cancelled">لغوشده</option>
            </select>
          </label>
          <label>مرتب‌سازی
            <select value={sort} onChange={(e) => { setSort(e.target.value); setAfter('') }}>
              <option value="remaining_desc">بیشترین مبلغ باقیمانده</option>
              <option value="amount_desc">بیشترین مبلغ سفارش</option>
              <option value="oldest">قدیمی‌ترین</option>
              <option value="newest">جدیدترین</option>
              <option value="id">شماره سیستم</option>
            </select>
          </label>
        </>}
        {liveApproval && <>
          <label>مرحله
            <select value={stage} onChange={(e) => { setStage(e.target.value); setAfter('') }}>
              <option value="">همهٔ مراحل</option>
              <option value="هیبرید">هیبرید من</option>
              <option value="سرپرست">سرپرست فروش</option>
              <option value="معاونت">معاونت فروش</option>
              <option value="مدیریت">مدیریت شعبه</option>
              <option value="unassigned">نیازمند بررسی دستی</option>
              <option value="confirmed">تأیید کامل شده</option>
            </select>
          </label>
          <label>انتظار
            <select value={aging} onChange={(e) => { setAging(e.target.value); setAfter('') }}>
              <option value="">همه</option>
              <option value="new">جدید (زیر ۲۴ ساعت)</option>
              <option value="overdue">معطل (بالای ۴۸ ساعت)</option>
            </select>
          </label>
          {config.features?.CUSTOMER && <label>وضعیت مالی
            <select value={risk} onChange={(e) => { setRisk(e.target.value); setAfter('') }}>
              <option value="">همه</option>
              <option value="flagged">دارای هشدار (چک/بدهی)</option>
              <option value="returned_cheque">دارای چک برگشتی</option>
              <option value="debt_over_60m">بدهی بالای ۶۰ میلیون</option>
              <option value="clean">بدهی و چک سالم</option>
            </select>
          </label>}
          <label>مرتب‌سازی
            <select value={sort} onChange={(e) => { setSort(e.target.value); setAfter('') }}>
              <option value="oldest">قدیمی‌ترین (بیشترین انتظار)</option>
              <option value="newest">جدیدترین</option>
              <option value="amount_desc">بیشترین مبلغ</option>
              <option value="id">شماره سیستم</option>
            </select>
          </label>
        </>}
      </div>
      <form className="p02-form" onSubmit={(event) => {
        event.preventDefault()
        setSearch(new FormData(event.currentTarget).get('search').trim())
        setAfter('')
      }}>
        <label className="wide">{(liveApproval || liveOrder) ? 'جست‌وجو (شماره، مشتری، فروشنده، شعبه)' : 'شمارهٔ سند یا نام شعبه'}
          <input name="search" maxLength={70} defaultValue={search} />
        </label>
        <button className="u-btn">جست‌وجو</button>
      </form>
      <State value={items} />
      {items.data?.disabled && <p className="u-pending">منبع برای این قابلیت فعال نیست.</p>}
      {items.data && !items.data.disabled && !items.data.items.length && <p className="u-pending">مشاهده‌ای در این دامنه موجود نیست.</p>}
      {!!items.data?.items.length && <div className="p02-table"><table>
        <thead><tr>
      <th>{(liveApproval || liveOrder) ? 'درخواست و مشتری' : liveSupply ? 'سفارش و شعبه راهکاران' : 'شماره درخواست'}</th>
      <th>{liveOrder ? 'تاریخ و فاکتور' : 'تاریخ ثبت'}</th>
      {(liveApproval || liveOrder) && <th>{liveOrder ? 'مبلغ و باقیمانده (تومان)' : 'مبلغ (تومان)'}</th>}
      <th>{liveApproval ? 'مرحله و وضعیت مالی' : liveOrder ? 'وضعیت تکمیل و علت' : liveSupply ? 'وضعیت و خروج کارخانه' : 'شواهد'}</th>
      {liveApproval && !selected && <th>انتظار مرحله / کل</th>}
    </tr></thead>
        <tbody>{items.data.items.map((row) => {
          const flags = row.decision_flags
          const ost = row.order_status
          const sst = row.supply_status
          const createdMins = ageMinutesAt(row.case.created_at, row.case.observed_at)
          const stageAnchor = row.stage_since || row.case.created_at
          const stageMins = ageMinutesAt(stageAnchor, row.case.observed_at)
          return <tr key={row.case.key} data-selected={row.case.key === selected}>
            <td><Link to={query(route, { tab, focus, lifecycle: liveOrder ? lifecycle : null, case: row.case.key })}>{row.case.number}</Link>
              {(liveApproval || liveOrder) && row.customer_summary?.name &&
                <strong className="p02-cust-name">{row.customer_summary.name}</strong>}
              {liveSupply && sst?.customer_name &&
                <strong className="p02-cust-name">{sst.customer_name}</strong>}
              <small className="u-sub">{row.case.approval_snapshot?.branch_name
                || row.case.order_snapshot?.branch_name
                || scopeLabel(row.case.scope, config.mode)}</small>
              {(row.case.approval_snapshot?.visitor_name || row.case.order_snapshot?.visitor_name) &&
                <small className="u-sub">{row.case.approval_snapshot?.visitor_name || row.case.order_snapshot?.visitor_name}</small>}</td>
            <td>{jalali(row.case.business_date)}
              {liveApproval && <small className="u-sub">{row.case.approval_snapshot?.payment_type || ''}</small>}
              {liveOrder && ost && <>
                <small className="u-sub">
                  {ost.invoice_count > 0
                    ? `${number(ost.invoice_count)} فاکتور · ${jalali(ost.last_invoice_date)}`
                    : 'بدون فاکتور'}
                </small>
                {ost.is_cross_month && <span className="p02-badge p02-badge-info">ماه بعد</span>}
              </>}</td>
            {liveApproval && <td>
              <strong>{toman(row.case.approval_snapshot?.total)}</strong>
              {flags?.amount_tier && flags.amount_tier !== 'under_100m' &&
                <small className="u-sub">
                  <span className={'p02-badge ' + (flags.amount_tier === 'over_200m' ? 'p02-badge-danger' : 'p02-badge-warn')}>
                    {flags.amount_tier === 'over_200m' ? 'بالای ۲۰۰ م' : 'بالای ۱۰۰ م'}
                  </span>
                </small>}
            </td>}
            {liveOrder && <td>
              <strong>{toman(ost?.request_total)}</strong>
              {ost?.invoiced_total != null && Number(ost.invoiced_total) > 0 &&
                <small className="u-sub">فاکتور: {toman(ost.invoiced_total)}</small>}
              {ost?.remaining_amount != null && Number(ost.remaining_amount) > 0 &&
                <small className="u-sub p02-amt-remain">باقیمانده: {toman(ost.remaining_amount)}</small>}
              {ost?.fill_rate_pct != null && <div className="p02-progress is-compact">
                <div className={'p02-progress-fill ' + (ost.fill_rate_pct >= 100 ? 'is-complete' : ost.fill_rate_pct > 0 ? 'is-partial' : 'is-empty')}
                  style={{ width: `${ost.fill_rate_pct}%` }} />
              </div>}
            </td>}
            <td>{liveOrder && ost
                ? <span className={'p02-badge ' + (ORDER_BADGE_CLASS[ost.lifecycle] || '')}>{label(ost.lifecycle)}</span>
                : liveSupply && sst
                  ? <span className="p02-badge p02-badge-info">{sst.state_label || label(row.case.state)}</span>
                  : approvalObservation(row.case, row.freshness)}
              <div className="p02-badges">
                {!liveOrder && <small className="u-sub">{label(row.freshness)}</small>}
                {liveApproval && (createdMins != null && createdMins < 1440 ? ageBadge(createdMins) : ageBadge(stageMins))}
                {flags?.has_returned_cheque === true && <span className="p02-badge p02-badge-danger">چک برگشتی</span>}
                {flags?.debt_over_60m === true && <span className="p02-badge p02-badge-danger">بدهی بالای ۶۰ م</span>}
                {flags?.has_returned_cheque === false && flags?.debt_over_60m === false &&
                  <span className="p02-badge p02-badge-ok">بدهی و چک سالم</span>}
                {liveOrder && ost?.shortage_items_count > 0 &&
                  <span className="p02-badge p02-badge-warn">{number(ost.shortage_items_count)} قلم کسری</span>}
                {liveOrder && ost?.stock_shortage_items_count > 0 &&
                  <span className="p02-badge p02-badge-danger">{number(ost.stock_shortage_items_count)} کمبود انبار</span>}
                {liveOrder && ost?.is_long_open &&
                  <span className="p02-badge p02-badge-danger">باز (+۷۲ س)</span>}
                {liveSupply && sst && <>
                  <span className="p02-badge">{number(sst.permit_count)} مجوز</span>
                  <span className="p02-badge p02-badge-ok">{number(sst.voucher_count)} حواله</span>
                </>}
              </div>
              {liveOrder && ost?.probable_cause && <small className="u-sub">{ost.probable_cause}</small>}
            </td>
            {liveApproval && !selected && <td>
              {elapsedAtObservation(stageAnchor, row.case.observed_at)}
              {row.stage_since && row.case.created_at && row.stage_since !== row.case.created_at &&
                <small className="u-sub">کل: {elapsedAtObservation(row.case.created_at, row.case.observed_at)}</small>}
            </td>}
          </tr>
        })}</tbody>
      </table></div>}
      <div className="p02-row">
        {after && <button className="u-btn" onClick={() => setAfter('')}>صفحه نخست</button>}
        {items.data?.next_cursor && <button className="u-btn" onClick={() => setAfter(items.data.next_cursor)}>صفحه بعد</button>}
      </div>
    </section>
    <div className={
      wideWorkbench && !selected
        ? 'p02-details p02-hidden-detail'
        : 'p02-details'
    }>
      {wideWorkbench && selected && <div className="p02-row">
        <Link className="u-btn" to={query(route, { tab, focus, lifecycle: liveOrder ? lifecycle : null })}>
          بستن جزئیات
        </Link>
      </div>}
      <State value={detail} />
      {!selected && <section className="u-card p02-empty"><h3>شواهد و اقدام بعدی</h3>
        <p>یک مرجع انتخاب کنید تا {tab === 'order' ? 'تاریخ درخواست و فاکتورهای مرتبط' : tab === 'approval' ? 'شاهد ثبت تأیید و وضعیت نقش جاری' : 'سفارش بومی، مجوز و حوالهٔ خروج'} را ببینید.</p>
        <p className="u-note">اگر پیگیری لازم است، اقدام بعدی را از همان مرجع ثبت کنید.</p>
      </section>}
      {detail.data && <CaseDetail key={detail.data.case.key} detail={detail.data} config={config} revision={revision} changed={changed} />}
    </div>
  </div>
}

function CaseDetail({ detail, config, revision, changed }) {
  const entry = detail.case
  const cf = entry.customer_finance
  const hasLedger = cf && cf.ledger_balance_rial != null
  return <>
    <section className="u-card" aria-label="شواهد پرونده">
      <header className="u-card-head"><h2>{entry.number}</h2>{detail.can_work && <a href="#p02-next-action">ثبت اقدام بعدی</a>}</header>
      <Facts pairs={[
        ['دامنه', entry.approval_snapshot?.branch_name
          || entry.order_snapshot?.branch_name
          || entry.supply_snapshot?.customer_name
          || scopeLabel(entry.scope, config.mode)], [entry.kind === 'order' ? 'تاریخ درخواست' : 'تاریخ سند', jalali(entry.business_date)],
        ['ثبت درخواست', jalali(entry.created_at, true)], ['مشاهده در اکسیر', jalali(entry.observed_at, true)],
        ['شواهد ERP', label(entry.state)], ['تازگی', label(detail.freshness)], ['پوشش', label(entry.coverage)],
        ...(entry.kind === 'order' && entry.evidence.length > 0 ? [['فاکتور مشاهده‌شده', number(entry.evidence.filter((e) => e.kind === 'invoice').length)]] : []),
        ...(entry.kind === 'approval'
          ? entry.approval_snapshot
            ? [
                ['وضعیت درخواست', approvalObservation(entry, detail.freshness)],
                ['مرحله پیشنهادی',
                  entry.approval_snapshot.routing_candidate?.name ?? 'نامشخص'],
              ]
            : [
                ['نقش جاری', label(detail.pending_role)],
                ['مرحله', number(detail.approval_stage)],
              ]
          : []),
        ...(entry.customer ? [['مشتری کارآمد', entry.customer.name], ['کد مشتری', entry.customer.code],
          ['مانده کل حساب مشتری', hasLedger ? toman(cf.ledger_balance_rial) : 'در دسترس نیست']] : []),
        ...(entry.kind !== 'approval' ? [['ارسال یا دریافت فیزیکی', 'نامشخص']] : []),
      ]} />
      {entry.kind === 'order' && <p className="u-note">فاکتور مرتبط، مقدار باقی‌مانده یا بسته شدن رسمی سفارش را تعیین نمی‌کند.</p>}
      {entry.evidence.length > 0 && <div className="p02-table"><table>
        <thead><tr><th>نوع سند یا مشاهده</th><th>مرجع</th><th>زمان</th><th>ثبت‌کننده</th></tr></thead>
        <tbody>{entry.evidence.map((e) => <tr key={e.ref}>
          <td>{label(e.kind)}</td><td>{
            e.kind === 'confirmation'
              ? entry.approval_snapshot?.flows.find(
                  flow => String(flow.id) === String(e.number)
                )?.name || e.number || e.ref
              : e.number || e.ref
          }</td>
          <td>{jalali(e.timestamp || e.date, Boolean(e.timestamp))}</td>
          <td>{e.actor_name || (e.actor_ref != null ? 'شناسه ' + number(e.actor_ref) : 'ثبت‌شده')}
            {e.flow_priority != null && <small className="u-sub">اولویت گردش {number(e.flow_priority)}</small>}
          </td>
        </tr>)}</tbody>
      </table></div>}
      {detail.episodes?.length > 0 && <details>
        <summary>گردش تأیید آزمایشی</summary>
        <ul>{detail.episodes.map((e) => <li key={e.sequence}>
          {number(e.sequence)} · {label(e.role)} · {jalali(e.opened_at, true)} · {label(e.outcome || 'pending')}
        </li>)}</ul>
      </details>}
      <Lines
        title={entry.kind === 'supply' ? 'اقلام بومی تأمین' : entry.kind === 'approval' ? 'اقلام سفارش‌داده‌شده در درخواست' : 'اقلام مستقل درخواست'}
        rows={entry.request_lines}
        defaultOpen={entry.kind === 'approval'}
      />
      <Lines title="اقلام مستقل فاکتورها" rows={entry.invoice_lines} />
      {!!entry.prior_orders?.length && <details open={entry.kind === 'approval'}>
        <summary>سوابق فاکتورهای قبلی مشتری در این شعبه ({number(entry.prior_orders.length)})</summary>
        <div className="p02-table"><table>
          <thead><tr><th>شماره فاکتور</th><th>تاریخ</th><th>مبلغ کل (تومان)</th></tr></thead>
          <tbody>{entry.prior_orders.map((prev) => <tr key={prev.ref}>
            <td>{prev.number}</td>
            <td>{jalali(prev.business_date)}</td>
            <td>{prev.total != null ? toman(prev.total) : 'نامشخص'}</td>
          </tr>)}</tbody>
        </table></div>
      </details>}
      {!entry.prior_orders?.length && !!detail.customer_history?.length && <details>
        <summary>سفارش‌های پیشین مشاهده‌شده در همین شعبه</summary>
        <ul>{detail.customer_history.map((previous) => <li key={previous.key}>
          <Link to={query(route, { tab: 'order', case: previous.key })}>{previous.number}</Link> · {jalali(previous.business_date)}
        </li>)}</ul>
      </details>}
      {entry.raw_status != null && <details><summary>جزئیات ثبت در منبع</summary>
        <p>کد ثبت سند در ERP: {number(entry.raw_status)}</p>
      </details>}
    </section>
    {entry.kind === 'order' && <OrderLifecycleFacts detail={detail} entry={entry} />}
    {entry.kind === 'supply' && <SupplyLifecycleFacts detail={detail} entry={entry} />}
    {entry.kind !== 'approval' && <OperatorLinks entry={entry} config={config} detail={detail} revision={revision} changed={changed} />}
    {entry.kind === 'approval' && <ApprovalFacts freshness={detail.freshness} entry={
      detail.freshness === 'fresh' ? entry : {
        ...entry,
        approval_snapshot: entry.approval_snapshot ? {
          ...entry.approval_snapshot,
          routing_candidate: null
        } : null
      }
    } />}
    {detail.can_work && <NewTask entry={entry} config={config} changed={changed} />}
    <Assistance id={entry.key} kind={entry.kind} canDraft={detail.can_draft} freshness={detail.freshness} />
    {detail.can_evaluate && <Evaluate entry={entry} config={config} changed={changed} />}
  </>
}

function OperatorLinks({ entry, config, detail, revision, changed }) {
  const otherKind = entry.kind === 'order' ? 'supply' : 'order'
  const otherScope = otherKind === 'supply' ? 'r:' : 'k:'
  const available = config.workflow && config.scopes.some((scope) => scope.startsWith(otherScope))
  const path = '/cases/' + encodeURIComponent(entry.key) + '/links'
  const links = useP02Data(available ? path : null, revision)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  if (!available) return null
  return <section className="u-card">
    <h3>ارتباط ثبت‌شده توسط کارشناس</h3>
    <p className="u-note">شناسهٔ مرجع این پرونده <bdi>{entry.key}</bdi></p>
    <State value={links} />
    {links.data?.map((link) => <p key={link.target}>
      <Link to={query(route, { tab: otherKind, case: link.target })}><bdi>{link.target}</bdi></Link>
      <span> · {link.reason}</span>
      <small className="u-sub">ثبت {link.author_name || ('کاربر ' + number(link.author))} · {jalali(link.at, true)}</small>
    </p>)}
    {detail.can_work && <form className="p02-form" onSubmit={async (event) => {
      event.preventDefault()
      const form = event.currentTarget
      const fields = new FormData(form)
      setBusy(true); setError(''); setMessage('')
      try {
        await api(path, { method: 'POST', body: { target: fields.get('target').trim(), reason: fields.get('reason').trim() } })
        form.reset(); setMessage('ارتباط محلی ثبت شد.'); changed()
      } catch (e) { setError(e.message) } finally { setBusy(false) }
    }}>
      <label>شناسهٔ مرجع پروندهٔ مرتبط<input className="p02-ltr" name="target" required pattern={otherKind + ':[1-9][0-9]{0,18}'} /></label>
      <label className="wide">دلیل و شاهد بررسی<textarea name="reason" maxLength={1000} required /></label>
      <button className="u-btn" disabled={busy}>ثبت ارتباط محلی</button>
    </form>}
    {message && <p role="status">{message}</p>}
    {error && <p role="alert" className="u-pending err">{error}</p>}
  </section>
}

function Lines({ title, rows, defaultOpen = false }) {
  if (!rows.length) return null
  const hasPrices = rows.some((row) => row.line_total != null || row.unit_price != null)
  return <details open={defaultOpen || undefined}>
    <summary>{title} ({number(rows.length)} ردیف)</summary>
    <div className="p02-table"><table>
      <thead><tr>
        <th>ردیف</th>
        <th>کالا</th>
        <th>مقدار</th>
        {hasPrices ? <><th>فی (تومان)</th><th>تخفیف</th><th>جمع سطر (تومان)</th><th>نوع</th></> : <th>واحد</th>}
      </tr></thead>
      <tbody>{rows.map((row) => <tr key={row.document_id + ':' + row.row}>
        <td>{number(row.row)}</td>
        <td>
          {row.product_name || ('کالا ' + number(row.product))}
          {row.product_code && <small className="u-sub p02-ltr-inline">{row.product_code}</small>}
        </td>
        <td>{number(row.quantity)}</td>
        {hasPrices ? <>
          <td>{toman(row.unit_price)}</td>
          <td>{toman(row.discount)}</td>
          <td>{toman(row.line_total)}</td>
          <td>{row.is_bonus ? <span className="p02-badge p02-badge-info">جایزه</span> : 'عادی'}</td>
        </> : <td>{row.unit || 'نامشخص'}</td>}
      </tr>)}</tbody>
    </table></div>
  </details>
}

const TASK_PRESETS = {
  approval: [
    ['approval', 'درخواست تأیید مازاد از مالی مرکزی', 'high', 'مبلغ یا وضعیت حساب مشتری نیازمند تأیید است'],
    ['exception', 'پیگیری وضعیت چک برگشتی مشتری با شعبه', 'high', 'چک برگشتی باز در حساب مشتری مشاهده شد'],
  ],
  order: [
    ['invoice', 'پیگیری کسری کالا و صدور فاکتور باقیمانده', 'high', 'سفارش ناقص و نیازمند پیگیری موجودی/تأمین'],
    ['promotion', 'درخواست حفظ شرایط پروموشن در ماه بعد', 'normal', 'انتقال سفارش یا فاکتور به ماه شمسی بعد'],
    ['exception', 'بررسی دلیل تاخیر صدور فاکتور در شعبه', 'normal', 'درخواست تأییدشده بیش از موعد بدون فاکتور مانده'],
  ],
  supply: [
    ['supply', 'پیگیری صدور مجوز و حواله خروج کارخانه', 'high', 'باقیمانده سفارش کارخانه هنوز خارج نشده است'],
    ['exception', 'استعلام شماره حواله و زمان بارگیری از انبار مرکزی', 'normal', 'هماهنگی زمان تحویل به شعبه'],
  ],
}

function NewTask({ entry, config, changed }) {
  const [task, setTask] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [purpose, setPurpose] = useState(entry.kind === 'order' ? 'invoice' : entry.kind)
  const actionRef = useRef(null)
  const reasonRef = useRef(null)
  const priorityRef = useRef(null)
  const command = useRef(null)
  const presets = TASK_PRESETS[entry.kind] || []
  const applyPreset = ([presetPurpose, presetAction, presetPriority, presetReason]) => {
    command.current = null
    setPurpose(presetPurpose)
    if (actionRef.current) actionRef.current.value = presetAction
    if (reasonRef.current) reasonRef.current.value = presetReason
    if (priorityRef.current) priorityRef.current.value = presetPriority
  }
  return <section className="u-card" id="p02-next-action">
    <h3>ثبت پیگیری محلی</h3>
    <p className="u-note">{entry.number} · {entry.order_snapshot?.branch_name || entry.approval_snapshot?.branch_name || scopeLabel(entry.scope, config.mode)}</p>
    {presets.length > 0 && <div className="p02-presets" role="group" aria-label="الگوهای سریع پیگیری">
      {presets.map((preset) => <button key={preset[1]} type="button" className="u-btn"
        onClick={() => applyPreset(preset)}>{preset[1]}</button>)}
    </div>}
    <form className="p02-form" onChange={() => { command.current = null }} onSubmit={async (event) => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      setBusy(true); setError('')
      try {
        command.current ||= globalThis.crypto?.randomUUID?.() || null
        const created = await api('/tasks', { method: 'POST', body: {
          case: entry.key, purpose, next_action: fields.get('action'),
          due_at: tehranInput(fields.get('due')), priority: fields.get('priority'), command_id: command.current,
          reason: fields.get('reason').trim() || null, description: fields.get('description').trim() || null,
          evidence_ref: fields.get('evidence') || null,
        } })
        setTask(created)
        changed()
      } catch (e) { setError(e.message) } finally { setBusy(false) }
    }}>
      <label>نوع
        <select value={purpose} onChange={(e) => setPurpose(e.target.value)}>
          {(entry.kind === 'order' ? ['invoice', 'exception', 'promotion'] : [entry.kind, 'exception']).map((p) => <option key={p} value={p}>{label(p)}</option>)}
        </select>
      </label>
      <label className="wide">اقدام بعدی<input ref={actionRef} name="action" required maxLength={400} /></label>
      {entry.evidence.some((item) => ['invoice', 'permit', 'outbound_voucher'].includes(item.kind)) &&
        <label>سند مرتبط<select name="evidence">
          <option value="">پروندهٔ اصلی</option>
          {entry.evidence.filter((item) => ['invoice', 'permit', 'outbound_voucher'].includes(item.kind)).map((item) =>
            <option key={item.ref} value={item.ref}>{label(item.kind)} · {item.number}</option>)}
        </select></label>}
      <label>دلیل<input ref={reasonRef} name="reason" maxLength={1000} /></label>
      <label className="wide">شرح<textarea name="description" maxLength={1000} /></label>
      <label>اولویت<select ref={priorityRef} name="priority"><option value="normal">عادی</option><option value="high">با اولویت</option></select></label>
      <label>موعد (میلادی، وقت تهران)<input name="due" type="datetime-local" /></label>
      <button className="u-btn primary" disabled={busy}>ذخیرهٔ پیگیری</button>
    </form>
    {task && <p role="status">{task.reused ? 'پیگیری باز قبلی موجود است. ' : 'پیگیری ثبت شد. '}
      <Link to={query(route, { tab: 'tasks', task: task.task.id })}>باز کردن پیگیری</Link>
    </p>}
    {error && <p role="alert" className="u-pending err">{error}</p>}
  </section>
}

function Assistance({ id, kind, canDraft, freshness }) {
  const [intent, setIntent] = useState('explain')
  const [requested, setRequested] = useState(null)
  const result = useP02Data(requested ? query('/cases/' + encodeURIComponent(id) + '/assistance', { intent: requested.intent }) : null, requested || freshness)
  return <section className="u-card">
    <h3>بررسی شواهد و اقدام بعدی</h3>
    <div className="p02-row">
      <label>نوع بررسی <select aria-label="نوع بررسی" value={intent} onChange={(e) => setIntent(e.target.value)}>
        <option value="explain">خلاصه پرونده</option>
        <option value="links">اسناد مرتبط</option>
        <option value="missing">اطلاعات نامشخص</option>
        <option value="next">اقدام پیشنهادی</option>
        {kind === 'supply' && <option value="supply">مجوز و حواله</option>}
        {canDraft && <option value="draft">پیشنهاد متن مکاتبه</option>}
      </select></label>
      <button className="u-btn" onClick={() => setRequested({ intent })}>بررسی</button>
    </div>
    <State value={result} />
    {result.data && <>
      <strong>{result.data.summary}</strong>
      <ul>{result.data.claims.map((c) => <li key={c.text}>{c.text}<small className="u-sub">{c.evidence_ids.join('، ')}</small></li>)}</ul>
      <ul>{result.data.uncertainties.map((text) => <li key={text}>{text}</li>)}</ul>
      <p className="u-note">{result.data.suggested_action_keys.map((key) => ({
        review_erp_reference: 'مرجع ERP را بررسی کنید', create_followup: 'پیگیری ثبت کنید',
        prepare_reviewable_draft: 'پیش‌نویس قابل بازبینی آماده کنید', request_scoped_refresh: 'خوانش مجاز و محدود را درخواست کنید',
        verify_pending_stage: 'مرحله را در کارتابل رسمی بررسی کنید', verify_branch_receipt: 'شاهد مستقل دریافت شعبه را بررسی کنید',
        verify_effective_quantity: 'شاهد مقدار مؤثر و تخصیص را بررسی کنید',
      }[key])).join(' · ')}</p>
      {result.data.optional_draft_text && <textarea readOnly rows={5} value={result.data.optional_draft_text} aria-label="پیشنهاد متن" />}
    </>}
  </section>
}

function Evaluate({ entry, config, changed }) {
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const controls = [['fail', 'اختلال منبع'], ['partial', 'خوانش ناقص'], ['recover', 'بازیابی منبع']]
  if (entry.kind === 'approval' && config.features.APPROVAL_ROUTING) controls.push(
    ['pending', 'ایجاد مرحله هیبرید'], ['handoff', 'ارجاع به مالی'], ['approved', 'نتیجه تأیید'],
    ['rejected', 'نتیجه رد'], ['cancelled', 'نتیجه لغو'], ['reopened', 'بازگشایی'],
  )
  if (entry.key === 'order:1001' && config.features.EXACT_LINES) controls.push(
    ['partial_order', '۶۰ از ۱۰۰ واحد'], ['adjusted', 'تعدیل به ۶۰ واحد'],
    ['unknown', 'تخصیص نامشخص'], ['partial_source', 'پوشش ناقص اقلام'],
  )
  if (entry.kind === 'order' && config.features.PROMOTION) controls.push(['promotion', 'ارزیابی مهلت طرح'])
  if (entry.kind === 'supply' && config.features.PHYSICAL_LOGISTICS) controls.push(
    ['logistics', 'دریافت نامشخص'], ['logistics_verified', 'شاهد ساختگی ارسال، دریافت و جایگزینی'],
  )
  if (entry.kind === 'supply' && config.features.CROSS_ERP) controls.push(['cross_scope', 'ارتباط آزمایشی دامنه‌ها'])
  return <details className="u-card p02-fixture" aria-label="ارزیابی آزمایشی">
    <summary>ارزیابی رفتار با دادهٔ آزمایشی</summary>
    <div className="p02-row">{controls.map(([action, title]) => <button key={action} className="u-btn" disabled={pending} onClick={async () => {
      setPending(true); setError('')
      try {
        const value = await api(query('/cases/' + encodeURIComponent(entry.key) + '/evaluate', { scenario: action }), { method: 'POST' })
        setResult(value)
        changed()
        window.dispatchEvent(new Event('p02-notice-refresh'))
      } catch (e) { setError(e.message) } finally { setPending(false) }
    }}>{title}</button>)}</div>
    {result && <div role="status"><Facts pairs={[
      ['نتیجه', result.changed === false ? 'رویداد قبلاً پردازش شده است.' : result.state ? label(result.state) : 'ارزیابی انجام شد.'],
      ...('remaining' in result ? [['مقدار مؤثر', number(result.effective)], ['مقدار فاکتور', number(result.invoiced)], ['باقی‌مانده', number(result.remaining)], ['مختومه', result.closure === 'complete' ? 'نتیجهٔ رسمی آزمایشی' : 'نامشخص']] : []),
      ...(result.adjustment ? [['شاهد تعدیل', 'تغییر ثبت‌شدهٔ مقدار در نمونهٔ آزمایشی']] : []),
      ...('invoice_deadline' in result ? [['مهلت فاکتور', jalali(result.invoice_deadline)], ['اقدام', result.action === 'verify_terms' ? 'شرایط طرح باید تأیید شود.' : 'بررسی انسانی'] ] : []),
      ...('receipt' in result ? [['دریافت شعبه', result.receipt && 'شاهد آزمایشی دریافت'], ['ارسال فیزیکی', result.physical_dispatch && 'شاهد آزمایشی ارسال'], ['سند جایگزین', result.replacement && 'شاهد آزمایشی جایگزینی'], ['پیوند بین منابع', result.cross_erp && 'پیوند آزمایشی با درخواست نمونه']] : []),
    ]} /></div>}
    {result?.task_id && <Link to={query(route, { tab: 'tasks', task: result.task_id })}>باز کردن پیگیری آزمایشی طرح</Link>}
    {error && <p role="alert" className="u-pending err">{error}</p>}
  </details>
}

