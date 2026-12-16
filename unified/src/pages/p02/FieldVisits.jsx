import { useEffect, useMemo, useRef, useState } from 'react'
import * as echarts from 'echarts'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'

import { jalali, label, number, query, scopeLabel, toman, useP02Data } from './api.js'
import { State } from './Cases.jsx'

function tehranIsoOffset(daysAgo = 0) {
  const now = new Date(Date.now() - daysAgo * 86400 * 1000)
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tehran' }).format(now)
}

function clockTime(iso) {
  if (!iso || iso.length <= 10) return '—'
  const dt = new Date(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(iso) && !iso.endsWith('Z') && !iso.includes('+') ? iso + '+03:30' : iso)
  if (Number.isNaN(dt.getTime())) return '—'
  return new Intl.DateTimeFormat('fa-IR', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Tehran' }).format(dt)
}

const STATUS_META = {
  ordered: { title: 'با سفارش', badge: 'p02-badge-ok', color: '#45d483', symbol: 'circle', size: 13 },
  no_order: { title: 'بدون سفارش', badge: 'p02-badge-warn', color: '#f5a623', symbol: 'diamond', size: 13 },
  unvisited: { title: 'ویزیت‌نشده', badge: 'p02-badge', color: '#8c96a8', symbol: 'circle', size: 9 },
}

function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const TILE_LAYERS = {
  osm: {
    url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '&copy; OpenStreetMap',
  },
  dark: {
    url: 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png',
    attribution: '&copy; OpenStreetMap &copy; CARTO',
  },
}

function RouteMapChart({ routeMap }) {
  const hostRef = useRef(null)
  const [tileMode, setTileMode] = useState('osm')
  const gpsStops = useMemo(
    () => (routeMap?.stops || []).filter((s) => s.has_gps && s.lat != null && s.lon != null),
    [routeMap],
  )

  useEffect(() => {
    const el = hostRef.current
    if (!el || !gpsStops.length) return undefined

    const map = L.map(el, {
      zoomControl: true,
      attributionControl: true,
    })

    const layerCfg = TILE_LAYERS[tileMode] || TILE_LAYERS.osm
    L.tileLayer(layerCfg.url, {
      maxZoom: 19,
      attribution: layerCfg.attribution,
    }).addTo(map)

    const pathCoords = (routeMap?.path || []).map((p) => [p.lat, p.lon])
    if (pathCoords.length >= 2) {
      L.polyline(pathCoords, {
        color: '#38bdf8',
        weight: 3,
        dashArray: '6 6',
        opacity: 0.9,
      }).addTo(map)
    }

    const bounds = []
    for (const st of gpsStops) {
      bounds.push([st.lat, st.lon])
      const kindCls = st.status === 'ordered' ? 'is-ordered' : st.status === 'no_order' ? 'is-no-order' : 'is-unvisited'
      const seqLabel = st.seq != null ? String(st.seq) : ''
      const icon = L.divIcon({
        className: 'p02-map-pin-wrap',
        html: `<span class="p02-map-pin ${kindCls}">${escapeHtml(seqLabel)}</span>`,
        iconSize: st.status === 'unvisited' ? [14, 14] : [26, 26],
        iconAnchor: st.status === 'unvisited' ? [7, 7] : [13, 13],
      })

      const title = st.customer_name || (st.customer_code ? `مشتری ${st.customer_code}` : `مشتری #${number(st.customer_ref)}`)
      const lines = [
        `<div dir="rtl" class="p02-map-popup">`,
        `<strong>${st.seq != null ? `#${escapeHtml(number(st.seq))} · ` : ''}${escapeHtml(title)}</strong>`,
        `<div>وضعیت: <b>${escapeHtml(STATUS_META[st.status]?.title || st.status)}</b></div>`,
        `<div>مسیر: ${escapeHtml(st.route_name || '—')}</div>`,
      ]
      if (st.timestamp) lines.push(`<div>زمان ثبت: ${escapeHtml(clockTime(st.timestamp))}</div>`)
      if (st.status === 'ordered') {
        lines.push(`<div>تعداد درخواست: ${escapeHtml(number(st.order_count))} · ${escapeHtml(toman(st.order_total_rial))}</div>`)
      }
      if (st.status === 'no_order' && st.no_order_reason) {
        lines.push(`<div class="p02-map-popup-warn">علت عدم خرید: ${escapeHtml(st.no_order_reason)}</div>`)
        if (st.no_order_description) lines.push(`<div>توضیح: ${escapeHtml(st.no_order_description)}</div>`)
      }
      lines.push(`<div dir="ltr" class="p02-map-popup-coords">${st.lat.toFixed(5)}, ${st.lon.toFixed(5)}</div></div>`)

      L.marker([st.lat, st.lon], { icon }).addTo(map).bindPopup(lines.join(''))
    }

    if (bounds.length === 1) {
      map.setView(bounds[0], 14)
    } else {
      map.fitBounds(bounds, { padding: [36, 36], maxZoom: 15 })
    }

    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => map.invalidateSize()) : null
    if (ro) ro.observe(el)
    return () => {
      if (ro) ro.disconnect()
      map.remove()
    }
  }, [gpsStops, routeMap, tileMode])

  if (!gpsStops.length) {
    return <p className="u-note">برای ویزیتور و روز انتخاب‌شده مختصات GPS معتبری در کارآمد ثبت نشده است؛ جدول ایستگاه‌ها در پایین صفحه نمایش داده می‌شود.</p>
  }

  return (
    <div className="p02-map-box">
      <div className="p02-map-toolbar">
        <div className="p02-map-legend">
          <span><i className="p02-map-dot is-ordered" /> با سفارش</span>
          <span><i className="p02-map-dot is-no-order" /> بدون سفارش</span>
          <span><i className="p02-map-dot is-unvisited" /> ویزیت‌نشده</span>
          <span><i className="p02-map-line" /> ترتیب زمانی ویزیت</span>
        </div>
        <div className="p02-presets">
          <button type="button" className={'u-btn' + (tileMode === 'osm' ? ' primary' : '')} onClick={() => setTileMode('osm')}>
            نقشه خیابان
          </button>
          <button type="button" className={'u-btn' + (tileMode === 'dark' ? ' primary' : '')} onClick={() => setTileMode('dark')}>
            نقشه تیره
          </button>
        </div>
      </div>
      <div ref={hostRef} className="p02-leaflet-map" aria-label="نقشه واقعی خیابان و مسیر روزانه ویزیتور" />
    </div>
  )
}

function NoOrderReasonChart({ reasons }) {
  const hostRef = useRef(null)

  useEffect(() => {
    const el = hostRef.current
    if (!el || !reasons?.length) return undefined

    const chart = echarts.init(el)
    const reversed = [...reasons].reverse()
    chart.setOption({
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        confine: true,
        backgroundColor: 'rgba(17, 24, 39, 0.96)',
        textStyle: { color: '#f1f5f9', fontFamily: 'Vazirmatn, Tahoma, sans-serif', fontSize: 12 },
        formatter: (items) => {
          const idx = items?.[0]?.dataIndex
          const r = idx != null ? reversed[idx] : null
          if (!r) return ''
          return `<div dir="rtl" style="text-align:right"><b>${r.reason}</b><br/>تعداد ثبت: ${number(r.count)} (${number(r.share_pct)}٪)<br/>مشتری یکتا: ${number(r.distinct_customers)}</div>`
        },
      },
      grid: { left: 28, right: 16, top: 12, bottom: 26, containLabel: true },
      xAxis: {
        type: 'value',
        minInterval: 1,
        axisLabel: { color: '#94a3b8', fontSize: 11 },
        splitLine: { lineStyle: { color: 'rgba(148, 163, 184, 0.14)' } },
      },
      yAxis: {
        type: 'category',
        data: reversed.map((r) => (r.reason.length > 34 ? r.reason.slice(0, 32) + '…' : r.reason)),
        axisLabel: { color: '#cbd5e1', fontFamily: 'Vazirmatn, Tahoma, sans-serif', fontSize: 11 },
      },
      series: [
        {
          type: 'bar',
          data: reversed.map((r) => r.count),
          barMaxWidth: 22,
          itemStyle: { color: '#f5a623', borderRadius: [4, 4, 4, 4] },
          label: { show: true, position: 'right', color: '#f8fafc', formatter: (p) => `${number(p.value)}` },
        },
      ],
    })

    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => chart.resize()) : null
    if (ro) ro.observe(el)
    return () => {
      if (ro) ro.disconnect()
      chart.dispose()
    }
  }, [reasons])

  if (!reasons?.length) {
    return <p className="u-note">در بازه و شعبهٔ انتخاب‌شده موردی در جدول عدم خرید (`tblNoOrder`) ثبت نشده است.</p>
  }

  return <div ref={hostRef} className="p02-field-reason-chart" aria-label="نمودار فراوانی دلایل عدم خرید" />
}

export default function FieldVisits({ config, revision }) {
  const [scope, setScope] = useState('')
  const [dateFrom, setDateFrom] = useState(() => tehranIsoOffset(13))
  const [dateTo, setDateTo] = useState(() => tehranIsoOffset(0))
  const [day, setDay] = useState('')
  const [visitorId, setVisitorId] = useState('')
  const [stopFilter, setStopFilter] = useState('all')
  const [localRev, setLocalRev] = useState(0)

  const path = useMemo(
    () => query('/field-visits', {
      scope: scope || null,
      date_from: dateFrom,
      date_to: dateTo,
      day: day || null,
      visitor_id: visitorId || null,
    }),
    [scope, dateFrom, dateTo, day, visitorId],
  )
  const report = useP02Data(path, revision + localRev)
  const data = report.data

  const kScopes = useMemo(
    () => (config?.scopes || []).filter((s) => s.startsWith('k:')),
    [config],
  )

  const applyPreset = (days) => {
    const end = tehranIsoOffset(0)
    const start = tehranIsoOffset(days - 1)
    setDateFrom(start)
    setDateTo(end)
    setDay('')
    setVisitorId('')
  }

  const branchOptions = useMemo(() => {
    const map = new Map()
    for (const s of kScopes) map.set(s, scopeLabel(s, config?.mode))
    for (const b of data?.by_branch || []) map.set(b.scope, b.branch_name || scopeLabel(b.scope, config?.mode))
    return Array.from(map.entries())
  }, [kScopes, data, config])

  const filteredStops = useMemo(() => {
    const stops = data?.route_map?.stops || []
    if (stopFilter === 'no_gps') return stops.filter((s) => !s.has_gps)
    if (stopFilter === 'all') return stops
    return stops.filter((s) => s.status === stopFilter)
  }, [data, stopFilter])

  const dayCountMap = useMemo(() => {
    const m = new Map()
    for (const item of data?.provenance?.day_stats || []) m.set(item.date, item.visited)
    return m
  }, [data])

  const kpis = data?.kpis
  const routeMap = data?.route_map

  return <div className="p02-field-wrap">
    <section className="u-card">
      <div className="p02-field-toolbar">
        <div className="p02-presets">
          <button type="button" className="u-btn" onClick={() => applyPreset(7)}>۷ روز اخیر</button>
          <button type="button" className="u-btn" onClick={() => applyPreset(14)}>۱۴ روز اخیر</button>
          <button type="button" className="u-btn" onClick={() => applyPreset(30)}>۳۰ روز اخیر</button>
        </div>
        <div className="p02-form">
          <label>شعبه هیبرید
            <select value={scope} onChange={(e) => { setScope(e.target.value); setVisitorId(''); setDay('') }}>
              <option value="">همه شعب مجاز ({number(kScopes.length)})</option>
              {branchOptions.map(([sc, title]) => <option key={sc} value={sc}>{title}</option>)}
            </select>
          </label>
          <label>از تاریخ (میلادی)
            <input type="date" value={dateFrom} max={dateTo} onChange={(e) => { setDateFrom(e.target.value); setDay('') }} />
          </label>
          <label>تا تاریخ (میلادی)
            <input type="date" value={dateTo} min={dateFrom} onChange={(e) => { setDateTo(e.target.value); setDay('') }} />
          </label>
          <label>روز مسیر نقشه
            <select value={day || routeMap?.day || ''} onChange={(e) => setDay(e.target.value)}>
              {!data?.provenance?.available_days?.length && <option value={dateTo}>{jalali(dateTo)}</option>}
              {(data?.provenance?.available_days || []).map((d) => {
                const vcnt = dayCountMap.get(d)
                return (
                  <option key={d} value={d}>
                    {jalali(d)}{vcnt != null ? ` · ${number(vcnt)} ویزیت` : ''}
                  </option>
                )
              })}
            </select>
          </label>
          <label>ویزیتور نقشه
            <select value={visitorId || (routeMap?.visitor_id ? String(routeMap.visitor_id) : '')} onChange={(e) => setVisitorId(e.target.value)}>
              <option value="">انتخاب خودکار فعال‌ترین ویزیتور</option>
              {(data?.by_visitor || []).map((v) => (
                <option key={`${v.scope}-${v.visitor_id}`} value={String(v.visitor_id)}>
                  {v.visitor_name} · {v.branch_name}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="u-btn" onClick={() => setLocalRev((n) => n + 1)}>به‌روزرسانی</button>
        </div>
      </div>

      <State value={report} />

      {data && <>
        <div className="p02-kpi-strip">
          <div className="p02-kpi-card">
            <span>پوشش مشتریان یکتای مسیر</span>
            <strong>{kpis.visit_coverage_pct != null ? `${number(kpis.visit_coverage_pct)}٪` : 'نامشخص'}</strong>
            <small className="u-sub">{number(kpis.visited_total)} مشتری یکتا از {number(kpis.planned_visits)} مشتری مسیر</small>
          </div>
          <div className="p02-kpi-card">
            <span>نرخ تبدیل ویزیت به سفارش</span>
            <strong>{kpis.order_conversion_pct != null ? `${number(kpis.order_conversion_pct)}٪` : 'نامشخص'}</strong>
            <small className="u-sub">{number(kpis.visited_ordered)} با سفارش · {number(kpis.visited_no_order)} عدم خرید</small>
          </div>
          <div className="p02-kpi-card is-warn">
            <span>دلایل عدم خرید ثبت‌شده</span>
            <strong>{number(kpis.no_order_total)}</strong>
            <small className="u-sub">در {number(kpis.branches_with_no_order)} شعبه ثبت‌کننده</small>
          </div>
          <div className="p02-kpi-card">
            <span>مشتریان ویزیت‌نشده</span>
            <strong>{number(kpis.unvisited)}</strong>
            <small className="u-sub">دارای برنامه در {number(kpis.branches_with_schedule)} شعبه</small>
          </div>
          <div className="p02-kpi-card">
            <span>پوشش GPS مشتریان فعال</span>
            <strong>{kpis.gps_coverage_pct != null ? `${number(kpis.gps_coverage_pct)}٪` : 'نامشخص'}</strong>
            <small className="u-sub">{number(kpis.gps_valid_customers)} از {number(kpis.gps_total_customers)} مشتری</small>
          </div>
        </div>
        <p className="u-note">
          {data.provenance?.coverage_note ? `${data.provenance.coverage_note} ` : ''}
          {data.provenance?.gps_note}
        </p>
      </>}
    </section>

    {data && <div className="p02-grid p02-field-main-grid">
      <section className="u-card">
        <header className="u-card-head">
          <div>
            <h2>مسیر روزانه ویزیتور روی مختصات GPS</h2>
            <p className="u-note">
              {routeMap?.visitor_name ? `${routeMap.visitor_name} · ${routeMap.branch_name} · ${jalali(routeMap.day)}` : 'مسیر انتخابی'}
              {routeMap?.route_names?.length ? ` · مسیر: ${routeMap.route_names.join('، ')}` : ''}
            </p>
          </div>
          <div className="p02-badges">
            <span className="p02-badge p02-badge-ok">با سفارش: {number(routeMap?.ordered_stops || 0)}</span>
            <span className="p02-badge p02-badge-warn">بدون سفارش: {number(routeMap?.no_order_stops || 0)}</span>
            <span className="p02-badge">ویزیت‌نشده: {number(routeMap?.unvisited_stops || 0)}</span>
            <span className="p02-badge p02-badge-info">GPS معتبر: {number(routeMap?.mapped_stops || 0)} از {number(routeMap?.total_stops || 0)}</span>
          </div>
        </header>
        <RouteMapChart routeMap={routeMap} />
      </section>

      <section className="u-card">
        <header className="u-card-head">
          <h2>آمار دلایل عدم خرید (`tblNoOrder`)</h2>
          <span className="p02-badge">{number(kpis.no_order_total)} مورد</span>
        </header>
        <NoOrderReasonChart reasons={data.by_reason} />
        {!!data.by_reason?.length && <div className="p02-table">
          <table>
            <thead>
              <tr><th>دلیل عدم خرید</th><th>تعداد</th><th>سهم</th><th>مشتری یکتا</th></tr>
            </thead>
            <tbody>
              {data.by_reason.map((r) => (
                <tr key={r.reason}>
                  <td>{r.reason}</td>
                  <td>{number(r.count)}</td>
                  <td>{number(r.share_pct)}٪</td>
                  <td>{number(r.distinct_customers)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>}
      </section>
    </div>}

    {data && <section className="u-card">
      <header className="u-card-head">
        <h2>ایستگاه‌های مسیر روزانه ({jalali(routeMap?.day)})</h2>
        <div className="p02-pill-bar">
          {[
            ['all', `همه (${number(routeMap?.total_stops || 0)})`],
            ['ordered', `با سفارش (${number(routeMap?.ordered_stops || 0)})`],
            ['no_order', `بدون سفارش (${number(routeMap?.no_order_stops || 0)})`],
            ['unvisited', `ویزیت‌نشده (${number(routeMap?.unvisited_stops || 0)})`],
            ['no_gps', `بدون GPS (${number(routeMap?.unmapped_stops || 0)})`],
          ].map(([key, title]) => (
            <button key={key} type="button" className={'u-btn' + (stopFilter === key ? ' primary' : '')} onClick={() => setStopFilter(key)}>
              {title}
            </button>
          ))}
        </div>
      </header>
      {!filteredStops.length ? <p className="u-note">ایستگاهی در این فیلتر ثبت نشده است.</p> : (
        <div className="p02-table">
          <table>
            <thead>
              <tr>
                <th>ترتیب</th><th>مشتری</th><th>مسیر</th><th>وضعیت</th><th>زمان</th><th>سفارش / علت عدم خرید</th><th>GPS</th>
              </tr>
            </thead>
            <tbody>
              {filteredStops.slice(0, 120).map((s) => (
                <tr key={`${s.customer_ref}-${s.route_name}`}>
                  <td>{s.seq != null ? `#${number(s.seq)}` : '—'}</td>
                  <td>{s.customer_name || (s.customer_code ? `کد ${s.customer_code}` : `شناسه ${number(s.customer_ref)}`)}</td>
                  <td>{s.route_name}</td>
                  <td><span className={`p02-badge ${STATUS_META[s.status]?.badge || ''}`}>{STATUS_META[s.status]?.title || label(s.status)}</span></td>
                  <td>{clockTime(s.timestamp)}</td>
                  <td>
                    {s.status === 'ordered' && `${number(s.order_count)} درخواست · ${toman(s.order_total_rial)}`}
                    {s.status === 'no_order' && `${s.no_order_reason || '—'}${s.no_order_description ? ` (${s.no_order_description})` : ''}`}
                    {s.status === 'unvisited' && 'برنامه‌ریزی‌شده، ثبت نشده'}
                  </td>
                  <td>{s.has_gps ? <span className="p02-badge p02-badge-ok">دارد</span> : <span className="p02-badge">ندارد</span>}</td>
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
          <h2>عملکرد میدانی ویزیتورها</h2>
          <small className="u-note">برای مشاهده مسیر هر ویزیتور روی ردیف کلیک کنید</small>
        </header>
        {!data.by_visitor?.length ? <p className="u-note">ویزیتور فعالی در این بازه مشاهده نشد.</p> : (
          <div className="p02-table">
            <table>
              <thead>
                <tr><th>ویزیتور</th><th>شعبه</th><th>برنامه</th><th>سفارش</th><th>عدم خرید</th><th>ویزیت‌نشده</th><th>تبدیل</th></tr>
              </thead>
              <tbody>
                {data.by_visitor.slice(0, 60).map((v) => {
                  const active = routeMap?.visitor_id === v.visitor_id && routeMap?.scope === v.scope
                  return (
                    <tr
                      key={`${v.scope}-${v.visitor_id}`}
                      className={active ? 'p02-field-active-row' : 'p02-field-click-row'}
                      onClick={() => setVisitorId(String(v.visitor_id))}
                    >
                      <td>{v.visitor_name}</td>
                      <td>{v.branch_name}</td>
                      <td>{number(v.planned)}</td>
                      <td>{number(v.ordered)}</td>
                      <td>{number(v.no_order)}</td>
                      <td>{number(v.unvisited)}</td>
                      <td>{v.conversion_pct != null ? `${number(v.conversion_pct)}٪` : '—'}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="u-card">
        <header className="u-card-head">
          <h2>آخرین ثبت‌های عدم خرید مشتریان</h2>
          <span className="p02-badge">{number(data.no_order_events?.length || 0)}</span>
        </header>
        {!data.no_order_events?.length ? <p className="u-note">موردی در بازه انتخابی ثبت نشده است.</p> : (
          <div className="p02-table">
            <table>
              <thead>
                <tr><th>تاریخ</th><th>شعبه</th><th>ویزیتور</th><th>مشتری</th><th>علت</th><th>توضیح</th></tr>
              </thead>
              <tbody>
                {data.no_order_events.slice(0, 50).map((ev, idx) => (
                  <tr key={`${ev.date}-${ev.visitor_id}-${idx}`}>
                    <td>{jalali(ev.date)} <small className="u-sub">{clockTime(ev.timestamp)}</small></td>
                    <td>{ev.branch_name}</td>
                    <td>{ev.visitor_name}</td>
                    <td>{ev.customer_name || (ev.customer_code ? `کد ${ev.customer_code}` : 'محدود')}</td>
                    <td><span className="p02-badge p02-badge-warn">{ev.reason}</span></td>
                    <td>{ev.description || '—'}</td>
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
