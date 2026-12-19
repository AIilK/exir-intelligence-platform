import { Fragment, useCallback, useDeferredValue, useEffect, useMemo, useState } from 'react'
import { faDigits, n0, qs } from '../data.js'
import { toEnDigits } from '../jalali.js'
import './channel-prices.css'
import './product-profit.css'

const API = '/api/v1/finance/product-profit'
const ROW_CAP = 100
const ROW_STEP = 200
const CHANNEL_KEYS = ['karamad', 'karamad_cash', 'rahkaran', 'chain', 'online']
const CHANNEL_KEY_SET = new Set(CHANNEL_KEYS)
const MARGIN_CHANNEL_KEYS = new Set(['chain', 'online'])
const KARAMAD_CASH_FACTOR = 0.78
const DEFAULT_CHANNELS = [
  { key: 'karamad', label: 'کارآمد چکی', default_opex_pct: 25, priced_count: 0 },
  { key: 'karamad_cash', label: 'کارآمد نقدی', default_opex_pct: 25, priced_count: 0 },
  { key: 'rahkaran', label: 'راهکاران', default_opex_pct: 15, priced_count: 0 },
  { key: 'chain', label: 'زنجیره‌ای', default_opex_pct: 10, default_margin_pct: 30, priced_count: 0 },
  { key: 'online', label: 'اینترنتی', default_opex_pct: 10, default_margin_pct: 30, priced_count: 0 },
]
const DEFAULT_OPEX = {
  karamad: '25',
  karamad_cash: '25',
  rahkaran: '15',
  chain: '10',
  online: '10',
}
const DEFAULT_CHANNEL_MARGIN = {
  chain: '30',
  online: '30',
}

function displayPctOrDefault(raw, fallback) {
  if (raw !== undefined && raw !== null && String(raw).trim() !== '') {
    return faDigits(raw)
  }
  return faDigits(fallback)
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

function parsePctOrNull(raw) {
  const s = toEnDigits(String(raw ?? '')).trim()
  if (s === '') return null
  const num = Number(s)
  return Number.isFinite(num) ? num : null
}

function parsePctOrZero(raw) {
  const v = parsePctOrNull(raw)
  return v === null ? 0 : v
}

function fmtTomanSigned(rial) {
  if (typeof rial !== 'number' || !Number.isFinite(rial)) return '—'
  const t = Math.round(rial / 10)
  if (t < 0) return `-${n0(Math.abs(t))}`
  return n0(t)
}

function fmtToman(rial) {
  if (typeof rial !== 'number' || !Number.isFinite(rial) || rial <= 0) return '—'
  return n0(Math.round(rial / 10))
}

function fmtRialTitle(rial, extra = '') {
  if (typeof rial !== 'number' || !Number.isFinite(rial)) return extra || undefined
  const t = Math.round(rial / 10)
  const base = `${t < 0 ? '-' : ''}${n0(Math.abs(rial))} ریال (${t < 0 ? '-' : ''}${n0(Math.abs(t))} تومان)`
  return extra ? `${base} · ${extra}` : base
}

function fmtPct(v) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  const absStr = new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 1, minimumFractionDigits: 1 }).format(Math.abs(v))
  return v < 0 ? `-${absStr}٪` : `${absStr}٪`
}

function marginPillClass(pct) {
  if (typeof pct !== 'number' || !Number.isFinite(pct)) return 'muted'
  if (pct < 0) return 'bad'
  if (pct < 15) return 'warn'
  return 'good'
}

function computeProfitJS(priceRial, cogsRial, opexPct, discountPct, channelMarginPct = 0) {
  if (typeof priceRial !== 'number' || !Number.isFinite(priceRial) || priceRial <= 0) return null
  const d = Math.max(0, Math.min(99.9, Number(discountPct) || 0))
  const o = Math.max(0, Math.min(100, Number(opexPct) || 0))
  const m = Math.max(0, Math.min(100, Number(channelMarginPct) || 0))
  const discountRial = priceRial * (d / 100)
  const netPriceRial = priceRial - discountRial
  const opexRial = netPriceRial * (o / 100)
  const channelMarginRial = netPriceRial * (m / 100)

  if (typeof cogsRial !== 'number' || !Number.isFinite(cogsRial) || cogsRial <= 0) {
    return {
      priceRial,
      discountPct: d,
      discountRial,
      netPriceRial,
      opexPct: o,
      opexRial,
      channelMarginPct: m,
      channelMarginRial,
      profitRial: null,
      marginPct: null,
    }
  }

  const profitRial = netPriceRial - cogsRial - opexRial - channelMarginRial
  const marginPct = netPriceRial > 0 ? Math.round((profitRial / netPriceRial) * 1000) / 10 : null
  return {
    priceRial,
    discountPct: d,
    discountRial,
    netPriceRial,
    opexPct: o,
    opexRial,
    channelMarginPct: m,
    channelMarginRial,
    profitRial,
    marginPct,
  }
}

function productFamilyPrefix(code) {
  const s = String(code ?? '').trim()
  return /^\d{8,}$/.test(s) ? s.slice(0, -3) : s
}

function dedupeSkuRows(rows) {
  const groups = new Map()
  for (const r of rows) {
    const sig = `${r.brand || ''}|${r.category || ''}|${productFamilyPrefix(r.code)}|${r.cogs_rial ?? ''}|${r.prices?.karamad ?? ''}|${r.prices?.karamad_cash ?? ''}|${r.prices?.rahkaran ?? ''}|${r.prices?.chain ?? ''}|${r.prices?.online ?? ''}`
    let bucket = groups.get(sig)
    if (!bucket) {
      bucket = []
      groups.set(sig, bucket)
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

function sortList(list, sortState, customGetters = {}) {
  if (!sortState?.key) return list
  const { key, dir } = sortState
  const getter = customGetters[key]
  return [...list].sort((a, b) => {
    const x = getter ? getter(a) : a[key]
    const y = getter ? getter(b) : b[key]
    const xEmpty = x === null || x === undefined || x === '' || (typeof x === 'number' && !Number.isFinite(x))
    const yEmpty = y === null || y === undefined || y === '' || (typeof y === 'number' && !Number.isFinite(y))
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

function SortTh({ label, sortKey, sort, onSort, isText = false, sub = '', className = '' }) {
  const active = sort?.key === sortKey
  const ariaSort = active ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'
  const arrow = active ? (sort.dir === 1 ? '▲' : '▼') : '⇅'
  return (
    <th className={className}>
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

export default function ProductProfit() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveMsg, setSaveMsg] = useState(null)
  const [downloading, setDownloading] = useState(false)

  // Channel & parameter settings (strings so empty discount inputs never snap to "0")
  const [opexInputs, setOpexInputs] = useState(() => ({ ...DEFAULT_OPEX }))
  const [marginInputs, setMarginInputs] = useState(() => ({ ...DEFAULT_CHANNEL_MARGIN }))
  const [chDiscInputs, setChDiscInputs] = useState({ karamad: '', karamad_cash: '', rahkaran: '', chain: '', online: '' })
  const [skuDiscInputs, setSkuDiscInputs] = useState({})
  const [visibleChannels, setVisibleChannels] = useState({
    karamad: true,
    karamad_cash: true,
    rahkaran: true,
    chain: true,
    online: true,
  })

  // SKU filters & sorting
  const [search, setSearch] = useState('')
  const [brand, setBrand] = useState('all')
  const [category, setCategory] = useState('all')
  const [channelFilter, setChannelFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState('all')
  const [dedupeModels, setDedupeModels] = useState(false)
  const [skuSort, setSkuSort] = useState({ key: 'code', dir: 1 })
  const [skuLimit, setSkuLimit] = useState(ROW_CAP)
  const [expandedCode, setExpandedCode] = useState(null)

  const applyServerSettings = useCallback((settings) => {
    if (!settings) return
    const nextOpex = { ...DEFAULT_OPEX }
    for (const k of CHANNEL_KEYS) {
      if (settings.opex_pct?.[k] !== undefined && settings.opex_pct?.[k] !== null) {
        nextOpex[k] = String(settings.opex_pct[k])
      }
    }
    setOpexInputs(nextOpex)

    const nextMargin = { ...DEFAULT_CHANNEL_MARGIN }
    for (const k of MARGIN_CHANNEL_KEYS) {
      if (settings.channel_margin_pct?.[k] !== undefined && settings.channel_margin_pct?.[k] !== null) {
        nextMargin[k] = String(settings.channel_margin_pct[k])
      }
    }
    setMarginInputs(nextMargin)

    const nextChDisc = { karamad: '', karamad_cash: '', rahkaran: '', chain: '', online: '' }
    for (const k of CHANNEL_KEYS) {
      const v = settings.channel_discounts?.[k]
      if (v !== undefined && v !== null && Number(v) > 0) {
        nextChDisc[k] = String(v)
      }
    }
    setChDiscInputs(nextChDisc)

    const nextSkuDisc = {}
    for (const [code, v] of Object.entries(settings.sku_discounts || {})) {
      if (v !== undefined && v !== null && Number(v) > 0) {
        nextSkuDisc[code] = String(v)
      }
    }
    setSkuDiscInputs(nextSkuDisc)
  }, [])

  const loadOverview = useCallback(async (refresh = false) => {
    setLoading(true)
    setError('')
    try {
      const query = qs({
        cogs_profile: 'cogs',
        refresh: refresh ? 'true' : undefined,
      })
      const r = await fetch(`${API}/overview?${query}`, { credentials: 'include' })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
      setData(j)
      applyServerSettings(j.settings)
    } catch (e) {
      setError(e.message || 'خطا در دریافت داده‌های سود کالا')
    } finally {
      setLoading(false)
    }
  }, [applyServerSettings])

  useEffect(() => {
    loadOverview(false)
  }, [loadOverview])

  const channelsList = useMemo(() => {
    const serverChannels = (data?.channels || []).filter((c) => CHANNEL_KEY_SET.has(c.key))
    if (serverChannels.length === 0) return DEFAULT_CHANNELS
    const normalized = serverChannels.map((c) => (c.key === 'karamad' ? { ...c, label: 'کارآمد چکی' } : c))
    if (!normalized.some((c) => c.key === 'karamad_cash')) {
      const kdIdx = normalized.findIndex((c) => c.key === 'karamad')
      if (kdIdx >= 0) {
        normalized.splice(kdIdx + 1, 0, {
          key: 'karamad_cash',
          label: 'کارآمد نقدی',
          default_opex_pct: normalized[kdIdx].default_opex_pct ?? 25,
          priced_count: normalized[kdIdx].priced_count ?? 0,
        })
      }
    }
    return normalized
  }, [data])

  const activeChannels = useMemo(
    () => channelsList.filter((c) => visibleChannels[c.key]),
    [channelsList, visibleChannels],
  )

  const effectiveChannelList = useMemo(
    () => (activeChannels.length > 0 ? activeChannels : channelsList),
    [activeChannels, channelsList],
  )

  const buildPayloadSettings = useCallback(() => {
    const opex_pct = {}
    for (const ch of channelsList) {
      const parsed = parsePctOrNull(opexInputs[ch.key])
      opex_pct[ch.key] = parsed !== null ? Math.max(0, Math.min(100, parsed)) : ch.default_opex_pct
    }
    const channel_margin_pct = {}
    for (const ch of channelsList) {
      if (!MARGIN_CHANNEL_KEYS.has(ch.key)) continue
      const parsed = parsePctOrNull(marginInputs[ch.key])
      const fallback = ch.default_margin_pct ?? Number(DEFAULT_CHANNEL_MARGIN[ch.key])
      channel_margin_pct[ch.key] = parsed !== null ? Math.max(0, Math.min(100, parsed)) : fallback
    }
    const channel_discounts = {}
    for (const ch of channelsList) {
      const parsed = parsePctOrNull(chDiscInputs[ch.key])
      if (parsed !== null && parsed > 0) {
        channel_discounts[ch.key] = Math.min(99.9, parsed)
      }
    }
    const sku_discounts = {}
    for (const [code, raw] of Object.entries(skuDiscInputs)) {
      const parsed = parsePctOrNull(raw)
      if (parsed !== null && parsed > 0) {
        sku_discounts[code] = Math.min(99.9, parsed)
      }
    }
    return { opex_pct, channel_margin_pct, channel_discounts, sku_discounts }
  }, [channelsList, opexInputs, marginInputs, chDiscInputs, skuDiscInputs])

  const handleSaveSettings = async () => {
    setSaving(true)
    setSaveMsg(null)
    try {
      const payload = buildPayloadSettings()
      const r = await fetch(`${API}/settings`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
      setSaveMsg({ err: false, text: 'تنظیمات Opex، Margin و تخفیف‌ها با موفقیت ذخیره شد.' })
    } catch (e) {
      setSaveMsg({ err: true, text: e.message || 'خطا در ذخیره تنظیمات' })
    } finally {
      setSaving(false)
    }
  }

  const handleClearDiscounts = () => {
    setChDiscInputs({ karamad: '', karamad_cash: '', rahkaran: '', chain: '', online: '' })
    setSkuDiscInputs({})
    setSaveMsg(null)
  }

  const handleResetOpex = () => {
    setOpexInputs({ ...DEFAULT_OPEX })
    setMarginInputs({ ...DEFAULT_CHANNEL_MARGIN })
    setSaveMsg(null)
  }

  const handleDownloadExcel = async () => {
    setDownloading(true)
    setError('')
    try {
      const settings = buildPayloadSettings()
      const r = await fetch(`${API}/export.xlsx`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          cogs_profile: 'cogs',
          ...settings,
          brand: brand !== 'all' ? brand : null,
          category: category !== 'all' ? category : null,
          search: search.trim() || null,
          visible_channels: effectiveChannelList.map((c) => c.key),
        }),
      })
      if (!r.ok) {
        const j = await r.json().catch(() => ({}))
        throw new Error(j.detail || `خطای ${r.status}`)
      }
      const blob = await r.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'product-profit.xlsx'
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (e) {
      setError(e.message || 'خطا در ساخت اکسل سود کالا')
    } finally {
      setDownloading(false)
    }
  }

  // Enrich every SKU row with live profit calculation across the channels
  const computedItems = useMemo(() => {
    const raw = data?.items || []
    const opexMap = {
      karamad: parsePctOrZero(opexInputs.karamad),
      karamad_cash: parsePctOrZero(opexInputs.karamad_cash),
      rahkaran: parsePctOrZero(opexInputs.rahkaran),
      chain: parsePctOrZero(opexInputs.chain),
      online: parsePctOrZero(opexInputs.online),
    }
    const marginMap = {
      karamad: 0,
      karamad_cash: 0,
      rahkaran: 0,
      chain: parsePctOrZero(marginInputs.chain),
      online: parsePctOrZero(marginInputs.online),
    }
    const chDiscMap = {
      karamad: parsePctOrZero(chDiscInputs.karamad),
      karamad_cash: parsePctOrZero(chDiscInputs.karamad_cash),
      rahkaran: parsePctOrZero(chDiscInputs.rahkaran),
      chain: parsePctOrZero(chDiscInputs.chain),
      online: parsePctOrZero(chDiscInputs.online),
    }

    return raw.map((it) => {
      const skuDiscParsed = parsePctOrNull(skuDiscInputs[it.code])
      const profits = {}
      let hasAnyProfit = false
      let hasAnyLoss = false
      for (const ch of CHANNEL_KEYS) {
        const disc = skuDiscParsed !== null ? skuDiscParsed : chDiscMap[ch]
        const priceVal =
          ch === 'karamad_cash'
            ? (it.prices?.karamad_cash ?? (it.prices?.karamad > 0 ? Math.round(it.prices.karamad * KARAMAD_CASH_FACTOR * 100) / 100 : null))
            : it.prices?.[ch]
        const res = computeProfitJS(priceVal, it.cogs_rial, opexMap[ch], disc, marginMap[ch])
        profits[ch] = res
        if (res && res.profitRial !== null) {
          hasAnyProfit = true
          if (res.profitRial < 0) hasAnyLoss = true
        }
      }
      return {
        ...it,
        skuDiscParsed,
        profits,
        hasAnyProfit,
        hasAnyLoss,
      }
    })
  }, [data, opexInputs, marginInputs, chDiscInputs, skuDiscInputs])

  // KPI summary across all SKUs for visible channels
  const kpiSummary = useMemo(() => {
    const totalSkus = computedItems.length
    const withCogs = computedItems.filter((it) => it.cogs_rial > 0).length
    const perChannel = {}
    for (const ch of effectiveChannelList) {
      let netSum = 0
      let profitSum = 0
      let profitable = 0
      let loss = 0
      let priced = 0
      for (const it of computedItems) {
        const p = it.profits[ch.key]
        if (!p) continue
        priced += 1
        if (p.profitRial !== null && p.netPriceRial > 0) {
          netSum += p.netPriceRial
          profitSum += p.profitRial
          if (p.profitRial >= 0) profitable += 1
          else loss += 1
        }
      }
      perChannel[ch.key] = {
        priced,
        profitable,
        loss,
        marginPct: netSum > 0 ? Math.round((profitSum / netSum) * 1000) / 10 : null,
      }
    }
    return { totalSkus, withCogs, perChannel }
  }, [computedItems, effectiveChannelList])

  const deferredSearch = useDeferredValue(search)

  // Filtered & sorted SKU rows
  const filteredSkus = useMemo(() => {
    const q = normText(deferredSearch)
    const filtered = computedItems.filter((r) => {
      if (brand !== 'all' && r.brand !== brand) return false
      if (category !== 'all' && r.category !== category) return false
      if (channelFilter !== 'all' && !r.prices?.[channelFilter]) return false
      if (statusFilter === 'with_cogs' && !(r.cogs_rial > 0)) return false
      if (statusFilter === 'no_cogs' && r.cogs_rial > 0) return false
      if (statusFilter === 'profitable' && !(r.hasAnyProfit && !r.hasAnyLoss)) return false
      if (statusFilter === 'loss' && !r.hasAnyLoss) return false
      if (q) {
        const hay = normText(`${r.code} ${r.name} ${r.brand} ${r.category}`)
        if (!hay.includes(q)) return false
      }
      return true
    })
    const deduped = dedupeModels ? dedupeSkuRows(filtered) : filtered
    const getters = {}
    for (const ch of CHANNEL_KEYS) {
      getters[`p:${ch}`] = (r) => r.profits[ch]?.priceRial ?? null
      getters[`pr:${ch}`] = (r) => r.profits[ch]?.profitRial ?? null
      getters[`m:${ch}`] = (r) => r.profits[ch]?.marginPct ?? null
    }
    return sortList(deduped, skuSort, getters)
  }, [computedItems, deferredSearch, brand, category, channelFilter, statusFilter, dedupeModels, skuSort])

  return (
    <div className="u-page">
      {loading && <div className="u-loadbar" />}

      <header className="u-head">
        <div>
          <div className="u-crumb">مالی و خزانه / سود کالا</div>
          <h1>سود کالا</h1>
          <p>
            محاسبه سود خالص و درصد سود هر SKU بر اساس لیست قیمت کانال‌ها و بهای تمام شده
            {' · بر اساس جدیدترین قیمت ثبت‌شده همه کالاهای قیمت‌دار'}
            {data?.generated_at ? ` · آخرین دریافت: ${faDigits(data.generated_at)}` : ''}
          </p>
        </div>
        <div className="u-head-tools">
          <button type="button" className="u-btn" onClick={() => loadOverview(true)} disabled={loading}>
            {loading ? 'در حال دریافت…' : 'بروزرسانی زنده'}
          </button>
          <button
            type="button"
            className="u-btn primary"
            onClick={handleDownloadExcel}
            disabled={downloading || loading || !data}
          >
            {downloading ? 'در حال ساخت اکسل…' : 'دانلود اکسل'}
          </button>
        </div>
      </header>

      {error && <div className="u-pending err">{error}</div>}
      {data?.errors?.length > 0 && (
        <div className="u-pending err">
          {data.errors.map((err, i) => <div key={i}>{err}</div>)}
        </div>
      )}
      {data?.warnings?.length > 0 && (
        <div className="u-note">
          هشدارهای محاسبه بهای تمام شده: {data.warnings.join(' | ')}
        </div>
      )}

      {/* PARAMETERS CARD */}
      <section className="u-card">
        <div className="u-card-head">
          <div>
            <h2>تنظیمات Opex، Margin و تخفیف مدیریت</h2>
            <small>
              درصد Opex هر کانال و Margin پیش‌فرض ۳۰٪ برای زنجیره‌ای و اینترنتی تنظیم شده و تخفیف مدیریت خالی است؛ با تغییر هر عدد، سود همه کالاها لحظه‌ای محاسبه می‌شود.
            </small>
          </div>
          <div className="u-row-gap">
            <button type="button" className="u-btn ghost" onClick={handleResetOpex}>
              بازگشت به پیش‌فرض‌ها
            </button>
            <button type="button" className="u-btn" onClick={handleClearDiscounts}>
              پاک کردن تخفیف‌ها
            </button>
            <button type="button" className="u-btn primary" onClick={handleSaveSettings} disabled={saving}>
              {saving ? 'در حال ذخیره…' : 'ذخیره تنظیمات'}
            </button>
          </div>
        </div>

        <div className="pp-card-grid">
          {channelsList.map((ch) => {
            const isOn = !!visibleChannels[ch.key]
            const hasMargin = MARGIN_CHANNEL_KEYS.has(ch.key)
            return (
              <div key={ch.key} className={`pp-ch-box ${isOn ? 'on' : 'off'}`}>
                <div className="pp-ch-head">
                  <label className="pp-ch-toggle">
                    <input
                      type="checkbox"
                      checked={isOn}
                      onChange={(e) => setVisibleChannels((prev) => ({ ...prev, [ch.key]: e.target.checked }))}
                    />
                    <span>{ch.label}</span>
                  </label>
                  <span className="u-pill muted">{n0(ch.priced_count)} SKU</span>
                </div>
                <div className={`pp-ch-inputs ${hasMargin ? 'pp-ch-inputs-3' : ''}`}>
                  <div className="pp-field">
                    <label htmlFor={`opex-${ch.key}`}>Opex (٪)</label>
                    <div className="pp-pct-wrap">
                      <input
                        id={`opex-${ch.key}`}
                        type="number"
                        step="0.5"
                        min="0"
                        max="100"
                        className="pp-pct-input"
                        value={opexInputs[ch.key] ?? ''}
                        onChange={(e) => setOpexInputs((prev) => ({ ...prev, [ch.key]: e.target.value }))}
                      />
                      <span className="pp-pct-unit">٪</span>
                    </div>
                  </div>
                  {hasMargin && (
                    <div className="pp-field">
                      <label htmlFor={`margin-${ch.key}`}>Margin (٪)</label>
                      <div className="pp-pct-wrap">
                        <input
                          id={`margin-${ch.key}`}
                          type="number"
                          step="0.5"
                          min="0"
                          max="100"
                          className="pp-pct-input"
                          value={marginInputs[ch.key] ?? ''}
                          onChange={(e) => setMarginInputs((prev) => ({ ...prev, [ch.key]: e.target.value }))}
                        />
                        <span className="pp-pct-unit">٪</span>
                      </div>
                    </div>
                  )}
                  <div className="pp-field">
                    <label htmlFor={`disc-${ch.key}`}>تخفیف (٪)</label>
                    <div className="pp-pct-wrap">
                      <input
                        id={`disc-${ch.key}`}
                        type="number"
                        step="0.5"
                        min="0"
                        max="99.9"
                        placeholder="۰"
                        className="pp-pct-input"
                        value={chDiscInputs[ch.key] ?? ''}
                        onChange={(e) => setChDiscInputs((prev) => ({ ...prev, [ch.key]: e.target.value }))}
                      />
                      <span className="pp-pct-unit">٪</span>
                    </div>
                  </div>
                </div>
              </div>
            )
          })}
        </div>

        <div className="pp-formula-strip">
          <div>
            <code>قیمت خالص = قیمت لیست × (۱ - تخفیف٪)</code>{' '}
            <code>سود خالص = قیمت خالص - بهای تمام شده - (قیمت خالص × Opex٪) - (قیمت خالص × Margin٪)</code>{' '}
            <code>درصد سود = (سود خالص ÷ قیمت خالص) × ۱۰۰</code>
          </div>
        </div>

        {saveMsg && (
          <div className={`pp-toast ${saveMsg.err ? 'err' : ''}`}>
            {saveMsg.text}
          </div>
        )}
      </section>

      {/* KPI SUMMARY STRIP */}
      <section className="u-kpis">
        <div className="u-kpi">
          <div className="u-kpi-top">
            <span>پوشش بهای تمام شده</span>
            <span className="u-chip fin">بهای تمام شده اصلی</span>
          </div>
          <div className="u-kpi-val">
            <b>{n0(kpiSummary.withCogs)}</b>
            <small>از {n0(kpiSummary.totalSkus)} SKU</small>
          </div>
          <div
            className="u-kpi-sub"
            title={
              data?.inactive_no_cogs_excluded > 0
                ? `${n0(data.inactive_no_cogs_excluded)} کالای غیرفعال بدون بهای تمام شده (بدون موجودی و بدون فروش ۲ سال اخیر) حذف شده است`
                : undefined
            }
          >
            {n0(Math.max(0, kpiSummary.totalSkus - kpiSummary.withCogs))} کالا بدون بهای تمام شده
          </div>
        </div>

        {effectiveChannelList.map((ch) => {
          const stat = kpiSummary.perChannel[ch.key] || { priced: 0, profitable: 0, loss: 0, marginPct: null }
          const hasMargin = MARGIN_CHANNEL_KEYS.has(ch.key)
          const opexDisplay = displayPctOrDefault(opexInputs[ch.key], ch.default_opex_pct)
          const marginDisplay = hasMargin
            ? displayPctOrDefault(marginInputs[ch.key], ch.default_margin_pct ?? DEFAULT_CHANNEL_MARGIN[ch.key])
            : null
          return (
            <div key={ch.key} className="u-kpi">
              <div className="u-kpi-top">
                <span>حاشیه سود {ch.label}</span>
                <span className={`u-pill ${marginPillClass(stat.marginPct)}`}>
                  Opex {opexDisplay}٪{hasMargin ? ` · Margin ${marginDisplay}٪` : ''}
                </span>
              </div>
              <div className="u-kpi-val">
                <b className={stat.marginPct !== null && stat.marginPct < 0 ? 'pp-neg' : 'pp-pos'}>
                  {fmtPct(stat.marginPct)}
                </b>
                <small>میانگین وزنی</small>
              </div>
              <div className="u-kpi-sub">
                {n0(stat.profitable)} سودده ·{' '}
                <span className={stat.loss > 0 ? 'pp-neg' : ''}>{n0(stat.loss)} زیان‌ده</span> ·{' '}
                {n0(stat.priced)} قیمت‌دار
              </div>
            </div>
          )
        })}
      </section>

      {/* SKU PROFIT TABLE */}
      <section className="u-card">
        <div className="u-card-head">
          <div>
            <h2>سود کالا به ریز SKU (تومان)</h2>
            <small>روی هر ردیف کلیک کنید تا جزئیات کامل محاسبه قیمت، تخفیف، Opex و سود هر کانال باز شود.</small>
          </div>
          <div className="u-row-gap">
            <button
              type="button"
              className={`u-btn ${dedupeModels ? 'cp-toggle-on' : ''}`}
              onClick={() => setDedupeModels((v) => !v)}
            >
              {dedupeModels ? 'یک مدل از هر قیمت ✓' : 'نمایش همه SKUها'}
            </button>
            <span className="u-pill muted">{n0(filteredSkus.length)} کالا</span>
          </div>
        </div>

        <div className="cp-filters">
          <input
            type="search"
            className="cp-input"
            placeholder="جستجوی کد کالا، نام کالا، برند یا گروه…"
            value={search}
            onChange={(e) => { setSearch(e.target.value); setSkuLimit(ROW_CAP) }}
          />
          <select
            className="cp-select"
            value={brand}
            onChange={(e) => { setBrand(e.target.value); setSkuLimit(ROW_CAP) }}
            aria-label="فیلتر برند"
          >
            <option value="all">همه برندها</option>
            {(data?.brands || []).map((b) => <option key={b} value={b}>{b}</option>)}
          </select>
          <select
            className="cp-select"
            value={category}
            onChange={(e) => { setCategory(e.target.value); setSkuLimit(ROW_CAP) }}
            aria-label="فیلتر گروه کالا"
          >
            <option value="all">همه گروه‌های کالا</option>
            {(data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select
            className="cp-select"
            value={channelFilter}
            onChange={(e) => { setChannelFilter(e.target.value); setSkuLimit(ROW_CAP) }}
            aria-label="فیلتر کانال"
          >
            <option value="all">همه کانال‌ها</option>
            {channelsList.map((ch) => (
              <option key={ch.key} value={ch.key}>دارای {ch.label}</option>
            ))}
          </select>
          <select
            className="cp-select"
            value={statusFilter}
            onChange={(e) => { setStatusFilter(e.target.value); setSkuLimit(ROW_CAP) }}
            aria-label="فیلتر وضعیت"
          >
            <option value="all">همه وضعیت‌ها</option>
            <option value="with_cogs">دارای بهای تمام شده</option>
            <option value="profitable">سودده</option>
            <option value="loss">زیان‌ده</option>
            <option value="no_cogs">بدون بهای تمام شده</option>
          </select>
          {(search || brand !== 'all' || category !== 'all' || channelFilter !== 'all' || statusFilter !== 'all') && (
            <button
              type="button"
              className="u-link-btn"
              onClick={() => {
                setSearch('')
                setBrand('all')
                setCategory('all')
                setChannelFilter('all')
                setStatusFilter('all')
                setSkuLimit(ROW_CAP)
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
                <th colSpan={6} className="pp-th-group">مشخصات کالا و بهای تمام شده</th>
                {effectiveChannelList.map((ch) => {
                  const hasMargin = MARGIN_CHANNEL_KEYS.has(ch.key)
                  const opexDisplay = displayPctOrDefault(opexInputs[ch.key], ch.default_opex_pct)
                  const marginDisplay = hasMargin
                    ? displayPctOrDefault(marginInputs[ch.key], ch.default_margin_pct ?? DEFAULT_CHANNEL_MARGIN[ch.key])
                    : null
                  return (
                    <th key={ch.key} colSpan={3} className="pp-th-group pp-th-sep">
                      {ch.label} (Opex {opexDisplay}٪{hasMargin ? ` · Margin ${marginDisplay}٪` : ''})
                    </th>
                  )
                })}
              </tr>
              <tr>
                <SortTh label="کد کالا" sortKey="code" sort={skuSort} onSort={(k, t) => toggleSortState(setSkuSort, k, t)} isText />
                <SortTh label="نام کالا" sortKey="name" sort={skuSort} onSort={(k, t) => toggleSortState(setSkuSort, k, t)} isText />
                <SortTh label="گروه کالا" sortKey="category" sort={skuSort} onSort={(k, t) => toggleSortState(setSkuSort, k, t)} isText />
                <SortTh label="برند" sortKey="brand" sort={skuSort} onSort={(k, t) => toggleSortState(setSkuSort, k, t)} isText />
                <SortTh label="بهای تمام شده" sub="تومان" sortKey="cogs_rial" sort={skuSort} onSort={(k) => toggleSortState(setSkuSort, k)} />
                <th>تخفیف دستی (٪)</th>
                {effectiveChannelList.map((ch) => (
                  <Fragment key={ch.key}>
                    <SortTh label="قیمت" sub="تومان" sortKey={`p:${ch.key}`} sort={skuSort} onSort={(k) => toggleSortState(setSkuSort, k)} className="pp-th-sep" />
                    <SortTh label="سود" sub="تومان" sortKey={`pr:${ch.key}`} sort={skuSort} onSort={(k) => toggleSortState(setSkuSort, k)} />
                    <SortTh label="٪ سود" sortKey={`m:${ch.key}`} sort={skuSort} onSort={(k) => toggleSortState(setSkuSort, k)} />
                  </Fragment>
                ))}
              </tr>
            </thead>
            <tbody>
              {filteredSkus.slice(0, skuLimit).map((r) => {
                const isOpen = expandedCode === r.code
                const colSpan = 6 + effectiveChannelList.length * 3
                return (
                  <Fragment key={r.code}>
                    <tr
                      className={`cp-row-click ${isOpen ? 'cp-row-active' : ''}`}
                      onClick={() => setExpandedCode(isOpen ? null : r.code)}
                    >
                      <td><span className="cp-code">{r.code}</span></td>
                      <td>
                        <span className="cp-name-wrap">
                          <span className="cp-name" title={r.name}>{r.name || '—'}</span>
                          {r._variantCount > 1 && (
                            <span
                              className="cp-var-badge"
                              title={`شامل ${n0(r._variantCount)} مدل${r._variantNames?.length ? `: ${r._variantNames.join('، ')}` : ''}`}
                            >
                              {n0(r._variantCount)} مدل
                            </span>
                          )}
                        </span>
                      </td>
                      <td>{r.category}</td>
                      <td>{r.brand}</td>
                      <td className="cp-num" title={fmtRialTitle(r.cogs_rial)}>
                        {fmtToman(r.cogs_rial)}
                      </td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <input
                          type="number"
                          step="0.5"
                          min="0"
                          max="99.9"
                          placeholder="—"
                          aria-label={`تخفیف دستی ${r.code}`}
                          className={`pp-sku-disc-input ${skuDiscInputs[r.code] ? 'filled' : ''}`}
                          value={skuDiscInputs[r.code] ?? ''}
                          onChange={(e) => {
                            const val = e.target.value
                            setSkuDiscInputs((prev) => {
                              const next = { ...prev }
                              if (val === '') delete next[r.code]
                              else next[r.code] = val
                              return next
                            })
                          }}
                        />
                      </td>
                      {effectiveChannelList.map((ch) => {
                        const p = r.profits[ch.key]
                        if (!p) {
                          return (
                            <Fragment key={ch.key}>
                              <td className="cp-num pp-th-sep">—</td>
                              <td className="cp-num">—</td>
                              <td>—</td>
                            </Fragment>
                          )
                        }
                        return (
                          <Fragment key={ch.key}>
                            <td className="cp-num pp-th-sep" title={fmtRialTitle(p.priceRial)}>
                              {fmtToman(p.priceRial)}
                            </td>
                            <td
                              className={`cp-num ${p.profitRial !== null && p.profitRial < 0 ? 'pp-neg' : ''}`}
                              title={p.profitRial !== null ? fmtRialTitle(p.profitRial) : 'بهای تمام شده ثبت نشده'}
                            >
                              {fmtTomanSigned(p.profitRial)}
                            </td>
                            <td>
                              {p.marginPct !== null ? (
                                <span className={`u-pill ${marginPillClass(p.marginPct)}`}>
                                  {fmtPct(p.marginPct)}
                                </span>
                              ) : '—'}
                            </td>
                          </Fragment>
                        )
                      })}
                    </tr>
                    {isOpen && (
                      <tr>
                        <td colSpan={colSpan} className="cp-detail-cell">
                          <div className="pp-breakdown-grid">
                            {channelsList.map((ch) => {
                              const p = r.profits[ch.key]
                              if (!p) return null
                              return (
                                <div key={ch.key} className="pp-breakdown-card">
                                  <h4>
                                    <span>{ch.label}</span>
                                    <span className={`u-pill ${marginPillClass(p.marginPct)}`}>
                                      {p.marginPct !== null ? fmtPct(p.marginPct) : 'بدون بها'}
                                    </span>
                                  </h4>
                                  <div className="pp-breakdown-row">
                                    <span>قیمت لیست</span>
                                    <b>{fmtToman(p.priceRial)} تومان</b>
                                  </div>
                                  <div className="pp-breakdown-row">
                                    <span>تخفیف ({fmtPct(p.discountPct)})</span>
                                    <b className="pp-neg">-{fmtTomanSigned(p.discountRial)} تومان</b>
                                  </div>
                                  <div className="pp-breakdown-row">
                                    <span>قیمت خالص</span>
                                    <b>{fmtToman(p.netPriceRial)} تومان</b>
                                  </div>
                                  <div className="pp-breakdown-row">
                                    <span>بهای تمام شده</span>
                                    <b>{r.cogs_rial ? `${fmtToman(r.cogs_rial)} تومان` : 'ثبت نشده'}</b>
                                  </div>
                                  <div className="pp-breakdown-row">
                                    <span>Opex ({fmtPct(p.opexPct)})</span>
                                    <b className="pp-neg">-{fmtTomanSigned(p.opexRial)} تومان</b>
                                  </div>
                                  {MARGIN_CHANNEL_KEYS.has(ch.key) && (
                                    <div className="pp-breakdown-row">
                                      <span>Margin ({fmtPct(p.channelMarginPct)})</span>
                                      <b className="pp-neg">-{fmtTomanSigned(p.channelMarginRial)} تومان</b>
                                    </div>
                                  )}
                                  <div className="pp-breakdown-row pp-breakdown-total">
                                    <span>سود خالص</span>
                                    <b className={p.profitRial !== null && p.profitRial < 0 ? 'pp-neg' : 'pp-pos'}>
                                      {p.profitRial !== null ? `${fmtTomanSigned(p.profitRial)} تومان` : '—'}
                                    </b>
                                  </div>
                                </div>
                              )
                            })}
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
              {filteredSkus.length === 0 && (
                <tr>
                  <td colSpan={6 + effectiveChannelList.length * 3} className="u-note" style={{ textAlign: 'center', padding: 24 }}>
                    {loading ? 'در حال دریافت داده‌های سود کالا…' : 'کالایی با این فیلترها پیدا نشد.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {filteredSkus.length > skuLimit && (
          <div className="cp-footer-bar">
            <span className="u-note">نمایش {n0(skuLimit)} از {n0(filteredSkus.length)} کالا</span>
            <button type="button" className="u-btn" onClick={() => setSkuLimit((n) => n + ROW_STEP)}>
              نمایش {n0(ROW_STEP)} ردیف بیشتر
            </button>
          </div>
        )}
      </section>
    </div>
  )
}
