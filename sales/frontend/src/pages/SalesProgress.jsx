import { useEffect, useMemo, useState } from 'react'
import { useApp, fetchJson, fmtInt, fmtMoney, fmtPct, fmtCompact, UNITS, faDigits, isNum } from '../lib.jsx'
import { Card, ErrorBox, Loading, MultiSelect, Tabs } from '../components/ui.jsx'
import { Chart, baseOption } from '../components/Chart.jsx'
import { PageHead } from '../components/Layout.jsx'

const MONTHS = [
  { mm: '01', name: 'فروردین' },
  { mm: '02', name: 'اردیبهشت' },
  { mm: '03', name: 'خرداد' },
  { mm: '04', name: 'تیر' },
  { mm: '05', name: 'مرداد' },
  { mm: '06', name: 'شهریور' },
  { mm: '07', name: 'مهر' },
  { mm: '08', name: 'آبان' },
  { mm: '09', name: 'آذر' },
  { mm: '10', name: 'دی' },
  { mm: '11', name: 'بهمن' },
  { mm: '12', name: 'اسفند' },
]

const METRIC_TABS = [
  { value: 'rial', label: 'فروش خالص (ریالی)' },
  { value: 'gross', label: 'فروش ناخالص (ریالی)' },
  { value: 'qty', label: 'فروش تعدادی' },
]

const SCOPE_TABS = [
  { value: 'all', label: 'کل' },
  { value: 'unit', label: 'واحد' },
  { value: 'brand', label: 'برند' },
  { value: 'branch', label: 'شهر / شعبه' },
]

function GrowthBadge({ value }) {
  if (!isNum(value)) return <span className="muted">—</span>
  const pctText = fmtPct(Math.abs(value), 1)
  const up = value >= 0
  return (
    <span className={`pill ${up ? 'st-green' : 'st-red'}`}>
      {up ? '▲' : '▼'} {pctText}
    </span>
  )
}

/**
 * نمودارهای پیشرفت فروش: مقایسه چندساله، ماه‌به‌ماه، با فیلتر کل، واحد، برند و شهر/شعبه (ریالی و تعدادی).
 * compact=true برای نمایش فشرده در پایین نمای مدیریتی.
 */
export default function SalesProgress({ compact = false }) {
  const { unit, vat, version, rkVersion } = useApp()
  const [years, setYears] = useState([])
  const [months, setMonths] = useState([])
  const [metric, setMetric] = useState('rial')
  const [scope, setScope] = useState('all')
  const [chartType, setChartType] = useState('bar') // bar | line
  const [units, setUnits] = useState([])
  const [brands, setBrands] = useState([])
  const [branches, setBranches] = useState([])
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const [warmTick, setWarmTick] = useState(0)

  const query = useMemo(() => {
    const p = new URLSearchParams()
    p.set('metric', metric)
    p.set('vat', vat ? '1' : '0')
    years.forEach((y) => p.append('year', y))
    months.forEach((m) => p.append('month', m))
    units.forEach((u) => p.append('unit', u))
    brands.forEach((b) => p.append('brand', b))
    branches.forEach((b) => p.append('branch', b))
    return p.toString()
  }, [metric, vat, years, months, units, brands, branches])

  useEffect(() => {
    let alive = true
    setLoading(true)
    setError(null)
    fetchJson(`/api/sales-progress?${query}`)
      .then((res) => {
        if (!alive) return
        setData(res)
      })
      .catch((e) => {
        if (alive) setError(e.message || 'خطا در دریافت داده‌های پیشرفت فروش')
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => { alive = false }
  }, [query, version, rkVersion, warmTick])

  useEffect(() => {
    if (!data?.warming_rahkaran) return
    const id = setTimeout(() => setWarmTick((t) => t + 1), 4000)
    return () => clearTimeout(id)
  }, [data?.warming_rahkaran, warmTick])

  const isQty = metric === 'qty'
  const fmtVal = (v) => (isQty ? fmtInt(v) : fmtMoney(v, unit))
  const unitLabel = isQty ? 'عدد' : UNITS[unit]?.label || 'میلیون تومان'

  const toggleYear = (y) => {
    setYears((prev) => {
      const base = prev.length ? prev : (data?.selected_years || [])
      if (base.includes(y)) return base.length > 1 ? base.filter((x) => x !== y) : base
      return [...base, y].sort()
    })
  }
  const toggleMonth = (mm) => {
    setMonths((prev) => (prev.includes(mm) ? prev.filter((x) => x !== mm) : [...prev, mm].sort()))
  }
  const toggleItem = (setter, key) => {
    setter((prev) => (prev.includes(key) ? prev.filter((x) => x !== key) : [...prev, key]))
  }
  const clearFilters = () => {
    setMonths([])
    setUnits([])
    setBrands([])
    setBranches([])
    setScope('all')
  }
  const hasFilters = months.length > 0 || units.length > 0 || brands.length > 0 || branches.length > 0

  const activeYears = data?.selected_years || years
  const prevYear = activeYears.length >= 2 ? activeYears[activeYears.length - 2] : null
  const curYear = activeYears.length >= 1 ? activeYears[activeYears.length - 1] : null

  const branchOptions = useMemo(() => {
    const opts = data?.options?.branches || []
    if (!units.length) return opts
    return opts.filter((o) => units.includes(o.unit))
  }, [data, units])

  const breakdownRows = useMemo(() => {
    if (!data?.breakdowns) return []
    if (scope === 'unit') return data.breakdowns.by_unit || []
    if (scope === 'brand') return data.breakdowns.by_brand || []
    if (scope === 'branch') return data.breakdowns.by_branch || []
    return data.breakdowns.by_unit || []
  }, [data, scope])

  const activeSelectionSet = useMemo(() => {
    if (scope === 'unit') return new Set(units)
    if (scope === 'brand') return new Set(brands)
    if (scope === 'branch') return new Set(branches)
    return new Set()
  }, [scope, units, brands, branches])

  const onBreakdownClick = (key) => {
    if (scope === 'unit') toggleItem(setUnits, key)
    else if (scope === 'brand') toggleItem(setBrands, key)
    else if (scope === 'branch') toggleItem(setBranches, key)
    else {
      setScope('unit')
      toggleItem(setUnits, key)
    }
  }

  return (
    <div>
      {!compact && (
        <PageHead
          title="نمودار پیشرفت فروش"
          desc="مقایسه روند رشد ماه‌به‌ماه سال‌ها با فیلتر کل، واحد (هیبرید، B2B، زنجیره‌ای، آنلاین، صادرات)، برند و شهر / شعبه"
        />
      )}

      {/* نوار کنترل و فیلترها */}
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="plan-bar" style={{ marginBottom: 10 }}>
          <div>
            <div className="muted small" style={{ marginBottom: 4 }}>مقایسه سال‌ها</div>
            <div className="chips" style={{ marginTop: 0 }}>
              {(data?.available_years || []).map((y) => (
                <button
                  key={y}
                  type="button"
                  className={`chip ${activeYears.includes(y) ? 'on' : ''}`}
                  style={{ cursor: 'pointer' }}
                  onClick={() => toggleYear(y)}
                >
                  {faDigits(y)}
                </button>
              ))}
            </div>
          </div>

          <div>
            <div className="muted small" style={{ marginBottom: 4 }}>مبنای محاسبه</div>
            <Tabs tabs={METRIC_TABS} value={metric} onChange={setMetric} />
          </div>

          <div>
            <div className="muted small" style={{ marginBottom: 4 }}>تفکیک</div>
            <Tabs tabs={SCOPE_TABS} value={scope} onChange={(v) => { setScope(v); if (v === 'all') { setUnits([]); setBrands([]); setBranches([]) } }} />
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <MultiSelect
              label="واحد"
              value={units}
              onChange={(v) => { setUnits(v); if (v.length && scope === 'all') setScope('unit') }}
              options={data?.options?.units || []}
            />
            <MultiSelect
              label="برند"
              value={brands}
              onChange={(v) => { setBrands(v); if (v.length && scope === 'all') setScope('brand') }}
              options={data?.options?.brands || []}
            />
            <MultiSelect
              label="شهر / شعبه"
              value={branches}
              onChange={(v) => { setBranches(v); if (v.length && scope === 'all') setScope('branch') }}
              options={branchOptions}
            />
            {hasFilters && (
              <button type="button" className="btn ghost sm" onClick={clearFilters}>
                پاک کردن فیلترها
              </button>
            )}
          </div>
        </div>

        {/* فیلتر ماه به ماه */}
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', borderTop: '1px solid var(--border)', paddingTop: 10 }}>
          <span className="muted small" style={{ marginLeft: 4 }}>ماه به ماه:</span>
          <button
            type="button"
            className={`chip ${months.length === 0 ? 'on' : ''}`}
            style={{ cursor: 'pointer' }}
            onClick={() => setMonths([])}
          >
            همه ماه‌ها
          </button>
          {MONTHS.map((m) => (
            <button
              key={m.mm}
              type="button"
              className={`chip ${months.includes(m.mm) ? 'on' : ''}`}
              style={{ cursor: 'pointer' }}
              onClick={() => toggleMonth(m.mm)}
            >
              {m.name}
            </button>
          ))}
          {data?.warming_rahkaran && (
            <span className="pill st-blue" style={{ marginRight: 'auto' }}>
              در حال تکمیل داده‌های B2B و صادرات…
            </span>
          )}
        </div>
      </div>

      {error && <ErrorBox error={error} />}
      {!data && loading && <Loading />}

      {data && (
        <>
          {/* کارت‌های خلاصه سال‌ها و رشد */}
          <div className="kpis" style={{ marginBottom: 14 }}>
            {activeYears.map((y) => {
              const total = data.totals?.[y] ?? 0
              const comp = data.comparable_totals?.[y] ?? 0
              const c = isQty ? { value: fmtInt(total), unit: 'عدد' } : fmtCompact(total)
              return (
                <div key={y} className="kpi">
                  <div className="kpi-label">جمع سال {faDigits(y)}</div>
                  <div className="kpi-value">
                    {c.value}
                    <span className="kpi-unit">{c.unit}</span>
                  </div>
                  {prevYear && curYear && data.comparable_months?.length > 0 && data.comparable_months.length < 12 && (
                    <div className="kpi-sub">
                      در {fmtInt(data.comparable_months.length)} ماه هم‌وزن: {fmtVal(comp)} {unitLabel}
                    </div>
                  )}
                </div>
              )
            })}

            {prevYear && curYear && (
              <div className={`kpi ${isNum(data.yoy_growth) ? (data.yoy_growth >= 0 ? 'st-green' : 'st-red') : ''}`}>
                <div className="kpi-label">
                  رشد {faDigits(curYear)} نسبت به {faDigits(prevYear)}
                </div>
                <div className="kpi-value">
                  {isNum(data.yoy_growth) ? `${data.yoy_growth >= 0 ? '+' : '−'}${fmtPct(Math.abs(data.yoy_growth), 1)}` : '—'}
                </div>
                <div className="kpi-sub">
                  {data.comparable_months?.length
                    ? `مقایسه هم‌وزن ${fmtInt(data.comparable_months.length)} ماه دارای فروش در ${faDigits(curYear)}`
                    : 'بدون داده هم‌وزن'}
                </div>
              </div>
            )}
          </div>

          {/* جدول تفکیک انتخابی (واحد / برند / شهر-شعبه) */}
          {(scope !== 'all' || !compact) && breakdownRows.length > 0 && (
            <Card
              title={
                scope === 'brand'
                  ? 'عملکرد به تفکیک برند'
                  : scope === 'branch'
                    ? 'عملکرد به تفکیک شهر / شعبه'
                    : 'عملکرد به تفکیک واحدهای فروش'
              }
              subtitle={`برای فیلتر کردن نمودار، روی هر ردیف کلیک کنید · مبالغ به ${unitLabel}`}
              className="span2"
              actions={
                activeSelectionSet.size > 0 && (
                  <button
                    type="button"
                    className="btn ghost sm"
                    onClick={() => {
                      if (scope === 'unit') setUnits([])
                      else if (scope === 'brand') setBrands([])
                      else if (scope === 'branch') setBranches([])
                    }}
                  >
                    نمایش همه
                  </button>
                )
              }
            >
              <div className="table-scroll" style={{ maxHeight: compact ? 250 : 360 }}>
                <table className="dense">
                  <thead>
                    <tr>
                      <th>نام</th>
                      {activeYears.map((y) => (
                        <th key={y} className="num">سال {faDigits(y)}</th>
                      ))}
                      {prevYear && curYear && <th className="num">رشد هم‌وزن</th>}
                      <th className="num">سهم</th>
                    </tr>
                  </thead>
                  <tbody>
                    {breakdownRows.slice(0, compact ? 10 : 30).map((r) => {
                      const active = activeSelectionSet.has(r.key)
                      return (
                        <tr
                          key={r.key}
                          className={`clickable${active ? ' active-row' : ''}`}
                          onClick={() => onBreakdownClick(r.key)}
                        >
                          <td>{r.label}</td>
                          {activeYears.map((y) => (
                            <td key={y} className="num">{fmtVal(r.values?.[y] ?? 0)}</td>
                          ))}
                          {prevYear && curYear && (
                            <td className="num"><GrowthBadge value={r.yoy} /></td>
                          )}
                          <td className="num">{isNum(r.share) ? fmtPct(r.share, 1) : '—'}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {/* نمودار روند پایین بخش */}
          <Card
            title="نمودار روند پیشرفت فروش (ماه به ماه)"
            subtitle={`واحد: ${unitLabel}${months.length ? ` · ${fmtInt(months.length)} ماه انتخاب‌شده` : ' · ۱۲ ماه سال'}`}
            actions={
              <Tabs
                tabs={[
                  { value: 'bar', label: 'ستونی' },
                  { value: 'line', label: 'خطی' },
                ]}
                value={chartType}
                onChange={setChartType}
              />
            }
          >
            <Chart
              height={compact ? 310 : 390}
              onClick={(p) => {
                const row = data.months?.[p.dataIndex]
                if (row?.mm) toggleMonth(row.mm)
              }}
              option={(t) => {
                const labels = (data.months || []).map((m) => m.name)
                const series = activeYears.map((y, idx) => {
                  const isLatest = idx === activeYears.length - 1
                  const base = {
                    name: `سال ${faDigits(y)}`,
                    data: (data.months || []).map((m) => m.values?.[y] ?? 0),
                    itemStyle: { color: t.series[idx % t.series.length], borderRadius: [4, 4, 0, 0] },
                    lineStyle: { width: isLatest ? 3 : 2, color: t.series[idx % t.series.length] },
                    smooth: 0.25,
                  }
                  if (chartType === 'line') {
                    return { ...base, type: 'line', symbolSize: 7 }
                  }
                  return { ...base, type: 'bar', barMaxWidth: 26, barGap: '15%' }
                })

                return {
                  grid: { left: 16, right: 16, top: 40, bottom: 28, containLabel: true },
                  legend: { top: 4, right: 0, textStyle: { color: t.text } },
                  tooltip: {
                    ...baseOption(t).tooltip,
                    trigger: 'axis',
                    axisPointer: { type: chartType === 'bar' ? 'shadow' : 'line' },
                    formatter: (ps) => {
                      const idx = ps[0]?.dataIndex ?? 0
                      const m = data.months?.[idx]
                      const lines = ps.map((p) => `${p.marker} ${p.seriesName}: <b>${fmtVal(p.value)}</b> ${unitLabel}`)
                      if (m && isNum(m.yoy)) {
                        lines.push(`رشد نسبت به سال قبل: <b>${m.yoy >= 0 ? '+' : '−'}${fmtPct(Math.abs(m.yoy), 1)}</b>`)
                      }
                      return `<b>${ps[0]?.name || ''}</b><br/>${lines.join('<br/>')}`
                    },
                  },
                  xAxis: {
                    type: 'category',
                    inverse: true,
                    data: labels,
                    axisLabel: { color: t.text },
                    axisLine: { lineStyle: { color: t.axis } },
                  },
                  yAxis: {
                    type: 'value',
                    position: 'right',
                    axisLabel: { color: t.text, formatter: (v) => fmtVal(v) },
                    splitLine: { lineStyle: { color: t.grid } },
                  },
                  series,
                }
              }}
            />
          </Card>
        </>
      )}
    </div>
  )
}
