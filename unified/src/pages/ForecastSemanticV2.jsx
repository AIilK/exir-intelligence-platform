import { useEffect, useMemo, useRef, useState } from 'react'
import ReactECharts from 'echarts-for-react'
import { buildWorkbook, tableSheet } from '@sales/xlsx.js'
import { faDigits, monthName, n0, qs } from '../data.js'
import './productionForecast.css'

const API = '/api/v1/forecast'
const UNITS = new Intl.NumberFormat('fa-IR', { notation: 'compact', maximumFractionDigits: 1 })
const monthLabel = (m) => (m ? `${monthName(m)} ${faDigits(m.slice(0, 4))}` : '—')
const pctStr = (x, digits = 2) => (x == null || !Number.isFinite(Number(x))) ? '—' : `${faDigits(Number(x).toFixed(digits))}٪`
const stamp = (s) => {
  const date = new Date(s || '')
  if (!Number.isFinite(date.getTime())) return '—'
  return new Intl.DateTimeFormat('fa-IR', {
    timeZone: 'Asia/Tehran',
    dateStyle: 'medium',
    ...(s.includes('T') ? { timeStyle: 'short' } : {}),
  }).format(date)
}

const FILTERS = {
  all: 'همه کالاها',
  lower: 'کاهش نسبت به سیستم فعلی (تورم‌زدایی)',
  higher: 'افزایش نسبت به سیستم فعلی',
  stockout: 'دارای سابقه کمبود انبار',
}

const SORTS = {
  v2_4m: 'مرتب‌سازی: بیشترین پیش‌بینی V2',
  delta_abs: 'مرتب‌سازی: بیشترین اختلاف با سیستم فعلی',
  cur_4m: 'مرتب‌سازی: بیشترین پیش‌بینی سیستم فعلی',
  stockout: 'مرتب‌سازی: بیشترین ماه‌های کمبود انبار',
}

async function request(path) {
  const result = await fetch(`${API}${path}`, { cache: 'no-store' })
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
  return <div className="pf-state">{empty || 'داده‌ای یافت نشد.'}</div>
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

function SemanticProductDialog({ code, onClose }) {
  const dialog = useRef(null)
  const state = useApi(code ? `/semantic-v2/${encodeURIComponent(code)}` : null)

  useEffect(() => {
    const node = dialog.current
    if (code && node && !node.open) node.showModal()
  }, [code])

  const p = state.data?.product
  const months = state.data?.overview?.months || []
  const hist = state.data?.history || []

  const chartOpt = useMemo(() => {
    if (!p) return {}
    const histLabels = hist.map((h) => monthLabel(h.pm))
    const futLabels = months.map((m) => monthLabel(m))
    const labels = [...histLabels, ...futLabels]
    const nH = hist.length
    const nF = months.length
    const padF = Array(nF).fill(null)
    const padH = Array(nH).fill(null)

    const curSeries = [...padH, p.cur_m1 || 0, p.cur_m2 || 0, p.cur_m3 || 0, p.cur_m4 || 0]
    const v2Series = [...padH, p.v2_m1 || 0, p.v2_m2 || 0, p.v2_m3 || 0, p.v2_m4 || 0]
    const p85Series = [...padH, p.v2_p85_m1 || 0, p.v2_p85_m2 || 0, p.v2_p85_m3 || 0, p.v2_p85_m4 || 0]

    return {
      animation: false,
      color: ['#63a5ff', '#f4b751', '#ef87a1', '#22c9b5', '#a99afc'],
      textStyle: { fontFamily: 'Vazirmatn, Tahoma, sans-serif', color: '#96aab9' },
      grid: { left: 56, right: 18, top: 44, bottom: 56 },
      legend: { top: 0, textStyle: { color: '#8fa8bb' } },
      tooltip: { trigger: 'axis', confine: true, valueFormatter: (v) => (v == null ? '—' : n0(Math.round(v))) },
      xAxis: { type: 'category', data: labels, axisLabel: { color: '#91a6bb', rotate: 28, fontSize: 10 } },
      yAxis: {
        type: 'value',
        min: 0,
        axisLabel: { formatter: (v) => UNITS.format(v), color: '#91a6bb' },
        splitLine: { lineStyle: { color: '#5879902c', type: 'dashed' } },
      },
      series: [
        { name: 'فروش ناخالص واقعی (هیبرید + B2B)', type: 'bar', barMaxWidth: 22, data: [...hist.map((h) => Math.round((h.hyb || 0) + (h.b2b || 0))), ...padF] },
        { name: 'تقاضای واقعی بازسازی‌شده (Semantic)', type: 'line', smooth: true, symbol: 'circle', data: [...hist.map((h) => Math.round(h.true_est || 0)), ...padF] },
        { name: 'پیش‌بینی سیستم فعلی', type: 'line', smooth: false, lineStyle: { type: 'dashed', width: 2 }, data: curSeries },
        { name: 'پیش‌بینی هوشمند V2', type: 'line', smooth: false, lineStyle: { width: 3 }, data: v2Series },
        { name: 'سقف اطمینان P85 (سمانتیک)', type: 'line', smooth: false, lineStyle: { type: 'dotted', width: 2 }, data: p85Series },
      ],
    }
  }, [p, hist, months])

  return <dialog ref={dialog} className="pf-dialog" style={{ width: 'min(1060px, calc(100vw - 24px))' }} onClose={onClose}
    onClick={(e) => { if (e.target === e.currentTarget) e.currentTarget.close() }}>
    <div className="pf-dialog-inner">
      <div className="pf-panel-head">
        <div>
          <small className="pf-muted">کالبدشکافی سمانتیک تقاضای ماهانه · {faDigits(code)} · {p?.brand || '—'}</small>
          <h2>{p?.name || 'کالا'}</h2>
          {p && <p className="pf-muted">{p.category} · موجودی فعلی: {n0(p.total_stock)} عدد · فروش پایه سالانه: {n0(p.annual_base)} عدد</p>}
        </div>
        <button type="button" className="pf-control" onClick={() => dialog.current.close()} aria-label="بستن">×</button>
      </div>

      {!p || state.error ? <LoadState state={state} /> : <>
        <div className="pf-detail-stats">
          <div><small>سیستم فعلی (۴ ماهه)</small><strong>{n0(p.cur_4m)}</strong></div>
          <div style={{ border: '1px solid var(--u-fin)' }}><small>مدل هوشمند V2 (۴ ماهه)</small><strong style={{ color: 'var(--u-fin)' }}>{n0(p.v2_4m)}</strong></div>
          <div><small>اختلاف V2 با فعلی</small><strong style={{ color: p.delta_4m < 0 ? '#22c9b5' : '#f4b751' }}>{p.delta_4m >= 0 ? `+${n0(p.delta_4m)}` : `−${n0(Math.abs(p.delta_4m))}`}</strong></div>
          <div><small>نیاز تولید فعلی vs V2</small><strong>{n0(p.cur_need)} ← {n0(p.v2_need)}</strong></div>
          <div><small>ذخیره ایمنی سمانتیک (سقف ۳۰٪)</small><strong>{n0(p.v2_safety_capped)}</strong></div>
          <div><small>ماه‌های کمبود انبار / ریبانـد (۱۲م)</small><strong>{n0(p.stockout_months_12m)} کمبود / {n0(p.rebound_months_12m)} ریبانـد</strong></div>
        </div>

        <div style={{ border: '1px solid var(--u-border)', borderRadius: 12, padding: 12, background: 'var(--u-surface-2)' }}>
          <h3 style={{ fontSize: '.92rem', marginBottom: 8 }}>روند ۱۸ ماه گذشته (فروش واقعی vs تقاضای بازسازی‌شده) و مقایسه ۴ ماه آینده</h3>
          <ReactECharts option={chartOpt} style={{ height: 270, width: '100%' }} notMerge />
        </div>

        <div>
          <h3 style={{ fontSize: '.92rem', marginBottom: 6 }}>جدول مقایسه ماه‌به‌ماه ({months.map(monthLabel).join(' · ')})</h3>
          <div className="pf-overflow">
            <table className="pf-table" style={{ minWidth: 680 }}>
              <thead>
                <tr>
                  <th>ماه هدف</th>
                  <th>سیستم فعلی</th>
                  <th>مدل هوشمند V2 (جمع)</th>
                  <th>سهم هیبرید V2</th>
                  <th>سهم B2B V2</th>
                  <th>سقف اطمینان P85</th>
                  <th>اختلاف V2 − فعلی</th>
                </tr>
              </thead>
              <tbody>
                {months.map((m, idx) => {
                  const i = idx + 1
                  const cur = p[`cur_m${i}`] || 0
                  const v2 = p[`v2_m${i}`] || 0
                  const diff = Math.round(v2 - cur)
                  return <tr key={m}>
                    <td><b>{monthLabel(m)}</b></td>
                    <td>{n0(cur)}</td>
                    <td><b style={{ color: 'var(--u-fin)' }}>{n0(v2)}</b></td>
                    <td>{n0(p[`v2_hyb_m${i}`] || 0)}</td>
                    <td>{n0(p[`v2_b2b_m${i}`] || 0)}</td>
                    <td className="pf-muted">{n0(p[`v2_p85_m${i}`] || 0)}</td>
                    <td><b style={{ color: diff < 0 ? '#22c9b5' : '#f4b751' }}>{diff >= 0 ? `+${n0(diff)}` : `−${n0(Math.abs(diff))}`}</b></td>
                  </tr>
                })}
              </tbody>
            </table>
          </div>
        </div>

        <div>
          <h3 style={{ fontSize: '.92rem', marginBottom: 6 }}>ردپای سمانتیک ۱۸ ماه اخیر (تشخیص کمبود انبار، ریبانـد، سفارشات SLS3 و تولید)</h3>
          <div className="pf-overflow" style={{ maxHeight: 300, overflowY: 'auto' }}>
            <table className="pf-table" style={{ minWidth: 820 }}>
              <thead>
                <tr>
                  <th>ماه</th>
                  <th>فروش هیبرید</th>
                  <th>فروش B2B</th>
                  <th>برگشتی کل</th>
                  <th>تولید کارخانه</th>
                  <th>موجودی پایان ماه</th>
                  <th>روز موجودی مؤثر</th>
                  <th>سفارش SLS3</th>
                  <th>تقاضای بازسازی</th>
                  <th>وضعیت سمانتیک</th>
                </tr>
              </thead>
              <tbody>
                {[...hist].reverse().map((h) => (
                  <tr key={h.pm} style={h.stk_out ? { background: 'color-mix(in srgb, #ef4444 9%, transparent)' } : (h.reb ? { background: 'color-mix(in srgb, #f4b751 9%, transparent)' } : undefined)}>
                    <td><b>{monthLabel(h.pm)}</b></td>
                    <td>{n0(h.hyb)}</td>
                    <td>{n0(h.b2b)}</td>
                    <td className={h.ret > ((h.hyb + h.b2b) * 0.2) ? 'pf-muted' : undefined} style={h.ret > ((h.hyb + h.b2b) * 0.2) ? { color: '#ef87a1' } : undefined}>{n0(h.ret)}</td>
                    <td>{h.prod > 0 ? <b style={{ color: '#22c9b5' }}>{n0(h.prod)}</b> : <span className="pf-muted">۰</span>}</td>
                    <td>{n0(h.stk)}</td>
                    <td>{faDigits(h.eff_days)} روز</td>
                    <td>{n0(h.ord)}</td>
                    <td><b>{n0(h.true_est)}</b></td>
                    <td>
                      {h.stk_out && <span className="pf-badge" style={{ background: 'color-mix(in srgb, #ef4444 18%, transparent)', color: 'var(--u-bad-t)' }}>کمبود انبار</span>}
                      {h.reb && <span className="pf-badge" style={{ background: 'color-mix(in srgb, #f4b751 20%, transparent)', color: '#f4b751' }}>ریبانـد پس از کمبود</span>}
                      {!h.stk_out && !h.reb && <span className="pf-badge pf-badge-ok">عادی</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </>}
    </div>
  </dialog>
}

function exportComparisonExcel({ rows, months, filename }) {
  const num = (v) => (v == null || !Number.isFinite(Number(v)) ? 0 : Math.round(Number(v)))
  const cols = [
    { label: 'کد کالا', kind: 'text', headSt: 'head' },
    { label: 'نام کالا', kind: 'text', headSt: 'head' },
    { label: 'برند', kind: 'text', headSt: 'head' },
    { label: 'دسته‌بندی', kind: 'text', headSt: 'head' },
    { label: 'موجودی فعلی', kind: 'int', headSt: 'head_mrp' },
    { label: 'فروش پایه سالانه', kind: 'int', headSt: 'head_mrp' },
    { label: 'سیستم فعلی (۴ ماهه)', kind: 'int', headSt: 'head_use' },
    { label: 'مدل هوشمند V2 (۴ ماهه)', kind: 'int', headSt: 'head_buy' },
    { label: 'اختلاف V2 - فعلی', kind: 'int', headSt: 'head_alert' },
    { label: 'نیاز تولید فعلی', kind: 'int', headSt: 'head_use' },
    { label: 'نیاز تولید V2 (با ذخیره سمانتیک)', kind: 'int', headSt: 'head_buy' },
    ...months.map((m) => ({ label: `V2 ${monthLabel(m)}`, kind: 'int', headSt: 'head_buy', bodySt: 'buy_cell' })),
    ...months.map((m) => ({ label: `نیاز خالص V2 ${monthLabel(m)}`, kind: 'int', headSt: 'head_mrp', bodySt: 'buy_cell' })),
    ...months.map((m) => ({ label: `فعلی ${monthLabel(m)}`, kind: 'int', headSt: 'head_use', bodySt: 'use_cell' })),
    { label: 'ماه‌های کمبود انبار (۱۲م)', kind: 'int', headSt: 'head_alert' },
    { label: 'ماه‌های ریبانـد (۱۲م)', kind: 'int', headSt: 'head' },
    { label: 'ماه‌های تحریف برگشتی (۱۲م)', kind: 'int', headSt: 'head' },
  ]
  const data = rows.map((r) => {
    let rem = num(r.total_stock)
    const v2Net = [num(r.v2_m1), num(r.v2_m2), num(r.v2_m3), num(r.v2_m4)].map((d) => {
      const need = Math.max(0, d - rem)
      rem = Math.max(0, rem - d)
      return need
    })
    return [
      String(r.code || ''),
      r.name || '',
      r.brand || '',
      r.category || '',
      num(r.total_stock),
      num(r.annual_base),
      num(r.cur_4m),
      num(r.v2_4m),
      num(r.delta_4m),
      num(r.cur_need),
      num(r.v2_need),
      num(r.v2_m1), num(r.v2_m2), num(r.v2_m3), num(r.v2_m4),
      ...v2Net,
      num(r.cur_m1), num(r.cur_m2), num(r.cur_m3), num(r.cur_m4),
      num(r.stockout_months_12m),
      num(r.rebound_months_12m),
      num(r.return_distorted_12m),
    ]
  })
  const blob = buildWorkbook([tableSheet(cols, data, 'Semantic_V2_vs_Current', { filterRows: data.length, freezeCol: 2 })])
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}

export default function ForecastSemanticV2() {
  const [scope, setScope] = useState('18m')
  const [filter, setFilter] = useState('all')
  const [brand, setBrand] = useState('')
  const [sort, setSort] = useState('v2_4m')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [selectedCode, setSelectedCode] = useState(null)
  const [showScoreboard, setShowScoreboard] = useState(true)
  const [showAzarEval, setShowAzarEval] = useState(true)
  const [exporting, setExporting] = useState(false)
  const size = 25

  useEffect(() => {
    const t = window.setTimeout(() => { setSearch(query.trim()); setOffset(0) }, 220)
    return () => window.clearTimeout(t)
  }, [query])
  useEffect(() => setOffset(0), [scope, filter, brand, sort])

  const state = useApi(`/semantic-v2?${qs({ scope, filter, brand, query: search, sort, offset, limit: size })}`)
  const ov = state.data?.overview
  const months = ov?.months || []
  const stTot = ov?.scope_totals
  const sb = ov?.scoreboard
  const audit = ov?.semantic_audit
  const azarEval = ov?.azar_offers_eval

  const baseAll = (sb?.score_all_12 || []).find((x) => x.model === 'Baseline_MEAN4_Seas')
  const winAll = (sb?.score_all_12 || []).find((x) => x.model === 'V2D_Reconciled') || (sb?.score_all_12 || []).find((x) => x.model === 'V2D_Ensemble')
  const baseLate = (sb?.score_late_6_oos || []).find((x) => x.model === 'Baseline_MEAN4_Seas')
  const winLate = (sb?.score_late_6_oos || []).find((x) => x.model === 'V2D_Reconciled') || (sb?.score_late_6_oos || []).find((x) => x.model === 'V2D_Ensemble')

  const doExport = async () => {
    setExporting(true)
    try {
      const res = await request(`/semantic-v2/export?${qs({ scope, filter, brand, query: search, sort })}`)
      exportComparisonExcel({
        rows: res.rows || [],
        months: res.overview?.months || months,
        filename: `Semantic-V2-${scope}-${filter}.xlsx`,
      })
    } finally {
      setExporting(false)
    }
  }

  return <div className="u-page pf-page" dir="rtl">
    <header className="pf-hero">
      <div>
        <h1>پلتفرم آزمایشی پیش‌بینی ماهانه هوشمند (Semantic V2)</h1>
        <p>
          مقایسهٔ مستقیم <b>مدل ماهانهٔ سمانتیک V2</b> با سیستم فعلی: جداسازی <b>کمبود انبار</b>، <b>ریبانـد پس از تولید</b>، <b>سفارشات معوق SLS3</b>، <b>تعدیل برگشتی‌ها</b> و <b>چرخهٔ خرید B2B</b> — بدون تغییر در آمار رسمی تولید.
        </p>
        {ov && <div className="pf-dates">
          <span><small>مبنای داده</small><b>تا پایان {monthLabel(ov.closed_month)}</b></span>
          <span><small>افق پیش‌بینی</small><b>{months.map(monthLabel).join(' · ')}</b></span>
          <span><small>به‌روزرسانی آزمایشگاه</small><b>{stamp(ov.generated_at)}</b></span>
        </div>}
      </div>
      <div className="pf-segments" aria-label="فیلتر کالاهای فعال">
        <button type="button" aria-pressed={scope === '12m'} onClick={() => setScope('12m')}>تولید ۱۲ ماه اخیر</button>
        <button type="button" aria-pressed={scope === '18m'} onClick={() => setScope('18m')}>تولید ۱۸ ماه اخیر</button>
        <button type="button" aria-pressed={scope === 'all'} onClick={() => setScope('all')}>کل کالاها</button>
      </div>
    </header>

    {!ov && (state.error || state.loading) ? <LoadState state={state} /> : ov && <>
      <div className="pf-metrics">
        <div className="pf-metric pf-fin" style={{ cursor: 'default' }}>
          <span>دقت ماه آینده (m+1) در بک‌تست ۱۲ ماهه</span>
          <strong>{pctStr(winAll?.wape_m1, 2)} <small>خطای WAPE</small></strong>
          <span className="pf-metric-note">در برابر {pctStr(baseAll?.wape_m1, 2)} سیستم فعلی ({faDigits(((winAll?.wape_m1 || 0) - (baseAll?.wape_m1 || 0)).toFixed(2))}٪ بهبود)</span>
        </div>
        <div className="pf-metric pf-blue" style={{ cursor: 'default' }}>
          <span>دقت تجمعی ۴ ماهه (کل افق)</span>
          <strong>{pctStr(winAll?.wape_4m_sum, 2)} <small>خطای ۴ ماهه</small></strong>
          <span className="pf-metric-note">در برابر {pctStr(baseAll?.wape_4m_sum, 2)} سیستم فعلی · بایاس: {pctStr(winAll?.bias_pct, 2)}</span>
        </div>
        <div className="pf-metric" style={{ cursor: 'default' }}>
          <span>دقت ۶ ماه اخیر (Out-of-Sample)</span>
          <strong>{pctStr(winLate?.wape_monthly_avg, 2)} <small>ماهانه</small></strong>
          <span className="pf-metric-note">۴ ماهه: {pctStr(winLate?.wape_4m_sum, 2)} در برابر {pctStr(baseLate?.wape_4m_sum, 2)} فعلی</span>
        </div>
        <div className="pf-metric pf-gold" style={{ cursor: 'default' }}>
          <span>تشخیص تحریف‌های سمانتیک انبار و فروش</span>
          <strong>{pctStr(audit?.stockout_pct, 1)} <small>کمبود مؤثر</small></strong>
          <span className="pf-metric-note">{pctStr(audit?.return_distorted_pct, 1)} برگشتی شدید · {pctStr(audit?.price_hike_pct, 1)} شوک قیمتی</span>
        </div>
      </div>

      {stTot && (
        <section className="pf-panel" style={{ padding: '12px 18px', display: 'flex', flexWrap: 'wrap', gap: 18, justifyContent: 'space-between', alignItems: 'center' }}>
          <div>
            <small className="pf-muted">جمع ۴ ماهه (محدوده انتخابی: {n0(stTot.sku_count)} کالا)</small>
            <div style={{ fontSize: '1rem', marginTop: 2 }}>
              سیستم فعلی: <b>{n0(stTot.cur_4m)}</b> ← مدل هوشمند V2: <b style={{ color: 'var(--u-fin)' }}>{n0(stTot.v2_4m)}</b>{' '}
              <span style={{ color: stTot.delta_4m < 0 ? '#22c9b5' : '#f4b751' }}>
                ({stTot.delta_4m >= 0 ? `+${n0(stTot.delta_4m)}` : `−${n0(Math.abs(stTot.delta_4m))}`})
              </span>
            </div>
          </div>
          <div>
            <small className="pf-muted">نیاز کل تولید (پس از کسر موجودی)</small>
            <div style={{ fontSize: '1rem', marginTop: 2 }}>
              فعلی: <b>{n0(stTot.cur_need)}</b> ← V2 (با سقف ایمنی سمانتیک): <b style={{ color: 'var(--u-fin)' }}>{n0(stTot.v2_need)}</b>
            </div>
          </div>
          <div>
            <small className="pf-muted">کالاهای متأثر از کمبود انبار (۱۲ ماه اخیر)</small>
            <div style={{ fontSize: '1rem', marginTop: 2 }}>
              <b>{n0(stTot.stockout_affected_skus)}</b> <small className="pf-muted">قلم</small>
            </div>
          </div>
        </section>
      )}

      <section className="pf-panel">
        <div className="pf-panel-head">
          <div>
            <h2>جدول امتیاز بک‌تست ۱۲ دورهٔ گذشته (مقایسه مدل‌ها بر پایهٔ ماه)</h2>
            <p>ارزیابی کاملاً Causal روی دوره‌های <b>۱۴۰۴/۰۵ تا ۱۴۰۵/۰۴</b> (خطای کمتر = پیش‌بینی دقیق‌تر؛ ستون Clean فقط روی ماه‌های بدون کمبود انبار)</p>
          </div>
          <button type="button" className="pf-control" onClick={() => setShowScoreboard((v) => !v)}>
            {showScoreboard ? 'بستن جدول بک‌تست' : 'نمایش جدول بک‌تست'}
          </button>
        </div>
        {showScoreboard && (
          <div className="pf-overflow"><table className="pf-table" style={{ minWidth: 920 }}>
            <thead>
              <tr>
                <th>مدل</th>
                <th>خطای ماه ۱ (m+1)</th>
                <th>خطای ماه ۲ (m+2)</th>
                <th>خطای ماه ۳ (m+3)</th>
                <th>خطای ماه ۴ (m+4)</th>
                <th>میانگین ماهانه</th>
                <th>خطای جمع ۴ ماهه</th>
                <th>ماه‌های سالم (Clean)</th>
                <th>بایاس کل</th>
              </tr>
            </thead>
            <tbody>
              {(sb?.score_all_12 || []).map((r) => (
                <tr key={r.model} style={r.model === 'V2D_Reconciled' ? { background: 'color-mix(in srgb, var(--u-fin) 10%, transparent)' } : undefined}>
                  <td><b>{r.model}</b></td>
                  <td><b>{pctStr(r.wape_m1, 2)}</b></td>
                  <td>{pctStr(r.wape_m2, 2)}</td>
                  <td>{pctStr(r.wape_m3, 2)}</td>
                  <td>{pctStr(r.wape_m4, 2)}</td>
                  <td><b>{pctStr(r.wape_monthly_avg, 2)}</b></td>
                  <td><b>{pctStr(r.wape_4m_sum, 2)}</b></td>
                  <td>{pctStr(r.wape_unconstrained, 2)}</td>
                  <td>{pctStr(r.bias_pct, 2)}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </section>

      {azarEval && (
        <section className="pf-panel" style={{ borderColor: 'var(--u-fin)' }}>
          <div className="pf-panel-head">
            <div>
              <h2>ارزیابی پروموشن‌های آذر ۱۴۰۵ در برابر فروش واقعی تا امروز (به‌همراه یادداشت‌های تحلیلی)</h2>
              <p>
                دادهٔ زندهٔ KDB تا <b>{faDigits(azarEval.as_of_pd)}</b> (روز {n0(azarEval.days_elapsed)} از ۳۰ روز آذر) ·
                فروش واقعی کل هیبرید تا امروز: <b>{n0(azarEval.live_gross_total)}</b> عدد ·
                میانگین روزانهٔ دهه اول (۱ تا ۱۰ آذر): <b>{n0(azarEval.daily_pace_1_10)}</b> عدد ← پس از دهم آذر:{' '}
                <b style={{ color: '#f4b751' }}>{n0(azarEval.daily_pace_11_plus)} عدد ({faDigits(azarEval.post_10_drop_pct)}٪)</b>
              </p>
            </div>
            <button type="button" className="pf-control" onClick={() => setShowAzarEval((v) => !v)}>
              {showAzarEval ? 'بستن گزارش آفرهای آذر' : 'نمایش گزارش آفرهای آذر'}
            </button>
          </div>

          {showAzarEval && (
            <div style={{ display: 'grid', gap: 14 }}>
              <div className="pf-overflow"><table className="pf-table" style={{ minWidth: 1020 }}>
                <thead>
                  <tr>
                    <th>دسته ابلاغیه‌ها</th>
                    <th>تعداد کالا</th>
                    <th>آفر جدید / میانگین ۶م</th>
                    <th>واقعی معادل ۳۰ روز</th>
                    <th>مدل فعلی (پایه ← با آفر)</th>
                    <th>مدل V2 (پایه ← با آفر)</th>
                    <th>نتیجه / قضاوت</th>
                  </tr>
                </thead>
                <tbody>
                  {(azarEval.segments || []).map((seg) => (
                    <tr key={seg.label}>
                      <td><b>{seg.label}</b></td>
                      <td>{n0(seg.skus)}</td>
                      <td><b>{pctStr(seg.avg_offer_pct, 1)}</b> <small className="pf-muted">(قبلاً {pctStr(seg.avg_base_promo_pct, 1)})</small></td>
                      <td><b>{n0(seg.prorated_30d)}</b></td>
                      <td>
                        <span>{pctStr(seg.cur_base_wape, 2)} ← <b style={{ color: seg.improved_cur ? '#22c9b5' : '#ef87a1' }}>{pctStr(seg.cur_adj_wape, 2)}</b></span>
                        <small style={{ display: 'block' }} className="pf-muted">بایاس: {faDigits(seg.cur_base_bias)}٪ ← {faDigits(seg.cur_adj_bias)}٪</small>
                      </td>
                      <td>
                        <span>{pctStr(seg.v2_base_wape, 2)} ← <b style={{ color: seg.improved_v2 ? '#22c9b5' : '#ef87a1' }}>{pctStr(seg.v2_adj_wape, 2)}</b></span>
                        <small style={{ display: 'block' }} className="pf-muted">بایاس: {faDigits(seg.v2_base_bias)}٪ ← {faDigits(seg.v2_adj_bias)}٪</small>
                      </td>
                      <td>
                        <span className={seg.improved_cur || seg.improved_v2 ? 'pf-badge pf-badge-ok' : 'pf-badge pf-badge-soon'}>
                          {seg.verdict}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table></div>

              <div className="pf-location-grid">
                <div>
                  <h3 style={{ fontSize: '.92rem', marginBottom: 6 }}>بیشترین جهش تقاضا (آفر جدید بالاتر از ۶ ماه اخیر)</h3>
                  <div className="pf-overflow" style={{ maxHeight: 230, overflowY: 'auto' }}>
                    <table className="pf-table" style={{ minWidth: 420 }}>
                      <thead><tr><th>گروه کالا</th><th>آفر / سابقه</th><th>اثر فعلی</th><th>اثر V2</th><th>موجودی</th></tr></thead>
                      <tbody>
                        {(azarEval.top_lifts || []).map((r) => (
                          <tr key={r.group}>
                            <td><b>{r.group}</b></td>
                            <td>{pctStr(r.offer_pct, 0)} <small className="pf-muted">({pctStr(r.base_promo_pct, 1)})</small></td>
                            <td style={{ color: '#22c9b5' }}>+{n0(r.cur_lift)}</td>
                            <td><b style={{ color: '#22c9b5' }}>+{n0(r.v2_lift)}</b></td>
                            <td>{n0(r.stock)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div>
                  <h3 style={{ fontSize: '.92rem', marginBottom: 6 }}>گروه‌های انقباضی (کاهش تخفیف + تسویه پای بار)</h3>
                  <div className="pf-overflow" style={{ maxHeight: 230, overflowY: 'auto' }}>
                    <table className="pf-table" style={{ minWidth: 420 }}>
                      <thead><tr><th>گروه کالا</th><th>آفر / سابقه</th><th>اثر فعلی</th><th>اثر V2</th><th>موجودی</th></tr></thead>
                      <tbody>
                        {(azarEval.top_tightenings || []).map((r) => (
                          <tr key={r.group}>
                            <td><b>{r.group}</b></td>
                            <td>{pctStr(r.offer_pct, 0)} <small className="pf-muted">({pctStr(r.base_promo_pct, 1)})</small></td>
                            <td style={{ color: '#f4b751' }}>−{n0(Math.abs(r.cur_lift))}</td>
                            <td><b style={{ color: '#f4b751' }}>−{n0(Math.abs(r.v2_lift))}</b></td>
                            <td>{n0(r.stock)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>

              <div style={{ border: '1px solid var(--u-border)', borderRadius: 12, padding: '12px 16px', background: 'var(--u-surface-2)' }}>
                <h3 style={{ fontSize: '.95rem', marginBottom: 8 }}>یادداشت‌های تحلیلی و نکات کلیدی آذر ۱۴۰۵</h3>
                <ul style={{ margin: 0, paddingRight: 18, display: 'grid', gap: 6, fontSize: '.86rem', lineHeight: 1.7 }}>
                  {(azarEval.notes || []).map((note, idx) => <li key={idx}>{faDigits(note)}</li>)}
                </ul>
                {azarEval.stockout_risks?.length > 0 && (
                  <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px dashed var(--u-border)', fontSize: '.82rem' }}>
                    <b>کالاهای کم‌موجودی در معرض کسری به‌خاطر آفر آذر: </b>
                    {azarEval.stockout_risks.map((rk, idx) => (
                      <span key={rk.code} className="pf-badge" style={{ marginLeft: 6, marginTop: 4, background: 'color-mix(in srgb, #ef4444 16%, transparent)', color: 'var(--u-bad-t)' }}>
                        {rk.name} (موجودی: {n0(rk.stock)} / کسری: {n0(rk.gap)})
                        {idx < azarEval.stockout_risks.length - 1 ? '' : ''}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </section>
      )}

      <section className="pf-panel">
        <div className="pf-panel-head">
          <div>
            <h2>مقایسهٔ محصول‌به‌محصول (سیستم فعلی در برابر مدل هوشمند V2)</h2>
            <p>روی هر ردیف کلیک کنید تا نمودار ۱۸ ماه اخیر، <b>تقاضای واقعی بازسازی‌شده</b> و ردپای کمبود انبار / ریبانـد / سفارشات SLS3 را ببینید.</p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <input className="pf-control pf-search" aria-label="جستجوی محصول" placeholder="کد، نام، برند یا گروه" value={query} onChange={(e) => setQuery(e.target.value)} />
            <button type="button" className="pf-control pf-primary" disabled={exporting || !state.data?.total} onClick={doExport}>
              {exporting ? 'در حال ساخت اکسل…' : 'خروجی اکسل مقایسه (Excel)'}
            </button>
          </div>
        </div>

        <div className="pf-market-controls" style={{ flexWrap: 'wrap', gap: 10 }}>
          <div className="pf-segments" aria-label="فیلتر تفاوت">
            {Object.entries(FILTERS).map(([k, label]) => (
              <button key={k} type="button" aria-pressed={filter === k} onClick={() => setFilter(k)}>{label}</button>
            ))}
          </div>
          <select className="pf-control" aria-label="فیلتر برند" value={brand} onChange={(e) => setBrand(e.target.value)}>
            <option value="">همه برندها</option>
            {(state.data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
          </select>
          <select className="pf-control" aria-label="مرتب‌سازی" value={sort} onChange={(e) => setSort(e.target.value)}>
            {Object.entries(SORTS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </div>

        {!state.data?.rows?.length || state.error ? <LoadState state={state} /> : <>
          <div className="pf-overflow"><table className="pf-table" style={{ minWidth: 1220 }}>
            <thead>
              <tr>
                <th>کد و نام کالا</th>
                <th>سیستم فعلی (۴م)</th>
                <th>مدل هوشمند V2 (۴م)</th>
                {months.map((m) => <th key={m}>{monthName(m)} (V2)</th>)}
                <th>اختلاف (V2 − فعلی)</th>
                <th>شاخص سمانتیک (۱۲م)</th>
              </tr>
            </thead>
            <tbody>
              {state.data.rows.map((r) => (
                <tr key={r.code} onClick={() => setSelectedCode(r.code)} style={{ cursor: 'pointer' }}>
                  <td>
                    <button className="pf-product" type="button" onClick={(e) => { e.stopPropagation(); setSelectedCode(r.code) }}>
                      <b>{r.name || faDigits(r.code)}</b>
                      <small>
                        {faDigits(r.code)} · {r.brand || '—'} · موجودی: {n0(r.total_stock)}
                        {r.azar_offer_pct != null && ` · آفر آذر: ${faDigits(r.azar_offer_pct)}٪`}
                        {r.azar_live_gross > 0 && ` · فروش آذر تا امروز: ${n0(r.azar_live_gross)}`}
                      </small>
                    </button>
                  </td>
                  <td>{n0(r.cur_4m)}</td>
                  <td><b style={{ color: 'var(--u-fin)' }}>{n0(r.v2_4m)}</b></td>
                  <td>{n0(r.v2_m1)}</td>
                  <td>{n0(r.v2_m2)}</td>
                  <td>{n0(r.v2_m3)}</td>
                  <td>{n0(r.v2_m4)}</td>
                  <td>
                    <b style={{ color: r.delta_4m < 0 ? '#22c9b5' : '#f4b751' }}>
                      {r.delta_4m >= 0 ? `+${n0(r.delta_4m)}` : `−${n0(Math.abs(r.delta_4m))}`}
                    </b>
                    {r.delta_pct != null && <small style={{ display: 'block' }} className="pf-muted">{faDigits(r.delta_pct)}٪</small>}
                  </td>
                  <td>
                    {r.stockout_months_12m > 0
                      ? <span className="pf-badge" style={{ background: 'color-mix(in srgb, #ef4444 18%, transparent)', color: 'var(--u-bad-t)' }}>{n0(r.stockout_months_12m)} کمبود</span>
                      : <span className="pf-badge pf-badge-ok">بدون کمبود</span>}
                    {r.rebound_months_12m > 0 && <span className="pf-badge" style={{ marginRight: 4, background: 'color-mix(in srgb, #f4b751 18%, transparent)', color: '#f4b751' }}>{n0(r.rebound_months_12m)} ریبانـد</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
          <Pager offset={offset} total={state.data.total} size={size} setOffset={setOffset} />
        </>}
      </section>
    </>}

    {selectedCode && <SemanticProductDialog code={selectedCode} onClose={() => setSelectedCode(null)} />}
  </div>
}
