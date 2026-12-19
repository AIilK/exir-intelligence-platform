import { useEffect, useMemo, useRef, useState } from 'react'
import ReactECharts from 'echarts-for-react'
import { buildWorkbook, tableSheet } from '@sales/xlsx.js'
import { faDigits, monthName, n0, qs } from '../data.js'
import './productionForecast.css'

const API = '/api/v1/forecast'
const HORIZONS = [1, 2, 3, 4, 6, 12]
const KINDS = { all: 'همهٔ اقلام', raw: 'مواد اولیه شیمیایی', packaging: 'ملزومات بسته‌بندی', non_bom: 'اقلام خارج از BOM' }
const KIND_BADGE = { raw: 'مواد اولیه', packaging: 'بسته‌بندی', other: 'خارج از BOM / سایر' }
const STATUSES = {
  all: 'همه',
  buy: 'نیازمند درخواست خرید',
  covered: 'پوشش کامل (انبار + در راه)',
  active: 'دارای نیاز در برنامه',
}
const PURCHASE_FILTERS = {
  all: 'همه سوابق خرید',
  bought_1405: 'خرید ۱۴۰۵',
  bought_1404: 'خرید ۱۴۰۴',
  bought_1404_1405: 'خرید ۱۴۰۴ یا ۱۴۰۵',
  has_price: 'دارای آخرین فی',
}
const MRP_SORTS = {
  default: 'پیش‌فرض (نیاز خرید)',
  last_purchase_date: 'تاریخ آخرین خرید',
  last_price: 'آخرین فی (تومان)',
  bought_1405: 'خرید ۱۴۰۵',
  bought_1404: 'خرید ۱۴۰۴',
  used_1405: 'مصرف ۱۴۰۵',
  used_1404: 'مصرف ۱۴۰۴',
  required: 'مصرف برنامه',
  stock: 'موجودی انبار اصلی',
}
const UNITS = new Intl.NumberFormat('fa-IR', { notation: 'compact', maximumFractionDigits: 1 })
const formatTomanPrice = (val) => {
  const num = Number(val || 0)
  if (!Number.isFinite(num) || num <= 0) return '—'
  const formatted = num >= 100
    ? n0(Math.round(num))
    : faDigits(num.toLocaleString('en-US', { maximumFractionDigits: 2 }))
  return `${formatted} تومان`
}
const monthLabel = (m) => `${monthName(m)} ${faDigits(m.slice(0, 4))}`
const stamp = (s) => {
  const date = new Date(s || '')
  if (!Number.isFinite(date.getTime())) return '—'
  return new Intl.DateTimeFormat('fa-IR', { timeZone: 'Asia/Tehran', dateStyle: 'medium', ...(s.includes('T') ? { timeStyle: 'short' } : {}) }).format(date)
}
const formatQty = (qty, unit) => {
  const val = Number(qty || 0)
  if (!Number.isFinite(val)) return '—'
  if (unit === 'گرم' && Math.abs(val) >= 1000) {
    return `${n0(val)} گرم (${faDigits((val / 1000).toFixed(1))} ک‌گ)`
  }
  return `${n0(val)} ${unit || ''}`.trim()
}
const compactQty = (qty, unit) => {
  const val = Number(qty || 0)
  if (!Number.isFinite(val) || val === 0) return '۰'
  if (unit === 'گرم' && Math.abs(val) >= 1000) {
    return `${faDigits((val / 1000).toFixed(1))} ک‌گ`
  }
  return n0(val)
}

async function request(path, options) {
  const result = await fetch(`${API}${path}`, { cache: 'no-store', ...options })
  const data = await result.json().catch(() => ({}))
  if (!result.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'دریافت داده انجام نشد.')
  return data
}

function useApi(path) {
  const [state, setState] = useState({ data: null, error: '', loading: Boolean(path) })
  useEffect(() => {
    if (!path) return undefined
    const controller = new AbortController()
    setState((prev) => ({ ...prev, error: '', loading: true }))
    fetch(`${API}${path}`, { cache: 'no-store', signal: controller.signal })
      .then(async (res) => {
        const payload = await res.json().catch(() => ({}))
        if (!res.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'دریافت داده انجام نشد.')
        if (!controller.signal.aborted) setState({ data: payload, error: '', loading: false })
      })
      .catch((err) => {
        if (!controller.signal.aborted) setState((prev) => ({ ...prev, error: err.message, loading: false }))
      })
    return () => controller.abort()
  }, [path])
  return state
}

function LoadState({ state, empty }) {
  if (state.error) return <div className="pf-state pf-error" role="alert">{state.error}</div>
  if (state.loading) return <div className="pf-state" role="status">در حال دریافت داده…</div>
  return <div className="pf-state">{empty || 'داده‌ای برای این انتخاب یافت نشد.'}</div>
}

function Pager({ offset, total, size, setOffset }) {
  return <div className="pf-pager">
    <span>{total ? `${n0(offset + 1)} تا ${n0(Math.min(total, offset + size))} از ${n0(total)}` : '۰ نتیجه'}</span>
    <div>
      <button type="button" className="pf-control" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - size))}>قبلی</button>
      <button type="button" className="pf-control" disabled={offset + size >= total} onClick={() => setOffset(offset + size)}>بعدی</button>
    </div>
  </div>
}

function StoreFilterPanel({ availableStores, selectedStores, onChange }) {
  if (!availableStores?.length) return null
  const defaultCodes = availableStores.filter((s) => s.active_default).map((s) => s.store)
  const activeSet = new Set(selectedStores ?? defaultCodes)
  const allCodes = availableStores.map((s) => s.store)

  const toggle = (code) => {
    const next = new Set(activeSet)
    if (next.has(code)) next.delete(code)
    else next.add(code)
    onChange([...next])
  }

  return <section className="pf-panel">
    <div className="pf-panel-head">
      <div>
        <h2>فیلتر انبارهای اصلی (موجودی مؤثر در محاسبهٔ MRP)</h2>
        <p>به‌صورت پیش‌فرض فقط <b>انبارهای اصلی مواد اولیه و بسته‌بندی (۵، ۶، ۷)</b> در موجودی لحاظ می‌شوند و برای <b>اقلام خارج از BOM</b> (مانند کاسه رنگ و کاتالوگ‌ها) <b>انبار ۴</b> نیز به‌طور خودکار در حالت پیش‌فرض اضافه می‌شود. انبارهای توزین (۳۱، ۳۲، ۳۳) در ستون جداگانه نمایش داده می‌شوند و فقط <b>اسناد دائم راهکاران</b> محاسبه می‌شوند.</p>
      </div>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
        <button type="button" className="pf-control pf-btn-sm" onClick={() => onChange(defaultCodes)}>انبارهای اصلی پیش‌فرض (۵، ۶، ۷)</button>
        <button type="button" className="pf-control pf-btn-sm" onClick={() => onChange(allCodes)}>انتخاب همه</button>
        <button type="button" className="pf-control pf-btn-sm" onClick={() => onChange([])}>بدون موجودی (کل نیاز ناخالص)</button>
      </div>
    </div>
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
      {availableStores.map((st) => {
        const checked = activeSet.has(st.store)
        const isWeigh = ['31', '32', '33'].includes(st.store)
        return <label key={st.store} style={{
          display: 'inline-flex', alignItems: 'center', gap: 7, padding: '6px 11px', borderRadius: 10, cursor: 'pointer',
          border: `1px solid ${checked ? 'var(--u-fin)' : 'var(--u-border)'}`,
          background: checked ? 'color-mix(in srgb, var(--u-fin) 14%, var(--u-surface-2))' : 'var(--u-bg)',
          fontSize: '.8rem',
        }}>
          <input type="checkbox" checked={checked} onChange={() => toggle(st.store)} />
          <span><b>{faDigits(st.store)}</b> · {st.store_name}</span>
          <span className={st.active_default ? 'pf-badge pf-badge-ok' : 'pf-badge pf-badge-soon'}>
            {n0(st.part_count)} قلم{isWeigh ? ' · توزین' : (!st.active_default ? ' · راکد/سایر' : '')}
          </span>
        </label>
      })}
    </div>
  </section>
}

function IngredientDialog({ code, horizon, scope, selectedStores, initialYear = '1405', onClose }) {
  const dialog = useRef(null)
  const [stationYear, setStationYear] = useState(initialYear || '1405')
  const [invYear, setInvYear] = useState('all')
  const params = { horizon, scope }
  if (selectedStores !== null) params.stores = selectedStores.join(',')
  const state = useApi(code ? `/mrp/${encodeURIComponent(code)}?${qs(params)}` : null)

  useEffect(() => {
    const node = dialog.current
    if (code && node && !node.open) node.showModal()
  }, [code])

  useEffect(() => { setInvYear('all') }, [code])

  const ing = state.data?.ingredient
  const hist = state.data?.monthly_history || []
  const drivers = state.data?.drivers || []
  const stores = state.data?.stores || []
  const openPrs = state.data?.open_prs || []
  const stationsByYear = state.data?.stations_by_year || { '1404': [], '1405': [] }
  const activeStations = stationsByYear[stationYear] || []
  const purchases = state.data?.purchases || []
  const usages = state.data?.usages || []
  const procInvoices = state.data?.procurement_invoices || []
  const invYears = useMemo(() => {
    const ys = Array.from(new Set(procInvoices.map((x) => x.y).filter(Boolean)))
    return ys.sort((a, b) => b.localeCompare(a))
  }, [procInvoices])
  const filteredInvoices = useMemo(
    () => (invYear === 'all' ? procInvoices : procInvoices.filter((x) => x.y === invYear)),
    [procInvoices, invYear],
  )
  const latestInv = procInvoices[0] || null
  const formatPrice = (v, currency = 'ریال') => {
    const num = Number(v || 0)
    if (!Number.isFinite(num) || num <= 0) return '—'
    const formatted = num >= 100
      ? n0(Math.round(num))
      : faDigits(num.toLocaleString('en-US', { maximumFractionDigits: 2 }))
    return `${formatted} ${currency}`
  }

  const stationChartOpt = useMemo(() => {
    const top = [...activeStations].slice(0, 10).reverse()
    return {
      animation: false,
      color: ['#f4b751'],
      textStyle: { fontFamily: 'Vazirmatn, Tahoma, sans-serif', color: '#96aab9' },
      grid: { left: 155, right: 20, top: 14, bottom: 26 },
      tooltip: { trigger: 'axis', confine: true, valueFormatter: (v) => `${n0(v)} ${ing?.unit || ''}` },
      xAxis: { type: 'value', min: 0, axisLabel: { formatter: (v) => UNITS.format(v), color: '#91a6bb' }, splitLine: { lineStyle: { color: '#5879902c', type: 'dashed' } } },
      yAxis: { type: 'category', data: top.map((x) => x.station), axisTick: { show: false }, axisLabel: { color: '#91a6bb' } },
      series: [{ name: `مصرف سال ${faDigits(stationYear)}`, type: 'bar', barMaxWidth: 24, data: top.map((x) => x.qty) }],
    }
  }, [activeStations, ing?.unit, stationYear])

  const chartOpt = useMemo(() => ({
    animation: false,
    color: ['#22c9b5', '#f4b751'],
    textStyle: { fontFamily: 'Vazirmatn, Tahoma, sans-serif', color: '#96aab9' },
    grid: { left: 56, right: 18, top: 40, bottom: 30 },
    legend: { top: 0, textStyle: { color: '#8fa8bb' } },
    tooltip: { trigger: 'axis', confine: true, valueFormatter: (v) => `${n0(v)} ${ing?.unit || ''}` },
    xAxis: { type: 'category', data: hist.map((x) => monthLabel(x.pm)), axisLabel: { color: '#91a6bb' } },
    yAxis: { type: 'value', min: 0, axisLabel: { formatter: (v) => UNITS.format(v), color: '#91a6bb' }, splitLine: { lineStyle: { color: '#5879902c', type: 'dashed' } } },
    series: [
      { name: 'خرید خالص ماهانه', type: 'bar', barMaxWidth: 32, data: hist.map((x) => x.bought) },
      { name: 'مصرف خالص تولید', type: 'bar', barMaxWidth: 32, data: hist.map((x) => x.used) },
    ],
  }), [hist, ing?.unit])

  return <dialog ref={dialog} className="pf-dialog" style={{ width: 'min(1020px, calc(100vw - 26px))' }} onClose={onClose}
    onClick={(e) => { if (e.target === e.currentTarget) e.currentTarget.close() }}>
    <div className="pf-dialog-inner">
      <div className="pf-panel-head">
        <div>
          <small className="pf-muted">پرونده ماده اولیه / بسته‌بندی · {faDigits(code)} · {KIND_BADGE[ing?.kind] || '—'}</small>
          <h2>{ing?.name || 'قلم'}</h2>
          {ing && <p className="pf-muted">واحد اصلی: {ing.unit} · پیش‌بینی {n0(horizon)} ماهه · محصولات تولید {scope === '12m' ? '۱۲' : '۱۸'} ماه اخیر</p>}
        </div>
        <button type="button" className="pf-control" onClick={() => dialog.current.close()} aria-label="بستن">×</button>
      </div>

      {!ing || state.error ? <LoadState state={state} /> : <>
        <div className="pf-detail-stats">
          <div>
            <small>مصرف برنامه (Plan)</small>
            <strong>{formatQty(ing.required_qty, ing.unit)}</strong>
            {ing.is_non_bom && <small className="pf-muted">{ing.demand_source === 'forecast_plan' ? 'منبع: پیش‌بینی فروش سیستم' : 'منبع: پیش‌بینی روند خروج/فروش'}</small>}
          </div>
          <div>
            <small>موجودی انبار اصلی (دائم)</small>
            <strong>{formatQty(ing.current_stock, ing.unit)}</strong>
            {ing.temp_stock > 0 && <small className="pf-muted">اسناد موقت (لحاظ‌نشده): {formatQty(ing.temp_stock, ing.unit)}</small>}
          </div>
          <div><small>موجودی توزین (جداگانه)</small><strong>{formatQty(ing.weighing_stock, ing.unit)}</strong></div>
          <div><small>کسری اولیه</small><strong>{formatQty(ing.gross_shortage, ing.unit)}</strong></div>
          <div><small>درخواست خرید در راه</small><strong>{formatQty(ing.open_pr_qty, ing.unit)}</strong></div>
          <div style={ing.net_buy_qty > 0 ? { border: '1px solid var(--u-warn)' } : undefined}>
            <small>نیاز به درخواست خرید جدید</small>
            <strong>{formatQty(ing.net_buy_qty, ing.unit)}</strong>
          </div>
        </div>

        <div style={{ border: '1px solid var(--u-fin)', borderRadius: 12, padding: 14, background: 'color-mix(in srgb, var(--u-fin) 6%, var(--u-surface-2))' }}>
          <div className="pf-panel-head" style={{ marginBottom: 10, gap: 10 }}>
            <div>
              <h3>سوابق خرید، تأمین‌کنندگان و قیمت (فاکتور مرور تدارکات راهکاران)</h3>
              <p className="pf-muted">
                {latestInv
                  ? <>آخرین فاکتور: <b>{faDigits(latestInv.pd)}</b> از <b>{latestInv.supplier}</b> به فی <b>{formatPrice(latestInv.unit_price, latestInv.currency)}</b> (فی خالص با مالیات: {formatPrice(latestInv.net_unit_price, latestInv.currency)})
                    {ing.net_buy_qty > 0 && latestInv.net_unit_price > 0 && <> · برآورد هزینه خرید جدید: <b>{n0(Math.round(ing.net_buy_qty * latestInv.net_unit_price / 10))} تومان</b></>}
                  </>
                  : 'بر اساس فاکتورهای قطعی خرید در ماژول تدارکات راهکاران (PRC3.Invoice)'}
              </p>
            </div>
            {invYears.length > 0 && (
              <div className="pf-segments" aria-label="فیلتر سال فاکتور خرید">
                <button type="button" aria-pressed={invYear === 'all'} onClick={() => setInvYear('all')}>
                  همه سال‌ها ({n0(procInvoices.length)})
                </button>
                {invYears.map((y) => (
                  <button key={y} type="button" aria-pressed={invYear === y} onClick={() => setInvYear(y)}>
                    {faDigits(y)} ({n0(procInvoices.filter((x) => x.y === y).length)})
                  </button>
                ))}
              </div>
            )}
          </div>
          {filteredInvoices.length === 0 ? (
            <p className="pf-muted">فاکتور خرید قطعی در مرور تدارکات راهکاران برای این کالا ثبت نشده است.</p>
          ) : (
            <div className="pf-overflow" style={{ maxHeight: 280, overflowY: 'auto' }}>
              <table className="pf-table" style={{ minWidth: 700 }}>
                <thead>
                  <tr>
                    <th>سال</th>
                    <th>تاریخ فاکتور</th>
                    <th>تأمین‌کننده</th>
                    <th>فی واحد ({filteredInvoices[0]?.currency || 'ریال'})</th>
                    <th>فی خالص واحد</th>
                    <th>مقدار خرید</th>
                    <th>مبلغ خالص کل</th>
                    <th>شماره فاکتور</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredInvoices.map((inv, idx) => (
                    <tr key={`${inv.inv_no}-${inv.d}-${idx}`}>
                      <td><span className="pf-badge">{faDigits(inv.y)}</span></td>
                      <td><b>{faDigits(inv.pd)}</b></td>
                      <td><b>{inv.supplier}</b></td>
                      <td style={{ color: 'var(--u-fin)' }}><b>{formatPrice(inv.unit_price, inv.currency)}</b></td>
                      <td className="pf-muted">{formatPrice(inv.net_unit_price, inv.currency)}</td>
                      <td>{formatQty(inv.qty, ing.unit)}</td>
                      <td>{formatPrice(inv.net_price, inv.currency)}</td>
                      <td><small>{faDigits(inv.inv_no)}</small></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div style={{ border: '1px solid var(--u-border)', borderRadius: 12, padding: 14, background: 'var(--u-surface-2)' }}>
          <div className="pf-panel-head" style={{ marginBottom: 10 }}>
            <div>
              <h3>ایستگاه‌های مصرفی و خطوط تولید (سال {faDigits(stationYear)})</h3>
              <p className="pf-muted">تفکیک دقیق مقدار مصرف این کالا در هر خط تولید / ایستگاه مصرفی (بر اساس اسناد مصرف تولید راهکاران)</p>
            </div>
            <div className="pf-segments">
              <button type="button" aria-pressed={stationYear === '1404'} onClick={() => setStationYear('1404')}>
                سال ۱۴۰۴ ({compactQty(ing.used_1404, ing.unit)})
              </button>
              <button type="button" aria-pressed={stationYear === '1405'} onClick={() => setStationYear('1405')}>
                سال ۱۴۰۵ ({compactQty(ing.used_1405, ing.unit)})
              </button>
            </div>
          </div>
          {activeStations.length === 0 ? (
            <p className="pf-muted">در سال {faDigits(stationYear)} مصرف تولیدی برای این قلم ثبت نشده است.</p>
          ) : (
            <div className="pf-location-grid">
              <div>
                <ReactECharts option={stationChartOpt} style={{ height: Math.max(160, Math.min(280, activeStations.length * 32 + 40)), width: '100%' }} notMerge />
              </div>
              <div className="pf-overflow" style={{ maxHeight: 260, overflowY: 'auto' }}>
                <table className="pf-table" style={{ minWidth: 320 }}>
                  <thead><tr><th>خط تولید / ایستگاه مصرفی</th><th>مقدار مصرف</th><th>سهم</th></tr></thead>
                  <tbody>{activeStations.map((st) => <tr key={st.station}>
                    <td><b>{st.station}</b></td>
                    <td><b>{formatQty(st.qty, ing.unit)}</b></td>
                    <td><span className="pf-badge">{faDigits(String(st.pct))}٪</span></td>
                  </tr>)}</tbody>
                </table>
              </div>
            </div>
          )}
        </div>

        <div>
          <h3 style={{ fontSize: '.92rem', marginBottom: 6 }}>درخواست‌های خرید باز / در راه ({n0(openPrs.length)} درخواست · جمع مانده: {formatQty(ing.open_pr_qty, ing.unit)})</h3>
          {openPrs.length === 0 ? (
            <p className="pf-muted">درخواست خرید باز یا در راهی برای این کالا ثبت نشده است.</p>
          ) : (
            <div className="pf-overflow" style={{ maxHeight: 220, overflowY: 'auto' }}>
              <table className="pf-table" style={{ minWidth: 680 }}>
                <thead><tr><th>شماره درخواست</th><th>تاریخ ثبت</th><th>تاریخ نیاز</th><th>مقدار درخواست</th><th>تحویل‌شده</th><th>مانده در راه</th><th>وضعیت</th><th>توضیحات</th></tr></thead>
                <tbody>{openPrs.map((pr, i) => <tr key={`${pr.number}-${i}`}>
                  <td><b>{faDigits(pr.number)}</b></td>
                  <td>{faDigits(pr.pd)}</td>
                  <td>{pr.demand_pd ? faDigits(pr.demand_pd) : '—'}</td>
                  <td>{formatQty(pr.req_qty, ing.unit)}</td>
                  <td>{formatQty(pr.delivered_qty, ing.unit)}</td>
                  <td><b style={{ color: 'var(--u-fin)' }}>{formatQty(pr.open_qty, ing.unit)}</b></td>
                  <td>{pr.state_label ? <span className="pf-badge">{pr.state_label}</span> : '—'}</td>
                  <td><small className="pf-muted">{pr.description || '—'}</small></td>
                </tr>)}</tbody>
              </table>
            </div>
          )}
        </div>

        {hist.length > 0 && <div>
          <h3 style={{ fontSize: '.92rem', marginBottom: 6 }}>روند خرید در برابر مصرف تولید (ماه‌های اخیر)</h3>
          <ReactECharts option={chartOpt} style={{ height: 210, width: '100%' }} notMerge />
        </div>}

        <div className="pf-location-grid">
          <div>
            <h3>تاریخچهٔ خرید (به تفکیک تاریخ)</h3>
            {purchases.length ? <div className="pf-overflow" style={{ maxHeight: 220, overflowY: 'auto' }}>
              <table className="pf-table" style={{ minWidth: 360 }}>
                <thead><tr><th>تاریخ</th><th>نوع سند</th><th>مقدار</th><th>انبار</th></tr></thead>
                <tbody>{purchases.map((p, i) => <tr key={`${p.d}-${i}`}>
                  <td><b>{faDigits(p.pd)}</b></td>
                  <td>{p.spec}</td>
                  <td><b>{formatQty(p.qty, ing.unit)}</b></td>
                  <td><small>{p.store}</small></td>
                </tr>)}</tbody>
              </table>
            </div> : <p className="pf-muted">در ۲۴ ماه گذشته خریدی ثبت نشده است.</p>}
          </div>

          <div>
            <h3>تاریخچهٔ مصرف تولید (به تفکیک تاریخ و ایستگاه)</h3>
            {usages.length ? <div className="pf-overflow" style={{ maxHeight: 220, overflowY: 'auto' }}>
              <table className="pf-table" style={{ minWidth: 380 }}>
                <thead><tr><th>تاریخ</th><th>ایستگاه / خط</th><th>مقدار</th><th>سند</th></tr></thead>
                <tbody>{usages.map((u, i) => <tr key={`${u.d}-${i}`}>
                  <td><b>{faDigits(u.pd)}</b></td>
                  <td>{u.station || '—'}</td>
                  <td><b>{formatQty(u.qty, ing.unit)}</b></td>
                  <td><small>{u.spec}</small></td>
                </tr>)}</tbody>
              </table>
            </div> : <p className="pf-muted">در ۲۴ ماه گذشته مصرفی ثبت نشده است.</p>}
          </div>
        </div>

        <div className="pf-location-grid">
          <div>
            <h3>محصولات مصرف‌کننده ({n0(drivers.length)} کالا در برنامه)</h3>
            {drivers.length ? <div className="pf-overflow" style={{ maxHeight: 210, overflowY: 'auto' }}>
              <table className="pf-table" style={{ minWidth: 360 }}>
                <thead><tr><th>محصول نهایی</th><th>تیراژ تولید</th><th>ضریب فرمول اصلی</th><th>نیاز این ماده</th></tr></thead>
                <tbody>{drivers.map((d) => <tr key={d.code}>
                  <td><b>{d.name || faDigits(d.code)}</b><small>{faDigits(d.code)}</small></td>
                  <td>
                    {n0(d.sku_need)}
                    {d.batch_size > 0 && <small style={{ display: 'block' }} className="pf-muted">بچ: {n0(d.batch_size)}{d.raw_sku_need !== d.sku_need ? ` (قبل گرد: ${n0(d.raw_sku_need)})` : ''}</small>}
                  </td>
                  <td>{faDigits(String(d.qty_per_unit))}</td>
                  <td><b>{formatQty(d.req_qty, ing.unit)}</b></td>
                </tr>)}</tbody>
              </table>
            </div> : <p className="pf-muted">هیچ محصولی در این برنامه برای این قلم نیاز ندارد.</p>}
          </div>

          <div>
            <h3>موجودی به تفکیک انبارهای راهکاران</h3>
            {stores.length ? <ul>{stores.map((s) => (
              <li key={s.store}>
                <span>
                  {faDigits(s.store)} · {s.store_name}{' '}
                  {s.selected
                    ? <span className="pf-badge pf-badge-ok">لحاظ‌شده در MRP</span>
                    : <span className="pf-badge pf-badge-soon">جداگانه / خارج از فیلتر</span>}
                </span>
                <b>{formatQty(s.qty, ing.unit)}</b>
              </li>
            ))}</ul> : <p className="pf-muted">موجودی در هیچ انباری ثبت نشده است.</p>}
          </div>
        </div>
      </>}
    </div>
  </dialog>
}

function exportLiveFormulaWorkbook({
  rows,
  planRows = [],
  bomRows = [],
  supplierRows = [],
  supplierProposal = null,
  filename,
  titleLabel,
}) {
  const num = (v) => (v == null || !Number.isFinite(Number(v)) ? 0 : Math.round(Number(v)))
  const dec = (v) => (v == null || !Number.isFinite(Number(v)) ? 0 : Math.round(Number(v) * 1000000) / 1000000)

  const planEnd = Math.max(2, planRows.length + 1)
  const bomEnd = Math.max(2, bomRows.length + 1)

  // Sheet 1: Reordered, Color-Coded Planner MRP Template with LIVE FORMULAS linked to BOM and Plan
  // A:Code B:Name C:Unit D:Group E:Con F:PartCat G:Brand H:Category I:Source
  // J:Plan(F) K:Inventory L:Weighing M:Balance(K-J) N:GrossShortage(MAX) O:OpenPR P:NetBuy(MAX) Q:ManualReq R:ImportOrder S:Notes
  // T:LastSupplier U:LastPriceRial V:LastNetPriceToman W:LastDate
  // X:Buy1405 Y:Use1405 Z:Buy1404 AA:Use1404 AB:Buy1403 AC:Use1403 AD:Buy1402 AE:Use1402
  const mrpCols = [
    { label: 'ConsumedPartCode', kind: 'text', headSt: 'head' },
    { label: 'ConsumedPartName', kind: 'text', headSt: 'head' },
    { label: 'واحد', kind: 'text', headSt: 'head' },
    { label: 'گروه کالا (الگوی کد)', kind: 'text', headSt: 'head' },
    { label: 'Con', kind: 'text', headSt: 'head' },
    { label: 'دسته بندی', kind: 'text', headSt: 'head' },
    { label: 'Brand', kind: 'text', headSt: 'head' },
    { label: 'Category', kind: 'text', headSt: 'head' },
    { label: 'محل تامین', kind: 'text', headSt: 'head' },
    { label: `plan (${titleLabel})`, kind: 'int', headSt: 'head_mrp' },
    { label: 'inventori (انبار اصلی)', kind: 'int', headSt: 'head_mrp' },
    { label: 'موجودی توزین', kind: 'int', headSt: 'head_mrp' },
    { label: 'کسری (inventori - plan)', kind: 'int', headSt: 'head_alert' },
    { label: 'موردنیاز (کسری اولیه)', kind: 'int', headSt: 'head_alert' },
    { label: 'در راه', kind: 'int', headSt: 'head_mrp' },
    { label: 'نیاز پس از کسر در راه', kind: 'int', headSt: 'head_alert' },
    { label: 'مورد نیاز (درخواست دستی)', kind: 'int', headSt: 'head_mrp' },
    { label: 'سفارش واردات', kind: 'int', headSt: 'head_mrp' },
    { label: 'توضیحات', kind: 'text', headSt: 'head_mrp' },
    { label: 'آخرین تأمین‌کننده', kind: 'text', headSt: 'head_proc', bodySt: 'proc_cell' },
    { label: 'آخرین فی خرید (ریال)', kind: 'money', headSt: 'head_proc', bodySt: 'proc_cell' },
    { label: 'آخرین فی با مالیات (تومان)', kind: 'money', headSt: 'head_proc', bodySt: 'proc_cell' },
    { label: 'تاریخ آخرین خرید', kind: 'text', headSt: 'head_proc', bodySt: 'proc_cell' },
    { label: 'خرید 1405', kind: 'int', headSt: 'head_buy', bodySt: 'buy_cell' },
    { label: 'مصرف 1405', kind: 'int', headSt: 'head_use', bodySt: 'use_cell' },
    { label: 'خرید 1404', kind: 'int', headSt: 'head_buy', bodySt: 'buy_cell' },
    { label: 'مصرف 1404', kind: 'int', headSt: 'head_use', bodySt: 'use_cell' },
    { label: 'خرید 1403', kind: 'int', headSt: 'head_buy', bodySt: 'buy_cell' },
    { label: 'مصرف 1403', kind: 'int', headSt: 'head_use', bodySt: 'use_cell' },
    { label: 'خرید 1402', kind: 'int', headSt: 'head_buy', bodySt: 'buy_cell' },
    { label: 'مصرف 1402', kind: 'int', headSt: 'head_use', bodySt: 'use_cell' },
  ]
  const mrpData = rows.map((r, idx) => {
    const rowNum = idx + 2
    const hasShort = num(r.gross_shortage) > 0
    const hasBuy = num(r.net_buy_qty) > 0
    const hasOpenPr = num(r.open_pr_qty) > 0
    const netPriceToman = Number(r.last_net_unit_price_toman ?? ((r.last_net_unit_price || r.last_unit_price || 0) / 10))
    const lastBuyPd = r.last_buy_pd || r.last_invoice_pd || r.last_purchase_pd || '—'
    return [
      String(r.code || ''),
      r.name || '',
      r.unit || '',
      r.item_group || '—',
      r.con || String(r.code || '').slice(0, 3),
      r.part_category || KIND_BADGE[r.kind] || '—',
      r.brand || '-',
      r.category || '-',
      r.source_type || '',
      { f: `SUMIF('BOM'!$C$2:$C$${bomEnd},A${rowNum},'BOM'!$H$2:$H$${bomEnd})`, v: num(r.required_qty), k: 'int' },
      num(r.current_stock),
      num(r.weighing_stock),
      { f: `K${rowNum}-J${rowNum}`, v: num(r.current_stock) - num(r.required_qty), k: 'int', st: hasShort ? 'alert' : 'body' },
      { f: `MAX(0,J${rowNum}-K${rowNum})`, v: num(r.gross_shortage), k: 'int', st: hasShort ? 'alert' : 'body' },
      { v: num(r.open_pr_qty), k: 'int', st: hasOpenPr ? 'ok' : 'body' },
      { f: `MAX(0,J${rowNum}-K${rowNum}-O${rowNum})`, v: num(r.net_buy_qty), k: 'int', st: hasBuy ? 'alert' : (num(r.required_qty) > 0 ? 'ok' : 'body') },
      { v: '', st: 'input', k: 'int' },
      { v: 0, st: 'input', k: 'int' },
      { v: '', st: 'input', k: 'text' },
      r.last_supplier || '—',
      num(r.last_unit_price),
      num(netPriceToman),
      lastBuyPd,
      num(r.bought_1405),
      num(r.used_1405),
      num(r.bought_1404),
      num(r.used_1404),
      num(r.bought_1403),
      num(r.used_1403),
      num(r.bought_1402),
      num(r.used_1402),
    ]
  })

  // Sheet 2: Plan (Editable yellow manual input column E — edit any product qty in Excel!)
  const planCols = [
    { label: 'کد محصول', kind: 'text', headSt: 'head' },
    { label: 'نام محصول', kind: 'text', headSt: 'head' },
    { label: 'برند', kind: 'text', headSt: 'head' },
    { label: `پیشنهاد پیش‌بینی (${titleLabel})`, kind: 'int', headSt: 'head_mrp' },
    { label: 'تیراژ تولید دستی (قابل ویرایش)', kind: 'int', headSt: 'head_alert' },
    { label: 'وضعیت فرمول اصلی (BOM)', kind: 'text', headSt: 'head' },
  ]
  const planData = planRows.map((p) => [
    String(p.code || ''),
    p.name || '',
    p.brand || '',
    num(p.qty),
    { v: num(p.qty), st: 'input', k: 'int' },
    p.has_bom ? 'دارد' : 'فاقد فرمول اصلی',
  ])

  // Sheet 3: BOM (Live formulas pulling manual qty from Plan!E and multiplying by unit qty F!)
  const bomCols = [
    { label: 'کد محصول نهایی', kind: 'text', headSt: 'head' },
    { label: 'نام محصول نهایی', kind: 'text', headSt: 'head' },
    { label: 'کد متریال', kind: 'text', headSt: 'head' },
    { label: 'نام متریال', kind: 'text', headSt: 'head' },
    { label: 'واحد', kind: 'text', headSt: 'head' },
    { label: 'ضریب مصرف واحد (فرمول اصلی)', kind: 'dec', headSt: 'head_mrp' },
    { label: 'تیراژ برنامه محصول (از شیت Plan)', kind: 'int', headSt: 'head_mrp' },
    { label: 'مقدار کل مصرفی', kind: 'int', headSt: 'head_alert' },
  ]
  const bomData = bomRows.map((b, idx) => {
    const rowNum = idx + 2
    return [
      String(b.sku_code || ''),
      b.sku_name || '',
      String(b.ing_code || ''),
      b.ing_name || '',
      b.unit || '',
      dec(b.qty_per_unit),
      { f: `SUMIF('Plan'!$A$2:$A$${planEnd},A${rowNum},'Plan'!$E$2:$E$${planEnd})`, v: num(b.sku_qty), k: 'int' },
      { f: `F${rowNum}*G${rowNum}`, v: num(b.req_qty), k: 'int' },
    ]
  })

  // Sheet 4: Suppliers / Procurement Invoice History (filterable by supplier or part in Excel!)
  const supCols = [
    { label: 'کد کالا', kind: 'text', headSt: 'head' },
    { label: 'نام کالا', kind: 'text', headSt: 'head' },
    { label: 'گروه کالا', kind: 'text', headSt: 'head' },
    { label: 'سال', kind: 'text', headSt: 'head_proc' },
    { label: 'تاریخ فاکتور', kind: 'text', headSt: 'head_proc' },
    { label: 'تأمین‌کننده', kind: 'text', headSt: 'head_proc', bodySt: 'proc_cell' },
    { label: 'فی واحد (ریال)', kind: 'money', headSt: 'head_buy', bodySt: 'buy_cell' },
    { label: 'فی خالص با مالیات (ریال)', kind: 'money', headSt: 'head_buy', bodySt: 'buy_cell' },
    { label: 'مقدار خرید', kind: 'int', headSt: 'head_mrp' },
    { label: 'واحد', kind: 'text', headSt: 'head' },
    { label: 'مبلغ خالص کل (ریال)', kind: 'money', headSt: 'head_proc' },
    { label: 'شماره فاکتور', kind: 'text', headSt: 'head' },
  ]
  const supData = supplierRows.map((s) => [
    String(s.code || ''),
    s.name || '',
    s.item_group || '—',
    String(s.year || ''),
    String(s.pd || ''),
    s.supplier || '',
    num(s.unit_price),
    num(s.net_unit_price),
    num(s.qty),
    s.unit || '',
    num(s.net_price),
    String(s.inv_no || ''),
  ])

  const sheets = [
    tableSheet(mrpCols, mrpData, 'MRP', { filterRows: mrpData.length, freezeCol: 2 }),
  ]

  // If exporting for a selected supplier, put the Purchase Proposal right after MRP!
  if (supplierProposal && supplierProposal.buy_items?.length) {
    const propCols = [
      { label: 'کد کالا', kind: 'text', headSt: 'head' },
      { label: 'نام کالا', kind: 'text', headSt: 'head' },
      { label: 'گروه کالا', kind: 'text', headSt: 'head' },
      { label: 'واحد', kind: 'text', headSt: 'head' },
      { label: 'مصرف برنامه', kind: 'int', headSt: 'head_mrp' },
      { label: 'موجودی اصلی', kind: 'int', headSt: 'head_mrp' },
      { label: 'در راه', kind: 'int', headSt: 'head_mrp' },
      { label: 'کسری خالص', kind: 'int', headSt: 'head_alert' },
      { label: 'تعداد پیشنهادی سفارش', kind: 'int', headSt: 'head_alert' },
      { label: 'تعداد تایید کارشناس', kind: 'int', headSt: 'head_mrp' },
      { label: 'آخرین فی این تأمین‌کننده (ریال)', kind: 'money', headSt: 'head_proc', bodySt: 'proc_cell' },
      { label: 'برآورد مبلغ سفارش (تومان)', kind: 'money', headSt: 'head_buy', bodySt: 'buy_cell' },
      { label: 'تاریخ آخرین خرید', kind: 'text', headSt: 'head_proc' },
      { label: 'توضیح پیشنهاد', kind: 'text', headSt: 'head' },
    ]
    const propData = supplierProposal.buy_items.map((it) => [
      String(it.code || ''),
      it.name || '',
      it.item_group || '—',
      it.unit || '',
      num(it.required_qty),
      num(it.current_stock),
      { v: num(it.open_pr_qty), k: 'int', st: num(it.open_pr_qty) > 0 ? 'ok' : 'body' },
      { v: num(it.net_buy_qty), k: 'int', st: 'alert' },
      { v: num(it.recommended_qty), k: 'int', st: 'alert' },
      { v: num(it.recommended_qty), k: 'int', st: 'input' },
      num(it.supplier_last_unit_price),
      num(it.estimated_toman),
      it.supplier_last_pd || '—',
      it.recommendation_note || '',
    ])
    sheets.push(tableSheet(propCols, propData, 'پیشنهاد خرید تأمین‌کننده', { filterRows: propData.length, freezeCol: 2 }))
  }

  // Sheet for supplier pending proformas / orders / paid proformas (طلب و در راه از تأمین‌کننده)
  const sc = supplierProposal?.supplier_claims
  if (sc && (sc.pending_items?.length || sc.paid_proformas?.length)) {
    const claimCols = [
      { label: 'بخش', kind: 'text', headSt: 'head' },
      { label: 'شماره پیش‌فاکتور / سند', kind: 'text', headSt: 'head_proc' },
      { label: 'شماره سفارش', kind: 'text', headSt: 'head_proc' },
      { label: 'تاریخ', kind: 'text', headSt: 'head_proc' },
      { label: 'کد کالا', kind: 'text', headSt: 'head' },
      { label: 'نام کالا / شرح', kind: 'text', headSt: 'head' },
      { label: 'واحد', kind: 'text', headSt: 'head' },
      { label: 'مقدار ثبت‌شده', kind: 'int', headSt: 'head_mrp' },
      { label: 'تحویل‌شده', kind: 'int', headSt: 'head_mrp' },
      { label: 'مانده در راه (طلب)', kind: 'int', headSt: 'head_alert' },
      { label: 'مبلغ / پرداخت (تومان)', kind: 'money', headSt: 'head_buy', bodySt: 'buy_cell' },
      { label: 'وضعیت', kind: 'text', headSt: 'head' },
    ]
    const claimData = [
      ...(sc.pending_items || []).map((it) => [
        'پیش‌فاکتور / سفارش تحویل‌نشده',
        it.quotation_no || '—',
        it.order_no || '—',
        it.quotation_date_jalali || it.order_date_jalali || '—',
        String(it.part_code || ''),
        it.part_name || '',
        it.unit || '',
        num(it.ordered_qty),
        num(it.delivered_qty),
        { v: num(it.remaining_qty), k: 'int', st: 'ok' },
        it.has_real_price ? num(it.net_price_toman) : 0,
        `${it.status_label || ''}${it.prepaid_matched ? ' · پیش‌پرداخت‌شده' : ''}`.trim(),
      ]),
      ...(sc.paid_proformas || []).map((pf) => [
        'پیش‌فاکتور پرداخت‌شده (۵۱۱۰۰۲)',
        pf.proforma_no || '—',
        pf.matched_order?.number || '—',
        pf.last_date_jalali || '—',
        '—',
        (pf.sample_descriptions || []).join(' | ') || '—',
        'تومان',
        0,
        0,
        0,
        num(pf.total_paid_toman),
        pf.matched_invoice ? `فاکتور ${pf.matched_invoice.number}` : (pf.open_cheque_count > 0 ? `${pf.open_cheque_count} چک در جریان` : 'پرداخت ثبت‌شده'),
      ]),
    ]
    sheets.push(tableSheet(claimCols, claimData, 'طلب و پیش‌فاکتور تأمین‌کننده', { filterRows: claimData.length, freezeCol: 2 }))
  }

  sheets.push(
    tableSheet(planCols, planData, 'Plan', { filterRows: planData.length, freezeCol: 2 }),
    tableSheet(bomCols, bomData, 'BOM', { filterRows: bomData.length, freezeCol: 2 }),
    tableSheet(supCols, supData, 'تأمین‌کنندگان', { filterRows: supData.length, freezeCol: 2 }),
  )

  const blob = buildWorkbook(sheets)
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}

function OpenPrDialog({ item, onClose, onOpenFull }) {
  const dialog = useRef(null)
  useEffect(() => {
    const node = dialog.current
    if (item && node && !node.open) node.showModal()
  }, [item])

  if (!item) return null
  const openPrs = item.open_prs || []
  return <dialog ref={dialog} className="pf-dialog" style={{ width: 'min(860px, calc(100vw - 26px))' }} onClose={onClose}
    onClick={(e) => { if (e.target === e.currentTarget) e.currentTarget.close() }}>
    <div className="pf-dialog-inner">
      <div className="pf-panel-head">
        <div>
          <small className="pf-muted">درخواست‌های خرید باز / در راه · {faDigits(item.code)}</small>
          <h2>{item.name || item.code}</h2>
          <p className="pf-muted">جمع مانده در راه: <b>{formatQty(item.open_pr_qty, item.unit)}</b> ({n0(openPrs.length)} ردیف درخواست)</p>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <button type="button" className="pf-control pf-btn-sm pf-primary" onClick={() => { dialog.current.close(); onOpenFull(item.code) }}>
            پرونده کامل کالا
          </button>
          <button type="button" className="pf-control" onClick={() => dialog.current.close()} aria-label="بستن">×</button>
        </div>
      </div>

      {openPrs.length === 0 ? (
        <p className="pf-muted">جزئیات درخواست خرید باز برای این کالا در حال حاضر موجود نیست.</p>
      ) : (
        <div className="pf-overflow" style={{ maxHeight: 360, overflowY: 'auto' }}>
          <table className="pf-table" style={{ minWidth: 680 }}>
            <thead>
              <tr>
                <th>شماره درخواست</th>
                <th>تاریخ ثبت</th>
                <th>تاریخ نیاز</th>
                <th>مقدار درخواست</th>
                <th>تحویل‌شده</th>
                <th>مانده در راه</th>
                <th>وضعیت</th>
                <th>توضیحات</th>
              </tr>
            </thead>
            <tbody>
              {openPrs.map((pr, i) => (
                <tr key={`${pr.number}-${i}`}>
                  <td><b>{faDigits(pr.number)}</b></td>
                  <td>{faDigits(pr.pd)}</td>
                  <td>{pr.demand_pd ? faDigits(pr.demand_pd) : '—'}</td>
                  <td>{formatQty(pr.req_qty, item.unit)}</td>
                  <td>{formatQty(pr.delivered_qty, item.unit)}</td>
                  <td><b style={{ color: 'var(--u-fin)' }}>{formatQty(pr.open_qty, item.unit)}</b></td>
                  <td>{pr.state_label ? <span className="pf-badge">{pr.state_label}</span> : '—'}</td>
                  <td><small className="pf-muted">{pr.description || '—'}</small></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  </dialog>
}

function SupplierOrderPanel({
  availableSuppliers = [],
  selectedSupplier,
  onSelectSupplier,
  proposal,
  onOpenItem,
  onOpenPrs,
  onExportSupplier,
  exporting,
}) {
  const [supQuery, setSupQuery] = useState('')
  const [onlyWithClaims, setOnlyWithClaims] = useState(false)
  const filteredSups = useMemo(() => {
    const q = supQuery.trim().toLowerCase()
    const list = availableSuppliers.filter((s) => {
      if (q && !s.supplier.toLowerCase().includes(q)) return false
      if (onlyWithClaims && !(s.open_proforma_items_count > 0 || s.prepayment_balance_toman > 0)) return false
      return true
    })
    return list.slice(0, 14)
  }, [availableSuppliers, supQuery, onlyWithClaims])

  if (!availableSuppliers.length) return null

  const claims = proposal?.supplier_claims
  const financial = claims?.financial
  const pendingItems = claims?.pending_items || []
  const paidProformas = claims?.paid_proformas || []

  return <section className="pf-panel" style={{ padding: '14px 18px', borderColor: selectedSupplier ? 'var(--u-fin)' : undefined }}>
    <div className="pf-panel-head" style={{ marginBottom: 10, gap: 10 }}>
      <div>
        <h2 style={{ fontSize: '1rem', marginBottom: 2 }}>تأمین‌کنندگان: طلب / پیش‌فاکتورهای در راه و پیشنهاد سفارش MRP</h2>
        <p className="pf-muted" style={{ fontSize: '.82rem' }}>
          نام تأمین‌کننده (مثلاً <b>ساپل</b>، <b>هونام</b> یا <b>چاپ دیجیتال رز</b>) را انتخاب کنید تا هم <b>پیش‌فاکتورها و پیش‌پرداخت‌های تحویل‌نشده (طلب از تأمین‌کننده)</b> و هم <b>اقلام دارای کسری MRP برای سفارش جدید</b> را ببینید.
        </p>
      </div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <div className="pf-segments" aria-label="فیلتر تأمین‌کنندگان">
          <button type="button" aria-pressed={!onlyWithClaims} onClick={() => setOnlyWithClaims(false)}>همه تأمین‌کنندگان</button>
          <button type="button" aria-pressed={onlyWithClaims} onClick={() => setOnlyWithClaims(true)}>دارای طلب / پیش‌فاکتور باز</button>
        </div>
        <input
          className="pf-control pf-search"
          aria-label="جستجوی تأمین‌کننده"
          placeholder="جستجوی تأمین‌کننده (مثلاً ساپل، هونام، چاپ…)"
          value={supQuery}
          onChange={(e) => setSupQuery(e.target.value)}
        />
        {selectedSupplier && (
          <>
            <button type="button" className="pf-control pf-primary" disabled={exporting} onClick={onExportSupplier}>
              {exporting ? 'در حال ساخت اکسل…' : 'خروجی اکسل سفارش این تأمین‌کننده'}
            </button>
            <button type="button" className="pf-control" onClick={() => { onSelectSupplier(''); setSupQuery('') }}>
              حذف فیلتر تأمین‌کننده ×
            </button>
          </>
        )}
      </div>
    </div>

    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 7, marginBottom: proposal ? 14 : 0 }}>
      {filteredSups.map((s) => {
        const active = selectedSupplier === s.supplier
        return (
          <button
            key={s.supplier}
            type="button"
            onClick={() => onSelectSupplier(active ? '' : s.supplier)}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 6, padding: '5px 10px', borderRadius: 10, cursor: 'pointer',
              fontSize: '.78rem',
              border: `1px solid ${active ? 'var(--u-fin)' : 'var(--u-border)'}`,
              background: active ? 'color-mix(in srgb, var(--u-fin) 18%, var(--u-surface-2))' : 'var(--u-bg)',
              color: 'var(--u-text)',
            }}
          >
            <b>{s.supplier}</b>
            {s.open_proforma_items_count > 0 && (
              <span className="pf-badge pf-badge-ok" title="اقلام پیش‌فاکتور یا سفارش تحویل‌نشده از این تأمین‌کننده">
                {n0(s.open_proforma_items_count)} پیش‌فاکتور در راه
              </span>
            )}
            {s.prepayment_balance_toman > 0 && (
              <span className="pf-badge" style={{ background: 'color-mix(in srgb, #f4b751 20%, transparent)', color: 'var(--u-warn-t, #f4b751)' }} title="مانده پیش‌پرداخت باز (معین ۵۱۱۰۰۲)">
                طلب: {UNITS.format(s.prepayment_balance_toman)} ت
              </span>
            )}
            {s.to_buy > 0 && <span className="pf-badge" style={{ background: 'color-mix(in srgb, #ef4444 18%, transparent)', color: 'var(--u-bad-t)' }}>{n0(s.to_buy)} کسری</span>}
            {s.total > 0 && <span className="pf-muted">({n0(s.total)})</span>}
          </button>
        )
      })}
      {!filteredSups.length && <span className="pf-muted">تأمین‌کننده‌ای با این فیلتر پیدا نشد.</span>}
    </div>

    {proposal && (
      <div style={{ borderTop: '1px solid var(--u-border)', paddingTop: 14, display: 'grid', gap: 14 }}>
        <div className="pf-detail-stats">
          <div><small>تأمین‌کننده انتخابی</small><strong style={{ fontSize: '.95rem' }}>{proposal.supplier}</strong></div>
          <div style={(claims?.pending_items_count || 0) > 0 ? { border: '1px solid var(--u-fin)' } : undefined}>
            <small>پیش‌فاکتور و سفارش در راه (تحویل‌نشده)</small>
            <strong style={{ color: (claims?.pending_items_count || 0) > 0 ? 'var(--u-fin)' : undefined }}>{n0(claims?.pending_items_count || 0)} قلم</strong>
          </div>
          <div style={(financial?.balance_toman || 0) > 0 ? { border: '1px solid #f4b751' } : undefined}>
            <small>مانده پیش‌پرداخت (طلب مالی ۵۱۱۰۰۲)</small>
            <strong style={{ color: (financial?.balance_toman || 0) > 0 ? '#f4b751' : undefined }}>
              {(financial?.balance_toman || 0) > 0 ? `${n0(financial.balance_toman)} تومان` : '۰ (تسویه)'}
            </strong>
            {financial?.status_label && <small className="pf-muted">{financial.status_label}{financial.open_cheque_count > 0 ? ` · ${n0(financial.open_cheque_count)} چک در جریان` : ''}</small>}
          </div>
          <div style={proposal.to_buy_count > 0 ? { border: '1px solid var(--u-warn)' } : undefined}>
            <small>اقلام پیشنهادی سفارش جدید (کسری MRP)</small>
            <strong style={{ color: proposal.to_buy_count > 0 ? 'var(--u-bad-t)' : undefined }}>{n0(proposal.to_buy_count)} قلم</strong>
          </div>
          <div><small>برآورد کل سفارش جدید</small><strong>{proposal.estimated_total_toman > 0 ? `${n0(proposal.estimated_total_toman)} تومان` : '—'}</strong></div>
        </div>

        {/* Section A: Supplier-specific pending proformas/orders & paid prepayments */}
        <div style={{ border: '1px solid var(--u-fin)', borderRadius: 12, padding: 14, background: 'color-mix(in srgb, var(--u-fin) 5%, var(--u-surface-2))', display: 'grid', gap: 14 }}>
          <div className="pf-panel-head" style={{ marginBottom: 0 }}>
            <div>
              <h3 style={{ fontSize: '.96rem', marginBottom: 2 }}>
                در راه / طلب از «{proposal.supplier}» (پیش‌فاکتورهای ثبت‌شده و پیش‌پرداخت‌شده)
              </h3>
              <p className="pf-muted" style={{ fontSize: '.8rem' }}>
                کالاهایی که بابت آن‌ها در راهکاران <b>پیش‌فاکتور یا سفارش خرید</b> ثبت شده و هنوز تحویل انبار نشده‌اند، به همراه <b>پیش‌فاکتورهای پرداخت‌شده / چک‌ها (معین ۵۱۱۰۰۲)</b>.
              </p>
            </div>
            {claims?.dl_code && <span className="pf-badge">کد تفصیلی: {faDigits(claims.dl_code)}</span>}
          </div>

          {!claims?.available ? (
            <p className="pf-muted">امکان دریافت لحظه‌ای پیش‌فاکتورها و پیش‌پرداخت‌ها از راهکاران در این لحظه وجود ندارد.</p>
          ) : (
            <>
              <div>
                <h4 style={{ fontSize: '.88rem', marginBottom: 6 }}>
                  ۱) پیش‌فاکتورها و سفارش‌های ثبت‌شده در سیستم (تحویل‌نشده / در راه ۱۴۰۵: {n0(pendingItems.length)} قلم)
                </h4>
                {pendingItems.length === 0 ? (
                  <p className="pf-muted" style={{ fontSize: '.82rem' }}>پیش‌فاکتور یا سفارش خرید تحویل‌نشده‌ای در سال ۱۴۰۵ برای این تأمین‌کننده در سیستم تدارکات ثبت نشده است.</p>
                ) : (
                  <div className="pf-overflow" style={{ maxHeight: 280, overflowY: 'auto' }}>
                    <table className="pf-table" style={{ minWidth: 900 }}>
                      <thead>
                        <tr>
                          <th>پیش‌فاکتور / سفارش</th>
                          <th>تاریخ</th>
                          <th>کد و نام کالا</th>
                          <th>مقدار ثبت‌شده</th>
                          <th>تحویل‌شده</th>
                          <th>مانده در راه (طلب ما)</th>
                          <th>مبلغ (تومان)</th>
                          <th>وضعیت</th>
                        </tr>
                      </thead>
                      <tbody>
                        {pendingItems.map((it, idx) => (
                          <tr key={`${it.part_code}-${it.quotation_no}-${it.order_no}-${idx}`}
                              onClick={() => it.part_code && onOpenItem(it.part_code)}
                              style={{ cursor: it.part_code ? 'pointer' : 'default' }}>
                            <td>
                              {it.quotation_no && <div><small className="pf-muted">پ‌ف:</small> <b>{faDigits(it.quotation_no)}</b></div>}
                              {it.order_no && <div><small className="pf-muted">سفارش:</small> <b>{faDigits(it.order_no)}</b></div>}
                            </td>
                            <td>{faDigits(it.quotation_date_jalali || it.order_date_jalali || '—')}</td>
                            <td>
                              <b>{it.part_name || faDigits(it.part_code)}</b>
                              <small style={{ display: 'block' }} className="pf-muted">{faDigits(it.part_code)}</small>
                            </td>
                            <td>{formatQty(it.ordered_qty, it.unit)}</td>
                            <td>{it.delivered_qty > 0 ? formatQty(it.delivered_qty, it.unit) : <span className="pf-muted">۰</span>}</td>
                            <td><b style={{ color: 'var(--u-fin)' }}>{formatQty(it.remaining_qty, it.unit)}</b></td>
                            <td>{it.has_real_price && it.net_price_toman > 0 ? `${n0(it.net_price_toman)} ت` : <span className="pf-muted">—</span>}</td>
                            <td>
                              <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                                <span className="pf-badge pf-badge-ok">{it.status_label}</span>
                                {it.prepaid_matched && <span className="pf-badge" style={{ background: 'color-mix(in srgb, #f4b751 20%, transparent)', color: '#f4b751' }}>پیش‌پرداخت‌شده</span>}
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {(paidProformas.length > 0 || (financial?.balance_rial || 0) > 0) && (
                <div>
                  <h4 style={{ fontSize: '.88rem', marginBottom: 6 }}>
                    ۲) پیش‌فاکتورهای پرداخت‌شده و پیش‌پرداخت‌های مالی ({n0(paidProformas.length)} مورد · اسناد پرداخت و چک‌ها)
                  </h4>
                  {paidProformas.length === 0 ? (
                    <p className="pf-muted" style={{ fontSize: '.82rem' }}>مانده بدهکار معین ۵۱۱۰۰۲ ثبت شده است اما شماره پیش‌فاکتور در شرح پرداخت‌ها استخراج نشد.</p>
                  ) : (
                    <div className="pf-overflow" style={{ maxHeight: 260, overflowY: 'auto' }}>
                      <table className="pf-table" style={{ minWidth: 900 }}>
                        <thead>
                          <tr>
                            <th>شماره پیش‌فاکتور</th>
                            <th>آخرین تاریخ</th>
                            <th>پرداخت نقدی/بانکی</th>
                            <th>چک پرداختی</th>
                            <th>شرح کالا و توضیحات پرداخت</th>
                            <th>وضعیت تطبیق</th>
                          </tr>
                        </thead>
                        <tbody>
                          {paidProformas.map((pf, idx) => (
                            <tr key={`${pf.proforma_no}-${idx}`}>
                              <td><b>{pf.proforma_no === 'بدون شماره پیش‌فاکتور' ? pf.proforma_no : `پ‌ف ${faDigits(pf.proforma_no)}`}</b></td>
                              <td>{pf.last_date_jalali ? faDigits(pf.last_date_jalali) : '—'}</td>
                              <td>{pf.payment_toman > 0 ? <b>{n0(pf.payment_toman)} ت</b> : <span className="pf-muted">۰</span>}</td>
                              <td>
                                {pf.cheque_toman > 0
                                  ? <><b>{n0(pf.cheque_toman)} ت</b>{pf.open_cheque_count > 0 && <small style={{ display: 'block', color: '#f4b751' }}>{n0(pf.open_cheque_count)} چک در جریان</small>}</>
                                  : <span className="pf-muted">۰</span>}
                              </td>
                              <td style={{ maxWidth: 380 }}>
                                <small className="pf-muted">{(pf.sample_descriptions || []).join(' | ') || '—'}</small>
                              </td>
                              <td>
                                <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                                  {pf.matched_quotation && <span className="pf-badge pf-badge-ok">پیش‌فاکتور {faDigits(pf.matched_quotation.number)}</span>}
                                  {pf.matched_order && <span className="pf-badge pf-badge-ok">سفارش {faDigits(pf.matched_order.number)}</span>}
                                  {pf.matched_invoice && <span className="pf-badge">فاکتور {faDigits(pf.matched_invoice.number)}</span>}
                                  {!pf.matched_quotation && !pf.matched_order && !pf.matched_invoice && <span className="pf-badge pf-badge-soon">پرداخت در حساب ۵۱۱۰۰۲</span>}
                                </div>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>

        {/* Section B: Existing MRP shortage purchase recommendations (kept intact) */}
        {proposal.buy_items?.length > 0 ? (
          <div>
            <h3 style={{ fontSize: '.92rem', marginBottom: 6 }}>لیست پیشنهادی سفارش جدید به «{proposal.supplier}» ({n0(proposal.buy_items.length)} قلم دارای کسری در MRP)</h3>
            <div className="pf-overflow" style={{ maxHeight: 310, overflowY: 'auto' }}>
              <table className="pf-table" style={{ minWidth: 960 }}>
                <thead>
                  <tr>
                    <th>کد و نام کالا</th>
                    <th>گروه کالا</th>
                    <th>مصرف برنامه</th>
                    <th>موجودی اصلی</th>
                    <th>در راه</th>
                    <th>کسری خالص</th>
                    <th>تعداد پیشنهادی سفارش</th>
                    <th>آخرین فی این تأمین‌کننده</th>
                    <th>برآورد مبلغ (تومان)</th>
                  </tr>
                </thead>
                <tbody>
                  {proposal.buy_items.map((it) => (
                    <tr key={it.code} onClick={() => onOpenItem(it.code)} style={{ cursor: 'pointer' }}>
                      <td>
                        <b>{it.name}</b>
                        <small style={{ display: 'block' }} className="pf-muted">{faDigits(it.code)} · {it.recommendation_note}</small>
                      </td>
                      <td><span className="pf-badge">{it.item_group || '—'}</span></td>
                      <td>{formatQty(it.required_qty, it.unit)}</td>
                      <td>{formatQty(it.current_stock, it.unit)}</td>
                      <td>{it.open_pr_qty > 0
                        ? <button type="button" className="pf-badge pf-badge-ok" style={{ cursor: 'pointer', border: 0 }} title="مشاهده شماره‌ها و جزئیات درخواست‌های خرید در راه"
                            onClick={(e) => { e.stopPropagation(); onOpenPrs(it) }}>
                            {formatQty(it.open_pr_qty, it.unit)}{it.open_pr_count > 1 ? ` (${n0(it.open_pr_count)})` : ''}
                          </button>
                        : <span className="pf-muted">۰</span>}</td>
                      <td><b style={{ color: 'var(--u-bad-t)' }}>{formatQty(it.net_buy_qty, it.unit)}</b></td>
                      <td><b style={{ color: 'var(--u-fin)' }}>{formatQty(it.recommended_qty, it.unit)}</b></td>
                      <td>
                        {it.supplier_last_unit_price > 0
                          ? <><b>{n0(Math.round(it.supplier_last_unit_price))} ریال</b><small style={{ display: 'block' }} className="pf-muted">{faDigits(it.supplier_last_pd)}</small></>
                          : <span className="pf-muted">—</span>}
                      </td>
                      <td><b>{it.estimated_toman > 0 ? `${n0(it.estimated_toman)} ت` : '—'}</b></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : (
          <p className="pf-muted">همهٔ اقلام دارای سابقه خرید از این تأمین‌کننده در افق انتخابی MRP تأمین هستند و کسری جدیدی ندارند.</p>
        )}

        {proposal.in_transit_items?.length > 0 && (
          <div>
            <h3 style={{ fontSize: '.88rem', marginBottom: 6 }}>درخواست‌های خرید باز (PR) برای اقلام این تأمین‌کننده ({n0(proposal.in_transit_items.length)} قلم)</h3>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 7 }}>
              {proposal.in_transit_items.map((it) => (
                <button key={it.code} type="button" className="pf-control pf-btn-sm" onClick={() => onOpenPrs(it)} title="مشاهده شماره‌ها و جزئیات درخواست‌های خرید در راه">
                  <b>{it.name}</b> · در راه: {formatQty(it.open_pr_qty, it.unit)}{it.open_pr_count > 1 ? ` (${n0(it.open_pr_count)} درخواست)` : ''}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    )}
  </section>
}

const COL_PRICE = { background: 'color-mix(in srgb, #22c9b5 11%, transparent)' }
const COL_1404_USE = { background: 'color-mix(in srgb, #f4b751 11%, transparent)' }
const COL_1404_BUY = { background: 'color-mix(in srgb, #22c9b5 10%, transparent)' }
const COL_1405_USE = { background: 'color-mix(in srgb, #ef87a1 11%, transparent)' }
const COL_1405_BUY = { background: 'color-mix(in srgb, #63a5ff 10%, transparent)' }

export default function ForecastMrp() {
  const [horizon, setHorizon] = useState(4)
  const [scope, setScope] = useState('18m')
  const [kind, setKind] = useState('all')
  const [itemGroup, setItemGroup] = useState('')
  const [selectedSupplier, setSelectedSupplier] = useState('')
  const [status, setStatus] = useState('buy')
  const [purchaseFilter, setPurchaseFilter] = useState('all')
  const [sortBy, setSortBy] = useState('default')
  const [sortDir, setSortDir] = useState('desc')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [selectedStores, setSelectedStores] = useState(null)
  const [dialogTarget, setDialogTarget] = useState(null)
  const [prDialogItem, setPrDialogItem] = useState(null)
  const [exporting, setExporting] = useState(false)
  const [exportErr, setExportErr] = useState('')
  const size = 25

  useEffect(() => {
    const t = window.setTimeout(() => { setSearch(query.trim()); setOffset(0) }, 220)
    return () => window.clearTimeout(t)
  }, [query])
  useEffect(() => setOffset(0), [horizon, scope, kind, itemGroup, selectedSupplier, status, purchaseFilter, sortBy, sortDir, selectedStores])

  const forecastParams = {
    horizon,
    scope,
    kind,
    status,
    purchase_filter: purchaseFilter,
    sort: sortBy,
    sort_dir: sortDir,
    query: search,
    offset,
    limit: size,
  }
  if (selectedStores !== null) forecastParams.stores = selectedStores.join(',')
  if (selectedSupplier) forecastParams.supplier = selectedSupplier
  if (itemGroup) forecastParams.item_group = itemGroup
  const state = useApi(`/mrp?${qs(forecastParams)}`)
  const summary = state.data?.summary
  const supplierProposal = state.data?.supplier_proposal

  const toggleSort = (col) => {
    if (sortBy === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
    } else {
      setSortBy(col)
      setSortDir('desc')
    }
  }

  const SortTh = ({ col, label, style }) => {
    const active = sortBy === col
    const arrow = active ? (sortDir === 'desc' ? '↓' : '↑') : '↕'
    return (
      <th style={style}>
        <button
          type="button"
          className="pf-th-sort"
          data-active={active}
          onClick={() => toggleSort(col)}
          title="مرتب‌سازی بر اساس این ستون"
        >
          <span>{label}</span>
          <span aria-hidden="true">{arrow}</span>
        </button>
      </th>
    )
  }

  const exportExcel = async (overrideStatus = null) => {
    setExporting(true)
    setExportErr('')
    try {
      const expStatus = overrideStatus || status
      const params = {
        horizon,
        scope,
        kind,
        status: expStatus,
        purchase_filter: purchaseFilter,
        sort: sortBy,
        sort_dir: sortDir,
        query: search,
      }
      if (selectedStores !== null) params.stores = selectedStores.join(',')
      if (selectedSupplier) params.supplier = selectedSupplier
      if (itemGroup) params.item_group = itemGroup
      const res = await request(`/mrp/export?${qs(params)}`)
      const supTag = selectedSupplier ? `-${selectedSupplier.slice(0, 18).replace(/[^\w\u0600-\u06FF-]+/g, '_')}` : ''
      exportLiveFormulaWorkbook({
        rows: res.rows || [],
        planRows: res.plan_rows || [],
        bomRows: res.bom_rows || [],
        supplierRows: res.supplier_rows || [],
        supplierProposal: res.supplier_proposal || null,
        filename: `MRP-${scope}-${horizon}m${supTag}-${expStatus}.xlsx`,
        titleLabel: `${n0(horizon)} ماهه · تولید ${scope === '12m' ? '۱۲م' : '۱۸م'}`,
      })
    } catch (err) {
      setExportErr(err.message || 'ساخت فایل اکسل انجام نشد.')
    } finally {
      setExporting(false)
    }
  }

  return <div className="u-page pf-page" dir="rtl">
    <header className="pf-hero">
      <div>
        <h1>برنامه‌ریزی مواد اولیه و بسته‌بندی (MRP)</h1>
        <p>محاسبهٔ نیاز خرید بر پایهٔ <b>فرمول‌های اصلی فعال (Major BOM)</b>، تفکیک <b>انبار اصلی از توزین</b>، کسر <b>درخواست‌های خرید در راه</b>، <b>پیشنهاد سفارش بر اساس تأمین‌کننده</b> و خروجی اکسل رنگی با <b>فرمول زنده</b></p>
        {summary && <div className="pf-dates">
          <span><small>قاعدهٔ فرمول</small><b>{summary.formula_rule}</b></span>
          {summary.voucher_rule && <span><small>قاعدهٔ اسناد انبار</small><b>{summary.voucher_rule}</b></span>}
          <span><small>آخرین ماه کامل فروش</small><b>{monthLabel(summary.closed_month)}</b></span>
          <span><small>به‌روزرسانی راهکاران</small><b>{stamp(summary.generated_at)}</b></span>
        </div>}
      </div>
      <div style={{ display: 'grid', gap: 10, justifyItems: 'end' }}>
        <div className="pf-segments" aria-label="فیلتر کالاهای در حال تولید">
          <button type="button" aria-pressed={scope === '12m'} onClick={() => setScope('12m')}>تولید ۱۲ ماه اخیر</button>
          <button type="button" aria-pressed={scope === '18m'} onClick={() => setScope('18m')}>تولید ۱۸ ماه اخیر</button>
        </div>
        <div className="pf-segments" aria-label="افق MRP">
          {HORIZONS.map((h) => (
            <button key={h} type="button" aria-pressed={horizon === h} onClick={() => setHorizon(h)}>
              {`${n0(h)} ماهه`}
            </button>
          ))}
        </div>
      </div>
    </header>

    <StoreFilterPanel
      availableStores={summary?.available_stores}
      selectedStores={selectedStores}
      onChange={setSelectedStores}
    />

    <SupplierOrderPanel
      availableSuppliers={summary?.available_suppliers}
      selectedSupplier={selectedSupplier}
      onSelectSupplier={(sup) => {
        setSelectedSupplier(sup)
        if (sup) setStatus('all')
      }}
      proposal={supplierProposal}
      onOpenItem={(code) => setDialogTarget({ code, year: '1405' })}
      onOpenPrs={(it) => setPrDialogItem(it)}
      onExportSupplier={() => exportExcel('all')}
      exporting={exporting}
    />

    {!summary && (state.error || state.loading) ? <LoadState state={state} /> : summary && <>
      <div className="pf-metrics">
        <button className="pf-metric pf-gold" type="button" onClick={() => setStatus('buy')}>
          <span>نیازمند درخواست خرید جدید ({n0(horizon)} ماهه)<i aria-hidden="true">↙</i></span>
          <strong>{n0(summary.ingredients_to_buy)} <small>قلم</small></strong>
          <span className="pf-metric-note">مواد اولیه: {n0(summary.by_kind?.raw?.to_buy || 0)} · بسته‌بندی: {n0(summary.by_kind?.packaging?.to_buy || 0)}</span>
        </button>
        <button className="pf-metric" type="button" onClick={() => setStatus('covered')}>
          <span>پوشش کامل (انبار اصلی + در راه)<i aria-hidden="true">↙</i></span>
          <strong>{n0(summary.covered_ingredients)} <small>قلم</small></strong>
          <span className="pf-metric-note">{n0(summary.open_pr_covered_count || 0)} قلم با درخواست خرید در راه تأمین شده</span>
        </button>
        <button className="pf-metric pf-blue" type="button" onClick={() => setStatus('active')}>
          <span>پوشش فرمول اصلی (Major BOM)<i aria-hidden="true">↙</i></span>
          <strong>{n0(summary.skus_with_bom)} <small>از {n0(summary.skus_with_need)} محصول</small></strong>
          <span className="pf-metric-note">فقط محصولات تولیدشده در {scope === '12m' ? '۱۲' : '۱۸'} ماه اخیر</span>
        </button>
        <button className="pf-metric pf-violet" type="button" onClick={() => setStatus('all')}>
          <span>کل اقلام فرمول‌های اصلی<i aria-hidden="true">↙</i></span>
          <strong>{n0(summary.total_ingredients)} <small>قلم</small></strong>
          <span className="pf-metric-note">انبارهای انتخابی: {n0(summary.selected_stores?.length || 0)} · توزین جداگانه</span>
        </button>
      </div>

      <section className="pf-panel">
        <div className="pf-panel-head">
          <div>
            <h2>جدول MRP {selectedSupplier ? `— فیلتر تأمین‌کننده: ${selectedSupplier}` : '(مصرف برنامه، انبار اصلی، توزین، در راه و سوابق)'}</h2>
            <p>برای دیدن <b>سوابق خرید، تأمین‌کنندگان و قیمت (فاکتور مرور تدارکات راهکاران)</b> و همچنین <b>ایستگاه‌های مصرفی / خطوط تولید</b>، روی هر ردیف یا عدد مصرف کلیک کنید. در فایل اکسل، با ویرایش ستون زردرنگ شیت <b>Plan</b>، کل شیت‌های <b>BOM</b> و <b>MRP</b> به‌صورت خودکار بازمحاسبه می‌شوند و شیت <b>تأمین‌کنندگان</b> نیز برای فیلتر مستقیم آماده است.</p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <input className="pf-control pf-search" aria-label="جستجوی ماده" placeholder="نام ماده، کد، گروه یا تأمین‌کننده" value={query} onChange={(e) => setQuery(e.target.value)} />
            <button type="button" className="pf-control pf-primary" disabled={exporting || !state.data?.total} onClick={() => exportExcel()}>
              {exporting ? 'در حال ساخت اکسل…' : 'خروجی اکسل رنگی (MRP + Plan + BOM + تأمین‌کنندگان)'}
            </button>
          </div>
        </div>

        {exportErr && <div className="pf-state pf-error" role="alert">{exportErr}</div>}

        <div className="pf-market-controls" style={{ flexWrap: 'wrap', gap: 10 }}>
          <div className="pf-segments" aria-label="گروه اقلام">
            {Object.entries(KINDS).map(([k, label]) => (
              <button key={k} type="button" aria-pressed={kind === k} onClick={() => { setKind(k); setItemGroup('') }}>{label}</button>
            ))}
          </div>
          <select
            className="pf-control"
            aria-label="فیلتر گروه کالا بر اساس الگوی کد"
            value={itemGroup}
            onChange={(e) => setItemGroup(e.target.value)}
            style={{ minWidth: 210 }}
          >
            <option value="">همه گروه‌های کالا (الگوی کد)</option>
            {(summary.available_groups || [])
              .filter((g) => kind === 'all' || g.kind === kind)
              .map((g) => (
                <option key={g.group} value={g.group}>
                  {g.group} ({n0(g.to_buy)} کسری / {n0(g.total)})
                </option>
              ))}
          </select>
          <div className="pf-segments" aria-label="وضعیت خرید">
            {Object.entries(STATUSES).map(([k, label]) => (
              <button key={k} type="button" aria-pressed={status === k} onClick={() => setStatus(k)}>{label}</button>
            ))}
          </div>
        </div>

        <div className="pf-market-controls" style={{ flexWrap: 'wrap', gap: 10 }}>
          <div className="pf-segments" aria-label="فیلتر سابقه خرید">
            {Object.entries(PURCHASE_FILTERS).map(([k, label]) => (
              <button key={k} type="button" aria-pressed={purchaseFilter === k} onClick={() => setPurchaseFilter(k)}>{label}</button>
            ))}
          </div>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <select
              className="pf-control"
              aria-label="مرتب‌سازی جدول MRP"
              value={sortBy}
              onChange={(e) => {
                setSortBy(e.target.value)
                setSortDir('desc')
              }}
              style={{ minWidth: 195 }}
            >
              {Object.entries(MRP_SORTS).map(([k, label]) => (
                <option key={k} value={k}>مرتب‌سازی: {label}</option>
              ))}
            </select>
            {sortBy !== 'default' && (
              <button
                type="button"
                className="pf-control pf-btn-sm"
                onClick={() => setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))}
                title="تغییر جهت مرتب‌سازی"
              >
                {sortDir === 'desc' ? 'نزولی ↓' : 'صعودی ↑'}
              </button>
            )}
          </div>
        </div>

        {!state.data?.rows?.length || state.error ? <LoadState state={state} /> : <>
          <div className="pf-overflow"><table className="pf-table" style={{ minWidth: 1560 }}>
            <thead>
              <tr>
                <th>کد، نام و گروه کالا</th>
                <SortTh col="required" label={`مصرف برنامه (${n0(horizon)} ماهه)`} />
                <SortTh col="stock" label="موجودی انبار اصلی" />
                <th>موجودی توزین</th>
                <th>کسری اولیه</th>
                <th>درخواست خرید در راه</th>
                <SortTh col="net_buy" label="نیاز درخواست خرید جدید" />
                <SortTh col="last_price" label="آخرین فی (تومان)" style={COL_PRICE} />
                <SortTh col="last_purchase_date" label="تاریخ آخرین خرید" style={COL_PRICE} />
                <SortTh col="used_1404" label="مصرف ۱۴۰۴ ↙" style={COL_1404_USE} />
                <SortTh col="bought_1404" label="خرید ۱۴۰۴" style={COL_1404_BUY} />
                <SortTh col="used_1405" label="مصرف ۱۴۰۵ ↙" style={COL_1405_USE} />
                <SortTh col="bought_1405" label="خرید ۱۴۰۵" style={COL_1405_BUY} />
              </tr>
            </thead>
            <tbody>{state.data.rows.map((r) => {
              const priceToman = Number(r.last_net_unit_price_toman ?? ((r.last_net_unit_price || r.last_unit_price || 0) / 10))
              const lastPd = r.last_buy_pd || r.last_invoice_pd || r.last_purchase_pd || ''
              const isReceiptFallback = !r.last_invoice_pd && Boolean(r.last_purchase_pd)
              return <tr key={r.code} onClick={() => setDialogTarget({ code: r.code, year: '1405' })} style={{ cursor: 'pointer' }}>
                <td>
                  <button className="pf-product" type="button" onClick={(e) => { e.stopPropagation(); setDialogTarget({ code: r.code, year: '1405' }) }}>
                    <b>{r.name || faDigits(r.code)}</b>
                    <small>
                      {faDigits(r.code)} · <span style={{ color: 'var(--u-fin)' }}>{r.item_group || KIND_BADGE[r.kind] || '—'}</span>
                      {r.is_non_bom && <> · <span className="pf-badge pf-badge-soon">خارج از BOM</span></>}
                      {' '}· {r.unit} · {r.is_non_bom ? (r.demand_source === 'forecast_plan' ? 'پیش‌بینی سیستم' : 'روند خروج/فروش') : `${n0(r.driver_count)} محصول`}
                      {r.last_supplier ? ` · آخرین خرید: ${r.last_supplier}` : ''}
                    </small>
                  </button>
                </td>
                <td><b>{formatQty(r.required_qty, r.unit)}</b></td>
                <td>{formatQty(r.current_stock, r.unit)}</td>
                <td className="pf-muted">{formatQty(r.weighing_stock, r.unit)}</td>
                <td>{formatQty(r.gross_shortage, r.unit)}</td>
                <td>
                  {r.open_pr_qty > 0
                    ? <button type="button" className="pf-badge pf-badge-ok" style={{ cursor: 'pointer', border: 0 }} title="مشاهده شماره‌ها و جزئیات درخواست‌های خرید در راه"
                        onClick={(e) => { e.stopPropagation(); setPrDialogItem(r) }}>
                        {formatQty(r.open_pr_qty, r.unit)}{r.open_pr_count > 1 ? ` (${n0(r.open_pr_count)})` : ''}
                      </button>
                    : <span className="pf-muted">۰</span>}
                </td>
                <td>
                  {r.net_buy_qty > 0
                    ? <b style={{ color: 'var(--u-bad-t)' }}>{formatQty(r.net_buy_qty, r.unit)}</b>
                    : <span className="pf-badge pf-badge-ok">۰ (تأمین)</span>}
                </td>
                <td style={COL_PRICE}>
                  {priceToman > 0
                    ? <b style={{ color: 'var(--u-fin)' }}>{formatTomanPrice(priceToman)}</b>
                    : <span className="pf-muted">—</span>}
                </td>
                <td style={COL_PRICE}>
                  {lastPd
                    ? <><b>{faDigits(lastPd)}</b>{isReceiptFallback && <small className="pf-muted">رسید انبار</small>}</>
                    : <span className="pf-muted">—</span>}
                </td>
                <td style={COL_1404_USE}>
                  <button type="button" className="pf-control pf-btn-sm" title="مشاهده ایستگاه‌های مصرفی سال ۱۴۰۴"
                    onClick={(e) => { e.stopPropagation(); setDialogTarget({ code: r.code, year: '1404' }) }}>
                    {compactQty(r.used_1404, r.unit)}
                  </button>
                </td>
                <td style={COL_1404_BUY}>{compactQty(r.bought_1404, r.unit)}</td>
                <td style={COL_1405_USE}>
                  <button type="button" className="pf-control pf-btn-sm" title="مشاهده ایستگاه‌های مصرفی سال ۱۴۰۵"
                    onClick={(e) => { e.stopPropagation(); setDialogTarget({ code: r.code, year: '1405' }) }}>
                    {compactQty(r.used_1405, r.unit)}
                  </button>
                </td>
                <td style={COL_1405_BUY}>{compactQty(r.bought_1405, r.unit)}</td>
              </tr>
            })}</tbody>
          </table></div>
          <Pager offset={offset} total={state.data.total} size={size} setOffset={setOffset} />
        </>}
      </section>
    </>}

    {dialogTarget && (
      <IngredientDialog
        key={`${dialogTarget.code}-${dialogTarget.year}-${horizon}-${scope}-${(selectedStores || []).join(',')}`}
        code={dialogTarget.code}
        horizon={horizon}
        scope={scope}
        selectedStores={selectedStores}
        initialYear={dialogTarget.year || '1405'}
        onClose={() => setDialogTarget(null)}
      />
    )}
    {prDialogItem && (
      <OpenPrDialog
        item={prDialogItem}
        onClose={() => setPrDialogItem(null)}
        onOpenFull={(code) => setDialogTarget({ code, year: '1405' })}
      />
    )}
  </div>
}
