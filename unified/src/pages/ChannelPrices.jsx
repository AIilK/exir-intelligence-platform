import { Fragment, useCallback, useDeferredValue, useEffect, useMemo, useState } from 'react'
import { faDigits, n0, qs } from '../data.js'
import { toEnDigits } from '../jalali.js'
import './channel-prices.css'

const API = '/api/v1/finance/channel-prices'
const ROW_CAP = 100
const ROW_STEP = 200
const CLIENT_CACHE_TTL = 5 * 60 * 1000
const overviewCache = new Map()
const sectionCache = new Map()

const TABS = [
  { key: 'matrix', label: 'مقایسه قیمت کانال‌ها' },
  { key: 'chains', label: 'فروشگاه‌های زنجیره‌ای' },
  { key: 'rahkaran', label: 'لیست‌های قیمت راهکاران' },
  { key: 'karamad', label: 'بخش‌های قیمت کارآمد' },
  { key: 'compare', label: 'مقایسه بخش‌های قیمت' },
]

const CHANNEL_FILTERS = [
  { key: 'all', label: 'همه کالاها' },
  { key: 'b2b', label: 'دارای B2B (راهکاران)' },
  { key: 'hybrid', label: 'دارای هیبرید' },
  { key: 'internet', label: 'دارای اینترنتی' },
  { key: 'chain', label: 'دارای زنجیره‌ای' },
  { key: 'export', label: 'دارای صادراتی' },
  { key: 'matched', label: 'موجود در هر دو سیستم' },
]

const RK_CHANNEL_FILTERS = [
  { key: 'all', label: 'همه' },
  { key: 'b2b', label: 'B2B' },
  { key: 'hybrid', label: 'هیبرید' },
  { key: 'internet', label: 'اینترنتی' },
  { key: 'chain', label: 'زنجیره‌ای' },
  { key: 'export', label: 'صادراتی' },
]

const KD_CHANNEL_FILTERS = [
  { key: 'all', label: 'همه' },
  { key: 'hybrid', label: 'هیبرید تهران' },
  { key: 'chain', label: 'زنجیره‌ای' },
  { key: 'internet', label: 'اینترنتی' },
]

function normText(v) {
  return toEnDigits(v ?? '')
    .replace(/ي/g, 'ی')
    .replace(/ك/g, 'ک')
    .replace(/\u200c/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase()
}

function tomanVal(rial) {
  if (typeof rial !== 'number' || !Number.isFinite(rial) || rial <= 0) return null
  return Math.round(rial / 10)
}

function fmtToman(rial) {
  const t = tomanVal(rial)
  return t === null ? '—' : n0(t)
}

function fmtRialTitle(rial, extra = '') {
  if (typeof rial !== 'number' || !Number.isFinite(rial) || rial <= 0) return extra || undefined
  const base = `${n0(rial)} ریال (${n0(Math.round(rial / 10))} تومان)`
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
  const [includeExpired, setIncludeExpired] = useState(false)
  const [downloading, setDownloading] = useState(false)

  // Tab 1: Matrix filters & sorting
  const [search, setSearch] = useState('')
  const [brand, setBrand] = useState('all')
  const [category, setCategory] = useState('all')
  const [channelFilter, setChannelFilter] = useState('all')
  const [matrixSort, setMatrixSort] = useState({ key: 'code', dir: 1 })
  const [matrixLimit, setMatrixLimit] = useState(ROW_CAP)
  const [expandedCode, setExpandedCode] = useState(null)
  const [detailCache, setDetailCache] = useState({})
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')

  // Tab 2: Chain stores matrix
  const [chainSearch, setChainSearch] = useState('')
  const [chainBrand, setChainBrand] = useState('all')
  const [chainCategory, setChainCategory] = useState('all')
  const [chainSort, setChainSort] = useState({ key: 'code', dir: 1 })
  const [chainLimit, setChainLimit] = useState(ROW_CAP)

  // Tab 3: Rahkaran price lists
  const [rkChannelFilter, setRkChannelFilter] = useState('all')
  const [rkSearch, setRkSearch] = useState('')
  const [selectedRkId, setSelectedRkId] = useState(null)
  const [rkSection, setRkSection] = useState(null)
  const [rkSectionLoading, setRkSectionLoading] = useState(false)
  const [rkSectionError, setRkSectionError] = useState('')
  const [rkItemSearch, setRkItemSearch] = useState('')
  const [rkItemSort, setRkItemSort] = useState({ key: 'code', dir: 1 })
  const [rkItemLimit, setRkItemLimit] = useState(ROW_CAP)

  // Tab 3: Karamad price types
  const [kdChannelFilter, setKdChannelFilter] = useState('all')
  const [kdSearch, setKdSearch] = useState('')
  const [selectedKdId, setSelectedKdId] = useState(null)
  const [selectedKdBranch, setSelectedKdBranch] = useState(null)
  const [kdSection, setKdSection] = useState(null)
  const [kdSectionLoading, setKdSectionLoading] = useState(false)
  const [kdSectionError, setKdSectionError] = useState('')
  const [kdItemSearch, setKdItemSearch] = useState('')
  const [kdItemSort, setKdItemSort] = useState({ key: 'code', dir: 1 })
  const [kdItemLimit, setKdItemLimit] = useState(ROW_CAP)

  // Tab 4: Multi-section comparator
  const [compTokens, setCompTokens] = useState([])
  const [compAddSource, setCompAddSource] = useState('karamad')
  const [compAddId, setCompAddId] = useState('')
  const [compData, setCompData] = useState(null)
  const [compLoading, setCompLoading] = useState(false)
  const [compError, setCompError] = useState('')
  const [compSearch, setCompSearch] = useState('')
  const [compOnlyOverlap, setCompOnlyOverlap] = useState(false)
  const [compSort, setCompSort] = useState({ key: 'diff_pct', dir: -1 })
  const [compLimit, setCompLimit] = useState(ROW_CAP)

  const loadOverview = useCallback(
    async (refresh = false, expiredFlag = includeExpired) => {
      const cacheKey = expiredFlag ? 'with_expired' : 'active'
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
          include_expired: expiredFlag ? 'true' : undefined,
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
    },
    [includeExpired],
  )

  useEffect(() => {
    loadOverview(false, includeExpired)
  }, [loadOverview, includeExpired])

  // Auto-select first Rahkaran list & Karamad type + default comparator preset once data arrives
  useEffect(() => {
    if (!data) return
    if (selectedRkId === null && data.rahkaran_lists?.length) {
      const preferred = data.rahkaran_lists.find((x) => x.channel === 'hybrid' && x.item_count > 100) || data.rahkaran_lists[0]
      if (preferred) setSelectedRkId(preferred.price_list_id)
    }
    if (selectedKdId === null && data.karamad_types?.length) {
      const preferred = data.karamad_types.find((x) => x.price_type_id === 1) || data.karamad_types.find((x) => x.goods_count > 0)
      if (preferred) setSelectedKdId(preferred.price_type_id)
    }
    if (compTokens.length === 0) {
      const defaults = []
      const rkHyb = (data.rahkaran_lists || []).find((x) => x.is_active && x.channel === 'hybrid' && x.item_count > 500)
      const rkB2b = (data.rahkaran_lists || []).find((x) => x.is_active && x.is_official_b2b && x.item_count > 100)
        || (data.rahkaran_lists || []).find((x) => x.is_active && x.channel === 'b2b' && x.item_count > 100)
      if (rkB2b) defaults.push(`rahkaran:${rkB2b.price_list_id}`)
      if (rkHyb) defaults.push(`rahkaran:${rkHyb.price_list_id}`)
      const kdIds = new Set((data.karamad_types || []).filter((x) => x.goods_count > 0).map((x) => x.price_type_id))
      if (kdIds.has(1)) defaults.push('karamad:1')
      if (kdIds.has(44)) defaults.push('karamad:44')
      if (kdIds.has(17)) defaults.push('karamad:17')
      if (kdIds.has(19)) defaults.push('karamad:19')
      if (defaults.length >= 2) setCompTokens(defaults.slice(0, 6))
    }
  }, [data, selectedRkId, selectedKdId, compTokens.length])

  // Load Rahkaran section items
  useEffect(() => {
    if (tab !== 'rahkaran' || !selectedRkId) return undefined
    const sKey = `rk:${selectedRkId}`
    const hit = sectionCache.get(sKey)
    if (hit && Date.now() - hit.at < CLIENT_CACHE_TTL) {
      setRkSection(hit.data)
      setRkSectionLoading(false)
      setRkSectionError('')
      setRkItemLimit(ROW_CAP)
      return undefined
    }
    let alive = true
    setRkSectionLoading(true)
    setRkSectionError('')
    setRkItemLimit(ROW_CAP)
    fetch(`${API}/section?source=rahkaran&section_id=${selectedRkId}`, { credentials: 'include' })
      .then(async (r) => {
        const j = await r.json().catch(() => ({}))
        if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
        return j
      })
      .then((j) => {
        sectionCache.set(sKey, { at: Date.now(), data: j })
        if (alive) setRkSection(j)
      })
      .catch((e) => alive && setRkSectionError(e.message || 'خطا در دریافت اقلام لیست'))
      .finally(() => alive && setRkSectionLoading(false))
    return () => { alive = false }
  }, [tab, selectedRkId])

  // Load Karamad section items
  useEffect(() => {
    if (tab !== 'karamad' || !selectedKdId) return undefined
    const sKey = `kd:${selectedKdId}:${selectedKdBranch ?? 'latest'}`
    const hit = sectionCache.get(sKey)
    if (hit && Date.now() - hit.at < CLIENT_CACHE_TTL) {
      setKdSection(hit.data)
      setKdSectionLoading(false)
      setKdSectionError('')
      setKdItemLimit(ROW_CAP)
      return undefined
    }
    let alive = true
    setKdSectionLoading(true)
    setKdSectionError('')
    setKdItemLimit(ROW_CAP)
    const query = qs({
      source: 'karamad',
      section_id: selectedKdId,
      branch_id: selectedKdBranch !== null ? selectedKdBranch : undefined,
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
  }, [tab, selectedKdId, selectedKdBranch])

  // Load comparison when compTokens change on compare tab
  useEffect(() => {
    if (tab !== 'compare') return undefined
    if (compTokens.length < 2) {
      setCompData(null)
      return undefined
    }
    let alive = true
    setCompLoading(true)
    setCompError('')
    setCompLimit(ROW_CAP)
    fetch(`${API}/compare?sections=${encodeURIComponent(compTokens.join(','))}`, { credentials: 'include' })
      .then(async (r) => {
        const j = await r.json().catch(() => ({}))
        if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
        return j
      })
      .then((j) => alive && setCompData(j))
      .catch((e) => alive && setCompError(e.message || 'خطا در مقایسه بخش‌ها'))
      .finally(() => alive && setCompLoading(false))
    return () => { alive = false }
  }, [tab, compTokens])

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
  const deferredRkItemSearch = useDeferredValue(rkItemSearch)
  const deferredKdItemSearch = useDeferredValue(kdItemSearch)
  const deferredCompSearch = useDeferredValue(compSearch)

  const filteredMatrix = useMemo(() => {
    const rows = data?.matrix || []
    const q = normText(deferredSearch)
    const filtered = rows.filter((r) => {
      if (channelFilter === 'b2b' && !r.b2b_rial) return false
      if (channelFilter === 'hybrid_rahkaran' && !r.hybrid_rahkaran_rial) return false
      if (channelFilter === 'hybrid_karamad' && !r.hybrid_karamad_rial) return false
      if (channelFilter === 'hybrid' && !r.hybrid_rahkaran_rial && !r.hybrid_karamad_rial) return false
      if (channelFilter === 'internet' && !r.internet_rial) return false
      if (channelFilter === 'chain' && !r.chain_min_rial) return false
      if (channelFilter === 'export' && !r.export_price) return false
      if (channelFilter === 'matched' && !(r.in_rahkaran && r.in_karamad)) return false
      if (brand !== 'all' && r.brand !== brand) return false
      if (category !== 'all' && r.category !== category) return false
      if (q) {
        const hay = normText(`${r.code} ${r.name} ${r.brand}`)
        if (!hay.includes(q)) return false
      }
      return true
    })
    return sortList(filtered, matrixSort)
  }, [data, deferredSearch, brand, category, channelFilter, matrixSort])

  const filteredChains = useMemo(() => {
    const rows = (data?.matrix || []).filter((r) => r.chain_count > 0)
    const q = normText(deferredChainSearch)
    const filtered = rows.filter((r) => {
      if (chainBrand !== 'all' && r.brand !== chainBrand) return false
      if (chainCategory !== 'all' && r.category !== chainCategory) return false
      if (q && !normText(`${r.code} ${r.name} ${r.brand}`).includes(q)) return false
      return true
    })
    const getters = {}
    for (const c of data?.chain_columns || []) {
      getters[`ch:${c.price_type_id}`] = (r) => r.chain_prices?.[String(c.price_type_id)] ?? null
    }
    return sortList(filtered, chainSort, getters)
  }, [data, deferredChainSearch, chainBrand, chainCategory, chainSort])

  const filteredRkLists = useMemo(() => {
    const q = normText(rkSearch)
    return (data?.rahkaran_lists || []).filter((pl) => {
      if (rkChannelFilter !== 'all' && pl.channel !== rkChannelFilter) return false
      if (q && !normText(`${pl.number} ${pl.title} ${pl.customer_groups}`).includes(q)) return false
      return true
    })
  }, [data, rkChannelFilter, rkSearch])

  const filteredRkItems = useMemo(() => {
    const q = normText(deferredRkItemSearch)
    const list = (rkSection?.items || []).filter(
      (it) => !q || normText(`${it.code} ${it.name} ${it.brand}`).includes(q),
    )
    return sortList(list, rkItemSort)
  }, [rkSection, deferredRkItemSearch, rkItemSort])

  const filteredKdTypes = useMemo(() => {
    const q = normText(kdSearch)
    return (data?.karamad_types || []).filter((t) => {
      if (kdChannelFilter !== 'all' && t.channel !== kdChannelFilter) return false
      if (q && !normText(`${t.code} ${t.name} ${t.primary_branch_name}`).includes(q)) return false
      return true
    })
  }, [data, kdChannelFilter, kdSearch])

  const filteredKdItems = useMemo(() => {
    const q = normText(deferredKdItemSearch)
    const list = (kdSection?.items || []).filter(
      (it) => !q || normText(`${it.code} ${it.name} ${it.brand} ${it.branch_name}`).includes(q),
    )
    return sortList(list, kdItemSort)
  }, [kdSection, deferredKdItemSearch, kdItemSort])

  const filteredCompRows = useMemo(() => {
    const q = normText(deferredCompSearch)
    const rows = (compData?.rows || []).filter((r) => {
      if (compOnlyOverlap && r.present_count < 2) return false
      if (q && !normText(`${r.code} ${r.name} ${r.brand}`).includes(q)) return false
      return true
    })
    const dynamicGetters = {}
    for (const col of compData?.columns || []) {
      dynamicGetters[`col:${col.key}`] = (r) => r.prices?.[col.key] ?? null
    }
    return sortList(rows, compSort, dynamicGetters)
  }, [compData, deferredCompSearch, compOnlyOverlap, compSort])

  const sectionLabelOf = useCallback(
    (token) => {
      const [src, idStr] = token.split(':')
      const id = Number(idStr)
      if (src === 'rahkaran') {
        const pl = (data?.rahkaran_lists || []).find((x) => x.price_list_id === id)
        return pl ? `راهکاران: ${pl.title} (#${faDigits(pl.number)})` : token
      }
      const pt = (data?.karamad_types || []).find((x) => x.price_type_id === id)
      return pt ? `کارآمد: ${pt.name}` : token
    },
    [data],
  )

  const handleAddCompareSection = () => {
    if (!compAddId || compTokens.length >= 6) return
    const tok = `${compAddSource}:${compAddId}`
    if (!compTokens.includes(tok)) {
      setCompTokens((prev) => [...prev, tok])
    }
  }

  const applyPresetMain = () => {
    const list = []
    const rkB2b = (data?.rahkaran_lists || []).find((x) => x.is_active && x.is_official_b2b && x.item_count > 100)
      || (data?.rahkaran_lists || []).find((x) => x.is_active && x.channel === 'b2b' && x.item_count > 100)
    const rkHyb = (data?.rahkaran_lists || []).find((x) => x.is_active && x.channel === 'hybrid' && x.item_count > 500)
    if (rkB2b) list.push(`rahkaran:${rkB2b.price_list_id}`)
    if (rkHyb) list.push(`rahkaran:${rkHyb.price_list_id}`)
    const activeKd = new Set((data?.karamad_types || []).filter((x) => x.goods_count > 0).map((x) => x.price_type_id))
    for (const id of [1, 44, 17, 19]) {
      if (activeKd.has(id) && list.length < 6) list.push(`karamad:${id}`)
    }
    if (list.length >= 2) setCompTokens(list)
  }

  const applyPresetChains = () => {
    const activeKd = new Set((data?.karamad_types || []).filter((x) => x.goods_count > 0).map((x) => x.price_type_id))
    const list = [19, 13, 16, 17, 18, 39].filter((id) => activeKd.has(id)).map((id) => `karamad:${id}`)
    if (list.length >= 2) setCompTokens(list)
  }

  const s = data?.summary

  return (
    <div className="u-page">
      {loading && <div className="u-loadbar" />}

      <header className="u-head">
        <div>
          <div className="u-crumb">مالی و خزانه / قیمت کانال‌ها و لیست قیمت‌ها</div>
          <h1>قیمت کانال‌ها و لیست قیمت‌ها</h1>
          <p>
            مشاهده یکپارچه نرخ فروش همه کانال‌ها (B2B، هیبرید، فروشگاه‌های زنجیره‌ای، اینترنتی و صادرات دلاری) به تفکیک بخش‌های رسمی راهکاران و کارآمد
            {` · جدیدترین نرخ‌ها · فقط کالاهای دارای فروش از ${faDigits(data?.sold_from_jalali || '1405/01/01')} به بعد`}
            {data?.generated_at ? ` · آخرین دریافت: ${faDigits(data.generated_at)}` : ''}
          </p>
        </div>
        <div className="u-head-tools">
          <button type="button" className="u-btn" onClick={() => loadOverview(true, includeExpired)} disabled={loading}>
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

      {s && (
        <section className="u-mini-kpis">
          <div className="u-mini">
            <small>کل کالاهای قیمت‌گذاری‌شده</small>
            <b>{n0(s.total_products)}</b>
            <span>{n0(s.matched_products)} کالا مشترک در هر دو سیستم</span>
          </div>
          <div className="u-mini">
            <small>لیست‌های قیمت فعال راهکاران</small>
            <b>{n0(s.active_rahkaran_lists)}</b>
            <span>از مجموع {n0(s.total_rahkaran_lists)} لیست ثبت‌شده</span>
          </div>
          <div className="u-mini">
            <small>بخش‌های قیمت کارآمد</small>
            <b>{n0(s.karamad_active_types)}</b>
            <span>دارای نرخ فعال از {n0(s.karamad_price_types)} نوع قیمت</span>
          </div>
          <div className="u-mini">
            <small>کالاهای دارای قیمت مصرف‌کننده</small>
            <b>{n0(s.consumer_priced_count)}</b>
            <span>ثبت‌شده در جدول قیمت مصرف‌کننده کارآمد</span>
          </div>
        </section>
      )}

      {data?.channels?.length > 0 && (
        <section className="cp-channels" aria-label="خلاصه کانال‌های فروش">
          {data.channels.map((ch) => {
            const isActive = tab === 'matrix' && channelFilter === ch.key
            return (
              <button
                key={ch.key}
                type="button"
                className={`cp-ch-card ${isActive ? 'on' : ''}`}
                onClick={() => {
                  setTab('matrix')
                  setChannelFilter((cur) => (cur === ch.key ? 'all' : ch.key))
                  setMatrixLimit(ROW_CAP)
                }}
              >
                <div className="cp-ch-top">
                  <span>{ch.label}</span>
                  <span className={`u-chip ${ch.erp === 'راهکاران' ? 'sales' : 'fin'}`}>{ch.erp}</span>
                </div>
                <div className="cp-ch-val">
                  <b>{n0(ch.sku_count)}</b>
                  <small>کالا</small>
                </div>
                <div className="cp-ch-sub">{n0(ch.section_count)} بخش / لیست قیمت فعال</div>
              </button>
            )
          })}
        </section>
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
              <h2>ماتریس قیمت کانال‌ها (تومان / ارز صادراتی)</h2>
              <small>روی هر ردیف کلیک کنید تا قیمت آن کالا در همه لیست‌های راهکاران و بخش‌های کارآمد باز شود. (شناور کردن ماوس روی هر قیمت، مبلغ دقیق ریالی و نام لیست منبع را نشان می‌دهد.)</small>
            </div>
            <span className="u-pill muted">{n0(filteredMatrix.length)} کالا</span>
          </div>

          <div className="cp-filters">
            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد کالا، نام کالا یا برند…"
              value={search}
              onChange={(e) => { setSearch(e.target.value); setMatrixLimit(ROW_CAP) }}
            />
            <select
              className="cp-select"
              value={brand}
              onChange={(e) => { setBrand(e.target.value); setMatrixLimit(ROW_CAP) }}
              aria-label="فیلتر برند"
            >
              <option value="all">همه برندها</option>
              {(data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <select
              className="cp-select"
              value={category}
              onChange={(e) => { setCategory(e.target.value); setMatrixLimit(ROW_CAP) }}
              aria-label="فیلتر دسته‌بندی"
            >
              <option value="all">همه دسته‌بندی‌ها</option>
              {(data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <select
              className="cp-select"
              value={channelFilter}
              onChange={(e) => { setChannelFilter(e.target.value); setMatrixLimit(ROW_CAP) }}
              aria-label="فیلتر کانال"
            >
              {CHANNEL_FILTERS.map((cf) => <option key={cf.key} value={cf.key}>{cf.label}</option>)}
            </select>
            {(search || brand !== 'all' || category !== 'all' || channelFilter !== 'all') && (
              <button
                type="button"
                className="u-link-btn"
                onClick={() => {
                  setSearch(''); setBrand('all'); setCategory('all'); setChannelFilter('all'); setMatrixLimit(ROW_CAP)
                }}
              >
                پاک کردن فیلترها
              </button>
            )}
          </div>

          <div className="u-table-wrap">
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <SortTh label="کد کالا" sortKey="code" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="name" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="گروه کالا" sortKey="category" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="برند" sortKey="brand" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                  <SortTh label="B2B راهکاران" sub="تومان" sortKey="b2b_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="هیبرید راهکاران" sub="تومان" sortKey="hybrid_rahkaran_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="هیبرید کارآمد" sub="تهران · تومان" sortKey="hybrid_karamad_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="اینترنتی" sub="تومان" sortKey="internet_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="زنجیره‌ای" sub="حداقل – حداکثر" sortKey="chain_min_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="صادراتی" sub="دلاری" sortKey="export_price" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="مصرف‌کننده" sub="تومان" sortKey="consumer_rial" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="اختلاف هیبرید/B2B" sub="٪" sortKey="spread_hybrid_vs_b2b_pct" sort={matrixSort} onSort={(k) => toggleSortState(setMatrixSort, k)} />
                  <SortTh label="آخرین تاریخ قیمت" sortKey="last_date" sort={matrixSort} onSort={(k, t) => toggleSortState(setMatrixSort, k, t)} isText />
                </tr>
              </thead>
              <tbody>
                {filteredMatrix.slice(0, matrixLimit).map((r) => {
                  const isExp = expandedCode === r.code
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
                    <Fragment key={r.code}>
                      <tr
                        className={`cp-row-click ${isExp ? 'cp-row-active' : ''}`}
                        onClick={() => handleToggleProduct(r.code)}
                      >
                        <td><span className="cp-code">{r.code}</span></td>
                        <td><span className="cp-name" title={r.name}>{r.name || '—'}</span></td>
                        <td>{r.category}</td>
                        <td>{r.brand}</td>
                        <td className="cp-num" title={fmtRialTitle(r.b2b_rial, r.b2b_list?.title)}>
                          {fmtToman(r.b2b_rial)}
                        </td>
                        <td className="cp-num" title={fmtRialTitle(r.hybrid_rahkaran_rial, r.hybrid_rahkaran_list?.title)}>
                          {fmtToman(r.hybrid_rahkaran_rial)}
                        </td>
                        <td className="cp-num" title={fmtRialTitle(r.hybrid_karamad_rial, r.hybrid_karamad_source)}>
                          {fmtToman(r.hybrid_karamad_rial)}
                        </td>
                        <td className="cp-num" title={fmtRialTitle(r.internet_rial, r.internet_karamad_source || 'فروش اینترنتی')}>
                          {fmtToman(r.internet_rial)}
                        </td>
                        <td className="cp-num" title={chainTooltip}>
                          {r.chain_min_rial
                            ? (r.chain_min_rial === r.chain_max_rial
                                ? fmtToman(r.chain_min_rial)
                                : `${fmtToman(r.chain_min_rial)} – ${fmtToman(r.chain_max_rial)}`)
                            : '—'}
                        </td>
                        <td className="cp-num" title={r.export_list?.title}>
                          {fmtForeign(r.export_price, r.export_currency)}
                        </td>
                        <td className="cp-num" title={fmtRialTitle(r.consumer_rial)}>
                          {fmtToman(r.consumer_rial)}
                        </td>
                        <td className="cp-num">
                          {r.spread_hybrid_vs_b2b_pct !== null && r.spread_hybrid_vs_b2b_pct !== undefined ? (
                            <span className={`u-pill ${r.spread_hybrid_vs_b2b_pct >= 0 ? 'good' : 'bad'}`}>
                              {faDigits(r.spread_hybrid_vs_b2b_pct)}٪
                            </span>
                          ) : '—'}
                        </td>
                        <td>{faDigits(r.last_date || '—')}</td>
                      </tr>
                      {isExp && (
                        <tr>
                          <td colSpan={13} className="cp-detail-cell">
                            <ProductDetailPanel
                              code={r.code}
                              detail={detailCache[r.code]}
                              loading={detailLoading && !detailCache[r.code]}
                              error={detailError}
                            />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
                {filteredMatrix.length === 0 && (
                  <tr>
                    <td colSpan={13} className="u-note" style={{ textAlign: 'center', padding: 24 }}>
                      {loading ? 'در حال دریافت لیست قیمت‌ها…' : 'کالایی با این فیلترها پیدا نشد.'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {filteredMatrix.length > matrixLimit && (
            <div className="cp-footer-bar">
              <span className="u-note">نمایش {n0(matrixLimit)} از {n0(filteredMatrix.length)} کالا</span>
              <button type="button" className="u-btn" onClick={() => setMatrixLimit((n) => n + ROW_STEP)}>
                نمایش {n0(ROW_STEP)} ردیف بیشتر
              </button>
            </div>
          )}
        </section>
      )}

      {/* TAB 2: CHAIN STORES MATRIX */}
      {tab === 'chains' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>لیست قیمت فروشگاه‌های زنجیره‌ای (شعبه زنجیره‌ای کارآمد)</h2>
              <small>نرخ مصوب هر فروشگاه زنجیره‌ای در کنار قیمت مرجع هیبرید تهران (تومان)</small>
            </div>
            <span className="u-pill muted">{n0(filteredChains.length)} کالا</span>
          </div>

          <div className="cp-filters">
            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد کالا، نام کالا یا برند…"
              value={chainSearch}
              onChange={(e) => { setChainSearch(e.target.value); setChainLimit(ROW_CAP) }}
            />
            <select
              className="cp-select"
              value={chainBrand}
              onChange={(e) => { setChainBrand(e.target.value); setChainLimit(ROW_CAP) }}
              aria-label="فیلتر برند"
            >
              <option value="all">همه برندها</option>
              {(data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <select
              className="cp-select"
              value={chainCategory}
              onChange={(e) => { setChainCategory(e.target.value); setChainLimit(ROW_CAP) }}
              aria-label="فیلتر گروه کالا"
            >
              <option value="all">همه گروه‌های کالا</option>
              {(data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            {(chainSearch || chainBrand !== 'all' || chainCategory !== 'all') && (
              <button
                type="button"
                className="u-link-btn"
                onClick={() => { setChainSearch(''); setChainBrand('all'); setChainCategory('all'); setChainLimit(ROW_CAP) }}
              >
                پاک کردن فیلترها
              </button>
            )}
          </div>

          <div className="u-table-wrap">
            <table className="u-table cp-table">
              <thead>
                <tr>
                  <SortTh label="کد کالا" sortKey="code" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="name" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="گروه کالا" sortKey="category" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="برند" sortKey="brand" sort={chainSort} onSort={(k, t) => toggleSortState(setChainSort, k, t)} isText />
                  <SortTh label="هیبرید تهران" sub="تومان" sortKey="hybrid_karamad_rial" sort={chainSort} onSort={(k) => toggleSortState(setChainSort, k)} />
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
                {filteredChains.slice(0, chainLimit).map((r) => (
                  <tr key={r.code}>
                    <td><span className="cp-code">{r.code}</span></td>
                    <td><span className="cp-name" title={r.name}>{r.name || '—'}</span></td>
                    <td>{r.category}</td>
                    <td>{r.brand}</td>
                    <td className="cp-num" title={fmtRialTitle(r.hybrid_karamad_rial, r.hybrid_karamad_source)}>
                      {fmtToman(r.hybrid_karamad_rial)}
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
                    <td colSpan={5 + (data?.chain_columns?.length || 0)} className="u-note" style={{ textAlign: 'center', padding: 24 }}>
                      کالایی با این فیلترها پیدا نشد.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {filteredChains.length > chainLimit && (
            <div className="cp-footer-bar">
              <span className="u-note">نمایش {n0(chainLimit)} از {n0(filteredChains.length)} کالا</span>
              <button type="button" className="u-btn" onClick={() => setChainLimit((n) => n + ROW_STEP)}>
                نمایش {n0(ROW_STEP)} ردیف بیشتر
              </button>
            </div>
          )}
        </section>
      )}

      {/* TAB 2: RAHKARAN PRICE LISTS */}
      {tab === 'rahkaran' && (
        <div className="cp-split">
          <section className="u-card">
            <div className="u-card-head">
              <div>
                <h2>لیست‌های قیمت راهکاران</h2>
                <small>{n0(filteredRkLists.length)} لیست قیمت</small>
              </div>
              <label className="u-note" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={includeExpired}
                  onChange={(e) => setIncludeExpired(e.target.checked)}
                />
                <span>نمایش لیست‌های منقضی‌شده</span>
              </label>
            </div>

            <div className="cp-pills">
              {RK_CHANNEL_FILTERS.map((f) => (
                <button
                  key={f.key}
                  type="button"
                  className={`cp-pill-btn ${rkChannelFilter === f.key ? 'on' : ''}`}
                  onClick={() => setRkChannelFilter(f.key)}
                >
                  {f.label}
                </button>
              ))}
            </div>

            <input
              type="search"
              className="cp-input"
              style={{ maxWidth: 'none' }}
              placeholder="جستجو در عنوان، شماره یا گروه مشتریان…"
              value={rkSearch}
              onChange={(e) => setRkSearch(e.target.value)}
            />

            <div className="cp-sec-list">
              {filteredRkLists.map((pl) => (
                <button
                  key={pl.price_list_id}
                  type="button"
                  className={`cp-sec-item ${selectedRkId === pl.price_list_id ? 'on' : ''}`}
                  onClick={() => setSelectedRkId(pl.price_list_id)}
                >
                  <div className="cp-sec-item-top">
                    <b className="cp-sec-title" title={pl.title}>{pl.title}</b>
                    <span className={`u-pill ${channelPillClass(pl.channel)}`}>{pl.channel_label}</span>
                  </div>
                  <div className="cp-sec-item-meta">
                    <span>#{faDigits(pl.number)}</span>
                    <span>·</span>
                    <span>{n0(pl.item_count)} کالا</span>
                    <span>·</span>
                    <span>{pl.currency}</span>
                    <span>·</span>
                    <span>{faDigits(pl.start_date || '—')}</span>
                    {!pl.is_active && <span className="t-bad">منقضی</span>}
                  </div>
                  {pl.customer_groups && (
                    <div className="cp-sec-groups" title={pl.customer_groups}>{pl.customer_groups}</div>
                  )}
                </button>
              ))}
            </div>
          </section>

          <section className="u-card">
            <div className="u-card-head">
              <div>
                <h2>{rkSection?.meta?.title || 'اقلام لیست قیمت'}</h2>
                <small>
                  {rkSection?.meta
                    ? `#${faDigits(rkSection.meta.number)} · ${rkSection.meta.channel_label} · ارز: ${rkSection.meta.currency} · ${n0(filteredRkItems.length)} کالا`
                    : 'یک لیست قیمت از سمت راست انتخاب کنید'}
                </small>
              </div>
              {rkSection?.meta && (
                <button
                  type="button"
                  className="u-btn ghost"
                  onClick={() => {
                    const tok = `rahkaran:${rkSection.meta.price_list_id}`
                    if (!compTokens.includes(tok) && compTokens.length < 6) setCompTokens((p) => [...p, tok])
                    setTab('compare')
                  }}
                >
                  افزودن به مقایسه
                </button>
              )}
            </div>

            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد، نام کالا یا برند در این لیست…"
              value={rkItemSearch}
              onChange={(e) => { setRkItemSearch(e.target.value); setRkItemLimit(ROW_CAP) }}
            />

            {rkSectionLoading && <div className="u-pending">در حال دریافت اقلام لیست قیمت…</div>}
            {rkSectionError && <div className="u-pending err">{rkSectionError}</div>}

            {!rkSectionLoading && !rkSectionError && (
              <div className="u-table-wrap">
                <table className="u-table cp-table">
                  <thead>
                    <tr>
                      <SortTh label="کد کالا" sortKey="code" sort={rkItemSort} onSort={(k, t) => toggleSortState(setRkItemSort, k, t)} isText />
                      <SortTh label="نام کالا" sortKey="name" sort={rkItemSort} onSort={(k, t) => toggleSortState(setRkItemSort, k, t)} isText />
                      <SortTh label="گروه کالا" sortKey="category" sort={rkItemSort} onSort={(k, t) => toggleSortState(setRkItemSort, k, t)} isText />
                      <SortTh label="برند" sortKey="brand" sort={rkItemSort} onSort={(k, t) => toggleSortState(setRkItemSort, k, t)} isText />
                      <th>واحد</th>
                      <SortTh label="قیمت لیست" sub={rkSection?.meta?.currency_ref === 1 ? 'تومان' : rkSection?.meta?.currency} sortKey="fee" sort={rkItemSort} onSort={(k) => toggleSortState(setRkItemSort, k)} />
                      <SortTh label="مصرف‌کننده کارآمد" sub="تومان" sortKey="consumer_price" sort={rkItemSort} onSort={(k) => toggleSortState(setRkItemSort, k)} />
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRkItems.slice(0, rkItemLimit).map((it) => (
                      <tr key={`${it.code}-${it.unit}`}>
                        <td><span className="cp-code">{it.code}</span></td>
                        <td><span className="cp-name" title={it.name}>{it.name}</span></td>
                        <td>{it.category}</td>
                        <td>{it.brand}</td>
                        <td>{it.unit}</td>
                        <td className="cp-num" title={it.currency_ref === 1 ? fmtRialTitle(it.fee) : undefined}>
                          {it.currency_ref === 1 ? fmtToman(it.fee) : fmtForeign(it.fee, it.currency)}
                        </td>
                        <td className="cp-num" title={fmtRialTitle(it.consumer_price)}>
                          {fmtToman(it.consumer_price)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {filteredRkItems.length > rkItemLimit && (
              <div className="cp-footer-bar">
                <span className="u-note">نمایش {n0(rkItemLimit)} از {n0(filteredRkItems.length)} کالا</span>
                <button type="button" className="u-btn" onClick={() => setRkItemLimit((n) => n + ROW_STEP)}>
                  نمایش {n0(ROW_STEP)} ردیف بیشتر
                </button>
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 3: KARAMAD PRICE TYPES */}
      {tab === 'karamad' && (
        <div className="cp-split">
          <section className="u-card">
            <div className="u-card-head">
              <div>
                <h2>بخش‌های قیمت کارآمد</h2>
                <small>{n0(filteredKdTypes.length)} نوع قیمت</small>
              </div>
            </div>

            <div className="cp-pills">
              {KD_CHANNEL_FILTERS.map((f) => (
                <button
                  key={f.key}
                  type="button"
                  className={`cp-pill-btn ${kdChannelFilter === f.key ? 'on' : ''}`}
                  onClick={() => setKdChannelFilter(f.key)}
                >
                  {f.label}
                </button>
              ))}
            </div>

            <input
              type="search"
              className="cp-input"
              style={{ maxWidth: 'none' }}
              placeholder="جستجو در نام بخش قیمت یا شعبه…"
              value={kdSearch}
              onChange={(e) => setKdSearch(e.target.value)}
            />

            <div className="cp-sec-list">
              {filteredKdTypes.map((pt) => (
                <button
                  key={pt.price_type_id}
                  type="button"
                  className={`cp-sec-item ${selectedKdId === pt.price_type_id ? 'on' : ''}`}
                  onClick={() => {
                    setSelectedKdId(pt.price_type_id)
                    setSelectedKdBranch(null)
                  }}
                >
                  <div className="cp-sec-item-top">
                    <b className="cp-sec-title" title={pt.name}>{pt.name}</b>
                    <span className={`u-pill ${channelPillClass(pt.channel)}`}>{pt.channel_label}</span>
                  </div>
                  <div className="cp-sec-item-meta">
                    <span>کد {faDigits(pt.code)}</span>
                    <span>·</span>
                    <span>{n0(pt.goods_count)} کالا</span>
                    {pt.primary_branch_name && (
                      <>
                        <span>·</span>
                        <span>{pt.primary_branch_name}</span>
                      </>
                    )}
                  </div>
                </button>
              ))}
            </div>
          </section>

          <section className="u-card">
            <div className="u-card-head">
              <div>
                <h2>{kdSection?.meta?.name || 'اقلام بخش قیمت کارآمد'}</h2>
                <small>
                  {kdSection?.meta
                    ? `${kdSection.meta.channel_label} · ${n0(filteredKdItems.length)} کالا`
                    : 'یک بخش قیمت از سمت راست انتخاب کنید'}
                </small>
              </div>
              <div className="u-row-gap">
                {kdSection?.branches?.length > 0 && (
                  <select
                    className="cp-select"
                    value={selectedKdBranch === null ? 'latest' : String(selectedKdBranch)}
                    onChange={(e) => setSelectedKdBranch(e.target.value === 'latest' ? null : Number(e.target.value))}
                    aria-label="انتخاب شعبه"
                  >
                    <option value="latest">جدیدترین نرخ هر کالا (بین همه شعب)</option>
                    {kdSection.branches.map((b) => (
                      <option key={b.branch_id} value={String(b.branch_id)}>
                        {b.branch_name} ({n0(b.count)} کالا)
                      </option>
                    ))}
                    {kdSection.branches.length > 1 && <option value="0">همه شعب ({n0(kdSection.meta.total_rows)} ردیف)</option>}
                  </select>
                )}
                {kdSection?.meta && (
                  <button
                    type="button"
                    className="u-btn ghost"
                    onClick={() => {
                      const br = kdSection.selected_branch_id
                      const tok = br ? `karamad:${kdSection.meta.price_type_id}:${br}` : `karamad:${kdSection.meta.price_type_id}`
                      if (!compTokens.includes(tok) && compTokens.length < 6) setCompTokens((p) => [...p, tok])
                      setTab('compare')
                    }}
                  >
                    افزودن به مقایسه
                  </button>
                )}
              </div>
            </div>

            <input
              type="search"
              className="cp-input"
              placeholder="جستجوی کد، نام کالا، برند یا شعبه…"
              value={kdItemSearch}
              onChange={(e) => { setKdItemSearch(e.target.value); setKdItemLimit(ROW_CAP) }}
            />

            {kdSectionLoading && <div className="u-pending">در حال دریافت اقلام بخش قیمت…</div>}
            {kdSectionError && <div className="u-pending err">{kdSectionError}</div>}

            {!kdSectionLoading && !kdSectionError && (
              <div className="u-table-wrap">
                <table className="u-table cp-table">
                  <thead>
                    <tr>
                      <SortTh label="کد کالا" sortKey="code" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                      <SortTh label="نام کالا" sortKey="name" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                      <SortTh label="گروه کالا" sortKey="category" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                      <SortTh label="برند" sortKey="brand" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                      <SortTh label="شعبه" sortKey="branch_name" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                      <SortTh label="تاریخ قیمت" sortKey="last_date" sort={kdItemSort} onSort={(k, t) => toggleSortState(setKdItemSort, k, t)} isText />
                      <SortTh label="قیمت بخش" sub="تومان" sortKey="price" sort={kdItemSort} onSort={(k) => toggleSortState(setKdItemSort, k)} />
                      <SortTh label="مصرف‌کننده" sub="تومان" sortKey="consumer_price" sort={kdItemSort} onSort={(k) => toggleSortState(setKdItemSort, k)} />
                    </tr>
                  </thead>
                  <tbody>
                    {filteredKdItems.slice(0, kdItemLimit).map((it) => (
                      <tr key={`${it.code}-${it.branch_id}`}>
                        <td><span className="cp-code">{it.code}</span></td>
                        <td><span className="cp-name" title={it.name}>{it.name}</span></td>
                        <td>{it.category}</td>
                        <td>{it.brand}</td>
                        <td>{it.branch_name}</td>
                        <td>{faDigits(it.last_date || '—')}</td>
                        <td className="cp-num" title={fmtRialTitle(it.price)}>{fmtToman(it.price)}</td>
                        <td className="cp-num" title={fmtRialTitle(it.consumer_price)}>{fmtToman(it.consumer_price)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {filteredKdItems.length > kdItemLimit && (
              <div className="cp-footer-bar">
                <span className="u-note">نمایش {n0(kdItemLimit)} از {n0(filteredKdItems.length)} ردیف</span>
                <button type="button" className="u-btn" onClick={() => setKdItemLimit((n) => n + ROW_STEP)}>
                  نمایش {n0(ROW_STEP)} ردیف بیشتر
                </button>
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 4: MULTI-SECTION COMPARATOR */}
      {tab === 'compare' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>مقایسه ستونی بخش‌های قیمت (۲ تا ۶ بخش)</h2>
              <small>هر ترکیب دلخواهی از لیست‌های راهکاران و بخش‌های کارآمد (مثل هیبرید، خانومی، هایپراستار، خرده‌فروش) را کنار هم مقایسه کنید.</small>
            </div>
            <div className="u-row-gap">
              <button type="button" className="u-btn ghost" onClick={applyPresetMain}>
                پیشنهاد: کانال‌های اصلی
              </button>
              <button type="button" className="u-btn ghost" onClick={applyPresetChains}>
                پیشنهاد: فروشگاه‌های زنجیره‌ای
              </button>
            </div>
          </div>

          <div className="cp-filters">
            <select
              className="cp-select"
              value={compAddSource}
              onChange={(e) => { setCompAddSource(e.target.value); setCompAddId('') }}
              aria-label="منبع بخش قیمت"
            >
              <option value="karamad">کارآمد</option>
              <option value="rahkaran">راهکاران</option>
            </select>

            <select
              className="cp-select"
              style={{ minWidth: 280, flex: '1 1 280px', maxWidth: 460 }}
              value={compAddId}
              onChange={(e) => setCompAddId(e.target.value)}
              aria-label="انتخاب بخش قیمت برای مقایسه"
            >
              <option value="">انتخاب بخش یا لیست قیمت…</option>
              {compAddSource === 'karamad'
                ? (data?.karamad_types || [])
                    .filter((t) => t.goods_count > 0)
                    .map((t) => (
                      <option key={t.price_type_id} value={t.price_type_id}>
                        {t.name} ({t.channel_label} · {n0(t.goods_count)} کالا)
                      </option>
                    ))
                : (data?.rahkaran_lists || []).map((pl) => (
                    <option key={pl.price_list_id} value={pl.price_list_id}>
                      #{faDigits(pl.number)} {pl.title} ({pl.currency} · {n0(pl.item_count)} کالا)
                    </option>
                  ))}
            </select>

            <button
              type="button"
              className="u-btn primary"
              onClick={handleAddCompareSection}
              disabled={!compAddId || compTokens.length >= 6}
            >
              افزودن به مقایسه ({n0(compTokens.length)}/۶)
            </button>
          </div>

          <div className="cp-comp-chips">
            {compTokens.map((tok) => (
              <span key={tok} className="cp-comp-chip">
                <span>{sectionLabelOf(tok)}</span>
                <button
                  type="button"
                  title="حذف از مقایسه"
                  onClick={() => setCompTokens((prev) => prev.filter((x) => x !== tok))}
                >
                  ×
                </button>
              </span>
            ))}
            {compTokens.length < 2 && <span className="u-note">حداقل ۲ بخش قیمت انتخاب کنید تا جدول مقایسه ساخته شود.</span>}
          </div>

          {compTokens.length >= 2 && (
            <>
              <div className="cp-filters">
                <input
                  type="search"
                  className="cp-input"
                  placeholder="جستجوی کد، نام کالا یا برند در مقایسه…"
                  value={compSearch}
                  onChange={(e) => { setCompSearch(e.target.value); setCompLimit(ROW_CAP) }}
                />
                <label className="u-note" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={compOnlyOverlap}
                    onChange={(e) => setCompOnlyOverlap(e.target.checked)}
                  />
                  <span>فقط کالاهای مشترک (حداقل در ۲ بخش)</span>
                </label>
                <span className="u-pill muted">{n0(filteredCompRows.length)} کالا</span>
              </div>

              {compLoading && <div className="u-pending">در حال محاسبه مقایسه ستونی…</div>}
              {compError && <div className="u-pending err">{compError}</div>}

              {!compLoading && !compError && compData && (
                <div className="u-table-wrap">
                  <table className="u-table cp-table">
                    <thead>
                      <tr>
                        <SortTh label="کد کالا" sortKey="code" sort={compSort} onSort={(k, t) => toggleSortState(setCompSort, k, t)} isText />
                        <SortTh label="نام کالا" sortKey="name" sort={compSort} onSort={(k, t) => toggleSortState(setCompSort, k, t)} isText />
                        <SortTh label="برند" sortKey="brand" sort={compSort} onSort={(k, t) => toggleSortState(setCompSort, k, t)} isText />
                        {compData.columns.map((col) => (
                          <SortTh
                            key={col.key}
                            label={col.short_label}
                            sub={`${col.channel_label} · ${col.currency_ref === 1 ? 'تومان' : col.currency}`}
                            sortKey={`col:${col.key}`}
                            sort={compSort}
                            onSort={(k) => toggleSortState(setCompSort, k)}
                          />
                        ))}
                        <SortTh label="اختلاف (حداکثر − حداقل)" sub="تومان" sortKey="diff_rial" sort={compSort} onSort={(k) => toggleSortState(setCompSort, k)} />
                        <SortTh label="اختلاف ٪" sortKey="diff_pct" sort={compSort} onSort={(k) => toggleSortState(setCompSort, k)} />
                      </tr>
                    </thead>
                    <tbody>
                      {filteredCompRows.slice(0, compLimit).map((r) => (
                        <tr key={r.code}>
                          <td><span className="cp-code">{r.code}</span></td>
                          <td><span className="cp-name" title={r.name}>{r.name}</span></td>
                          <td>{r.brand}</td>
                          {compData.columns.map((col) => {
                            const v = r.prices?.[col.key]
                            return (
                              <td
                                key={col.key}
                                className="cp-num"
                                title={col.currency_ref === 1 ? fmtRialTitle(v) : undefined}
                              >
                                {col.currency_ref === 1 ? fmtToman(v) : fmtForeign(v, col.currency)}
                              </td>
                            )
                          })}
                          <td className="cp-num" title={fmtRialTitle(r.diff_rial)}>
                            {fmtToman(r.diff_rial)}
                          </td>
                          <td className="cp-num">
                            {r.diff_pct !== null && r.diff_pct !== undefined ? (
                              <span className={`u-pill ${r.diff_pct > 25 ? 'warn' : 'good'}`}>
                                {faDigits(r.diff_pct)}٪
                              </span>
                            ) : '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {filteredCompRows.length > compLimit && (
                <div className="cp-footer-bar">
                  <span className="u-note">نمایش {n0(compLimit)} از {n0(filteredCompRows.length)} کالا</span>
                  <button type="button" className="u-btn" onClick={() => setCompLimit((n) => n + ROW_STEP)}>
                    نمایش {n0(ROW_STEP)} ردیف بیشتر
                  </button>
                </div>
              )}
            </>
          )}
        </section>
      )}
    </div>
  )
}
