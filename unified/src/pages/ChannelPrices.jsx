import { Fragment, useCallback, useDeferredValue, useEffect, useMemo, useState } from 'react'
import { faDigits, n0, qs } from '../data.js'
import { toEnDigits } from '../jalali.js'
import './channel-prices.css'

const API = '/api/v1/finance/channel-prices'
const CLIENT_CACHE_TTL = 5 * 60 * 1000
const overviewCache = new Map()
const sectionCache = new Map()

const TABS = [
  { key: 'matrix', label: 'مقایسه قیمت کالاها' },
  { key: 'chains', label: 'زنجیره‌ای' },
  { key: 'internet', label: 'اینترنتی' },
  { key: 'rahkaran', label: 'راهکاران' },
  { key: 'karamad', label: 'کارآمد' },
]

const CHANNEL_FILTERS = [
  { key: 'all', label: 'همه کالاها' },
  { key: 'rahkaran', label: 'دارای راهکاران' },
  { key: 'karamad', label: 'دارای کارآمد' },
  { key: 'chain', label: 'دارای زنجیره‌ای' },
  { key: 'internet', label: 'دارای اینترنتی' },
  { key: 'matched', label: 'موجود در هر دو سیستم' },
  { key: 'exc_kd_rk', label: 'استثناهای ضریب کارآمد به راهکاران (≠ ۱.۳۳)' },
]

const KD_RK_TARGET = 1.33
const KD_RK_TOL = 0.015
const KARAMAD_CASH_FACTOR = 0.78

function karamadCashRial(rial) {
  if (typeof rial !== 'number' || !Number.isFinite(rial) || rial <= 0) return null
  return Math.round(rial * KARAMAD_CASH_FACTOR * 100) / 100
}

function getKaramadCash(r) {
  return r?.hybrid_karamad_cash_rial ?? karamadCashRial(r?.hybrid_karamad_rial)
}

function isKdRkException(r) {
  return tomanVal(r.b2b_rial) > 0 && tomanVal(r.hybrid_karamad_rial) > 0 && Math.abs(r.hybrid_karamad_rial / r.b2b_rial - KD_RK_TARGET) > KD_RK_TOL
}

function fmtRatio(num, den) {
  if (!(tomanVal(num) > 0 && tomanVal(den) > 0)) return '—'
  return `${new Intl.NumberFormat('fa-IR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(num / den)} برابر`
}

function fmtRulePct(match, total) {
  if (!total) return '۰٪'
  return `${new Intl.NumberFormat('fa-IR', { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format((match / total) * 100)}٪`
}

function normText(v) {
  return toEnDigits(v ?? '')
    .replace(/ي/g, 'ی')
    .replace(/ك/g, 'ک')
    .replace(/\u200c/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase()
}

function productFamilyPrefix(code) {
  const s = String(code ?? '').trim()
  return /^\d{8,}$/.test(s) ? s.slice(0, -3) : s
}

function chainPriceSignature(chainPrices) {
  return Object.entries(chainPrices || {})
    .sort(([a], [b]) => String(a).localeCompare(String(b)))
    .map(([k, v]) => `${k}:${v ?? ''}`)
    .join(',')
}

function dedupePriceRows(rows, priceKeyFn) {
  const groups = new Map()
  for (const r of rows) {
    const key = `${r.brand || ''}|${r.category || ''}|${productFamilyPrefix(r.code)}|${priceKeyFn(r)}`
    let bucket = groups.get(key)
    if (!bucket) {
      bucket = []
      groups.set(key, bucket)
    }
    bucket.push(r)
  }
  const out = []
  for (const bucket of groups.values()) {
    let rep = bucket[0]
    for (let i = 1; i < bucket.length; i++) {
      if (String(bucket[i].code || '').localeCompare(String(rep.code || '')) < 0) {
        rep = bucket[i]
      }
    }
    out.push({
      ...rep,
      _variantCount: bucket.length,
      _variantNames: bucket.slice(0, 8).map((x) => x.name).filter(Boolean),
    })
  }
  return out
}

function tomanVal(rial) {
  if (typeof rial !== 'number' || !Number.isFinite(rial) || rial < 10) return null
  const t = Math.round(rial / 10)
  return t > 0 ? t : null
}

function fmtToman(rial) {
  const t = tomanVal(rial)
  return t === null ? '—' : n0(t)
}

function fmtRialTitle(rial, extra = '') {
  const t = tomanVal(rial)
  if (t === null) return extra || undefined
  const base = `${n0(rial)} ریال (${n0(t)} تومان)`
  return extra ? `${base} · ${extra}` : base
}

function fmtForeign(val, currency) {
  if (typeof val !== 'number' || !Number.isFinite(val) || val <= 0) return '—'
  const formatted = new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 2 }).format(val)
  return currency ? `${formatted} ${currency}` : formatted
}

function channelPillClass(ch) {
  if (ch === 'hybrid' || ch === 'hybrid_rahkaran' || ch === 'hybrid_karamad') return 'good'
  if (ch === 'chain') return 'warn'
  if (ch === 'export') return 'good'
  if (ch === 'internet' || ch === 'b2b') return 'muted'
  return 'muted'
}

function sortList(list, sortState, customGetters = {}) {
  if (!sortState?.key) return list
  const { key, dir } = sortState
  const getter = customGetters[key]
  return [...list].sort((a, b) => {
    const x = getter ? getter(a) : a[key]
    const y = getter ? getter(b) : b[key]
    const xEmpty = x === null || x === undefined || x === ''
    const yEmpty = y === null || y === undefined || y === ''
    if (xEmpty && yEmpty) return 0
    if (xEmpty) return 1
    if (yEmpty) return -1
    if (typeof x === 'number' && typeof y === 'number') {
      return (x - y) * dir
    }
    return String(x).localeCompare(String(y), 'fa') * dir
  })
}

function toggleSortState(setter, key, isText = false) {
  setter((cur) => ({
    key,
    dir: cur.key === key ? -cur.dir : isText ? 1 : -1,
  }))
}

function SortTh({ label, sortKey, sort, onSort, isText = false, sub = '' }) {
  const active = sort?.key === sortKey
  const ariaSort = active ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'
  const arrow = active ? (sort.dir === 1 ? '▲' : '▼') : '⇅'
  return (
    <th>
      <button type="button" className="u-sort" aria-sort={ariaSort} onClick={() => onSort(sortKey, isText)}>
        <span>
          {label}
          {sub ? <small>{sub}</small> : null}
        </span>
        <i>{arrow}</i>
      </button>
    </th>
  )
}

function ProductDetailPanel({ code, detail, loading, error }) {
  if (loading) return <div className="u-pending" style={{ minHeight: 80 }}>در حال دریافت همه نرخ‌های کالای {faDigits(code)}…</div>
  if (error) return <div className="u-pending err">{error}</div>
  if (!detail) return null

  const rk = detail.rahkaran_prices || []
  const kd = detail.karamad_prices || []
  const cp = detail.consumer_prices || []

  return (
    <div className="cp-detail-grid">
      <div className="cp-detail-box">
        <h4>
          <span>لیست‌های قیمت راهکاران</span>
          <span className="u-pill muted">{n0(rk.length)} لیست فعال</span>
        </h4>
        {rk.length === 0 ? (
          <div className="u-note">در هیچ لیست قیمت فعال راهکاران ثبت نشده است.</div>
        ) : (
          <div className="u-table-wrap" style={{ maxHeight: 280 }}>
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <th>لیست قیمت</th>
                  <th>شماره</th>
                  <th>کانال</th>
                  <th>تاریخ شروع</th>
                  <th>قیمت (تومان / ارز)</th>
                  <th>گروه مشتریان</th>
                </tr>
              </thead>
              <tbody>
                {rk.map((item) => (
                  <tr key={`${item.price_list_id}-${item.unit}`}>
                    <td><span className="cp-name" title={item.title}>{item.title}</span></td>
                    <td>#{faDigits(item.number)}</td>
                    <td><span className={`u-pill ${channelPillClass(item.channel)}`}>{item.channel_label}</span></td>
                    <td>{faDigits(item.start_date || '—')}</td>
                    <td className="cp-num" title={item.currency_ref === 1 ? fmtRialTitle(item.fee) : undefined}>
                      {item.currency_ref === 1 ? `${fmtToman(item.fee)} تومان` : fmtForeign(item.fee, item.currency)}
                    </td>
                    <td><span className="cp-name u-note" title={item.customer_groups || 'عمومی'}>{item.customer_groups || 'عمومی'}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="cp-detail-box">
        <h4>
          <span>بخش‌های قیمت کارآمد (شعب و کانال‌ها)</span>
          <span className="u-pill muted">{n0(kd.length)} نرخ</span>
        </h4>
        {kd.length === 0 ? (
          <div className="u-note">در هیچ بخش قیمتی در کارآمد نرخ غیرصفر ثبت نشده است.</div>
        ) : (
          <div className="u-table-wrap" style={{ maxHeight: 280 }}>
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <th>بخش قیمت</th>
                  <th>کانال</th>
                  <th>شعبه</th>
                  <th>تاریخ قیمت</th>
                  <th>قیمت (تومان)</th>
                </tr>
              </thead>
              <tbody>
                {kd.map((item) => (
                  <tr key={`${item.price_type_id}-${item.branch_id}`}>
                    <td>
                      <b>{item.name}</b>
                      {item.is_primary_branch && <span className="u-pill good" style={{ marginInlineStart: 6 }}>شعبه اصلی</span>}
                    </td>
                    <td><span className={`u-pill ${channelPillClass(item.channel)}`}>{item.channel_label}</span></td>
                    <td>{item.branch_name}</td>
                    <td>{faDigits(item.last_date || '—')}</td>
                    <td className="cp-num" title={fmtRialTitle(item.price)}>
                      {fmtToman(item.price)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {cp.length > 0 && (
          <div className="u-note">
            قیمت مصرف‌کننده ثبت‌شده در کارآمد:{' '}
            {cp.map((c) => `${c.branch_name}: ${fmtToman(c.price)} تومان`).join(' | ')}
          </div>
        )}
      </div>
    </div>
  )
}

export default function ChannelPrices() {
  const [tab, setTab] = useState('matrix')
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [downloading, setDownloading] = useState(false)
  const [dedupeModels, setDedupeModels] = useState(true)

  // Tab 1: Matrix filters & sorting
  const [search, setSearch] = useState('')
  const [brand, setBrand] = useState('all')
  const [category, setCategory] = useState('all')
  const [channelFilter, setChannelFilter] = useState('all')
  const [matrixSort, setMatrixSort] = useState({ key: 'code', dir: 1 })
  const [expandedCode, setExpandedCode] = useState(null)
  const [detailCache, setDetailCache] = useState({})
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')

  // Tab 2: Chain stores matrix
  const [chainSearch, setChainSearch] = useState('')
  const [chainBrand, setChainBrand] = useState('all')
  const [chainCategory, setChainCategory] = useState('all')
  const [chainSort, setChainSort] = useState({ key: 'code', dir: 1 })

  // Tab: Internet (Khanoumi)
  const [inetSearch, setInetSearch] = useState('')
  const [inetBrand, setInetBrand] = useState('all')
  const [inetCategory, setInetCategory] = useState('all')
  const [inetSort, setInetSort] = useState({ key: 'code', dir: 1 })

  // Tab 3: Rahkaran B2B unified table
  const [rkSearch, setRkSearch] = useState('')
  const [rkBrand, setRkBrand] = useState('all')
  const [rkCategory, setRkCategory] = useState('all')
  const [rkSort, setRkSort] = useState({ key: 'code', dir: 1 })

  // Tab 4: Karamad price types
  const [selectedKdId, setSelectedKdId] = useState(null)
  const [kdSection, setKdSection] = useState(null)
  const [kdSectionLoading, setKdSectionLoading] = useState(false)
  const [kdSectionError, setKdSectionError] = useState('')
  const [kdItemSearch, setKdItemSearch] = useState('')
  const [kdItemSort, setKdItemSort] = useState({ key: 'code', dir: 1 })

  const loadOverview = useCallback(async (refresh = false) => {
    const cacheKey = 'active'
    if (refresh) {
      overviewCache.clear()
      sectionCache.clear()
    } else {
      const hit = overviewCache.get(cacheKey)
      if (hit && Date.now() - hit.at < CLIENT_CACHE_TTL) {
        setData(hit.data)
        setLoading(false)
        return
      }
    }
    setLoading(true)
    setError('')
    try {
      const query = qs({
        refresh: refresh ? 'true' : undefined,
      })
      const r = await fetch(`${API}/overview${query ? `?${query}` : ''}`, { credentials: 'include' })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
      overviewCache.set(cacheKey, { at: Date.now(), data: j })
      setData(j)
      if (refresh) setDetailCache({})
    } catch (e) {
      setError(e.message || 'خطا در دریافت داده‌های قیمت کانال‌ها')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadOverview(false)
  }, [loadOverview])

  // Auto-select Karamad type once data arrives
  useEffect(() => {
    if (!data) return
    if (selectedKdId === null && data.karamad_types?.length) {
      const nonChain = data.karamad_types.filter((x) => x.channel !== 'chain')
      const preferred = nonChain.find((x) => x.price_type_id === 1) || nonChain[0]
      if (preferred) setSelectedKdId(preferred.price_type_id)
    }
  }, [data, selectedKdId])

  // Load Karamad section items (always latest/most updated rate across branches)
  useEffect(() => {
    if (tab !== 'karamad' || !selectedKdId) return undefined
    const sKey = `kd:${selectedKdId}:latest`
    const hit = sectionCache.get(sKey)
    if (hit && Date.now() - hit.at < CLIENT_CACHE_TTL) {
      setKdSection(hit.data)
      setKdSectionLoading(false)
      setKdSectionError('')
      return undefined
    }
    let alive = true
    setKdSectionLoading(true)
    setKdSectionError('')
    const query = qs({
      source: 'karamad',
      section_id: selectedKdId,
    })
    fetch(`${API}/section?${query}`, { credentials: 'include' })
      .then(async (r) => {
        const j = await r.json().catch(() => ({}))
        if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
        return j
      })
      .then((j) => {
        sectionCache.set(sKey, { at: Date.now(), data: j })
        if (alive) setKdSection(j)
      })
      .catch((e) => alive && setKdSectionError(e.message || 'خطا در دریافت اقلام بخش قیمت'))
      .finally(() => alive && setKdSectionLoading(false))
    return () => { alive = false }
  }, [tab, selectedKdId])

  const handleToggleProduct = async (code) => {
    if (expandedCode === code) {
      setExpandedCode(null)
      return
    }
    setExpandedCode(code)
    if (detailCache[code]) {
      setDetailError('')
      return
    }
    setDetailLoading(true)
    setDetailError('')
    try {
      const r = await fetch(`${API}/product/${encodeURIComponent(code)}`, { credentials: 'include' })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
      setDetailCache((prev) => ({ ...prev, [code]: j }))
    } catch (e) {
      setDetailError(e.message || 'خطا در دریافت جزئیات کالا')
    } finally {
      setDetailLoading(false)
    }
  }

  const handleDownloadExcel = async () => {
    setDownloading(true)
    try {
      const query = qs({
        channel: channelFilter !== 'all' ? channelFilter : undefined,
        brand: brand !== 'all' ? brand : undefined,
        search: search.trim() || undefined,
        dedupe: dedupeModels ? 'true' : 'false',
      })
      const r = await fetch(`${API}/export.xlsx${query ? `?${query}` : ''}`, { credentials: 'include' })
      if (!r.ok) {
        const j = await r.json().catch(() => ({}))
        throw new Error(j.detail || `خطای ${r.status}`)
      }
      const blob = await r.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'channel-prices.xlsx'
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(e.message || 'خطا در دانلود فایل اکسل')
    } finally {
      setDownloading(false)
    }
  }

  const deferredSearch = useDeferredValue(search)
  const deferredChainSearch = useDeferredValue(chainSearch)
  const deferredInetSearch = useDeferredValue(inetSearch)
  const deferredRkSearch = useDeferredValue(rkSearch)
  const deferredKdItemSearch = useDeferredValue(kdItemSearch)

  const conversionStats = useMemo(() => {
    const rows = data?.matrix || []
    let kdRkTotal = 0
    let kdRkExc = 0
    for (const r of rows) {
      if (tomanVal(r.b2b_rial) > 0 && tomanVal(r.hybrid_karamad_rial) > 0) {
        kdRkTotal += 1
        if (isKdRkException(r)) kdRkExc += 1
      }
    }
    return {
      kdRkTotal,
      kdRkMatch: kdRkTotal - kdRkExc,
      kdRkExc,
    }
  }, [data])

  const isExceptionView = channelFilter === 'exc_kd_rk'

  const filteredMatrix = useMemo(() => {
    const rows = data?.matrix || []
    const q = normText(deferredSearch)
    const filtered = rows.filter((r) => {
      if (channelFilter === 'rahkaran' && !r.b2b_rial && !r.hybrid_rahkaran_rial) return false
      if (channelFilter === 'karamad' && !r.hybrid_karamad_rial) return false
      if (channelFilter === 'chain' && !r.chain_min_rial) return false
      if (channelFilter === 'internet' && !r.internet_rial) return false
      if (channelFilter === 'matched' && !(r.in_rahkaran && r.in_karamad)) return false
      if (channelFilter === 'exc_kd_rk' && !isKdRkException(r)) return false
      if (brand !== 'all' && r.brand !== brand) return false
      if (category !== 'all' && r.category !== category) return false
      if (q) {
        const hay = normText(`${r.code} ${r.name} ${r.brand}`)
        if (!hay.includes(q)) return false
      }
      return true
    })
    const deduped = dedupeModels
      ? dedupePriceRows(
          filtered,
          (r) => `${r.packaging_rial ?? ''}|${r.b2b_rial ?? r.hybrid_rahkaran_rial ?? ''}|${r.hybrid_karamad_rial ?? ''}|${r.internet_rial ?? ''}|${chainPriceSignature(r.chain_prices)}`,
        )
      : filtered
    return sortList(deduped, matrixSort, {
      rahkaran_rial: (r) => r.b2b_rial ?? r.hybrid_rahkaran_rial ?? null,
      hybrid_karamad_cash_rial: (r) => getKaramadCash(r),
    })
  }, [data, deferredSearch, brand, category, channelFilter, matrixSort, dedupeModels])

  const filteredChains = useMemo(() => {
    const rows = (data?.matrix || []).filter((r) => r.chain_count > 0)
    const q = normText(deferredChainSearch)
    const filtered = rows.filter((r) => {
      if (chainBrand !== 'all' && r.brand !== chainBrand) return false
      if (chainCategory !== 'all' && r.category !== chainCategory) return false
      if (q && !normText(`${r.code} ${r.name} ${r.brand}`).includes(q)) return false
      return true
    })
    const deduped = dedupeModels
      ? dedupePriceRows(
          filtered,
          (r) => `${r.hybrid_karamad_rial ?? ''}|${chainPriceSignature(r.chain_prices)}`,
        )
      : filtered
    const getters = {
      hybrid_karamad_cash_rial: (r) => getKaramadCash(r),
    }
    for (const c of data?.chain_columns || []) {
      getters[`ch:${c.price_type_id}`] = (r) => r.chain_prices?.[String(c.price_type_id)] ?? null
    }
    return sortList(deduped, chainSort, getters)
  }, [data, deferredChainSearch, chainBrand, chainCategory, chainSort, dedupeModels])

  const filteredInternet = useMemo(() => {
    const rows = (data?.matrix || []).filter((r) => r.internet_rial > 0)
    const q = normText(deferredInetSearch)
    const filtered = rows.filter((r) => {
      if (inetBrand !== 'all' && r.brand !== inetBrand) return false
      if (inetCategory !== 'all' && r.category !== inetCategory) return false
      if (q && !normText(`${r.code} ${r.name} ${r.brand}`).includes(q)) return false
      return true
    })
    const deduped = dedupeModels
      ? dedupePriceRows(
          filtered,
          (r) => `${r.internet_rial ?? ''}`,
        )
      : filtered
    return sortList(deduped, inetSort)
  }, [data, deferredInetSearch, inetBrand, inetCategory, inetSort, dedupeModels])

  const filteredRkB2b = useMemo(() => {
    const rows = (data?.matrix || []).filter((r) => r.b2b_rial > 0)
    const q = normText(deferredRkSearch)
    const filtered = rows.filter((r) => {
      if (rkBrand !== 'all' && r.brand !== rkBrand) return false
      if (rkCategory !== 'all' && r.category !== rkCategory) return false
      if (q && !normText(`${r.code} ${r.name} ${r.brand} ${r.b2b_list?.title || ''}`).includes(q)) return false
      return true
    })
    const deduped = dedupeModels
      ? dedupePriceRows(filtered, (r) => `${r.b2b_rial ?? ''}|${r.b2b_list?.title || ''}`)
      : filtered
    return sortList(deduped, rkSort, {
      list_title: (r) => r.b2b_list?.title || '',
    })
  }, [data, deferredRkSearch, rkBrand, rkCategory, rkSort, dedupeModels])

  const filteredKdItems = useMemo(() => {
    const q = normText(deferredKdItemSearch)
    const list = (kdSection?.items || []).filter(
      (it) => !q || normText(`${it.code} ${it.name} ${it.brand} ${it.branch_name}`).includes(q),
    )
    const deduped = dedupeModels
      ? dedupePriceRows(list, (it) => `${it.price ?? ''}`)
      : list
    return sortList(deduped, kdItemSort, {
      cash_price: (it) => karamadCashRial(it.price),
    })
  }, [kdSection, deferredKdItemSearch, kdItemSort, dedupeModels])

  return (
    <div className="u-page">
      {loading && <div className="u-loadbar" />}

      <header className="u-head">
        <div>
          <div className="u-crumb">مالی و خزانه / لیست قیمت کالاها</div>
          <h1>لیست قیمت کالاها</h1>
          <p>
            مشاهده یکپارچه نرخ فروش کانال‌ها (راهکاران، کارآمد، فروشگاه‌های زنجیره‌ای و اینترنتی)
            {' · جدیدترین قیمت ثبت‌شده همه کالاهای قیمت‌دار'}
            {data?.generated_at ? ` · آخرین دریافت: ${faDigits(data.generated_at)}` : ''}
          </p>
        </div>
        <div className="u-head-tools">
          <button
            type="button"
            className={`u-btn ${dedupeModels ? 'cp-toggle-on' : ''}`}
            onClick={() => setDedupeModels((v) => !v)}
          >
            {dedupeModels ? 'یک مدل از هر قیمت ✓' : 'نمایش همه مدل‌ها'}
          </button>
          <button type="button" className="u-btn" onClick={() => loadOverview(true)} disabled={loading}>
            {loading ? 'در حال دریافت…' : 'بروزرسانی زنده'}
          </button>
          <button type="button" className="u-btn primary" onClick={handleDownloadExcel} disabled={downloading || loading || !data}>
            {downloading ? 'در حال ساخت اکسل…' : 'دانلود اکسل (۴ شیت)'}
          </button>
        </div>
      </header>

      {error && <div className="u-pending err">{error}</div>}
      {data?.errors?.length > 0 && (
        <div className="u-pending err">
          {data.errors.map((err, i) => <div key={i}>{err}</div>)}
        </div>
      )}

      <div className="u-tabs" role="tablist">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            className={tab === t.key ? 'on' : ''}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* TAB 1: UNIFIED CHANNEL MATRIX */}
      {tab === 'matrix' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>مقایسه قیمت کالاها (تومان)</h2>
              <small>شناور کردن ماوس روی هر قیمت، مبلغ دقیق ریالی و نام لیست منبع را نشان می‌دهد.</small>
            </div>
            <span className="u-pill muted">{n0(filteredMatrix.length)} کالا</span>
          </div>

          <div className="cp-rules-grid">
            <div className={`cp-rule-card ${channelFilter === 'exc_kd_rk' ? 'active' : ''}`}>
              <div className="cp-rule-head">
                <span className="cp-rule-formula">کارآمد چکی ≈ ۱.۳۳ × راهکاران</span>
                <span className="u-pill good">{fmtRulePct(conversionStats.kdRkMatch, conversionStats.kdRkTotal)} تطابق</span>
              </div>
              <div className="cp-rule-meta">
                <span>{n0(conversionStats.kdRkMatch)} از {n0(conversionStats.kdRkTotal)} کالا · {n0(conversionStats.kdRkExc)} استثنا</span>
                <button
                  type="button"
                  className={`u-btn cp-rule-btn ${channelFilter === 'exc_kd_rk' ? 'cp-toggle-on' : ''}`}
                  onClick={() => setChannelFilter((cur) => (cur === 'exc_kd_rk' ? 'all' : 'exc_kd_rk'))}
                >
                  {channelFilter === 'exc_kd_rk' ? 'بازگشت به همه' : `نمایش ${n0(conversionStats.kdRkExc)} استثنا`}
                </button>
              </div>
            </div>
          </div>

          <div className="cp-filters">
            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد کالا، نام کالا یا برند…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              className="cp-select"
              value={brand}
              onChange={(e) => setBrand(e.target.value)}
              aria-label="فیلتر برند"
            >
              <option value="all">همه برندها</option>
              {(data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <select
              className="cp-select"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              aria-label="فیلتر دسته‌بندی"
            >
              <option value="all">همه دسته‌بندی‌ها</option>
              {(data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <select
              className="cp-select"
              value={channelFilter}
              onChange={(e) => setChannelFilter(e.target.value)}
              aria-label="فیلتر کانال"
            >
              {CHANNEL_FILTERS.map((cf) => <option key={cf.key} value={cf.key}>{cf.label}</option>)}
            </select>
            {(search || brand !== 'all' || category !== 'all' || channelFilter !== 'all') && (
              <button
                type="button"
                className="u-link-btn"
                onClick={() => {
                  setSearch(''); setBrand('all'); setCategory('all'); setChannelFilter('all')
                }}
              >
                پاک کردن فیلترها
              </button>
            )}
          </div>

          <div className="u-table-wrap cp-scroll-box">
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <SortTh label="کد کالا" sortKey="code" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="name" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="گروه کالا" sortKey="category" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="برند" sortKey="brand" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="پکیجینگ" sub="تومان" sortKey="packaging_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="راهکاران" sub="تومان" sortKey="rahkaran_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="کارآمد چکی" sub="تومان" sortKey="hybrid_karamad_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="کارآمد نقدی" sub="۲۲٪-" sortKey="hybrid_karamad_cash_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="زنجیره‌ای" sub="حداقل – حداکثر" sortKey="chain_min_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="اینترنتی" sub="تومان" sortKey="internet_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  {isExceptionView && <th>ضریب واقعی</th>}
                </tr>
              </thead>
              <tbody>
                {filteredMatrix.map((r) => {
                  const chainTooltip = r.chain_count
                    ? (data?.chain_columns || [])
                        .map((c) => {
                          const p = r.chain_prices?.[String(c.price_type_id)]
                          return p ? `${c.name}: ${fmtToman(p)} تومان` : null
                        })
                        .filter(Boolean)
                        .join(' | ')
                    : undefined
                  return (
                    <tr key={r.code}>
                      <td><span className="cp-code">{r.code}</span></td>
                      <td>
                        <span className="cp-name-wrap">
                          <span className="cp-name" title={r.name}>{r.name || '—'}</span>
                          {r._variantCount > 1 && (
                            <span
                              className="cp-var-badge"
                              title={`شامل ${n0(r._variantCount)} مدل هم‌قیمت${r._variantNames?.length ? `: ${r._variantNames.join('، ')}` : ''}`}
                            >
                              {n0(r._variantCount)} مدل
                            </span>
                          )}
                        </span>
                      </td>
                      <td>{r.category}</td>
                      <td>{r.brand}</td>
                      <td className="cp-num" title={fmtRialTitle(r.packaging_rial, 'بهای پکیجینگ (دیتابیس راهکاران)')}>
                        {fmtToman(r.packaging_rial)}
                      </td>
                      <td
                        className="cp-num"
                        title={
                          r.b2b_rial
                            ? fmtRialTitle(r.b2b_rial, r.b2b_list?.title)
                            : fmtRialTitle(r.hybrid_rahkaran_rial, r.hybrid_rahkaran_list?.title)
                        }
                      >
                        {fmtToman(r.b2b_rial ?? r.hybrid_rahkaran_rial)}
                      </td>
                      <td className="cp-num" title={fmtRialTitle(r.hybrid_karamad_rial, r.hybrid_karamad_source ? `${r.hybrid_karamad_source} · کارآمد چکی` : 'کارآمد چکی')}>
                        {fmtToman(r.hybrid_karamad_rial)}
                      </td>
                      <td className="cp-num" title={fmtRialTitle(getKaramadCash(r), 'کارآمد نقدی (۲۲٪ کسر از قیمت چکی)')}>
                        {fmtToman(getKaramadCash(r))}
                      </td>
                      <td className="cp-num" title={chainTooltip}>
                        {r.chain_min_rial
                          ? (r.chain_min_rial === r.chain_max_rial
                              ? fmtToman(r.chain_min_rial)
                              : `${fmtToman(r.chain_min_rial)} – ${fmtToman(r.chain_max_rial)}`)
                          : '—'}
                      </td>
                      <td className="cp-num" title={fmtRialTitle(r.internet_rial, r.internet_karamad_source || 'سایت خانومی (اینترنتی)')}>
                        {fmtToman(r.internet_rial)}
                      </td>
                      {isExceptionView && (
                        <td>
                          <span className="cp-ratio-cell">
                            <span className="cp-ratio-pill" title="نسبت کارآمد به راهکاران (قاعده غالب: ۱.۳۳ برابر)">
                              کارآمد به راهکاران: <b>{fmtRatio(r.hybrid_karamad_rial, r.b2b_rial)}</b>
                            </span>
                          </span>
                        </td>
                      )}
                    </tr>
                  )
                })}
                {filteredMatrix.length === 0 && (
                  <tr>
                    <td colSpan={isExceptionView ? 11 : 10} className="u-note" style={{ textAlign: 'center', padding: 24 }}>
                      {loading ? 'در حال دریافت لیست قیمت‌ها…' : 'کالایی با این فیلترها پیدا نشد.'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* TAB 2: CHAIN STORES MATRIX */}
      {tab === 'chains' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>لیست قیمت فروشگاه‌های زنجیره‌ای (شعبه زنجیره‌ای کارآمد)</h2>
              <small>نرخ مصوب هر فروشگاه زنجیره‌ای در کنار قیمت مرجع کارآمد (تومان)</small>
            </div>
            <span className="u-pill muted">{n0(filteredChains.length)} کالا</span>
          </div>

          <div className="cp-filters">
            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد کالا، نام کالا یا برند…"
              value={chainSearch}
              onChange={(e) => setChainSearch(e.target.value)}
            />
            <select
              className="cp-select"
              value={chainBrand}
              onChange={(e) => setChainBrand(e.target.value)}
              aria-label="فیلتر برند"
            >
              <option value="all">همه برندها</option>
              {(data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <select
              className="cp-select"
              value={chainCategory}
              onChange={(e) => setChainCategory(e.target.value)}
              aria-label="فیلتر گروه کالا"
            >
              <option value="all">همه گروه‌های کالا</option>
              {(data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            {(chainSearch || chainBrand !== 'all' || chainCategory !== 'all') && (
              <button
                type="button"
                className="u-link-btn"
                onClick={() => { setChainSearch(''); setChainBrand('all'); setChainCategory('all') }}
              >
                پاک کردن فیلترها
              </button>
            )}
          </div>

          <div className="u-table-wrap cp-scroll-box">
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <SortTh label="کد کالا" sortKey="code" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="name" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="گروه کالا" sortKey="category" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="برند" sortKey="brand" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="پکیجینگ" sub="تومان" sortKey="packaging_rial" sort={chainSort} onSort={(k) => toggleSortState(setChainSort, k)} />
                  <SortTh label="کارآمد چکی" sub="تومان" sortKey="hybrid_karamad_rial" sort={chainSort} onSort={(k) => toggleSortState(setChainSort, k)} />
                  <SortTh label="کارآمد نقدی" sub="۲۲٪-" sortKey="hybrid_karamad_cash_rial" sort={chainSort} onSort={(k) => toggleSortState(setChainSort, k)} />
                  {(data?.chain_columns || []).map((col) => (
                    <SortTh
                      key={col.price_type_id}
                      label={col.name}
                      sub="تومان"
                      sortKey={`ch:${col.price_type_id}`}
                      sort={chainSort}
                      onSort={(k) => toggleSortState(setChainSort, k)}
                    />
                  ))}
                </tr>
              </thead>
              <tbody>
                {filteredChains.map((r) => (
                  <tr key={r.code}>
                    <td><span className="cp-code">{r.code}</span></td>
                    <td>
                      <span className="cp-name-wrap">
                        <span className="cp-name" title={r.name}>{r.name || '—'}</span>
                        {r._variantCount > 1 && (
                          <span
                            className="cp-var-badge"
                            title={`شامل ${n0(r._variantCount)} مدل هم‌قیمت${r._variantNames?.length ? `: ${r._variantNames.join('، ')}` : ''}`}
                          >
                            {n0(r._variantCount)} مدل
                          </span>
                        )}
                      </span>
                    </td>
                    <td>{r.category}</td>
                    <td>{r.brand}</td>
                    <td className="cp-num" title={fmtRialTitle(r.packaging_rial, 'بهای پکیجینگ (دیتابیس راهکاران)')}>
                      {fmtToman(r.packaging_rial)}
                    </td>
                    <td className="cp-num" title={fmtRialTitle(r.hybrid_karamad_rial, r.hybrid_karamad_source ? `${r.hybrid_karamad_source} · کارآمد چکی` : 'کارآمد چکی')}>
                      {fmtToman(r.hybrid_karamad_rial)}
                    </td>
                    <td className="cp-num" title={fmtRialTitle(getKaramadCash(r), 'کارآمد نقدی (۲۲٪ کسر از قیمت چکی)')}>
                      {fmtToman(getKaramadCash(r))}
                    </td>
                    {(data?.chain_columns || []).map((col) => {
                      const val = r.chain_prices?.[String(col.price_type_id)]
                      return (
                        <td key={col.price_type_id} className="cp-num" title={fmtRialTitle(val, col.name)}>
                          {fmtToman(val)}
                        </td>
                      )
                    })}
                  </tr>
                ))}
                {filteredChains.length === 0 && (
                  <tr>
                    <td colSpan={7 + (data?.chain_columns?.length || 0)} className="u-note" style={{ textAlign: 'center', padding: 24 }}>
                      کالایی با این فیلترها پیدا نشد.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* TAB 3: INTERNET (KHANOUMI) */}
      {tab === 'internet' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>لیست قیمت اینترنتی (سایت خانومی)</h2>
              <small>نرخ فروش اینترنتی از دیتابیس کارآمد · شعبه ۱۹ اینترنتی · ستون سایت خانومی (تومان)</small>
            </div>
            <span className="u-pill muted">{n0(filteredInternet.length)} کالا</span>
          </div>

          <div className="cp-filters">
            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد کالا، نام کالا یا برند…"
              value={inetSearch}
              onChange={(e) => setInetSearch(e.target.value)}
            />
            <select
              className="cp-select"
              value={inetBrand}
              onChange={(e) => setInetBrand(e.target.value)}
              aria-label="فیلتر برند"
            >
              <option value="all">همه برندها</option>
              {(data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <select
              className="cp-select"
              value={inetCategory}
              onChange={(e) => setInetCategory(e.target.value)}
              aria-label="فیلتر گروه کالا"
            >
              <option value="all">همه گروه‌های کالا</option>
              {(data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            {(inetSearch || inetBrand !== 'all' || inetCategory !== 'all') && (
              <button
                type="button"
                className="u-link-btn"
                onClick={() => { setInetSearch(''); setInetBrand('all'); setInetCategory('all') }}
              >
                پاک کردن فیلترها
              </button>
            )}
          </div>

          <div className="u-table-wrap cp-scroll-box">
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <SortTh label="کد کالا" sortKey="code" sort={inetSort} onSort={(k, t) => toggleSortState(setInetSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="name" sort={inetSort} onSort={(k, t) => toggleSortState(setInetSort, k, t)} isText />
                  <SortTh label="گروه کالا" sortKey="category" sort={inetSort} onSort={(k, t) => toggleSortState(setInetSort, k, t)} isText />
                  <SortTh label="برند" sortKey="brand" sort={inetSort} onSort={(k, t) => toggleSortState(setInetSort, k, t)} isText />
                  <SortTh label="پکیجینگ" sub="تومان" sortKey="packaging_rial" sort={inetSort} onSort={(k) => toggleSortState(setInetSort, k)} />
                  <SortTh label="قیمت اینترنتی (خانومی)" sub="تومان" sortKey="internet_rial" sort={inetSort} onSort={(k) => toggleSortState(setInetSort, k)} />
                </tr>
              </thead>
              <tbody>
                {filteredInternet.map((r) => (
                  <tr key={r.code}>
                    <td><span className="cp-code">{r.code}</span></td>
                    <td>
                      <span className="cp-name-wrap">
                        <span className="cp-name" title={r.name}>{r.name || '—'}</span>
                        {r._variantCount > 1 && (
                          <span
                            className="cp-var-badge"
                            title={`شامل ${n0(r._variantCount)} مدل هم‌قیمت${r._variantNames?.length ? `: ${r._variantNames.join('، ')}` : ''}`}
                          >
                            {n0(r._variantCount)} مدل
                          </span>
                        )}
                      </span>
                    </td>
                    <td>{r.category}</td>
                    <td>{r.brand}</td>
                    <td className="cp-num" title={fmtRialTitle(r.packaging_rial, 'بهای پکیجینگ (دیتابیس راهکاران)')}>
                      {fmtToman(r.packaging_rial)}
                    </td>
                    <td className="cp-num" title={fmtRialTitle(r.internet_rial, r.internet_karamad_source || 'سایت خانومی (اینترنتی)')}>
                      {fmtToman(r.internet_rial)}
                    </td>
                  </tr>
                ))}
                {filteredInternet.length === 0 && (
                  <tr>
                    <td colSpan={6} className="u-note" style={{ textAlign: 'center', padding: 24 }}>
                      {loading ? 'در حال دریافت نرخ‌های اینترنتی…' : 'کالایی با این فیلترها پیدا نشد.'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* TAB 3: RAHKARAN B2B */}
      {tab === 'rahkaran' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>راهکاران (B2B)</h2>
              <small>جدیدترین نرخ B2B ثبت‌شده هر کالا در راهکاران (تومان)</small>
            </div>
            <span className="u-pill muted">{n0(filteredRkB2b.length)} کالا</span>
          </div>

          <div className="cp-filters">
            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد کالا، نام کالا، برند یا نام لیست…"
              value={rkSearch}
              onChange={(e) => setRkSearch(e.target.value)}
            />
            <select
              className="cp-select"
              value={rkBrand}
              onChange={(e) => setRkBrand(e.target.value)}
              aria-label="فیلتر برند"
            >
              <option value="all">همه برندها</option>
              {(data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <select
              className="cp-select"
              value={rkCategory}
              onChange={(e) => setRkCategory(e.target.value)}
              aria-label="فیلتر گروه کالا"
            >
              <option value="all">همه گروه‌های کالا</option>
              {(data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            {(rkSearch || rkBrand !== 'all' || rkCategory !== 'all') && (
              <button
                type="button"
                className="u-link-btn"
                onClick={() => { setRkSearch(''); setRkBrand('all'); setRkCategory('all') }}
              >
                پاک کردن فیلترها
              </button>
            )}
          </div>

          <div className="u-table-wrap cp-scroll-box">
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <SortTh label="کد کالا" sortKey="code" sort={rkSort} onSort={(k, t) => toggleSortState(setRkSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="name" sort={rkSort} onSort={(k, t) => toggleSortState(setRkSort, k, t)} isText />
                  <SortTh label="گروه کالا" sortKey="category" sort={rkSort} onSort={(k, t) => toggleSortState(setRkSort, k, t)} isText />
                  <SortTh label="برند" sortKey="brand" sort={rkSort} onSort={(k, t) => toggleSortState(setRkSort, k, t)} isText />
                  <SortTh label="پکیجینگ" sub="تومان" sortKey="packaging_rial" sort={rkSort} onSort={(k) => toggleSortState(setRkSort, k)} />
                  <SortTh label="لیست قیمت" sortKey="list_title" sort={rkSort} onSort={(k, t) => toggleSortState(setRkSort, k, t)} isText />
                  <SortTh label="قیمت B2B" sub="تومان" sortKey="b2b_rial" sort={rkSort} onSort={(k) => toggleSortState(setRkSort, k)} />
                </tr>
              </thead>
              <tbody>
                {filteredRkB2b.map((r) => (
                  <tr key={r.code}>
                    <td><span className="cp-code">{r.code}</span></td>
                    <td>
                      <span className="cp-name-wrap">
                        <span className="cp-name" title={r.name}>{r.name || '—'}</span>
                        {r._variantCount > 1 && (
                          <span
                            className="cp-var-badge"
                            title={`شامل ${n0(r._variantCount)} مدل هم‌قیمت${r._variantNames?.length ? `: ${r._variantNames.join('، ')}` : ''}`}
                          >
                            {n0(r._variantCount)} مدل
                          </span>
                        )}
                      </span>
                    </td>
                    <td>{r.category}</td>
                    <td>{r.brand}</td>
                    <td className="cp-num" title={fmtRialTitle(r.packaging_rial, 'بهای پکیجینگ (دیتابیس راهکاران)')}>
                      {fmtToman(r.packaging_rial)}
                    </td>
                    <td><span className="cp-name" title={r.b2b_list?.title}>{r.b2b_list?.title || '—'}</span></td>
                    <td className="cp-num" title={fmtRialTitle(r.b2b_rial, r.b2b_list?.title)}>
                      {fmtToman(r.b2b_rial)}
                    </td>
                  </tr>
                ))}
                {filteredRkB2b.length === 0 && (
                  <tr>
                    <td colSpan={7} className="u-note" style={{ textAlign: 'center', padding: 24 }}>
                      {loading ? 'در حال دریافت نرخ‌های B2B راهکاران…' : 'کالایی با این فیلترها پیدا نشد.'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* TAB 4: KARAMAD PRICE TYPES */}
      {tab === 'karamad' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>کارآمد</h2>
              <small>
                {kdSection?.meta
                  ? `${n0(filteredKdItems.length)} کالا · جدیدترین نرخ ثبت‌شده هر کالا`
                  : 'در حال بارگذاری نرخ‌های کارآمد…'}
              </small>
            </div>
          </div>

          <div className="cp-filters">
            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد، نام کالا یا برند…"
              value={kdItemSearch}
              onChange={(e) => setKdItemSearch(e.target.value)}
            />
            <span className="u-pill muted">{n0(filteredKdItems.length)} کالا</span>
          </div>

          {kdSectionLoading && <div className="u-pending">در حال دریافت اقلام بخش قیمت…</div>}
          {kdSectionError && <div className="u-pending err">{kdSectionError}</div>}

          {!kdSectionLoading && !kdSectionError && (
            <div className="u-table-wrap cp-scroll-box">
              <table className="u-table cp-table">
                <thead>
                  <tr>
                    <SortTh label="کد کالا" sortKey="code" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                    <SortTh label="نام کالا" sortKey="name" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                    <SortTh label="گروه کالا" sortKey="category" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                    <SortTh label="برند" sortKey="brand" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                    <SortTh label="پکیجینگ" sub="تومان" sortKey="packaging_rial" sort={kdItemSort} onSort={(k) => toggleSortState(setKdItemSort, k)} />
                    <SortTh label="قیمت چکی" sub="تومان" sortKey="price" sort={kdItemSort} onSort={(k) => toggleSortState(setKdItemSort, k)} />
                    <SortTh label="قیمت نقدی" sub="۲۲٪-" sortKey="cash_price" sort={kdItemSort} onSort={(k) => toggleSortState(setKdItemSort, k)} />
                  </tr>
                </thead>
                <tbody>
                  {filteredKdItems.map((it) => (
                    <tr key={`${it.code}-${it.branch_id}`}>
                      <td><span className="cp-code">{it.code}</span></td>
                      <td>
                        <span className="cp-name-wrap">
                          <span className="cp-name" title={it.name}>{it.name}</span>
                          {it._variantCount > 1 && (
                            <span
                              className="cp-var-badge"
                              title={`شامل ${n0(it._variantCount)} مدل هم‌قیمت${it._variantNames?.length ? `: ${it._variantNames.join('، ')}` : ''}`}
                            >
                              {n0(it._variantCount)} مدل
                            </span>
                          )}
                        </span>
                      </td>
                      <td>{it.category}</td>
                      <td>{it.brand}</td>
                      <td className="cp-num" title={fmtRialTitle(it.packaging_rial, 'بهای پکیجینگ (دیتابیس راهکاران)')}>
                        {fmtToman(it.packaging_rial)}
                      </td>
                      <td className="cp-num" title={fmtRialTitle(it.price, 'کارآمد چکی')}>{fmtToman(it.price)}</td>
                      <td className="cp-num" title={fmtRialTitle(karamadCashRial(it.price), 'کارآمد نقدی (۲۲٪ کسر از قیمت چکی)')}>{fmtToman(karamadCashRial(it.price))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

        </section>
      )}

    </div>
  )
}
