import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import * as echarts from 'echarts'

import { jalali, number, query, route, scopeLabel, toman, useP02Data } from './api.js'
import { State } from './Cases.jsx'

function tehranIsoOffset(daysAgo = 0) {
  const now = new Date(Date.now() - daysAgo * 86400 * 1000)
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tehran' }).format(now)
}

const EXPIRY_BUCKET_META = {
  expired: { label: 'منقضی‌شده', badge: 'p02-badge-danger' },
  expiring_30d: { label: 'زیر ۳۰ روز', badge: 'p02-badge-danger' },
  expiring_90d: { label: '۳۱ تا ۹۰ روز', badge: 'p02-badge-warn' },
  expiring_180d: { label: '۹۱ تا ۱۸۰ روز', badge: 'p02-badge-info' },
  healthy: { label: 'بیش از ۱۸۰ روز', badge: 'p02-badge-ok' },
}

function BranchShortageChart({ branches }) {
  const hostRef = useRef(null)
  const items = useMemo(() => (branches || []).filter((b) => b.shortage_skus > 0).slice(0, 14), [branches])

  useEffect(() => {
    const el = hostRef.current
    if (!el || !items.length) return undefined
    const chart = echarts.init(el)
    const rev = [...items].reverse()
    chart.setOption({
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        confine: true,
        backgroundColor: 'rgba(17, 24, 39, 0.96)',
        textStyle: { color: '#f1f5f9', fontFamily: 'Vazirmatn, Tahoma, sans-serif', fontSize: 12 },
        formatter: (params) => {
          const idx = params?.[0]?.dataIndex
          const b = idx != null ? rev[idx] : null
          if (!b) return ''
          return `<div dir="rtl" style="text-align:right"><b>${b.branch_name}</b><br/>اقلام دارای کسری: ${number(b.shortage_skus)}<br/>موجودی صفر: ${number(b.zero_stock_skus)}<br/>رقابت چند سفارش: ${number(b.contention_skus)}<br/>سفارش در معرض کسری: ${number(b.at_risk_orders)}<br/>ارزش کسری: ${toman(b.shortage_value_rial)}</div>`
        },
      },
      legend: {
        top: 2,
        right: 8,
        textStyle: { color: '#cbd5e1', fontFamily: 'Vazirmatn, sans-serif', fontSize: 11 },
        data: ['کل اقلام کسری', 'موجودی صفر'],
      },
      grid: { left: 26, right: 16, top: 34, bottom: 24, containLabel: true },
      xAxis: {
        type: 'value',
        minInterval: 1,
        axisLabel: { color: '#94a3b8', fontSize: 11 },
        splitLine: { lineStyle: { color: 'rgba(148, 163, 184, 0.14)' } },
      },
      yAxis: {
        type: 'category',
        data: rev.map((b) => b.branch_name),
        axisLabel: { color: '#cbd5e1', fontFamily: 'Vazirmatn, Tahoma, sans-serif', fontSize: 11 },
      },
      series: [
        {
          name: 'کل اقلام کسری',
          type: 'bar',
          data: rev.map((b) => b.shortage_skus),
          barMaxWidth: 16,
          itemStyle: { color: '#f59e0b', borderRadius: [4, 4, 4, 4] },
        },
        {
          name: 'موجودی صفر',
          type: 'bar',
          data: rev.map((b) => b.zero_stock_skus),
          barMaxWidth: 16,
          itemStyle: { color: '#ef4444', borderRadius: [4, 4, 4, 4] },
        },
      ],
    })
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => chart.resize()) : null
    if (ro) ro.observe(el)
    return () => {
      if (ro) ro.disconnect()
      chart.dispose()
    }
  }, [items])

  if (!items.length) {
    return <p className="u-note">در بازه و شعب انتخاب‌شده کسری موجودی قبل از فاکتور مشاهده نشد.</p>
  }
  return <div ref={hostRef} className="p02-watch-chart" aria-label="نمودار کسری قبل از فاکتور به تفکیک شعبه" />
}

export default function StockWatch({ config, revision }) {
  const [scope, setScope] = useState('')
  const [dateFrom, setDateFrom] = useState(() => tehranIsoOffset(13))
  const [dateTo, setDateTo] = useState(() => tehranIsoOffset(0))
  const [horizonDays, setHorizonDays] = useState(180)
  const [skuFilter, setSkuFilter] = useState('all')
  const [skuSearch, setSkuSearch] = useState('')
  const [expFilter, setExpFilter] = useState('all')
  const [storeFilter, setStoreFilter] = useState('')
  const [localRev, setLocalRev] = useState(0)

  const path = useMemo(
    () => query('/stock-watch', {
      scope: scope || null,
      date_from: dateFrom,
      date_to: dateTo,
      horizon_days: horizonDays,
    }),
    [scope, dateFrom, dateTo, horizonDays],
  )
  const report = useP02Data(path, revision + localRev)
  const data = report.data

  const kScopes = useMemo(
    () => (config?.scopes || []).filter((s) => s.startsWith('k:')),
    [config],
  )

  const applyPreset = (days) => {
    setDateFrom(tehranIsoOffset(days - 1))
    setDateTo(tehranIsoOffset(0))
  }

  const branchOptions = useMemo(() => {
    const map = new Map()
    for (const s of kScopes) map.set(s, scopeLabel(s, config?.mode))
    for (const b of data?.shortage?.by_branch || []) map.set(b.scope, b.branch_name || scopeLabel(b.scope, config?.mode))
    return Array.from(map.entries())
  }, [kScopes, data, config])

  const shortage = data?.shortage
  const expiry = data?.expiry

  const filteredSkus = useMemo(() => {
    const q = skuSearch.trim().toLowerCase()
    return (shortage?.shortage_skus || []).filter((row) => {
      if (skuFilter === 'zero' && !row.is_zero_stock) return false
      if (skuFilter === 'contention' && !row.is_multi_order_contention) return false
      if (skuFilter === 'critical' && row.severity !== 'critical') return false
      if (q && !`${row.goods_code} ${row.goods_name} ${row.brand_name} ${row.branch_name}`.toLowerCase().includes(q)) return false
      return true
    })
  }, [shortage, skuFilter, skuSearch])

  const filteredExpiry = useMemo(() => {
    return (expiry?.items || []).filter((row) => {
      if (storeFilter && row.store_name !== storeFilter) return false
      if (expFilter === 'expired' && row.bucket !== 'expired') return false
      if (expFilter === '30d' && row.bucket !== 'expiring_30d') return false
      if (expFilter === '90d' && row.bucket !== 'expiring_90d') return false
      if (expFilter === '180d' && row.bucket !== 'expiring_180d') return false
      return true
    })
  }, [expiry, expFilter, storeFilter])

  const skpis = shortage?.kpis
  const esum = expiry?.summary

  return <div className="p02-watch-wrap">
    <section className="u-card">
      <div className="p02-field-toolbar">
        <div className="p02-presets">
          <button type="button" className="u-btn" onClick={() => applyPreset(7)}>۷ روز اخیر</button>
          <button type="button" className="u-btn" onClick={() => applyPreset(14)}>۱۴ روز اخیر</button>
          <button type="button" className="u-btn" onClick={() => applyPreset(30)}>۳۰ روز اخیر</button>
        </div>
        <div className="p02-form">
          <label>شعبه هیبرید
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="">همه شعب مجاز ({number(kScopes.length)})</option>
              {branchOptions.map(([sc, title]) => <option key={sc} value={sc}>{title}</option>)}
            </select>
          </label>
          <label>از تاریخ (میلادی)
            <input type="date" value={dateFrom} max={dateTo} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label>تا تاریخ (میلادی)
            <input type="date" value={dateTo} min={dateFrom} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <label>افق هشدار انقضا
            <select value={horizonDays} onChange={(e) => setHorizonDays(Number(e.target.value))}>
              <option value={90}>تا ۹۰ روز آینده</option>
              <option value={180}>تا ۱۸۰ روز آینده</option>
              <option value={365}>تا ۳۶۵ روز آینده</option>
            </select>
          </label>
          <button type="button" className="u-btn" onClick={() => setLocalRev((n) => n + 1)}>به‌روزرسانی</button>
        </div>
      </div>

      <State value={report} />

      {data && <>
        <div className="p02-kpi-strip">
          <div className="p02-kpi-card is-warn">
            <span>اقلام کسری قبل از فاکتور</span>
            <strong>{number(skpis.shortage_skus)}</strong>
            <small className="u-sub">در {number(skpis.branches_with_shortage)} شعبه از {number(skpis.open_sku_pairs)} قلم باز</small>
          </div>
          <div className="p02-kpi-card is-danger">
            <span>اقلام با موجودی صفر</span>
            <strong>{number(skpis.zero_stock_skus)}</strong>
            <small className="u-sub">نیازمند تأمین یا جایگزینی فوری</small>
          </div>
          <div className="p02-kpi-card">
            <span>رقابت چند سفارش روی یک کالا</span>
            <strong>{number(skpis.contention_skus)}</strong>
            <small className="u-sub">مصرف مشترک روی درخواست‌های باز</small>
          </div>
          <div className="p02-kpi-card">
            <span>سفارش‌های باز در معرض کسری</span>
            <strong>{number(skpis.at_risk_orders)}</strong>
            <small className="u-sub">ارزش کسری: {toman(skpis.shortage_value_rial)}</small>
          </div>
          <div className="p02-kpi-card is-warn">
            <span>بچ‌های کارخانه زیر ۹۰ روز انقضا</span>
            <strong>{esum ? number(esum.near_90d_total) : 'نامشخص'}</strong>
            <small className="u-sub">{esum ? `${number(esum.expiring_30d)} مورد زیر ۳۰ روز` : 'راهکاران غیرفعال یا قطع'}</small>
          </div>
          <div className="p02-kpi-card is-danger">
            <span>بچ‌های منقضی‌شده در انبار محصول</span>
            <strong>{esum ? number(esum.expired) : 'نامشخص'}</strong>
            <small className="u-sub">{esum ? `از ${number(esum.total_positive_batches)} بچ مثبت` : '—'}</small>
          </div>
        </div>
        <p className="u-note">
          {data.provenance?.shortage_note} {data.provenance?.karamad_expiry_note}
        </p>
      </>}
    </section>

    {data && <div className="p02-grid p02-dashboard">
      <section className="u-card">
        <header className="u-card-head">
          <h2>پراکندگی کسری قبل از فاکتور در شعب</h2>
          <span className="p02-badge p02-badge-warn">{number(skpis.shortage_skus)} قلم</span>
        </header>
        <BranchShortageChart branches={shortage.by_branch} />
      </section>

      <section className="u-card">
        <header className="u-card-head">
          <h2>وضعیت انبارهای محصول کارخانه (راهکاران)</h2>
          <span className="p02-badge">{expiry.status === 'ok' ? 'زنده از راهکاران' : 'در دسترس نیست'}</span>
        </header>
        {expiry.status !== 'ok' ? (
          <p className="u-note">دادهٔ انقضای راهکاران در این نشست فعال نیست یا اتصال موقتاً برقرار نشد.</p>
        ) : (
          <div className="p02-table">
            <table>
              <thead>
                <tr><th>انبار کارخانه</th><th>کل بچ مثبت</th><th>منقضی‌شده</th><th>زیر ۹۰ روز</th><th>۹۱ تا ۱۸۰ روز</th></tr>
              </thead>
              <tbody>
                {(expiry.by_store || []).map((st) => (
                  <tr key={st.store_name}>
                    <td>{st.store_name}</td>
                    <td>{number(st.batches)}</td>
                    <td>{st.expired ? <span className="p02-badge p02-badge-danger">{number(st.expired)}</span> : '۰'}</td>
                    <td>{st.near_90d ? <span className="p02-badge p02-badge-warn">{number(st.near_90d)}</span> : '۰'}</td>
                    <td>{number(st.near_180d)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!!esum?.invalid_date_batches && (
          <small className="u-sub">{number(esum.invalid_date_batches)} بچ به‌دلیل تاریخ نامعتبر در مبدأ از هشدار جدا شدند.</small>
        )}
      </section>
    </div>}

    {data && <section className="u-card">
      <header className="u-card-head">
        <h2>فهرست کالاهای دارای کسری قبل از صدور فاکتور</h2>
        <div className="p02-pill-bar">
          {[
            ['all', `همه (${number(shortage.shortage_skus.length)})`],
            ['zero', `موجودی صفر (${number(skpis.zero_stock_skus)})`],
            ['contention', `رقابت چند سفارش (${number(skpis.contention_skus)})`],
            ['critical', 'بحرانی'],
          ].map(([key, title]) => (
            <button key={key} type="button" className={'u-btn' + (skuFilter === key ? ' primary' : '')} onClick={() => setSkuFilter(key)}>
              {title}
            </button>
          ))}
        </div>
      </header>
      <div className="p02-form">
        <label>جست‌وجو در کالا / برند / شعبه
          <input value={skuSearch} onChange={(e) => setSkuSearch(e.target.value)} placeholder="کد یا نام کالا..." />
        </label>
      </div>
      {!filteredSkus.length ? <p className="u-note">موردی در این فیلتر یافت نشد.</p> : (
        <div className="p02-table">
          <table>
            <thead>
              <tr>
                <th>شعبه</th><th>کد و نام کالا</th><th>موجودی شعبه</th><th>تقاضای باز</th><th>کسری</th><th>پوشش</th><th>سفارش رقیب</th><th>ارزش کسری</th><th>وضعیت</th>
              </tr>
            </thead>
            <tbody>
              {filteredSkus.slice(0, 120).map((row) => (
                <tr key={`${row.scope}-${row.goods_ref}`} className={row.is_zero_stock ? 'p02-row-shortage' : undefined}>
                  <td>{row.branch_name}</td>
                  <td>
                    <div>{row.goods_name}</div>
                    <small className="u-sub">{row.goods_code} · {row.brand_name}</small>
                  </td>
                  <td>{number(row.sellable_stock_qty)}</td>
                  <td>{number(row.open_demand_qty)}</td>
                  <td className="p02-amt-remain">{number(row.shortage_qty)}</td>
                  <td>{number(row.coverage_pct)}٪</td>
                  <td>{number(row.open_order_count)}{row.is_multi_order_contention ? ' ⚡' : ''}</td>
                  <td>{toman(row.affected_value_rial)}</td>
                  <td>
                    <span className={`p02-badge ${row.severity === 'critical' ? 'p02-badge-danger' : 'p02-badge-warn'}`}>
                      {row.is_zero_stock ? 'موجودی صفر' : row.is_multi_order_contention ? 'رقابت کسری' : 'کسری جزئی'}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>}

    {data && <div className="p02-grid p02-dashboard">
      <section className="u-card">
        <header className="u-card-head">
          <h2>سفارش‌های باز در معرض کسری (پیش از تماس شعبه)</h2>
          <span className="p02-badge">{number(shortage.at_risk_orders.length)}</span>
        </header>
        {!shortage.at_risk_orders.length ? <p className="u-note">سفارش بازِ دارای کسری در این بازه مشاهده نشد.</p> : (
          <div className="p02-table">
            <table>
              <thead>
                <tr><th>شماره درخواست</th><th>شعبه</th><th>تاریخ</th><th>مشتری</th><th>اقلام کسری</th><th>مبلغ در معرض ریسک</th></tr>
              </thead>
              <tbody>
                {shortage.at_risk_orders.slice(0, 80).map((ord) => (
                  <tr key={ord.case_key}>
                    <td>
                      <Link className="u-btn" to={query(route, { tab: 'order', case: ord.case_key })}>
                        #{ord.order_number}
                      </Link>
                    </td>
                    <td>{ord.branch_name}</td>
                    <td>{jalali(ord.date)}</td>
                    <td>{ord.customer_name || (ord.customer_code ? `کد ${ord.customer_code}` : 'محدود')}</td>
                    <td>
                      {number(ord.shortage_lines)} از {number(ord.total_lines)}
                      {ord.has_contention ? ' · رقابت' : ''}
                    </td>
                    <td className="p02-amt-remain">{toman(ord.at_risk_rial)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="u-card">
        <header className="u-card-head">
          <h2>بچ‌های نزدیک انقضا و منقضی در انبار محصول</h2>
          <div className="p02-pill-bar">
            {[
              ['all', `همه (${number(expiry.items?.length || 0)})`],
              ['expired', `منقضی (${number(esum?.expired || 0)})`],
              ['30d', `زیر ۳۰ روز (${number(esum?.expiring_30d || 0)})`],
              ['90d', `۳۱-۹۰ روز (${number(esum?.expiring_90d || 0)})`],
              ['180d', `۹۱-۱۸۰ روز (${number(esum?.expiring_180d || 0)})`],
            ].map(([key, title]) => (
              <button key={key} type="button" className={'u-btn' + (expFilter === key ? ' primary' : '')} onClick={() => setExpFilter(key)}>
                {title}
              </button>
            ))}
          </div>
        </header>
        {!!expiry.by_store?.length && (
          <div className="p02-form">
            <label>فیلتر انبار کارخانه
              <select value={storeFilter} onChange={(e) => setStoreFilter(e.target.value)}>
                <option value="">همه انبارهای محصول</option>
                {expiry.by_store.map((st) => <option key={st.store_name} value={st.store_name}>{st.store_name}</option>)}
              </select>
            </label>
          </div>
        )}
        {!filteredExpiry.length ? (
          <p className="u-note">بچی در این بازهٔ انقضا یافت نشد.</p>
        ) : (
          <div className="p02-table">
            <table>
              <thead>
                <tr><th>انبار / کالا</th><th>بچ</th><th>موجودی</th><th>تاریخ انقضا</th><th>مانده</th><th>وضعیت</th></tr>
              </thead>
              <tbody>
                {filteredExpiry.slice(0, 100).map((item, idx) => (
                  <tr key={`${item.store_name}-${item.part_code}-${item.batch_number}-${idx}`}>
                    <td>
                      <div>{item.part_name}</div>
                      <small className="u-sub">{item.store_name} · {item.part_code}</small>
                    </td>
                    <td className="p02-ltr-inline">{item.batch_number}</td>
                    <td>{number(item.qty)}</td>
                    <td>{jalali(item.expiry_date)}</td>
                    <td>{item.days_left < 0 ? `${number(Math.abs(item.days_left))} روز گذشته` : `${number(item.days_left)} روز`}</td>
                    <td><span className={`p02-badge ${EXPIRY_BUCKET_META[item.bucket]?.badge || ''}`}>{EXPIRY_BUCKET_META[item.bucket]?.label || item.bucket}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>}
  </div>
}
