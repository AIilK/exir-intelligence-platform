import { useEffect, useMemo, useRef, useState } from 'react'
import ReactECharts from 'echarts-for-react'
import { buildXlsx } from '@sales/xlsx.js'
import { faDigits, monthName, n0, qs } from '../data.js'
import './productionForecast.css'

const API = '/api/v1/forecast'
const CHANNELS = { total: 'مجموع (هیبرید + B2B)', hybrid: 'هیبرید', b2b: 'B2B' }
const COLORS = ['#22c9b5', '#63a5ff', '#f4b751', '#ef87a1', '#a99afc', '#52aabd', '#8dd17e', '#ff9f68', '#c78cff', '#91a6bb']
const UNITS = new Intl.NumberFormat('fa-IR', { notation: 'compact', maximumFractionDigits: 1 })
const monthLabel = (m) => `${monthName(m)} ${faDigits(m.slice(0, 4))}`
const pct = (x, digits = 1) => (x == null || !Number.isFinite(Number(x))) ? '—' : `${faDigits((Number(x) * 100).toFixed(digits))}٪`
const stamp = (s) => {
  const date = new Date(s || '')
  if (!Number.isFinite(date.getTime())) return '—'
  return new Intl.DateTimeFormat('fa-IR', { timeZone: 'Asia/Tehran', dateStyle: 'medium', ...(s.includes('T') ? { timeStyle: 'short' } : {}) }).format(date)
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

function LeaderboardChart({ models }) {
  const ordered = [...models].reverse()
  const option = useMemo(() => ({
    animation: false,
    color: ['#22c9b5', '#63a5ff', '#f4b751'],
    textStyle: { fontFamily: 'Vazirmatn, Tahoma, sans-serif', color: '#96aab9' },
    grid: { left: 165, right: 24, top: 36, bottom: 26 },
    legend: { top: 0, textStyle: { color: '#8fa8bb' } },
    tooltip: { trigger: 'axis', confine: true, valueFormatter: (v) => `${faDigits(Number(v).toFixed(1))}٪` },
    xAxis: { type: 'value', min: 0, axisLabel: { formatter: (v) => `${faDigits(v)}٪`, color: '#91a6bb' }, splitLine: { lineStyle: { color: '#5879902c', type: 'dashed' } } },
    yAxis: { type: 'category', data: ordered.map((m) => `#${faDigits(m.rank)} ${m.short_label}`), axisTick: { show: false }, axisLabel: { color: '#91a6bb' } },
    series: [
      { name: 'خطای ترکیبی ۳ماهه (WAPE)', type: 'bar', data: ordered.map((m) => Number((m.combined_3m_wape * 100).toFixed(2))) },
      { name: 'خطای هیبرید ۳ماهه', type: 'bar', data: ordered.map((m) => Number((m.hybrid_3m_wape * 100).toFixed(2))) },
      { name: 'خطای B2B ۳ماهه', type: 'bar', data: ordered.map((m) => Number((m.b2b_3m_wape * 100).toFixed(2))) },
    ],
  }), [models])
  return <ReactECharts option={option} style={{ height: 340, width: '100%' }} notMerge />
}

function ProductModelsDialog({ code, onClose }) {
  const dialog = useRef(null)
  const [channel, setChannel] = useState('total')
  const state = useApi(code ? `/top-models/products/${encodeURIComponent(code)}` : null)
  useEffect(() => {
    const node = dialog.current
    if (code && node && !node.open) node.showModal()
  }, [code])

  const row = state.data?.product
  const months = state.data?.months || []
  const models = state.data?.models || []

  const chartOpt = useMemo(() => ({
    animation: false,
    color: COLORS,
    textStyle: { fontFamily: 'Vazirmatn, Tahoma, sans-serif', color: '#96aab9' },
    grid: { left: 52, right: 18, top: 44, bottom: 32 },
    legend: { type: 'scroll', top: 0, textStyle: { color: '#8fa8bb' }, pageTextStyle: { color: '#8fa8bb' } },
    tooltip: { trigger: 'axis', confine: true, valueFormatter: (v) => n0(v) },
    xAxis: { type: 'category', data: months.map(monthLabel), axisLabel: { color: '#91a6bb' } },
    yAxis: { type: 'value', min: 0, axisLabel: { formatter: (v) => UNITS.format(v), color: '#91a6bb' }, splitLine: { lineStyle: { color: '#5879902c', type: 'dashed' } } },
    series: models.map((m) => ({
      name: `#${faDigits(m.rank)} ${m.short_label}`,
      type: 'line',
      smooth: false,
      symbolSize: 6,
      lineStyle: { width: m.rank <= 3 ? 3 : 1.7 },
      data: m[channel] || [],
    })),
  }), [models, months, channel])

  return <dialog ref={dialog} className="pf-dialog" style={{ width: 'min(960px, calc(100vw - 26px))' }} onClose={onClose}
    onClick={(e) => { if (e.target === e.currentTarget) e.currentTarget.close() }}>
    <div className="pf-dialog-inner">
      <div className="pf-panel-head">
        <div>
          <small className="pf-muted">مقایسه ۱۰ مدل برتر برای کالا · {faDigits(code)}</small>
          <h2>{row?.name || 'کالا'}</h2>
          {row && <p className="pf-muted">{row.brand || '—'} {row.category && `· ${row.category}`} · موجودی فعلی: {n0(row.stock)} · پایهٔ سالانه: {n0(row.annual_base)}</p>}
        </div>
        <button type="button" className="pf-control" onClick={() => dialog.current.close()} aria-label="بستن">×</button>
      </div>
      {!row || state.error ? <LoadState state={state} /> : <>
        <div className="pf-market-controls">
          <span className="pf-muted">نمایش کانال:</span>
          <div className="pf-segments">
            {Object.entries(CHANNELS).map(([k, label]) => (
              <button key={k} type="button" aria-pressed={channel === k} onClick={() => setChannel(k)}>{label}</button>
            ))}
          </div>
        </div>
        <ReactECharts option={chartOpt} style={{ height: 265, width: '100%' }} notMerge />
        <div className="pf-overflow"><table className="pf-table">
          <thead>
            <tr>
              <th>رتبه و مدل</th>
              <th>خطای ۳ماهه</th>
              {months.map((m) => <th key={m}>{monthLabel(m)}</th>)}
              <th>جمع ۴ماهه ({CHANNELS[channel].split(' ')[0]})</th>
            </tr>
          </thead>
          <tbody>{models.map((m) => {
            const arr = m[channel] || []
            const tot = arr.reduce((a, b) => a + (Number(b) || 0), 0)
            return <tr key={m.id}>
              <td>
                <b>#{faDigits(m.rank)} {m.short_label}</b>
                {m.is_live_champion && <> <span className="pf-badge pf-badge-ok">مدل فعال فعلی</span></>}
                <small>{m.name_fa}</small>
              </td>
              <td>{pct(m.combined_3m_wape)}</td>
              {months.map((mo, idx) => <td key={mo}>{n0(arr[idx] || 0)}</td>)}
              <td><b>{n0(tot)}</b></td>
            </tr>
          })}</tbody>
        </table></div>
      </>}
    </div>
  </dialog>
}

export default function ForecastTopModels() {
  const [channel, setChannel] = useState('total')
  const [period, setPeriod] = useState('4m')
  const [sortBy, setSortBy] = useState('')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [selectedCode, setSelectedCode] = useState(null)
  const [exporting, setExporting] = useState(false)
  const [exportErr, setExportErr] = useState('')
  const size = 25

  useEffect(() => {
    const t = window.setTimeout(() => { setSearch(query.trim()); setOffset(0) }, 220)
    return () => window.clearTimeout(t)
  }, [query])
  useEffect(() => setOffset(0), [channel, period, sortBy])

  const metaState = useApi('/top-models')
  const prodState = useApi(
    metaState.data ? `/top-models/products?${qs({ channel, period, sort_by: sortBy, query: search, offset, limit: size })}` : null
  )

  const meta = metaState.data
  const models = meta?.models || []
  const months = meta?.months || []
  const periodOptions = [
    ['4m', 'جمع ۴ ماهه'],
    ['3m', 'جمع ۳ ماهه'],
    ...months.map((m) => [m, monthLabel(m)]),
  ]

  const exportExcel = async () => {
    setExporting(true)
    setExportErr('')
    try {
      const res = await request(`/top-models/products/export?${qs({ channel, period, sort_by: sortBy, query: search })}`)
      const colsMeta = res.models || []
      const num = (v) => (v == null || !Number.isFinite(Number(v)) ? 0 : Math.round(Number(v)))
      const cols = [
        ['کد کالا', 'text', (r) => String(r.code || '')],
        ['نام کالا', 'text', (r) => r.name || ''],
        ['برند', 'text', (r) => r.brand || ''],
        ['دسته‌بندی', 'text', (r) => r.category || ''],
        ['کلاس هیبرید', 'text', (r) => r.hybrid_class || '—'],
        ['کلاس B2B', 'text', (r) => r.b2b_class || '—'],
        ['موجودی کل', 'int', (r) => num(r.stock)],
        ['پایهٔ فروش سالانه', 'int', (r) => num(r.annual_base)],
        ...colsMeta.map((m) => [`#${m.rank} ${m.short_label}`, 'int', (r) => num(r.values?.[m.id])]),
        ['اختلاف بیشینه و کمینه (٪)', 'int', (r) => num(r.spread_pct)],
      ]
      const data = (res.rows || []).map((r) => cols.map(([, , fn]) => fn(r)))
      const totalRow = cols.map(([, kind], i) => {
        if (i === 0) return 'جمع'
        if (kind !== 'int' || i === cols.length - 1) return null
        return data.reduce((s, row) => s + (row[i] || 0), 0)
      })
      const blob = buildXlsx(cols.map(([label, kind]) => ({ label, kind })), [...data, totalRow], 'Top10Models', { filterRows: data.length, freezeCol: 2 })
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = `top10-models-${channel}-${period}.xlsx`
      a.click()
      window.setTimeout(() => URL.revokeObjectURL(a.href), 2000)
    } catch (err) {
      setExportErr(err.message || 'ساخت فایل اکسل انجام نشد.')
    } finally {
      setExporting(false)
    }
  }

  return <div className="u-page pf-page" dir="rtl">
    <header className="pf-hero">
      <div>
        <h1>مقایسه ۱۰ مدل برتر پیش‌بینی</h1>
        <p>رتبه‌بندی ۱۰ مدل برتر بر پایهٔ آزمون پیش‌بینی کور (Held-out Backtest) و نمایش خروجی پیش‌بینی هر مدل برای تک‌تک کالاها</p>
        {meta && <div className="pf-dates">
          <span><small>آخرین ماه کامل فروش</small><b>{monthLabel(meta.closed_month)}</b></span>
          <span><small>افق پیش‌بینی</small><b>{monthLabel(months[0])} تا {monthLabel(months.at(-1))}</b></span>
          <span><small>تعداد کالاهای مقایسه‌شده</small><b>{n0(meta.sku_count)} کالا</b></span>
          <span><small>زمان تولید</small><b>{stamp(meta.generated_at)}</b></span>
        </div>}
      </div>
    </header>

    {!meta || metaState.error ? <LoadState state={metaState} /> : <>
      <section className="pf-panel">
        <div className="pf-panel-head">
          <div>
            <h2>جدول رتبه‌بندی ۱۰ مدل برتر (کمترین خطا = بهترین رتبه)</h2>
            <p>رتبه بر اساس خطای سه‌ماههٔ کل تقاضای هر کالا (WAPE ترکیبی هیبرید + B2B) در بازهٔ آزمون نگهداری‌شده تعیین شده است. روی هر مدل کلیک کنید تا جدول کالاها بر اساس آن مرتب شود.</p>
          </div>
        </div>
        <LeaderboardChart models={models} />
        <div className="pf-overflow"><table className="pf-table">
          <thead>
            <tr>
              <th>رتبه</th>
              <th>نام مدل</th>
              <th>خطای کل ۳ماهه (WAPE)</th>
              <th>خطای با تلورانس (tolWAPE)</th>
              <th>خطای هیبرید ۳ماهه</th>
              <th>خطای B2B ۳ماهه</th>
              <th>خطای ماهانه (1m)</th>
              <th>سوگیری (Bias)</th>
              <th>جمع پیش‌بینی ۴ماهه</th>
            </tr>
          </thead>
          <tbody>{models.map((m) => <tr key={m.id} onClick={() => setSortBy(m.id)} style={{ cursor: 'pointer', ...(sortBy === m.id ? { background: 'color-mix(in srgb, var(--u-fin) 10%, var(--u-surface))' } : {}) }}>
            <td><b>#{faDigits(m.rank)}</b></td>
            <td>
              <b>{m.short_label}</b>{' '}
              {m.is_live_champion && <span className="pf-badge pf-badge-ok">مدل فعال سایت</span>}
              <small>{m.name_fa} · {m.description}</small>
            </td>
            <td><b>{pct(m.combined_3m_wape, 2)}</b></td>
            <td>{pct(m.combined_3m_tol_wape, 2)}</td>
            <td>{pct(m.hybrid_3m_wape, 2)}</td>
            <td>{pct(m.b2b_3m_wape, 2)}</td>
            <td>{pct(m.combined_1m_wape, 2)}</td>
            <td>{`${m.combined_bias >= 0 ? '+' : ''}${faDigits((m.combined_bias * 100).toFixed(1))}٪`}</td>
            <td><b>{n0(m.total_4m_demand)}</b><small>هیبرید {n0(m.total_4m_hybrid)} · B2B {n0(m.total_4m_b2b)}</small></td>
          </tr>)}</tbody>
        </table></div>
      </section>

      <section className="pf-panel">
        <div className="pf-panel-head">
          <div>
            <h2>پیش‌بینی تک‌تک کالاها به تفکیک هر ۱۰ مدل</h2>
            <p>برای مشاهدهٔ نمودار ماهانه و جزئیات کامل هر ۱۰ مدل، روی ردیف هر کالا کلیک کنید.</p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <input className="pf-control pf-search" aria-label="جستجوی کالا" placeholder="نام کالا، کد یا برند" value={query} onChange={(e) => setQuery(e.target.value)} />
            <button type="button" className="pf-control" disabled={exporting || !prodState.data?.total} onClick={exportExcel}>
              {exporting ? 'در حال ساخت اکسل…' : 'خروجی اکسل ۱۰ مدل'}
            </button>
          </div>
        </div>

        {exportErr && <div className="pf-state pf-error" role="alert">{exportErr}</div>}

        <div className="pf-market-controls">
          <div className="pf-segments" aria-label="انتخاب کانال">
            {Object.entries(CHANNELS).map(([k, label]) => (
              <button key={k} type="button" aria-pressed={channel === k} onClick={() => setChannel(k)}>{label}</button>
            ))}
          </div>
          <div className="pf-segments" aria-label="انتخاب بازه">
            {periodOptions.map(([k, label]) => (
              <button key={k} type="button" aria-pressed={period === k} onClick={() => setPeriod(k)}>{label}</button>
            ))}
          </div>
          <label>مرتب‌سازی
            <select className="pf-control" value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
              <option value="">مدل اول (#1)</option>
              {models.map((m) => <option key={m.id} value={m.id}>#{faDigits(m.rank)} {m.short_label}</option>)}
              <option value="spread">بیشترین اختلاف بین مدل‌ها</option>
            </select>
          </label>
        </div>

        {!prodState.data?.rows?.length || prodState.error ? <LoadState state={prodState} /> : <>
          <div className="pf-overflow"><table className="pf-table" style={{ minWidth: 1180 }}>
            <thead>
              <tr>
                <th>کالا و کد</th>
                <th>موجودی</th>
                <th>پایهٔ سالانه</th>
                {models.map((m) => (
                  <th key={m.id} title={m.name_fa}>
                    #{faDigits(m.rank)} {m.short_label}
                  </th>
                ))}
                <th>اختلاف مدل‌ها</th>
              </tr>
            </thead>
            <tbody>{prodState.data.rows.map((r) => <tr key={r.code} onClick={() => setSelectedCode(r.code)} style={{ cursor: 'pointer' }}>
              <td>
                <button className="pf-product" type="button" onClick={(e) => { e.stopPropagation(); setSelectedCode(r.code) }}>
                  <b>{r.name || faDigits(r.code)}</b>
                  <small>{faDigits(r.code)} {r.brand && `· ${r.brand}`} · کلاس {r.hybrid_class}/{r.b2b_class}</small>
                </button>
              </td>
              <td>{n0(r.stock)}</td>
              <td>{n0(r.annual_base)}</td>
              {models.map((m) => (
                <td key={m.id} style={m.rank === 1 ? { fontWeight: 750, color: 'var(--u-fin)' } : undefined}>
                  {n0(r.values?.[m.id] ?? 0)}
                </td>
              ))}
              <td>
                <span className={r.spread_pct >= 50 ? 'pf-badge pf-badge-soon' : 'pf-badge'}>
                  {faDigits(String(r.spread_pct ?? 0))}٪
                </span>
              </td>
            </tr>)}</tbody>
          </table></div>
          <Pager offset={offset} total={prodState.data.total} size={size} setOffset={setOffset} />
        </>}
      </section>
      {selectedCode && <ProductModelsDialog key={selectedCode} code={selectedCode} onClose={() => setSelectedCode(null)} />}
    </>}
  </div>
}
