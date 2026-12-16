import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { number, query, toman, useP02Data } from './api.js'
import { Facts, State } from './Cases.jsx'

function tehranIsoOffset(daysAgo = 0) {
  const now = new Date(Date.now() - daysAgo * 86400 * 1000)
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tehran' }).format(now)
}

const STATUS_BADGES = {
  complete: ['تکمیل‌شده', 'p02-badge-ok'],
  no_karamad: ['ثبت‌نشده در کارآمد', 'p02-badge-warn'],
  no_invoice: ['بدون فاکتور فروش', 'p02-badge-info'],
  pending_both: ['بدون فاکتور و کارآمد', 'p02-badge-danger'],
}

export default function SupplyTracking({ config, revision }) {
  const [dateFrom, setDateFrom] = useState(() => tehranIsoOffset(30))
  const [dateTo, setDateTo] = useState(() => tehranIsoOffset(0))
  const [region, setRegion] = useState('')
  const [status, setStatus] = useState('')
  const [search, setSearch] = useState('')
  const [selectedOrderId, setSelectedOrderId] = useState(null)
  const [localRev, setLocalRev] = useState(0)

  const path = useMemo(
    () => query('/supply-tracking', {
      date_from: dateFrom,
      date_to: dateTo,
      region: region || null,
      status: status || null,
      search: search.trim() || null,
      refresh: localRev > 0 ? 'true' : null,
    }),
    [dateFrom, dateTo, region, status, search, localRev],
  )
  const report = useP02Data(path, revision + localRev)
  const data = report.data

  const skuPath = selectedOrderId ? `/supply-tracking/${selectedOrderId}/skus` : null
  const skuDetail = useP02Data(skuPath, revision + localRev)

  const applyPreset = (days) => {
    setDateFrom(tehranIsoOffset(days))
    setDateTo(tehranIsoOffset(0))
  }

  const summary = data?.summary
  const statusCounts = data?.status_counts || {}
  const rows = data?.rows || []
  const byRegion = data?.by_region || []

  return <div className="p02-field-wrap">
    <section className="u-card">
      <header className="u-card-head">
        <div>
          <h2>پیگیری تأمین و حواله‌های خروج کل شعب هیبرید</h2>
          <p className="u-note">
            رصد زنده سفارش‌های شعب هیبرید به کارخانه (راهکاران ← حواله خروج ← فاکتور فروش ← رسید در کارآمد)؛ هم‌منبع با گزارش جامع حواله‌ها.
          </p>
        </div>
        <Link className="u-btn" to="/finance/hybridExitVouchers">
          گزارش کامل و اکسل در بخش مالی ←
        </Link>
      </header>

      <div className="p02-field-toolbar">
        <div className="p02-presets">
          <button type="button" className="u-btn" onClick={() => applyPreset(14)}>۱۴ روز اخیر</button>
          <button type="button" className="u-btn" onClick={() => applyPreset(30)}>۳۰ روز اخیر</button>
          <button type="button" className="u-btn" onClick={() => applyPreset(60)}>۶۰ روز اخیر</button>
        </div>
        <div className="p02-form">
          <label>منطقه / شعبه هیبرید
            <select value={region} onChange={(e) => { setRegion(e.target.value); setSelectedOrderId(null) }}>
              <option value="">همهٔ شعب هیبرید ({number(data?.regions?.length || 0)})</option>
              {(data?.regions || []).map((reg) => (
                <option key={reg} value={reg}>{reg}</option>
              ))}
            </select>
          </label>
          <label>از تاریخ (میلادی)
            <input type="date" value={dateFrom} max={dateTo} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label>تا تاریخ (میلادی)
            <input type="date" value={dateTo} min={dateFrom} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <label>جست‌وجو (سفارش، حواله، فاکتور، شعبه)
            <input type="search" value={search} placeholder="شماره یا نام..." onChange={(e) => setSearch(e.target.value)} />
          </label>
          <button type="button" className="u-btn" onClick={() => setLocalRev((n) => n + 1)}>
            تازه‌سازی زنده
          </button>
        </div>
      </div>

      <State value={report} />

      {data && <>
        <div className="p02-kpi-strip" role="region" aria-label="خلاصه وضعیت تأمین کارخانه">
          <button type="button" className={'p02-kpi-card' + (!status ? ' is-active' : '')} onClick={() => setStatus('')}>
            <span>کل سفارش‌های کارخانه</span>
            <strong>{number(summary?.total_orders || 0)}</strong>
            <small className="u-sub">در {number(byRegion.length)} منطقه/شعبه هیبرید</small>
          </button>
          <button type="button" className={'p02-kpi-card' + (status === 'complete' ? ' is-active' : '')} onClick={() => setStatus(status === 'complete' ? '' : 'complete')}>
            <span>تکمیل‌شده (رسیده به کارآمد)</span>
            <strong>{number(summary?.with_karamad_count || 0)}</strong>
            <small className="u-sub">{number(summary?.karamad_percent || 0)}٪ از کل سفارش‌ها</small>
          </button>
          <button type="button" className={'p02-kpi-card is-warn' + (status === 'no_karamad' ? ' is-active' : '')} onClick={() => setStatus(status === 'no_karamad' ? '' : 'no_karamad')}>
            <span>ثبت‌نشده در کارآمد (در راه)</span>
            <strong>{number(statusCounts.no_karamad || 0)}</strong>
            <small className="u-sub">فاکتور صادر شده · منتظر رسید شعبه</small>
          </button>
          <button type="button" className={'p02-kpi-card is-danger' + (status === 'pending_both' ? ' is-active' : '')} onClick={() => setStatus(status === 'pending_both' ? '' : 'pending_both')}>
            <span>بدون فاکتور و کارآمد</span>
            <strong>{number(statusCounts.pending_both || 0)}</strong>
            <small className="u-sub">معلق در خروج یا صدور فاکتور کارخانه</small>
          </button>
          <div className="p02-kpi-card">
            <span>میانگین زمان رسیدن به شعبه</span>
            <strong>{summary?.avg_days_order_to_karamad != null ? `${number(summary.avg_days_order_to_karamad)} روز` : 'نامشخص'}</strong>
            <small className="u-sub">
              {summary?.avg_days_order_to_invoice != null ? `صدور فاکتور: ${number(summary.avg_days_order_to_invoice)} روز` : 'بر اساس تطبیق حواله‌ها'}
            </small>
          </div>
        </div>

        <div className="p02-row p02-pill-bar">
          {[
            ['', `همه (${number(summary?.total_orders || 0)})`],
            ['no_karamad', `در راه / ثبت‌نشده در کارآمد (${number(statusCounts.no_karamad || 0)})`],
            ['pending_both', `بدون فاکتور و کارآمد (${number(statusCounts.pending_both || 0)})`],
            ['no_invoice', `بدون فاکتور فروش (${number(statusCounts.no_invoice || 0)})`],
            ['complete', `تکمیل‌شده (${number(statusCounts.complete || 0)})`],
          ].map(([val, title]) => (
            <button key={val || 'all'} type="button" className={'u-btn' + (status === val ? ' primary' : '')} onClick={() => setStatus(val)}>
              {title}
            </button>
          ))}
        </div>
      </>}
    </section>

    {data && <div className="p02-workbench is-wide">
      <section className="u-card">
        <header className="u-card-head">
          <h2>فهرست حواله‌ها و سفارش‌های کارخانه ({number(data.total_filtered ?? rows.length)})</h2>
          {data.total_filtered > rows.length && <small className="u-note">نمایش {number(rows.length)} ردیف اول</small>}
        </header>
        {!rows.length ? <p className="u-note">موردی در این فیلتر یافت نشد.</p> : (
          <div className="p02-table">
            <table>
              <thead>
                <tr>
                  <th>سفارش کارخانه</th>
                  <th>منطقه / مشتری راهکاران</th>
                  <th>قلم / مقدار</th>
                  <th>حواله خروج</th>
                  <th>فاکتور فروش راهکاران</th>
                  <th>رسید در کارآمد</th>
                  <th>وضعیت</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const [stText, stCls] = STATUS_BADGES[r.status] || [r.status_label || r.status, '']
                  const isSel = selectedOrderId === r.order_id
                  return (
                    <tr
                      key={r.order_id}
                      className={isSel ? 'p02-selected' : 'p02-field-click-row'}
                      aria-selected={isSel}
                      onClick={() => setSelectedOrderId(r.order_id)}
                    >
                      <td>
                        <strong>{r.order_no}</strong>
                        <small className="u-sub">{r.order_date_jalali || r.order_date_iso}</small>
                        <small className="u-sub">{r.order_state_label}</small>
                      </td>
                      <td>
                        <strong>{r.region}</strong>
                        <small className="u-sub">{r.customer_name}</small>
                        {r.store_name && <small className="u-sub">انبار: {r.store_name}</small>}
                      </td>
                      <td>
                        {number(r.sku_count)} قلم
                        <small className="u-sub">{number(r.ordered_qty)} واحد</small>
                      </td>
                      <td>
                        {r.voucher_no_display || '—'}
                      </td>
                      <td>
                        {r.has_invoice ? <>
                          <strong>{r.invoice_no_display}</strong>
                          <small className="u-sub">{r.invoice_date_jalali} · {toman(r.invoice_net_rial)}</small>
                        </> : <span className="u-sub">صادر نشده</span>}
                      </td>
                      <td>
                        {r.has_karamad ? <>
                          <strong>{r.karamad_code}</strong>
                          <small className="u-sub">{r.karamad_date_jalali}{r.days_order_to_karamad != null ? ` (${number(r.days_order_to_karamad)} روز)` : ''}</small>
                        </> : <span className="u-sub">ثبت نشده</span>}
                      </td>
                      <td>
                        <span className={`p02-badge ${stCls}`}>{stText}</span>
                        {r.match_label && r.match_label !== '—' && <small className="u-sub">{r.match_label}</small>}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className={selectedOrderId ? 'p02-details' : 'p02-details p02-hidden-detail'}>
        {selectedOrderId && <div className="p02-row">
          <button type="button" className="u-btn" onClick={() => setSelectedOrderId(null)}>بستن جزئیات</button>
        </div>}
        <State value={skuDetail} />
        {skuDetail.data && <section className="u-card">
          <header className="u-card-head">
            <h2>سفارش {skuDetail.data.order_no} · ریز کالاها (SKU)</h2>
            <span className="p02-badge p02-badge-info">{skuDetail.data.order_state_label}</span>
          </header>
          <Facts pairs={[
            ['منطقه هیبرید', skuDetail.data.region],
            ['مشتری در راهکاران', skuDetail.data.customer_name],
            ['انبار کارخانه', skuDetail.data.store_name || 'نامشخص'],
            ['تاریخ سفارش', skuDetail.data.order_date_jalali],
            ['جمع سفارش', number(skuDetail.data.total_ordered_qty)],
            ['جمع خروج قطعی', number(skuDetail.data.total_issued_qty)],
            ['باقیمانده خروج‌نخورده', number(skuDetail.data.total_remaining_qty)],
          ]} />
          {skuDetail.data.order_desc && <p className="u-note">شرح سند: {skuDetail.data.order_desc}</p>}
          <div className="p02-table">
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>کد و نام کالا</th>
                  <th>سفارش</th>
                  <th>خروج قطعی</th>
                  <th>باقیمانده</th>
                </tr>
              </thead>
              <tbody>
                {(skuDetail.data.skus || []).map((sk) => (
                  <tr key={sk.detail_id} className={sk.remaining_qty > 0 ? 'p02-row-shortage' : ''}>
                    <td>{number(sk.row_no)}</td>
                    <td>
                      {sk.part_name}
                      {sk.part_code && <small className="u-sub p02-ltr-inline">{sk.part_code}</small>}
                    </td>
                    <td>{number(sk.ordered_qty)}</td>
                    <td>{number(sk.issued_qty)}</td>
                    <td><strong>{number(sk.remaining_qty)}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>}
      </div>
    </div>}

    {data && !!byRegion.length && <section className="u-card">
      <header className="u-card-head">
        <h2>خلاصه عملکرد تأمین به تفکیک منطقه / شعبه هیبرید</h2>
        <span className="u-sub">برای فیلتر روی هر منطقه کلیک کنید</span>
      </header>
      <div className="p02-table">
        <table>
          <thead>
            <tr>
              <th>منطقه</th>
              <th>کل سفارش</th>
              <th>با فاکتور</th>
              <th>بدون فاکتور</th>
              <th>رسیده در کارآمد</th>
              <th>در راه / معطل</th>
              <th>نرخ وصول</th>
              <th>میانگین زمان (روز)</th>
            </tr>
          </thead>
          <tbody>
            {byRegion.map((b) => (
              <tr
                key={b.region}
                className={region === b.region ? 'p02-field-active-row' : 'p02-field-click-row'}
                onClick={() => setRegion(region === b.region ? '' : b.region)}
              >
                <td><strong>{b.region}</strong></td>
                <td>{number(b.order_count)}</td>
                <td>{number(b.with_invoice_count)}</td>
                <td>{number(b.without_invoice_count)}</td>
                <td>{number(b.with_karamad_count)}</td>
                <td>{number(b.without_karamad_count)}</td>
                <td>{number(b.karamad_percent)}٪</td>
                <td>{b.avg_days_order_to_karamad != null ? number(b.avg_days_order_to_karamad) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>}
  </div>
}
