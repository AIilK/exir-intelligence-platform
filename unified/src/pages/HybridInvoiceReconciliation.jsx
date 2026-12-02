import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import JalaliDateInput from '../JalaliDateInput.jsx'
import { faDigits, fullToman, mt, mtLabel, n0, qs } from '../data.js'
import { toEnDigits } from '../jalali.js'

const API = '/api/v1/finance/hybrid-invoice-reconciliation'
const ROW_CAP = 300

const TABS = [
  { key: 'branches', label: 'خلاصه شعب' },
  { key: 'invoices', label: 'تطبیق فاکتورها (Join)' },
  { key: 'discrepancies', label: 'مغایرت کالایی' },
  { key: 'zeroPrice', label: 'ردیف‌های فی صفر کارآمد' },
  { key: 'productMap', label: 'جدول مپینگ کالاها' },
  { key: 'branchMap', label: 'جدول مپینگ شعب' },
]

function statusPillClass(status) {
  if (!status) return 'muted'
  if (status === 'مطابق' || status === 'تطبیق کامل') return 'good'
  if (status.includes('کمبود') || status.includes('اضافه') || status.includes('بدون تطبیق') || status.includes('فقط در')) {
    return 'bad'
  }
  return 'warn'
}

function signedN0(v) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  if (v === 0) return faDigits('0')
  return `${v > 0 ? '+' : '−'}${n0(Math.abs(v))}`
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

function matchText(val, query) {
  const q = normText(query)
  if (!q) return true
  return normText(val).includes(q)
}

function matchNum(val, query) {
  const raw = toEnDigits(query ?? '').replace(/[,٬\s]/g, '').trim()
  if (!raw) return true
  const num = Number(val ?? 0)
  const opMatch = raw.match(/^(>=|<=|!=|>|<|=)(-?\d+(?:\.\d+)?)$/)
  if (opMatch) {
    const [, op, targetStr] = opMatch
    const target = Number(targetStr)
    if (!Number.isFinite(num) || !Number.isFinite(target)) return false
    if (op === '>') return num > target
    if (op === '>=') return num >= target
    if (op === '<') return num < target
    if (op === '<=') return num <= target
    if (op === '=') return num === target
    if (op === '!=') return num !== target
  }
  return String(val ?? '').includes(raw)
}

function sortList(list, sortState, customGetters = {}) {
  if (!sortState?.key) return list
  const { key, dir } = sortState
  const getter = customGetters[key]
  return [...list].sort((a, b) => {
    const x = getter ? getter(a) : a[key]
    const y = getter ? getter(b) : b[key]
    if (typeof x === 'number' && typeof y === 'number') {
      return (x - y) * dir
    }
    return String(x ?? '').localeCompare(String(y ?? ''), 'fa') * dir
  })
}

function toggleSortState(setter, key, isText = false) {
  setter((cur) => ({
    key,
    dir: cur.key === key ? -cur.dir : isText ? 1 : -1,
  }))
}

function hasActiveFilters(obj) {
  return Object.values(obj).some((v) => String(v ?? '').trim() !== '')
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

function ColFilterInput({ filters, setFilters, field, placeholder = 'فیلتر…', isNum = false }) {
  const val = filters[field] || ''
  return (
    <th>
      <input
        type="search"
        className={`u-col-filter${val ? ' active' : ''}`}
        value={val}
        placeholder={placeholder}
        title={isNum ? 'مقدار عددی یا شرط مانند >10، <0، =0' : 'جستجو در این ستون'}
        onClick={(e) => e.stopPropagation()}
        onChange={(e) => setFilters((cur) => ({ ...cur, [field]: e.target.value }))}
      />
    </th>
  )
}

function ColFilterSelect({ filters, setFilters, field, options, allLabel = 'همه' }) {
  const val = filters[field] || ''
  return (
    <th>
      <select
        className={`u-col-filter${val ? ' active' : ''}`}
        value={val}
        onClick={(e) => e.stopPropagation()}
        onChange={(e) => setFilters((cur) => ({ ...cur, [field]: e.target.value }))}
      >
        <option value="">{allLabel}</option>
        {options.map((opt) => (
          <option key={opt} value={opt}>
            {opt}
          </option>
        ))}
      </select>
    </th>
  )
}

async function downloadFile(url, fallbackName) {
  const r = await fetch(url, { credentials: 'include' })
  if (!r.ok) {
    const j = await r.json().catch(() => ({}))
    throw new Error(j.detail || `خطای ${r.status}`)
  }
  const blob = await r.blob()
  const m = (r.headers.get('content-disposition') || '').match(/filename\*=UTF-8''([^;]+)/)
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = m ? decodeURIComponent(m[1]) : fallbackName
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 4000)
}

export default function HybridInvoiceReconciliation() {
  const [fromDate, setFromDate] = useState('2026-03-21')
  const [toDate, setToDate] = useState('')
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [downloading, setDownloading] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [tab, setTab] = useState('branches')
  const [excludeTransfers, setExcludeTransfers] = useState(true)

  // Per-tab sorting and column-header filters
  const [branchSort, setBranchSort] = useState({ key: 'abs_diff', dir: -1 })
  const [branchFilters, setBranchFilters] = useState({})

  const [invSort, setInvSort] = useState({ key: 'abs_diff', dir: -1 })
  const [invFilters, setInvFilters] = useState({})

  const [discSort, setDiscSort] = useState({ key: 'abs_diff', dir: -1 })
  const [discFilters, setDiscFilters] = useState({})

  const [zpSort, setZpSort] = useState({ key: 'date_jalali', dir: 1 })
  const [zpFilters, setZpFilters] = useState({})

  const [pmSort, setPmSort] = useState({ key: 'qty_1405', dir: -1 })
  const [pmFilters, setPmFilters] = useState({})

  const [bmSort, setBmSort] = useState({ key: 'qty', dir: -1 })
  const [bmFilters, setBmFilters] = useState({})

  // Detail modal state & column filters
  const [detailTarget, setDetailTarget] = useState(null)
  const [detailData, setDetailData] = useState(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [rkDetailFilters, setRkDetailFilters] = useState({})
  const [rkDetailSort, setRkDetailSort] = useState({ key: 'date_iso', dir: -1 })
  const [kdDetailFilters, setKdDetailFilters] = useState({})
  const [kdDetailSort, setKdDetailSort] = useState({ key: 'date_iso', dir: -1 })

  const fileRef = useRef(null)

  const openDetail = useCallback(
    async (region, code, prodName) => {
      if (!region || !code) return
      setDetailTarget({ region, code, prod_name: prodName || '' })
      setDetailData(null)
      setDetailError('')
      setDetailLoading(true)
      setRkDetailFilters({})
      setKdDetailFilters({})
      try {
        const query = qs({
          region,
          code,
          from_date: fromDate,
          to_date: toDate || undefined,
          exclude_transfers: excludeTransfers ? 'true' : 'false',
        })
        const r = await fetch(`${API}/detail?${query}`, { credentials: 'include' })
        if (!r.ok) {
          const j = await r.json().catch(() => ({}))
          throw new Error(j.detail || `خطای ${r.status}`)
        }
        const json = await r.json()
        setDetailData(json)
      } catch (e) {
        setDetailError(e.message || 'خطا در دریافت جزئیات فاکتورها')
      } finally {
        setDetailLoading(false)
      }
    },
    [fromDate, toDate, excludeTransfers],
  )

  useEffect(() => {
    if (!detailTarget) return undefined
    const onKey = (ev) => {
      if (ev.key === 'Escape') setDetailTarget(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [detailTarget])

  const load = useCallback(
    async (refresh = false) => {
      setLoading(true)
      setError('')
      try {
        const query = qs({
          from_date: fromDate,
          to_date: toDate || undefined,
          exclude_transfers: excludeTransfers ? 'true' : 'false',
          refresh: refresh ? 'true' : undefined,
        })
        const r = await fetch(`${API}?${query}`, { credentials: 'include' })
        if (!r.ok) {
          const j = await r.json().catch(() => ({}))
          throw new Error(j.detail || `خطای ${r.status}`)
        }
        const json = await r.json()
        setData(json)
      } catch (e) {
        setError(e.message || 'خطا در دریافت گزارش مغایرت‌گیری')
      } finally {
        setLoading(false)
      }
    },
    [fromDate, toDate, excludeTransfers],
  )

  useEffect(() => {
    load(false)
  }, [load])

  const handleDownload = async () => {
    setDownloading(true)
    setError('')
    try {
      const query = qs({
        from_date: fromDate,
        to_date: toDate || undefined,
        exclude_transfers: excludeTransfers ? 'true' : 'false',
      })
      await downloadFile(`${API}.xlsx?${query}`, 'hybrid-invoice-reconciliation.xlsx')
    } catch (e) {
      setError(e.message || 'خطا در دانلود فایل اکسل')
    } finally {
      setDownloading(false)
    }
  }

  const handleUploadMapping = async (ev) => {
    const file = ev.target.files?.[0]
    ev.target.value = ''
    if (!file) return
    setUploading(true)
    setError('')
    setNotice('')
    try {
      const fd = new FormData()
      fd.append('file', file)
      const r = await fetch(`${API}/mapping`, { method: 'POST', body: fd, credentials: 'include' })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
      setNotice(`فایل مپینگ «${j.filename}» با ${n0(j.count)} جفت کد ثبت و اعمال شد.`)
      await load(true)
    } catch (e) {
      setError(e.message || 'خطا در بارگذاری فایل مپینگ')
    } finally {
      setUploading(false)
    }
  }

  const handleClearMapping = async () => {
    setUploading(true)
    setError('')
    setNotice('')
    try {
      const r = await fetch(`${API}/mapping`, { method: 'DELETE', credentials: 'include' })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`)
      setNotice('مپینگ سفارشی حذف شد و به مپینگ استنتاج‌شده پیش‌فرض بازگشت.')
      await load(true)
    } catch (e) {
      setError(e.message || 'خطا در حذف مپینگ سفارشی')
    } finally {
      setUploading(false)
    }
  }

  const s = data?.summary
  const branchList = useMemo(() => data?.branches || [], [data])
  const regionOptions = useMemo(
    () => [...new Set(branchList.map((b) => b.region))].sort((a, b) => a.localeCompare(b, 'fa')),
    [branchList],
  )
  const branchStatusOptions = useMemo(
    () => [...new Set(branchList.map((b) => b.status).filter(Boolean))],
    [branchList],
  )
  const invStatusOptions = useMemo(
    () => [...new Set((data?.invoice_matches || []).map((x) => x.join_status).filter(Boolean))],
    [data],
  )
  const discStatusOptions = useMemo(
    () => [...new Set((data?.discrepancies || []).map((x) => x.status).filter(Boolean))],
    [data],
  )
  const mapSourceOptions = useMemo(
    () => [...new Set((data?.product_mappings || []).map((x) => x.source).filter(Boolean))],
    [data],
  )

  // 1. Branches filtered & sorted
  const filteredBranches = useMemo(() => {
    const f = branchFilters
    const list = branchList.filter(
      (r) =>
        (!f.region || r.region === f.region) &&
        matchNum(r.rk_inv, f.rk_inv) &&
        matchNum(r.kd_inv, f.kd_inv) &&
        matchNum(r.rk_qty, f.rk_qty) &&
        matchNum(r.kd_qty, f.kd_qty) &&
        matchNum(r.qty_diff, f.qty_diff) &&
        matchNum(r.rk_net, f.rk_net) &&
        matchNum(r.kd_net, f.kd_net) &&
        matchNum(r.zero_lines, f.zero_lines) &&
        matchNum(r.sku_match_pct, f.sku_match_pct) &&
        (!f.status || r.status === f.status),
    )
    return sortList(list, branchSort, { abs_diff: (x) => Math.abs(x.qty_diff) })
  }, [branchList, branchFilters, branchSort])

  const branchTotals = useMemo(() => {
    return filteredBranches.reduce(
      (acc, r) => {
        acc.rk_inv += r.rk_inv || 0
        acc.kd_inv += r.kd_inv || 0
        acc.rk_qty += r.rk_qty || 0
        acc.kd_qty += r.kd_qty || 0
        acc.qty_diff += r.qty_diff || 0
        acc.rk_net += r.rk_net || 0
        acc.kd_net += r.kd_net || 0
        acc.zero_lines += r.zero_lines || 0
        acc.sku_total += r.sku_total || 0
        acc.sku_exact += r.sku_exact || 0
        return acc
      },
      { rk_inv: 0, kd_inv: 0, rk_qty: 0, kd_qty: 0, qty_diff: 0, rk_net: 0, kd_net: 0, zero_lines: 0, sku_total: 0, sku_exact: 0 },
    )
  }, [filteredBranches])

  // 2. Invoice matches (Join) filtered & sorted
  const filteredInvoices = useMemo(() => {
    const f = invFilters
    const list = (data?.invoice_matches || []).filter(
      (r) =>
        (!f.region || r.region === f.region) &&
        matchText(r.join_inv_no, f.join_inv_no) &&
        matchText(r.rk_inv_no, f.rk_inv_no) &&
        matchText(r.rk_date_jalali, f.rk_date_jalali) &&
        matchText(r.kd_factor_codes, f.kd_factor_codes) &&
        matchText(r.kd_supplier_factor_no, f.kd_supplier_factor_no) &&
        matchText(r.kd_date_jalali, f.kd_date_jalali) &&
        matchNum(r.rk_qty, f.rk_qty) &&
        matchNum(r.kd_qty, f.kd_qty) &&
        matchNum(r.qty_diff, f.qty_diff) &&
        matchNum(r.rk_net, f.rk_net) &&
        matchNum(r.kd_net, f.kd_net) &&
        (!f.join_status || r.join_status === f.join_status),
    )
    return sortList(list, invSort, { abs_diff: (x) => Math.abs(x.qty_diff) })
  }, [data, invFilters, invSort])

  // 3. Discrepancies filtered & sorted
  const filteredDiscrepancies = useMemo(() => {
    const f = discFilters
    const list = (data?.discrepancies || []).filter(
      (r) =>
        (!f.region || r.region === f.region) &&
        matchText(r.canon_code, f.canon_code) &&
        matchText(r.prod_name, f.prod_name) &&
        matchText(r.kd_codes, f.kd_codes) &&
        matchText(`${r.matched_inv_nos || ''} ${r.kd_supplier_inv_nos || ''} ${r.rk_inv_nos || ''}`, f.inv_ref) &&
        matchNum(r.rk_qty, f.rk_qty) &&
        matchNum(r.kd_qty, f.kd_qty) &&
        matchNum(r.qty_diff, f.qty_diff) &&
        matchNum(r.rk_net, f.rk_net) &&
        matchNum(r.kd_net, f.kd_net) &&
        matchNum(r.zero_lines, f.zero_lines) &&
        (!f.status || r.status === f.status),
    )
    return sortList(list, discSort, {
      abs_diff: (x) => Math.abs(x.qty_diff),
      inv_ref: (x) => x.matched_inv_nos || x.kd_supplier_inv_nos || x.rk_inv_nos || '',
    })
  }, [data, discFilters, discSort])

  // 4. Zero price rows filtered & sorted
  const filteredZeroPrice = useMemo(() => {
    const f = zpFilters
    const list = (data?.zero_price_rows || []).filter(
      (r) =>
        matchText(r.date_jalali, f.date_jalali) &&
        (!f.region || r.region === f.region) &&
        matchText(r.factor_code, f.factor_code) &&
        matchText(r.supplier_factor_no, f.supplier_factor_no) &&
        matchText(r.supplier, f.supplier) &&
        matchText(r.description, f.description) &&
        matchText(r.goods_code, f.goods_code) &&
        matchText(r.canon_code, f.canon_code) &&
        matchText(r.goods_name, f.goods_name) &&
        matchNum(r.master_t, f.master_t) &&
        matchNum(r.slave_t, f.slave_t) &&
        matchNum(r.total_t, f.total_t),
    )
    return sortList(list, zpSort)
  }, [data, zpFilters, zpSort])

  // 5. Product mappings filtered & sorted
  const filteredMappings = useMemo(() => {
    const f = pmFilters
    const list = (data?.product_mappings || []).filter(
      (r) =>
        matchText(r.kd_code, f.kd_code) &&
        matchText(r.kd_name, f.kd_name) &&
        matchNum(r.unity, f.unity) &&
        matchText(r.rk_code, f.rk_code) &&
        matchText(r.rk_name, f.rk_name) &&
        (!f.source || r.source === f.source) &&
        matchNum(r.qty_1405, f.qty_1405),
    )
    return sortList(list, pmSort)
  }, [data, pmFilters, pmSort])

  // 6. Branch mappings filtered & sorted
  const filteredBranchMappings = useMemo(() => {
    const f = bmFilters
    const list = (data?.branch_mappings || []).filter(
      (r) =>
        matchText(r.cust_code, f.cust_code) &&
        matchText(r.cust_name, f.cust_name) &&
        matchNum(r.inv_count, f.inv_count) &&
        matchNum(r.qty, f.qty) &&
        (!f.region || r.region === f.region) &&
        matchText(r.kd_branch_code, f.kd_branch_code) &&
        matchText(r.kd_branch_name, f.kd_branch_name),
    )
    return sortList(list, bmSort)
  }, [data, bmFilters, bmSort])

  // Detail modal filtered & sorted tables
  const filteredRkDetail = useMemo(() => {
    const f = rkDetailFilters
    const list = (detailData?.rahkaran_invoices || []).filter(
      (r) =>
        matchText(r.date_jalali, f.date_jalali) &&
        matchText(r.inv_no, f.inv_no) &&
        matchText((r.matched_kd_factors || []).join(' '), f.matched_kd) &&
        matchText(`${r.cust_name} ${r.cust_code}`, f.cust_name) &&
        matchNum(r.qty, f.qty) &&
        matchNum(r.gross, f.gross) &&
        matchNum(r.vat, f.vat) &&
        matchNum(r.net, f.net),
    )
    return sortList(list, rkDetailSort, {
      matched_kd: (x) => (x.matched_kd_factors || []).join(', '),
    })
  }, [detailData, rkDetailFilters, rkDetailSort])

  const filteredKdDetail = useMemo(() => {
    const f = kdDetailFilters
    const list = (detailData?.karamad_invoices || []).filter(
      (r) =>
        matchText(r.date_jalali, f.date_jalali) &&
        matchText(r.factor_code, f.factor_code) &&
        matchText(r.supplier_factor_no, f.supplier_factor_no) &&
        matchText(r.supplier, f.supplier) &&
        matchText(r.description, f.description) &&
        matchText(r.goods_code, f.goods_code) &&
        matchNum(r.qty, f.qty) &&
        matchNum(r.unit_price, f.unit_price) &&
        matchNum(r.net, f.net),
    )
    return sortList(list, kdDetailSort)
  }, [detailData, kdDetailFilters, kdDetailSort])

  const unitLabel = mtLabel()

  return (
    <div className="u-page">
      {loading && <div className="u-loadbar" />}

      <header className="u-head">
        <div>
          <div className="u-crumb">مالی و خزانه / تطبیق خرید و فروش درون‌گروهی</div>
          <h1>مغایرت‌گیری فاکتورهای فروش راهکاران ↔ خرید کارآمد (هیبریدها)</h1>
          <p>
            مقایسه فاکتورهای فروش کارخانه در راهکاران (وضعیت تأیید/قطعی) با فاکتورهای خرید شعب هیبرید در کارآمد بر اساس کد کالا و شماره فاکتور مرجع (Join)
            {s ? ` · بازه: ${faDigits(s.from_date_jalali)} تا ${faDigits(s.to_date_jalali)}` : ''}
          </p>
        </div>
        <div className="u-head-tools">
          <JalaliDateInput
            label="از:"
            value={fromDate}
            onChange={(iso) => setFromDate(iso || '2026-03-21')}
            title="از تاریخ (شمسی)"
          />
          <JalaliDateInput
            label="تا:"
            value={toDate}
            onChange={setToDate}
            allowClear
            placeholder="تا امروز"
            title="تا تاریخ (شمسی، اختیاری)"
          />
          <label className="u-btn" style={{ gap: 7, userSelect: 'none' }} title="فاکتورهای انتقال بین انبارها (مثل انتقال از سی‌وسه‌پل) و باطل‌شده/اشتباه در کارآمد را از مقایسه کنار می‌گذارد">
            <input type="checkbox" checked={excludeTransfers} onChange={(e) => setExcludeTransfers(e.target.checked)} />
            <span>حذف انتقال انبار / باطل‌شده</span>
          </label>
          <button type="button" className="u-btn" onClick={() => load(true)} disabled={loading}>
            {loading ? 'در حال دریافت…' : 'بروزرسانی زنده'}
          </button>
          <button type="button" className="u-btn primary" onClick={handleDownload} disabled={downloading || loading}>
            {downloading ? 'در حال ساخت اکسل…' : 'دانلود اکسل (۷ شیت)'}
          </button>
          <input ref={fileRef} type="file" accept=".xlsx,.xlsm" hidden onChange={handleUploadMapping} />
          <button type="button" className="u-btn ghost" onClick={() => fileRef.current?.click()} disabled={uploading}>
            {uploading ? 'در حال پردازش…' : 'بارگذاری اکسل مپینگ'}
          </button>
          {s?.custom_mapping?.active && (
            <button type="button" className="u-btn" onClick={handleClearMapping} disabled={uploading} title="بازگشت به مپینگ پیش‌فرض">
              حذف مپینگ سفارشی ({n0(s.custom_mapping.count)})
            </button>
          )}
        </div>
      </header>

      {s?.exclude_transfers && s?.excluded_invoice_count > 0 && (
        <div className="u-note">
          تعداد {n0(s.excluded_invoice_count)} فاکتور انتقال بین انبارها / باطل‌شده در کارآمد (جمع {n0(s.excluded_qty)} عدد) از مقایسه کنار گذاشته شد (در اکسل داخل شیت «فاکتورهای مستثنا شده» قابل مشاهده است).
        </div>
      )}

      {s?.custom_mapping?.active && (
        <div className="u-crosslink">
          <div>
            <b>مپینگ سفارشی فعال است: {s.custom_mapping.filename}</b>
            <small>
              {n0(s.custom_mapping.count)} جفت کد از فایل بارگذاری‌شده (تاریخ ثبت: {faDigits(s.custom_mapping.uploaded_at)}) در کنار مپینگ پیش‌فرض اعمال می‌شود.
            </small>
          </div>
          <span className="u-pill good">مپینگ سفارشی فعال</span>
        </div>
      )}

      {notice && <div className="u-card t-good">{notice}</div>}
      {error && <div className="u-pending err">{error}</div>}

      {s && (
        <section className="u-kpis">
          <div className="u-kpi">
            <div className="u-kpi-top">
              <span>فروش کارخانه (راهکاران)</span>
              <i className="u-dot sales" />
            </div>
            <div className="u-kpi-val">
              <b>{n0(s.rk_qty)}</b>
              <small>عدد</small>
            </div>
            <div className="u-kpi-sub" title={fullToman(s.rk_net)}>
              {n0(s.rk_inv)} فاکتور · خالص: <b>{mt(s.rk_net)}</b> {unitLabel}
            </div>
          </div>

          <div className="u-kpi">
            <div className="u-kpi-top">
              <span>خرید شعب (کارآمد)</span>
              <i className="u-dot fin" />
            </div>
            <div className="u-kpi-val">
              <b>{n0(s.kd_qty)}</b>
              <small>عدد</small>
            </div>
            <div className="u-kpi-sub" title={fullToman(s.kd_net)}>
              {n0(s.kd_inv)} فاکتور · قابل پرداخت: <b>{mt(s.kd_net)}</b> {unitLabel}
            </div>
          </div>

          <div className="u-kpi">
            <div className="u-kpi-top">
              <span>اختلاف تعدادی کل (کارآمد − راهکاران)</span>
              <i className={`u-dot ${s.qty_diff === 0 ? 'fin' : 'out'}`} />
            </div>
            <div className={`u-kpi-val ${s.qty_diff === 0 ? 't-good' : 't-bad'}`}>
              <b>{signedN0(s.qty_diff)}</b>
              <small>عدد</small>
            </div>
            <div className="u-kpi-sub" title={fullToman(s.net_diff)}>
              اختلاف ریالی: <b>{mt(s.net_diff)}</b> {unitLabel}
            </div>
          </div>

          <div className="u-kpi">
            <div className="u-kpi-top">
              <span>دقت تطبیق کد کالا (SKU)</span>
              <i className="u-dot fin" />
            </div>
            <div className="u-kpi-val t-good">
              <b>{faDigits(s.mapped_sku_match_pct.toFixed(1))}٪</b>
              <small>بعد از مپینگ</small>
            </div>
            <div className="u-kpi-sub">
              {n0(s.mapped_sku_exact)} از {n0(s.mapped_sku_total)} ردیف (قبل از مپینگ: {faDigits(s.raw_sku_match_pct.toFixed(1))}٪ · {n0(s.mapping_count)} کد مپ‌شده)
            </div>
          </div>

          <div className="u-kpi">
            <div className="u-kpi-top">
              <span>ردیف‌های خرید با فی صفر در کارآمد</span>
              <i className="u-dot out" />
            </div>
            <div className={`u-kpi-val ${s.zero_price_count > 0 ? 't-warn' : 't-good'}`}>
              <b>{n0(s.zero_price_count)}</b>
              <small>ردیف</small>
            </div>
            <div className="u-kpi-sub">
              {n0(s.discrepancy_count)} قلم کالای مغایر در {n0(s.branch_count)} شعبه
            </div>
          </div>
        </section>
      )}

      <nav className="u-tabs" aria-label="بخش‌های گزارش مغایرت">
        {TABS.map((t) => (
          <button key={t.key} type="button" className={tab === t.key ? 'on' : ''} onClick={() => setTab(t.key)}>
            <span>{t.label}</span>
            {t.key === 'invoices' && s && (
              <span className="u-pill good">
                {n0(s.invoice_matched_count)} / {n0(s.invoice_total_count)}
              </span>
            )}
            {t.key === 'discrepancies' && s && <span className="u-pill bad">{n0(s.discrepancy_count)}</span>}
            {t.key === 'zeroPrice' && s && <span className="u-pill warn">{n0(s.zero_price_count)}</span>}
            {t.key === 'productMap' && s && <span className="u-pill muted">{n0(s.mapping_count)}</span>}
          </button>
        ))}
      </nav>

      {tab === 'branches' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>مقایسه شعب هیبرید</h2>
              <small>برای مشاهده اقلام مغایر هر شعبه، روی ردیف همان شعبه کلیک کنید. مبالغ بر حسب {unitLabel} نمایش داده شده‌اند.</small>
            </div>
            {hasActiveFilters(branchFilters) && (
              <button type="button" className="u-btn" onClick={() => setBranchFilters({})}>
                پاک کردن فیلترها
              </button>
            )}
          </div>
          <div className="u-table-wrap">
            <table className="u-table">
              <thead>
                <tr>
                  <SortTh label="شعبه / منطقه" sortKey="region" sort={branchSort} onSort={(k, t) => toggleSortState(setBranchSort, k, t)} isText />
                  <SortTh label="فاکتور راهکاران" sortKey="rk_inv" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="فاکتور کارآمد" sortKey="kd_inv" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="تعداد راهکاران" sortKey="rk_qty" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="تعداد کارآمد" sortKey="kd_qty" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="اختلاف تعداد" sortKey="qty_diff" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="خالص راهکاران" sub={`(${unitLabel})`} sortKey="rk_net" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="قابل پرداخت کارآمد" sub={`(${unitLabel})`} sortKey="kd_net" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="ردیف فی صفر" sortKey="zero_lines" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="تطبیق SKU" sortKey="sku_match_pct" sort={branchSort} onSort={(k) => toggleSortState(setBranchSort, k)} />
                  <SortTh label="وضعیت" sortKey="status" sort={branchSort} onSort={(k, t) => toggleSortState(setBranchSort, k, t)} isText />
                </tr>
                <tr className="u-filter-row">
                  <ColFilterSelect filters={branchFilters} setFilters={setBranchFilters} field="region" options={regionOptions} allLabel="همه شعب" />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="rk_inv" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="kd_inv" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="rk_qty" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="kd_qty" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="qty_diff" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="rk_net" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="kd_net" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="zero_lines" isNum />
                  <ColFilterInput filters={branchFilters} setFilters={setBranchFilters} field="sku_match_pct" isNum />
                  <ColFilterSelect filters={branchFilters} setFilters={setBranchFilters} field="status" options={branchStatusOptions} />
                </tr>
              </thead>
              <tbody>
                {filteredBranches.map((r) => (
                  <tr
                    key={r.region}
                    style={{ cursor: 'pointer' }}
                    onClick={() => {
                      setDiscFilters((cur) => ({ ...cur, region: r.region }))
                      setTab('discrepancies')
                    }}
                  >
                    <td><b>{r.region}</b></td>
                    <td>{n0(r.rk_inv)}</td>
                    <td>{n0(r.kd_inv)}</td>
                    <td>{n0(r.rk_qty)}</td>
                    <td>{n0(r.kd_qty)}</td>
                    <td className={r.qty_diff === 0 ? 't-good' : 't-bad'}><b>{signedN0(r.qty_diff)}</b></td>
                    <td title={fullToman(r.rk_net)}>{mt(r.rk_net)}</td>
                    <td title={fullToman(r.kd_net)}>{mt(r.kd_net)}</td>
                    <td className={r.zero_lines > 0 ? 't-warn' : 't-muted'}>{n0(r.zero_lines)}</td>
                    <td>{faDigits(r.sku_match_pct.toFixed(1))}٪ <small className="t-muted">({n0(r.sku_exact)}/{n0(r.sku_total)})</small></td>
                    <td><span className={`u-pill ${statusPillClass(r.status)}`}>{r.status}</span></td>
                  </tr>
                ))}
                {!filteredBranches.length && (
                  <tr><td colSpan={11} className="t-muted" style={{ textAlign: 'center', padding: 24 }}>شعبه‌ای با این فیلتر یافت نشد.</td></tr>
                )}
              </tbody>
              {filteredBranches.length > 0 && (
                <tfoot>
                  <tr>
                    <td><b>جمع ردیف‌های فیلترشده</b></td>
                    <td><b>{n0(branchTotals.rk_inv)}</b></td>
                    <td><b>{n0(branchTotals.kd_inv)}</b></td>
                    <td><b>{n0(branchTotals.rk_qty)}</b></td>
                    <td><b>{n0(branchTotals.kd_qty)}</b></td>
                    <td className={branchTotals.qty_diff === 0 ? 't-good' : 't-bad'}><b>{signedN0(branchTotals.qty_diff)}</b></td>
                    <td><b>{mt(branchTotals.rk_net)}</b></td>
                    <td><b>{mt(branchTotals.kd_net)}</b></td>
                    <td className="t-warn"><b>{n0(branchTotals.zero_lines)}</b></td>
                    <td>
                      <b>
                        {faDigits(
                          (branchTotals.sku_total ? (100 * branchTotals.sku_exact) / branchTotals.sku_total : 0).toFixed(1),
                        )}
                        ٪
                      </b>
                    </td>
                    <td />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        </section>
      )}

      {tab === 'invoices' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>تطبیق فاکتور به فاکتور (مبنای Join: شماره فاکتور فروش راهکاران ↔ شماره فاکتور مرجع در کارآمد)</h2>
              <small>
                نمایش {n0(Math.min(filteredInvoices.length, ROW_CAP))} از {n0(filteredInvoices.length)} فاکتور · شماره فاکتور مبنای Join همان شماره فاکتور فروش در راهکاران و فیلد مرجع در فاکتور خرید کارآمد است.
              </small>
            </div>
            {hasActiveFilters(invFilters) && (
              <button type="button" className="u-btn" onClick={() => setInvFilters({})}>
                پاک کردن فیلترها
              </button>
            )}
          </div>
          <div className="u-table-wrap">
            <table className="u-table">
              <thead>
                <tr>
                  <SortTh label="شعبه" sortKey="region" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                  <SortTh label="شماره فاکتور مبنای Join" sortKey="join_inv_no" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                  <SortTh label="شماره فاکتور راهکاران" sortKey="rk_inv_no" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                  <SortTh label="تاریخ راهکاران" sortKey="rk_date_jalali" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                  <SortTh label="شماره فاکتور کارآمد" sortKey="kd_factor_codes" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                  <SortTh label="شماره مرجع در کارآمد" sortKey="kd_supplier_factor_no" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                  <SortTh label="تاریخ کارآمد" sortKey="kd_date_jalali" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                  <SortTh label="تعداد راهکاران" sortKey="rk_qty" sort={invSort} onSort={(k) => toggleSortState(setInvSort, k)} />
                  <SortTh label="تعداد کارآمد" sortKey="kd_qty" sort={invSort} onSort={(k) => toggleSortState(setInvSort, k)} />
                  <SortTh label="اختلاف تعداد" sortKey="qty_diff" sort={invSort} onSort={(k) => toggleSortState(setInvSort, k)} />
                  <SortTh label="خالص راهکاران" sub={`(${unitLabel})`} sortKey="rk_net" sort={invSort} onSort={(k) => toggleSortState(setInvSort, k)} />
                  <SortTh label="پرداختنی کارآمد" sub={`(${unitLabel})`} sortKey="kd_net" sort={invSort} onSort={(k) => toggleSortState(setInvSort, k)} />
                  <SortTh label="وضعیت Join" sortKey="join_status" sort={invSort} onSort={(k, t) => toggleSortState(setInvSort, k, t)} isText />
                </tr>
                <tr className="u-filter-row">
                  <ColFilterSelect filters={invFilters} setFilters={setInvFilters} field="region" options={regionOptions} allLabel="همه شعب" />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="join_inv_no" placeholder="شماره Join…" />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="rk_inv_no" placeholder="شماره راهکاران…" />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="rk_date_jalali" placeholder="۱۴۰۵/…" />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="kd_factor_codes" placeholder="کد فاکتور…" />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="kd_supplier_factor_no" placeholder="شماره مرجع…" />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="kd_date_jalali" placeholder="۱۴۰۵/…" />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="rk_qty" isNum />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="kd_qty" isNum />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="qty_diff" isNum />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="rk_net" isNum />
                  <ColFilterInput filters={invFilters} setFilters={setInvFilters} field="kd_net" isNum />
                  <ColFilterSelect filters={invFilters} setFilters={setInvFilters} field="join_status" options={invStatusOptions} />
                </tr>
              </thead>
              <tbody>
                {filteredInvoices.slice(0, ROW_CAP).map((r, idx) => (
                  <tr key={`${r.region}-${r.join_inv_no}-${r.kd_factor_codes}-${idx}`}>
                    <td>{r.region}</td>
                    <td>
                      {r.join_inv_no ? (
                        <code className={r.rk_inv_no && r.kd_supplier_factor_no ? 't-good' : ''}>
                          <b>{faDigits(r.join_inv_no)}</b>
                        </code>
                      ) : (
                        <span className="t-muted">—</span>
                      )}
                    </td>
                    <td>{r.rk_inv_no ? <code>{faDigits(r.rk_inv_no)}</code> : '—'}</td>
                    <td>{r.rk_date_jalali ? faDigits(r.rk_date_jalali) : '—'}</td>
                    <td>{r.kd_factor_codes ? <code>{faDigits(r.kd_factor_codes)}</code> : '—'}</td>
                    <td>{r.kd_supplier_factor_no ? <code>{faDigits(r.kd_supplier_factor_no)}</code> : '—'}</td>
                    <td>{r.kd_date_jalali ? faDigits(r.kd_date_jalali) : '—'}</td>
                    <td>{n0(r.rk_qty)}</td>
                    <td>{n0(r.kd_qty)}</td>
                    <td className={r.qty_diff === 0 ? 't-good' : 't-bad'}><b>{signedN0(r.qty_diff)}</b></td>
                    <td title={fullToman(r.rk_net)}>{mt(r.rk_net)}</td>
                    <td title={fullToman(r.kd_net)}>{mt(r.kd_net)}</td>
                    <td><span className={`u-pill ${statusPillClass(r.join_status)}`}>{r.join_status}</span></td>
                  </tr>
                ))}
                {!filteredInvoices.length && (
                  <tr><td colSpan={13} className="t-muted" style={{ textAlign: 'center', padding: 24 }}>فاکتوری با این فیلتر یافت نشد.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'discrepancies' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>مغایرت کالایی به تفکیک شعبه و کد کالا</h2>
              <small>
                نمایش {n0(Math.min(filteredDiscrepancies.length, ROW_CAP))} از {n0(filteredDiscrepancies.length)} ردیف مغایر · برای مشاهده ریز فاکتورهای راهکاران و کارآمد، روی هر ردیف کلیک کنید
                {filteredDiscrepancies.length > ROW_CAP ? ' (برای مشاهده کامل، فیلتر سرستون‌ها را محدود کنید یا اکسل را دانلود کنید)' : ''}
              </small>
            </div>
            {hasActiveFilters(discFilters) && (
              <button type="button" className="u-btn" onClick={() => setDiscFilters({})}>
                پاک کردن فیلترها
              </button>
            )}
          </div>
          <div className="u-table-wrap">
            <table className="u-table">
              <thead>
                <tr>
                  <SortTh label="شعبه" sortKey="region" sort={discSort} onSort={(k, t) => toggleSortState(setDiscSort, k, t)} isText />
                  <SortTh label="کد معیار (راهکاران)" sortKey="canon_code" sort={discSort} onSort={(k, t) => toggleSortState(setDiscSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="prod_name" sort={discSort} onSort={(k, t) => toggleSortState(setDiscSort, k, t)} isText />
                  <SortTh label="کد(های) کارآمد" sortKey="kd_codes" sort={discSort} onSort={(k, t) => toggleSortState(setDiscSort, k, t)} isText />
                  <SortTh label="شماره فاکتور مرجع (Join)" sortKey="inv_ref" sort={discSort} onSort={(k, t) => toggleSortState(setDiscSort, k, t)} isText />
                  <SortTh label="تعداد راهکاران" sortKey="rk_qty" sort={discSort} onSort={(k) => toggleSortState(setDiscSort, k)} />
                  <SortTh label="تعداد کارآمد" sortKey="kd_qty" sort={discSort} onSort={(k) => toggleSortState(setDiscSort, k)} />
                  <SortTh label="اختلاف تعداد" sortKey="qty_diff" sort={discSort} onSort={(k) => toggleSortState(setDiscSort, k)} />
                  <SortTh label="خالص راهکاران" sub={`(${unitLabel})`} sortKey="rk_net" sort={discSort} onSort={(k) => toggleSortState(setDiscSort, k)} />
                  <SortTh label="پرداختنی کارآمد" sub={`(${unitLabel})`} sortKey="kd_net" sort={discSort} onSort={(k) => toggleSortState(setDiscSort, k)} />
                  <SortTh label="فی صفر" sortKey="zero_lines" sort={discSort} onSort={(k) => toggleSortState(setDiscSort, k)} />
                  <SortTh label="وضعیت" sortKey="status" sort={discSort} onSort={(k, t) => toggleSortState(setDiscSort, k, t)} isText />
                </tr>
                <tr className="u-filter-row">
                  <ColFilterSelect filters={discFilters} setFilters={setDiscFilters} field="region" options={regionOptions} allLabel="همه شعب" />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="canon_code" placeholder="کد راهکاران…" />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="prod_name" placeholder="نام کالا…" />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="kd_codes" placeholder="کد کارآمد…" />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="inv_ref" placeholder="شماره فاکتور…" />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="rk_qty" isNum />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="kd_qty" isNum />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="qty_diff" isNum />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="rk_net" isNum />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="kd_net" isNum />
                  <ColFilterInput filters={discFilters} setFilters={setDiscFilters} field="zero_lines" isNum />
                  <ColFilterSelect filters={discFilters} setFilters={setDiscFilters} field="status" options={discStatusOptions} />
                </tr>
              </thead>
              <tbody>
                {filteredDiscrepancies.slice(0, ROW_CAP).map((r) => {
                  const invTooltip = [
                    r.rk_inv_nos ? `راهکاران: ${faDigits(r.rk_inv_nos)}` : '',
                    r.kd_supplier_inv_nos ? `مرجع کارآمد: ${faDigits(r.kd_supplier_inv_nos)}` : '',
                  ]
                    .filter(Boolean)
                    .join(' | ')
                  const invShown = r.matched_inv_nos || r.kd_supplier_inv_nos || r.rk_inv_nos
                  return (
                    <tr
                      key={`${r.region}-${r.canon_code}`}
                      style={{ cursor: 'pointer' }}
                      title="کلیک برای مشاهده ریز فاکتورهای راهکاران و کارآمد"
                      onClick={() => openDetail(r.region, r.canon_code, r.prod_name)}
                    >
                      <td>{r.region}</td>
                      <td><code>{r.canon_code}</code></td>
                      <td>{r.prod_name}</td>
                      <td><small className="t-muted">{r.kd_codes || '—'}</small></td>
                      <td title={invTooltip}>
                        {invShown ? (
                          r.matched_inv_nos ? (
                            <code className="t-good">{faDigits(r.matched_inv_nos)}</code>
                          ) : (
                            <small className="t-muted">{faDigits(invShown)}</small>
                          )
                        ) : (
                          '—'
                        )}
                      </td>
                      <td>{n0(r.rk_qty)}</td>
                      <td>{n0(r.kd_qty)}</td>
                      <td className={r.qty_diff < 0 ? 't-bad' : 't-warn'}><b>{signedN0(r.qty_diff)}</b></td>
                      <td title={fullToman(r.rk_net)}>{mt(r.rk_net)}</td>
                      <td title={fullToman(r.kd_net)}>{mt(r.kd_net)}</td>
                      <td>{r.zero_lines > 0 ? <span className="t-warn">{n0(r.zero_lines)}</span> : '—'}</td>
                      <td><span className={`u-pill ${statusPillClass(r.status)}`}>{r.status}</span></td>
                    </tr>
                  )
                })}
                {!filteredDiscrepancies.length && (
                  <tr><td colSpan={12} className="t-muted" style={{ textAlign: 'center', padding: 24 }}>مغایرتی با این فیلتر یافت نشد.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'zeroPrice' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>ردیف‌های خرید با فی صفر در کارآمد</h2>
              <small>
                نمایش {n0(Math.min(filteredZeroPrice.length, ROW_CAP))} از {n0(filteredZeroPrice.length)} ردیف با فی واحد صفر · برای مشاهده ریز فاکتورهای راهکاران و کارآمد، روی هر ردیف کلیک کنید
              </small>
            </div>
            {hasActiveFilters(zpFilters) && (
              <button type="button" className="u-btn" onClick={() => setZpFilters({})}>
                پاک کردن فیلترها
              </button>
            )}
          </div>
          <div className="u-table-wrap">
            <table className="u-table">
              <thead>
                <tr>
                  <SortTh label="تاریخ" sortKey="date_jalali" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="شعبه" sortKey="region" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="شماره فاکتور" sortKey="factor_code" sort={zpSort} onSort={(k) => toggleSortState(setZpSort, k)} />
                  <SortTh label="شماره فاکتور فروش (مرجع)" sortKey="supplier_factor_no" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="تأمین‌کننده" sortKey="supplier" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="شرح" sortKey="description" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="کد کارآمد" sortKey="goods_code" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="کد راهکاران" sortKey="canon_code" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="نام کالا" sortKey="goods_name" sort={zpSort} onSort={(k, t) => toggleSortState(setZpSort, k, t)} isText />
                  <SortTh label="کارتن" sortKey="master_t" sort={zpSort} onSort={(k) => toggleSortState(setZpSort, k)} />
                  <SortTh label="جزء" sortKey="slave_t" sort={zpSort} onSort={(k) => toggleSortState(setZpSort, k)} />
                  <SortTh label="جمع تعداد" sortKey="total_t" sort={zpSort} onSort={(k) => toggleSortState(setZpSort, k)} />
                </tr>
                <tr className="u-filter-row">
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="date_jalali" placeholder="۱۴۰۵/…" />
                  <ColFilterSelect filters={zpFilters} setFilters={setZpFilters} field="region" options={regionOptions} allLabel="همه شعب" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="factor_code" placeholder="کد فاکتور…" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="supplier_factor_no" placeholder="شماره مرجع…" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="supplier" placeholder="تأمین‌کننده…" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="description" placeholder="شرح…" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="goods_code" placeholder="کد…" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="canon_code" placeholder="کد…" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="goods_name" placeholder="نام کالا…" />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="master_t" isNum />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="slave_t" isNum />
                  <ColFilterInput filters={zpFilters} setFilters={setZpFilters} field="total_t" isNum />
                </tr>
              </thead>
              <tbody>
                {filteredZeroPrice.slice(0, ROW_CAP).map((r, idx) => (
                  <tr
                    key={`${r.region}-${r.factor_code}-${r.goods_code}-${idx}`}
                    style={{ cursor: 'pointer' }}
                    title="کلیک برای مشاهده ریز فاکتورهای راهکاران و کارآمد"
                    onClick={() => openDetail(r.region, r.canon_code, r.goods_name)}
                  >
                    <td>{faDigits(r.date_jalali)}</td>
                    <td>{r.region}</td>
                    <td>{n0(r.factor_code)}</td>
                    <td>
                      {r.supplier_factor_no ? (
                        <span className={`u-pill ${r.rk_matched_inv_no ? 'good' : 'muted'}`}>
                          {faDigits(r.supplier_factor_no)}
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td>{r.supplier}</td>
                    <td><small className="t-muted">{r.description || '—'}</small></td>
                    <td><code>{r.goods_code}</code></td>
                    <td><code>{r.canon_code}</code></td>
                    <td>{r.goods_name}</td>
                    <td>{n0(r.master_t)}</td>
                    <td>{n0(r.slave_t)}</td>
                    <td><b>{n0(r.total_t)}</b></td>
                  </tr>
                ))}
                {!filteredZeroPrice.length && (
                  <tr><td colSpan={12} className="t-muted" style={{ textAlign: 'center', padding: 24 }}>ردیفی یافت نشد.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'productMap' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>جدول مپینگ کد کالاها ({n0(filteredMappings.length)} کد)</h2>
              <small>تطبیق کدهای تغییرکارتن‌یافته و کدهای جایگزین بین کارآمد و راهکاران؛ با بارگذاری اکسل خانم فراهانی می‌توانید این جدول را تکمیل کنید.</small>
            </div>
            {hasActiveFilters(pmFilters) && (
              <button type="button" className="u-btn" onClick={() => setPmFilters({})}>
                پاک کردن فیلترها
              </button>
            )}
          </div>
          <div className="u-table-wrap">
            <table className="u-table">
              <thead>
                <tr>
                  <SortTh label="کد کارآمد" sortKey="kd_code" sort={pmSort} onSort={(k, t) => toggleSortState(setPmSort, k, t)} isText />
                  <SortTh label="نام کالا در کارآمد" sortKey="kd_name" sort={pmSort} onSort={(k, t) => toggleSortState(setPmSort, k, t)} isText />
                  <SortTh label="ضریب کارتن" sortKey="unity" sort={pmSort} onSort={(k) => toggleSortState(setPmSort, k)} />
                  <SortTh label="کد معادل راهکاران" sortKey="rk_code" sort={pmSort} onSort={(k, t) => toggleSortState(setPmSort, k, t)} isText />
                  <SortTh label="نام کالا در راهکاران" sortKey="rk_name" sort={pmSort} onSort={(k, t) => toggleSortState(setPmSort, k, t)} isText />
                  <SortTh label="منبع / روش مپینگ" sortKey="source" sort={pmSort} onSort={(k, t) => toggleSortState(setPmSort, k, t)} isText />
                  <SortTh label="جمع خرید ۱۴۰۵" sortKey="qty_1405" sort={pmSort} onSort={(k) => toggleSortState(setPmSort, k)} />
                </tr>
                <tr className="u-filter-row">
                  <ColFilterInput filters={pmFilters} setFilters={setPmFilters} field="kd_code" placeholder="کد کارآمد…" />
                  <ColFilterInput filters={pmFilters} setFilters={setPmFilters} field="kd_name" placeholder="نام کالا…" />
                  <ColFilterInput filters={pmFilters} setFilters={setPmFilters} field="unity" isNum />
                  <ColFilterInput filters={pmFilters} setFilters={setPmFilters} field="rk_code" placeholder="کد راهکاران…" />
                  <ColFilterInput filters={pmFilters} setFilters={setPmFilters} field="rk_name" placeholder="نام کالا…" />
                  <ColFilterSelect filters={pmFilters} setFilters={setPmFilters} field="source" options={mapSourceOptions} />
                  <ColFilterInput filters={pmFilters} setFilters={setPmFilters} field="qty_1405" isNum />
                </tr>
              </thead>
              <tbody>
                {filteredMappings.map((r) => (
                  <tr key={r.kd_code}>
                    <td><code>{r.kd_code}</code></td>
                    <td>{r.kd_name}</td>
                    <td>{n0(r.unity)}</td>
                    <td><code>{r.rk_code}</code></td>
                    <td>{r.rk_name}</td>
                    <td><span className="u-pill muted">{r.source}</span></td>
                    <td><b>{n0(r.qty_1405)}</b></td>
                  </tr>
                ))}
                {!filteredMappings.length && (
                  <tr><td colSpan={7} className="t-muted" style={{ textAlign: 'center', padding: 24 }}>مپینگی با این فیلتر یافت نشد.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'branchMap' && (
        <section className="u-card">
          <div className="u-card-head">
            <div>
              <h2>جدول اتصال مشتریان هیبرید راهکاران به شعب کارآمد</h2>
              <small>تمامی حساب‌های برندمحور هیبرید در راهکاران بر اساس منطقه به شعبه متناظر در کارآمد متصل شده‌اند.</small>
            </div>
            {hasActiveFilters(bmFilters) && (
              <button type="button" className="u-btn" onClick={() => setBmFilters({})}>
                پاک کردن فیلترها
              </button>
            )}
          </div>
          <div className="u-table-wrap">
            <table className="u-table">
              <thead>
                <tr>
                  <SortTh label="کد مشتری راهکاران" sortKey="cust_code" sort={bmSort} onSort={(k, t) => toggleSortState(setBmSort, k, t)} isText />
                  <SortTh label="نام مشتری راهکاران" sortKey="cust_name" sort={bmSort} onSort={(k, t) => toggleSortState(setBmSort, k, t)} isText />
                  <SortTh label="تعداد فاکتور" sortKey="inv_count" sort={bmSort} onSort={(k) => toggleSortState(setBmSort, k)} />
                  <SortTh label="جمع تعداد" sortKey="qty" sort={bmSort} onSort={(k) => toggleSortState(setBmSort, k)} />
                  <SortTh label="منطقه معیار" sortKey="region" sort={bmSort} onSort={(k, t) => toggleSortState(setBmSort, k, t)} isText />
                  <SortTh label="کد شعبه کارآمد" sortKey="kd_branch_code" sort={bmSort} onSort={(k, t) => toggleSortState(setBmSort, k, t)} isText />
                  <SortTh label="نام شعبه کارآمد" sortKey="kd_branch_name" sort={bmSort} onSort={(k, t) => toggleSortState(setBmSort, k, t)} isText />
                </tr>
                <tr className="u-filter-row">
                  <ColFilterInput filters={bmFilters} setFilters={setBmFilters} field="cust_code" placeholder="کد مشتری…" />
                  <ColFilterInput filters={bmFilters} setFilters={setBmFilters} field="cust_name" placeholder="نام مشتری…" />
                  <ColFilterInput filters={bmFilters} setFilters={setBmFilters} field="inv_count" isNum />
                  <ColFilterInput filters={bmFilters} setFilters={setBmFilters} field="qty" isNum />
                  <ColFilterSelect filters={bmFilters} setFilters={setBmFilters} field="region" options={regionOptions} allLabel="همه مناطق" />
                  <ColFilterInput filters={bmFilters} setFilters={setBmFilters} field="kd_branch_code" placeholder="کد شعبه…" />
                  <ColFilterInput filters={bmFilters} setFilters={setBmFilters} field="kd_branch_name" placeholder="نام شعبه…" />
                </tr>
              </thead>
              <tbody>
                {filteredBranchMappings.map((r, idx) => (
                  <tr key={`${r.cust_code}-${r.kd_branch_code}-${idx}`}>
                    <td><code>{r.cust_code || '—'}</code></td>
                    <td>{r.cust_name}</td>
                    <td>{n0(r.inv_count)}</td>
                    <td>{n0(r.qty)}</td>
                    <td><b>{r.region}</b></td>
                    <td>{r.kd_branch_code ?? '—'}</td>
                    <td>{r.kd_branch_name}</td>
                  </tr>
                ))}
                {!filteredBranchMappings.length && (
                  <tr><td colSpan={7} className="t-muted" style={{ textAlign: 'center', padding: 24 }}>اتصالی با این فیلتر یافت نشد.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {detailTarget && (
        <div
          role="dialog"
          aria-modal="true"
          onClick={() => setDetailTarget(null)}
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(4, 12, 20, 0.78)',
            backdropFilter: 'blur(3px)',
            zIndex: 1000,
            display: 'grid',
            placeItems: 'center',
            padding: 18,
          }}
        >
          <div
            className="u-card"
            onClick={(e) => e.stopPropagation()}
            style={{
              width: 'min(1260px, 96vw)',
              maxHeight: '88vh',
              overflowY: 'auto',
              borderColor: 'var(--u-fin)',
              boxShadow: '0 24px 60px rgba(0, 0, 0, 0.55)',
            }}
          >
            <div className="u-card-head" style={{ alignItems: 'center' }}>
              <div>
                <h2 style={{ gap: 10 }}>
                  <span>{detailData?.prod_name || detailTarget.prod_name || detailTarget.code}</span>
                  <span className="u-pill fin">{detailTarget.region}</span>
                </h2>
                <small>
                  کد معیار راهکاران: <code>{detailTarget.code}</code>
                </small>
              </div>
              <button type="button" className="u-btn" onClick={() => setDetailTarget(null)} aria-label="بستن جزئیات">
                ✕ بستن
              </button>
            </div>

            {detailLoading && <div className="u-pending">در حال بارگذاری ریز فاکتورها…</div>}
            {detailError && <div className="u-pending err">{detailError}</div>}

            {detailData && (
              <>
                <div className="u-mini-kpis">
                  <div className="u-mini">
                    <small>فروش راهکاران</small>
                    <b>{n0(detailData.summary.rk_qty)} <small>عدد</small></b>
                    <span>{n0(detailData.summary.rk_count)} ردیف فاکتور · {mt(detailData.summary.rk_net)} {unitLabel}</span>
                  </div>
                  <div className="u-mini">
                    <small>خرید کارآمد</small>
                    <b>{n0(detailData.summary.kd_qty)} <small>عدد</small></b>
                    <span>{n0(detailData.summary.kd_count)} ردیف فاکتور · {mt(detailData.summary.kd_net)} {unitLabel}</span>
                  </div>
                  <div className="u-mini">
                    <small>اختلاف تعداد (کارآمد − راهکاران)</small>
                    <b className={detailData.summary.qty_diff === 0 ? 't-good' : 't-bad'}>
                      {signedN0(detailData.summary.qty_diff)} <small>عدد</small>
                    </b>
                    <span title={fullToman(detailData.summary.net_diff)}>
                      اختلاف ریالی: {mt(detailData.summary.net_diff)} {unitLabel}
                    </span>
                  </div>
                  <div className="u-mini">
                    <small>ردیف‌های فی صفر کارآمد</small>
                    <b className={detailData.summary.zero_price_lines > 0 ? 't-warn' : 't-good'}>
                      {n0(detailData.summary.zero_price_lines)}
                    </b>
                    <span>از {n0(detailData.summary.kd_count)} فاکتور خرید</span>
                  </div>
                </div>

                <div className="u-stack" style={{ marginTop: 4 }}>
                  <div>
                    <div className="u-card-head" style={{ marginBottom: 6 }}>
                      <h2>فاکتورهای فروش راهکاران ({n0(filteredRkDetail.length)})</h2>
                      {hasActiveFilters(rkDetailFilters) && (
                        <button type="button" className="u-btn" onClick={() => setRkDetailFilters({})}>
                          پاک کردن فیلترها
                        </button>
                      )}
                    </div>
                    <div className="u-table-wrap">
                      <table className="u-table">
                        <thead>
                          <tr>
                            <SortTh label="تاریخ" sortKey="date_iso" sort={rkDetailSort} onSort={(k, t) => toggleSortState(setRkDetailSort, k, t)} isText />
                            <SortTh label="شماره فاکتور" sortKey="inv_no" sort={rkDetailSort} onSort={(k, t) => toggleSortState(setRkDetailSort, k, t)} isText />
                            <SortTh label="فاکتور خرید کارآمد (Join)" sortKey="matched_kd" sort={rkDetailSort} onSort={(k, t) => toggleSortState(setRkDetailSort, k, t)} isText />
                            <SortTh label="مشتری" sortKey="cust_name" sort={rkDetailSort} onSort={(k, t) => toggleSortState(setRkDetailSort, k, t)} isText />
                            <SortTh label="تعداد" sortKey="qty" sort={rkDetailSort} onSort={(k) => toggleSortState(setRkDetailSort, k)} />
                            <SortTh label="ناخالص" sub={`(${unitLabel})`} sortKey="gross" sort={rkDetailSort} onSort={(k) => toggleSortState(setRkDetailSort, k)} />
                            <SortTh label="مالیات" sub={`(${unitLabel})`} sortKey="vat" sort={rkDetailSort} onSort={(k) => toggleSortState(setRkDetailSort, k)} />
                            <SortTh label="خالص" sub={`(${unitLabel})`} sortKey="net" sort={rkDetailSort} onSort={(k) => toggleSortState(setRkDetailSort, k)} />
                          </tr>
                          <tr className="u-filter-row">
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="date_jalali" placeholder="۱۴۰۵/…" />
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="inv_no" placeholder="شماره فاکتور…" />
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="matched_kd" placeholder="کد کارآمد…" />
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="cust_name" placeholder="مشتری…" />
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="qty" isNum />
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="gross" isNum />
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="vat" isNum />
                            <ColFilterInput filters={rkDetailFilters} setFilters={setRkDetailFilters} field="net" isNum />
                          </tr>
                        </thead>
                        <tbody>
                          {filteredRkDetail.map((r, i) => (
                            <tr key={`${r.inv_no}-${r.cust_code}-${i}`}>
                              <td>{faDigits(r.date_jalali)}</td>
                              <td><code>{faDigits(r.inv_no)}</code></td>
                              <td>
                                {r.matched_kd_factors?.length ? (
                                  <span className="u-pill good">
                                    کارآمد: {faDigits(r.matched_kd_factors.join('، '))}
                                  </span>
                                ) : (
                                  <span className="u-pill bad">بدون تطبیق</span>
                                )}
                              </td>
                              <td>{r.cust_name} <small className="t-muted">({r.cust_code})</small></td>
                              <td><b>{n0(r.qty)}</b></td>
                              <td title={fullToman(r.gross)}>{mt(r.gross)}</td>
                              <td title={fullToman(r.vat)}>{mt(r.vat)}</td>
                              <td title={fullToman(r.net)}><b>{mt(r.net)}</b></td>
                            </tr>
                          ))}
                          {!filteredRkDetail.length && (
                            <tr>
                              <td colSpan={8} className="t-muted" style={{ textAlign: 'center', padding: 16 }}>
                                فاکتور فروشی در راهکاران با این فیلتر یافت نشد.
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div>
                    <div className="u-card-head" style={{ marginBottom: 6 }}>
                      <h2>فاکتورهای خرید کارآمد ({n0(filteredKdDetail.length)})</h2>
                      {hasActiveFilters(kdDetailFilters) && (
                        <button type="button" className="u-btn" onClick={() => setKdDetailFilters({})}>
                          پاک کردن فیلترها
                        </button>
                      )}
                    </div>
                    <div className="u-table-wrap">
                      <table className="u-table">
                        <thead>
                          <tr>
                            <SortTh label="تاریخ" sortKey="date_iso" sort={kdDetailSort} onSort={(k, t) => toggleSortState(setKdDetailSort, k, t)} isText />
                            <SortTh label="شماره فاکتور" sortKey="factor_code" sort={kdDetailSort} onSort={(k) => toggleSortState(setKdDetailSort, k)} />
                            <SortTh label="شماره فاکتور فروش (مبنای Join)" sortKey="supplier_factor_no" sort={kdDetailSort} onSort={(k, t) => toggleSortState(setKdDetailSort, k, t)} isText />
                            <SortTh label="تأمین‌کننده" sortKey="supplier" sort={kdDetailSort} onSort={(k, t) => toggleSortState(setKdDetailSort, k, t)} isText />
                            <SortTh label="شرح / حواله" sortKey="description" sort={kdDetailSort} onSort={(k, t) => toggleSortState(setKdDetailSort, k, t)} isText />
                            <SortTh label="کد کارآمد" sortKey="goods_code" sort={kdDetailSort} onSort={(k, t) => toggleSortState(setKdDetailSort, k, t)} isText />
                            <th>کارتن × مبنا + جزء</th>
                            <SortTh label="جمع تعداد" sortKey="qty" sort={kdDetailSort} onSort={(k) => toggleSortState(setKdDetailSort, k)} />
                            <SortTh label="فی واحد (ریال)" sortKey="unit_price" sort={kdDetailSort} onSort={(k) => toggleSortState(setKdDetailSort, k)} />
                            <SortTh label="قابل پرداخت" sub={`(${unitLabel})`} sortKey="net" sort={kdDetailSort} onSort={(k) => toggleSortState(setKdDetailSort, k)} />
                          </tr>
                          <tr className="u-filter-row">
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="date_jalali" placeholder="۱۴۰۵/…" />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="factor_code" placeholder="شماره…" />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="supplier_factor_no" placeholder="شماره مرجع…" />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="supplier" placeholder="تأمین‌کننده…" />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="description" placeholder="شرح…" />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="goods_code" placeholder="کد…" />
                            <th />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="qty" isNum />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="unit_price" isNum />
                            <ColFilterInput filters={kdDetailFilters} setFilters={setKdDetailFilters} field="net" isNum />
                          </tr>
                        </thead>
                        <tbody>
                          {filteredKdDetail.map((r, i) => (
                            <tr key={`${r.factor_code}-${r.goods_code}-${i}`}>
                              <td>{faDigits(r.date_jalali)}</td>
                              <td><code>{n0(r.factor_code)}</code></td>
                              <td>
                                {r.supplier_factor_no ? (
                                  <span
                                    className={`u-pill ${r.join_matched ? 'good' : 'warn'}`}
                                    title={r.join_matched ? `متصل به فاکتور فروش ${faDigits(r.matched_rk_inv_no)} در راهکاران` : 'در فاکتورهای فروش راهکاران برای این کالا یافت نشد'}
                                  >
                                    {faDigits(r.supplier_factor_no)}
                                  </span>
                                ) : (
                                  <span className="t-muted">—</span>
                                )}
                              </td>
                              <td>{r.supplier}</td>
                              <td><small className="t-muted">{r.description || '—'}</small></td>
                              <td><code>{r.goods_code}</code></td>
                              <td>
                                <small className="t-muted">
                                  {n0(r.master_t)} × {n0(r.unity)} + {n0(r.slave_t)}
                                </small>
                              </td>
                              <td><b>{n0(r.qty)}</b></td>
                              <td>
                                {r.is_zero_price ? (
                                  <span className="u-pill warn">فی صفر</span>
                                ) : (
                                  n0(r.unit_price)
                                )}
                              </td>
                              <td title={fullToman(r.net)}><b>{mt(r.net)}</b></td>
                            </tr>
                          ))}
                          {!filteredKdDetail.length && (
                            <tr>
                              <td colSpan={10} className="t-muted" style={{ textAlign: 'center', padding: 16 }}>
                                فاکتور خریدی در کارآمد با این فیلتر یافت نشد.
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
