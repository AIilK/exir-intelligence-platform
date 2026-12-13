import { useMemo, useState } from 'react'
import { useApp, useFetch, fetchJson, sendJson, fmtInt, fmtPct, fmtMoney, faDigits, UNITS } from '../lib.jsx'
import { Card, Loading, ErrorBox, DataTable, Tabs, Empty, Kpi, MultiSelect } from '../components/ui.jsx'
import { PageHead } from '../components/Layout.jsx'
import { MONTH_NAMES, addDays, parseDate, toJdn, weekIndex } from '../jalali.js'
import { achPill, REGIONAL_MANAGERS, regionalManagerOf } from './Commission.jsx'

// صفحه «مسابقه»: مسابقه‌های فروش (بازه، کالاها، تارگت ویزیتورها، گروه A/B شعب) در data/contests.json تعریف می‌شوند
// (بیرون از صفحه، با contest.save)؛ این صفحه فقط نمایش و حذف پس از پایان مسابقه را دارد.
// ریز فروش فاکتور شده (فروشنده × کالا) یک بار از سرور می‌آید و همه فیلترها و تجمیع‌ها همین‌جا انجام می‌شود.

const FILTERS = [
  ['region_manager', 'مدیر منطقه'], ['tier', 'گروه هیبرید'], ['branch', 'هیبرید'], ['supervisor', 'سرپرست'],
  ['seller_key', 'ویزیتور'], ['category', 'گروه کالا'], ['brand', 'برند'], ['product_code', 'کالا (SKU)'],
]
const PERSON_KEYS = ['region_manager', 'tier', 'branch', 'supervisor', 'seller_key']
const sum = (rows, k) => rows.reduce((a, r) => a + (r[k] || 0), 0)

function applyContestMetrics(entry, byNet, fullOverride) {
  const fv = fullOverride ?? (byNet ? entry.net : entry.qty)
  entry.full = fv
  entry.ach = entry.target ? fv / entry.target : null
  entry.gap = entry.target ? Math.max(0, entry.target - fv) : null
  entry.in = !!entry.target && fv >= entry.target
  entry.excess = entry.in ? fv - entry.target : null
  entry.status = !entry.target ? 'بدون تارگت' : entry.in ? 'وارد مسابقه شده' : 'هنوز به تارگت نرسیده'
  return entry
}

const byContestRank = (a, b) =>
  (b.in - a.in) || (b.in ? b.excess - a.excess : (b.ach ?? -1) - (a.ach ?? -1)) || b.qty - a.qty

export default function Contest() {
  const { unit, vat } = useApp()
  const list = useFetch('/api/contest')
  const [sel, setSel] = useState(null)
  const contests = list.data?.contests || []
  const cur = contests.find((c) => c.id === sel) || contests[0]

  const reload = (id) => fetchJson('/api/contest').then((d) => { list.setData(d); if (id !== undefined) setSel(id) })
  const remove = async (c) => {
    if (!window.confirm(`مسابقه «${c.name}» و تارگت‌هایش برای همیشه حذف شود؟`)) return
    try {
      await sendJson(`/api/contest/${c.id}`, 'DELETE')
      reload(null)
    } catch (e) { window.alert(e.message) }
  }

  if (list.loading && !list.data) return <Loading />
  if (list.error) return <ErrorBox error={list.error} />
  return (
    <>
      <PageHead title="مسابقه" desc="مسابقه‌های فروش بر اساس فاکتور (دارای درخواست و فاکتور در همان بازه، منهای برگشتی): فروش تعدادی و ریالی کالاهای مسابقه به تفکیک هیبرید، ویزیتور و SKU، تحقق تارگت و نفرات برتر">
        <div className="pill-row">
          {cur && <button className="btn ghost" onClick={() => remove(cur)}>حذف مسابقه</button>}
        </div>
      </PageHead>
      {contests.length > 1 && (
        <div style={{ marginBottom: 12 }}>
          <Tabs value={cur?.id} onChange={setSel} tabs={contests.map((c) => ({ value: c.id, label: c.name }))} />
        </div>
      )}
      {!cur ? (
        <Card><Empty text="مسابقه فعالی تعریف نشده است." /></Card>
      ) : <ContestView key={cur.id + (cur.updated || '')} contest={cur} unit={unit} vat={vat} />}
    </>
  )
}

// ---------------------------------------------------------------- نمایش یک مسابقه
function ContestView({ contest, unit, vat }) {
  const { meta } = useApp()
  // بازه تاریخ داخل مسابقه؛ خالی = کل بازه مسابقه (سرور بیرون از بازه مسابقه را می‌بُرد)
  // پیش‌فرض: روز شروع شمارش تعریف‌شده در مسابقه (default_from، مثلاً ۱۰ آبان)
  const dr0 = { date_from: contest.default_from && contest.default_from > contest.date_from ? contest.default_from : '', date_to: '' }
  const [dr, setDr] = useState(dr0)
  const q = `vat=${vat ? 1 : 0}${dr.date_from ? `&date_from=${dr.date_from}` : ''}${dr.date_to ? `&date_to=${dr.date_to}` : ''}`
  const { data, loading, error } = useFetch(`/api/contest/${contest.id}/data?${q}`)
  const [f, setF] = useState({})
  const [topWho, setTopWho] = useState('persons')
  const [topTier, setTopTier] = useState('all')
  const [topBy, setTopBy] = useState('excess')
  const [view, setView] = useState('people')
  const [skuVal, setSkuVal] = useState('qty')
  const [supTier, setSupTier] = useState('all')  // به تفکیک سرپرست: کل / A / B
  const [brTier, setBrTier] = useState('all')    // به تفکیک هیبرید: کل / A / B
  const [psTier, setPsTier] = useState('all')    // به تفکیک ویزیتور: کل / A / B
  const byNet = contest.target_unit === 'net'

  const rows = useMemo(() => (data?.rows || []).map((r) => ({ ...r, region_manager: regionalManagerOf(r.branch)?.name || '' })), [data?.rows])
  const people = useMemo(() => (data?.people || []).map((p) => ({ ...p, region_manager: regionalManagerOf(p.branch)?.name || '' })), [data?.people])
  // ردیف‌های فیلترشده و فهرست گزینه‌های هر فیلتر (از همه ردیف‌ها)
  const options = useMemo(() => {
    const o = {}
    const src = [...rows, ...people.map((p) => ({ ...p }))]
    for (const [k] of FILTERS) {
      const m = new Map()
      for (const r of src) {
        if (r[k] == null || r[k] === '') continue
        const label = k === 'seller_key' ? `${r.seller}${r.seller_code ? ` (${faDigits(r.seller_code)})` : ''}`
          : k === 'product_code' ? r.product : k === 'tier' ? `هیبرید ${r.tier}` : r[k]
        const group = k === 'seller_key' || k === 'supervisor' ? r.branch : k === 'product_code' ? r.category : undefined
        if (!m.has(r[k])) m.set(r[k], { value: r[k], label, group })
      }
      o[k] = [...m.values()].sort((a, b) => String(a.label).localeCompare(String(b.label), 'fa'))
    }
    return o
  }, [rows, people])
  const pass = (r, keys) => keys.every((k) => !f[k]?.length || f[k].includes(r[k]))
  const allKeys = FILTERS.map(([k]) => k)
  const fr = useMemo(() => rows.filter((r) => pass(r, allKeys)), [rows, f])  // eslint-disable-line react-hooks/exhaustive-deps

  // جمع هر ویزیتور: فروش فیلترشده + تارگت (ویزیتورهای تارگت‌دار بی‌فروش هم می‌آیند)
  const persons = useMemo(() => {
    const m = new Map()
    for (const p of people) {
      if (!pass(p, PERSON_KEYS)) continue
      m.set(p.seller_key, { ...p, key: p.seller_key, qty: 0, sale_qty: 0, ret_qty: 0, net: 0, customers: 0, skus: 0 })
    }
    for (const r of fr) {
      let p = m.get(r.seller_key)
      if (!p) {
        p = { key: r.seller_key, seller_key: r.seller_key, branch: r.branch, tier: r.tier, seller: r.seller, seller_code: r.seller_code,
          supervisor: r.supervisor, region_manager: r.region_manager, target: null, qty: 0, sale_qty: 0, ret_qty: 0, net: 0, customers: 0, skus: 0 }
        m.set(r.seller_key, p)
      }
      p.qty += r.qty; p.sale_qty += r.sale_qty || 0; p.ret_qty += r.ret_qty || 0; p.net += r.net
      p.customers = Math.max(p.customers, r.customers)
      if (r.qty > 0) p.skus += 1
    }
    const out = [...m.values()]
    // ورود به مسابقه: فروش خالص فاکتور شده همان بازه و کالاهای انتخاب‌شده (همان عددی که در جدول دیده می‌شود) به تارگت برسد
    for (const p of out) {
      applyContestMetrics(p, byNet)
      p.label = p.seller
    }
    return out.sort(byContestRank)
  }, [people, fr, f, byNet])  // eslint-disable-line react-hooks/exhaustive-deps

  // تجمیع و رتبه‌بندی سرپرستان: تارگت هر سرپرست = جمع تارگت ویزیتورهای او
  const supervisors = useMemo(() => {
    const m = new Map()
    for (const p of persons) {
      if (!p.supervisor || p.supervisor === 'بدون سرپرست') continue
      const key = `${p.branch}|${p.supervisor}`
      const s = m.get(key) || {
        key, supervisor: p.supervisor, label: p.supervisor, branch: p.branch, tier: p.tier,
        region_manager: p.region_manager, qty: 0, sale_qty: 0, ret_qty: 0, net: 0, full: 0, target: 0,
        sellers: 0, active: 0, done: 0,
      }
      s.qty += p.qty; s.sale_qty += p.sale_qty || 0; s.ret_qty += p.ret_qty || 0; s.net += p.net; s.target += p.target || 0; s.sellers += 1
      if (p.target) s.full += p.full
      if (p.qty > 0) s.active += 1
      if (p.in) s.done += 1
      m.set(key, s)
    }
    const out = [...m.values()]
    for (const s of out) {
      applyContestMetrics(s, byNet, s.full)
      s.per_seller = s.sellers ? s.qty / s.sellers : null
      s.sublabel = `${s.branch} · گروه ${s.tier} · ${fmtInt(s.sellers)} ویزیتور`
    }
    return out.sort(byContestRank).map((s, i) => ({ ...s, rank: i + 1 }))
  }, [persons, byNet])

  // تجمیع و رتبه‌بندی مدیران منطقه بر اساس نگاشت شعب در پورسانت‌ها (زارعی و داغستانی)
  const managers = useMemo(() => {
    const activeMgrs = f.region_manager?.length
      ? REGIONAL_MANAGERS.filter((m) => f.region_manager.includes(m.name))
      : REGIONAL_MANAGERS
    const m = new Map(activeMgrs.map((rm) => [rm.key, {
      key: rm.key, name: rm.name, label: rm.name, branchesSet: new Set(),
      qty: 0, sale_qty: 0, ret_qty: 0, net: 0, full: 0, target: 0, sellers: 0, active: 0, done: 0,
    }]))
    for (const p of persons) {
      const rm = regionalManagerOf(p.branch)
      if (!rm) continue
      const cur = m.get(rm.key)
      if (!cur) continue
      cur.branchesSet.add(p.branch)
      cur.qty += p.qty; cur.sale_qty += p.sale_qty || 0; cur.ret_qty += p.ret_qty || 0; cur.net += p.net; cur.target += p.target || 0; cur.sellers += 1
      if (p.target) cur.full += p.full
      if (p.qty > 0) cur.active += 1
      if (p.in) cur.done += 1
    }
    const out = [...m.values()].map(({ branchesSet, ...cur }) => {
      const branches = [...branchesSet].sort((a, b) => a.localeCompare(b, 'fa'))
      applyContestMetrics(cur, byNet, cur.full)
      cur.branches = branches
      cur.branch_count = branches.length
      cur.per_seller = cur.sellers ? cur.qty / cur.sellers : null
      cur.sublabel = `${fmtInt(branches.length)} هیبرید · ${fmtInt(cur.sellers)} ویزیتور`
      return cur
    })
    return out.sort(byContestRank).map((rm, i) => ({ ...rm, rank: i + 1 }))
  }, [persons, f.region_manager, byNet])

  const branches = useMemo(() => {
    const m = new Map()
    for (const p of persons) {
      const b = m.get(p.branch) || { key: p.branch, label: p.branch, tier: p.tier, region_manager: p.region_manager, qty: 0, net: 0, full: 0, target: 0, sellers: 0, active: 0, done: 0 }
      b.qty += p.qty; b.net += p.net; b.target += p.target || 0; b.sellers += 1
      if (p.target) b.full += p.full
      if (p.qty > 0) b.active += 1
      if (p.in) b.done += 1
      m.set(p.branch, b)
    }
    const out = [...m.values()]
    for (const b of out) {
      b.ach = b.target ? b.full / b.target : null
      b.per_seller = b.sellers ? b.qty / b.sellers : null
    }
    return out.sort((a, b) => b.qty - a.qty)
  }, [persons, byNet])

  if (loading && !data) return <Loading />
  if (error) return <ErrorBox error={error} />

  const totQty = sum(persons, 'qty'), totNet = sum(persons, 'net'), totTarget = sum(persons, 'target')
  const totFull = sum(persons.filter((p) => p.target), 'full')
  const done = persons.filter((p) => p.in).length
  // فقط کسانی که به تارگتشان رسیده‌اند در رتبه‌بندی مسابقه هستند
  const rawPool = topWho === 'managers' ? managers : topWho === 'supervisors' ? supervisors : persons
  const inTier = topWho === 'managers' ? rawPool : rawPool.filter((p) => topTier === 'all' || p.tier === topTier)
  const ranked = inTier.filter((p) => p.in).sort((a, b) => (b[topBy] ?? -1) - (a[topBy] ?? -1)).slice(0, 10)
  const near = inTier.filter((p) => p.target && !p.in).sort((a, b) => b.ach - a.ach).slice(0, 5)
  const topEntered = inTier.filter((p) => p.in).length
  const topWhoLabel = topWho === 'managers' ? 'مدیر مناطق' : topWho === 'supervisors' ? 'سرپرست‌ها' : 'ویزیتورها'
  const loose = people.filter((p) => p.loose)
  const tgt = byNet ? { type: 'money' } : { type: 'int' }
  const active = Object.values(f).some((v) => v?.length) || dr.date_from !== dr0.date_from || !!dr.date_to

  const statusCol = { key: 'status', label: 'وضعیت', render: (r) => (r.in ? <b style={{ color: 'var(--good, #16a34a)' }}>✓ وارد مسابقه شده</b> : <span className="muted">{r.status}</span>) }
  const achCol = { key: 'ach', label: 'درصد تحقق', type: 'pct', render: (r) => (r.target ? achPill('ach')(r) : '—') }
  const metricCols = [
    { key: 'sale_qty', label: 'تعداد فروش', type: 'int' },
    { key: 'ret_qty', label: 'تعداد برگشتی', type: 'int' },
    { key: 'qty', label: 'تعداد خالص', type: 'int' },
    { key: 'net', label: 'مبلغ خالص', type: 'money' },
    { key: 'target', label: byNet ? 'تارگت ریالی' : 'تارگت (تعداد)', ...tgt },
    achCol,
    statusCol,
    { key: 'excess', label: 'مازاد بر تارگت', ...tgt },
    { key: 'gap', label: 'مانده تا ورود', ...tgt },
  ]
  const teamCols = [
    { key: 'sellers', label: 'ویزیتور', type: 'int' },
    { key: 'active', label: 'ویزیتور با فروش', type: 'int' },
    { key: 'done', label: 'وارد مسابقه شده', type: 'int' },
  ]
  const personCols = [
    { key: 'rank', label: 'رتبه', type: 'int' },
    { key: 'label', label: 'ویزیتور' },
    { key: 'seller_code', label: 'کد', render: (r) => faDigits(r.seller_code) },
    { key: 'branch', label: 'هیبرید' },
    { key: 'tier', label: 'گروه' },
    { key: 'supervisor', label: 'سرپرست' },
    ...metricCols,
    { key: 'skus', label: 'تنوع SKU', type: 'int' },
  ]
  const supCols = [
    { key: 'rank', label: 'رتبه', type: 'int' },
    { key: 'label', label: 'سرپرست' },
    { key: 'branch', label: 'هیبرید' },
    { key: 'tier', label: 'گروه' },
    { key: 'region_manager', label: 'مدیر منطقه' },
    ...metricCols,
    ...teamCols,
    { key: 'per_seller', label: 'میانگین تعداد هر ویزیتور', type: 'int' },
  ]
  const managerCols = [
    { key: 'rank', label: 'رتبه', type: 'int' },
    { key: 'label', label: 'مدیر منطقه' },
    { key: 'branch_count', label: 'هیبریدها', render: (r) => <span title={r.branches?.join('، ')}>{r.branches?.length ? `${fmtInt(r.branches.length)} هیبرید` : '—'}</span> },
    ...metricCols,
    ...teamCols,
  ]
  const rankedPersons = persons.map((p, i) => ({ ...p, rank: i + 1 }))
  const tierFilter = (v, set) => <Tabs value={v} onChange={set} tabs={[{ value: 'all', label: 'کل' }, { value: 'A', label: 'هیبرید A' }, { value: 'B', label: 'هیبرید B' }]} />
  const ofTier = (t) => (r) => t === 'all' || r.tier === t
  const supRows = supervisors.filter(ofTier(supTier))
  const brRows = branches.filter(ofTier(brTier))
  const psRows = rankedPersons.filter(ofTier(psTier))
  const lineRows = fr.filter(ofTier(psTier))
  const groupTotals = (rs) => ({
    label: 'جمع', sale_qty: sum(rs, 'sale_qty'), ret_qty: sum(rs, 'ret_qty'), qty: sum(rs, 'qty'), net: sum(rs, 'net'), target: sum(rs, 'target'),
    ach: sum(rs, 'target') ? sum(rs, 'full') / sum(rs, 'target') : null,
    excess: sum(rs, 'excess'), gap: sum(rs, 'gap'), sellers: sum(rs, 'sellers'), active: sum(rs, 'active'), done: sum(rs, 'done'),
  })
  const branchCols = [
    { key: 'label', label: 'هیبرید' }, { key: 'tier', label: 'گروه' }, { key: 'region_manager', label: 'مدیر منطقه' },
    { key: 'qty', label: 'تعداد خالص', type: 'int' }, { key: 'net', label: 'مبلغ خالص', type: 'money' },
    { key: 'target', label: byNet ? 'تارگت ریالی' : 'تارگت (تعداد)', ...tgt },
    achCol,
    ...teamCols,
    { key: 'per_seller', label: 'میانگین تعداد هر ویزیتور', type: 'int' },
  ]
  const lineCols = [
    { key: 'seller', label: 'ویزیتور' }, { key: 'branch', label: 'هیبرید' }, { key: 'tier', label: 'گروه' },
    { key: 'product_code', label: 'کد کالا' }, { key: 'product', label: 'کالا' }, { key: 'category', label: 'گروه کالا' },
    { key: 'brand', label: 'برند' },
    { key: 'sale_qty', label: 'تعداد فروش', type: 'int' }, { key: 'ret_qty', label: 'تعداد برگشتی', type: 'int' },
    { key: 'qty', label: 'تعداد خالص', type: 'int' }, { key: 'net', label: 'مبلغ خالص', type: 'money' },
    { key: 'customers', label: 'مشتری', type: 'int' }, { key: 'invoices', label: 'فاکتور', type: 'int' },
  ]

  return (
    <>
      <div className="filterbar">
        <DayRange contest={contest} value={dr} onChange={setDr} today={meta?.file?.today} />
        <PeriodNote contest={contest} period={data.period} lastDate={data.last_date} rule={data.rule} />
        {FILTERS.map(([k, label]) => (
          <MultiSelect key={k} label={label} value={f[k] || []} options={options[k] || []} allMode={k === 'product_code'}
            onChange={(v) => setF((x) => ({ ...x, [k]: v }))} />
        ))}
        {active && <button className="btn ghost" onClick={() => { setF({}); setDr(dr0) }}>حذف فیلترها</button>}
      </div>

      <div className="kpis">
        <Kpi label="تعداد خالص" value={totQty} type="int" hint="تعداد فروش فاکتور شده (با درخواست در همان بازه) منهای برگشتی کالاهای مسابقه" />
        <Kpi label="مبلغ خالص" value={totNet} hint={vat ? 'با ارزش افزوده (قابل پرداخت)' : 'پس از تخفیف، بدون ارزش افزوده'} />
        <Kpi label={byNet ? 'تارگت ریالی' : 'تارگت (تعداد)'} value={totTarget} type={byNet ? 'money' : 'int'} />
        <Kpi label="تحقق کل" value={totTarget ? totFull / totTarget : null} type="pct" hint="فروش خالص فاکتور شده بازه و کالاهای انتخاب‌شده نسبت به تارگت" />
        <Kpi label="وارد مسابقه شده" value={done} type="int" hint="ویزیتورهایی که به تارگتشان رسیده‌اند؛ فقط این‌ها در رتبه‌بندی هستند"
          sub={`از ${fmtInt(persons.filter((p) => p.target).length)} ویزیتور تارگت‌دار`} />
      </div>

      {loose.length > 0 && (
        <div className="state" style={{ textAlign: 'start', marginBottom: 12 }}>
          {loose.length > 0 && <div>فقط با کد فروشنده تطبیق شد، نامشان با فایل تارگت یکی نیست: {loose.map((p) => `${p.file_name} ← ${p.seller}`).join('، ')}</div>}
        </div>
      )}

      <div className="grid g2">
        <Card title="نفرات برتر" className="span2"
          subtitle={`فقط ${topWhoLabel}یی که به تارگتشان رسیده‌اند وارد مسابقه می‌شوند (${fmtInt(topEntered)} نفر). تارگت، مازاد و درصد تحقق از فروش خالص فاکتور شده همین بازه و کالاهای انتخاب‌شده`}
          actions={<>
            <Tabs value={topWho} onChange={setTopWho} tabs={[{ value: 'persons', label: 'ویزیتورها' }, { value: 'supervisors', label: 'سرپرست‌ها' }, { value: 'managers', label: 'مدیر مناطق' }]} />
            <Tabs value={topBy} onChange={setTopBy} tabs={[{ value: 'excess', label: 'مازاد بر تارگت' }, { value: 'ach', label: 'درصد تحقق' }, { value: 'qty', label: 'تعداد' }, { value: 'net', label: 'مبلغ' }]} />
            {topWho !== 'managers' && <Tabs value={topTier} onChange={setTopTier} tabs={[{ value: 'all', label: 'کل' }, { value: 'A', label: 'هیبرید A' }, { value: 'B', label: 'هیبرید B' }]} />}
          </>}>
          {ranked.length ? <Podium rows={ranked} by={topBy} unit={unit} byNet={byNet} />
            : <Empty text="هنوز کسی به تارگتش نرسیده و وارد مسابقه نشده است." />}
          {near.length > 0 && (
            <div className="muted small" style={{ marginTop: 10 }}>
              نزدیک‌ترین‌ها به ورود: {near.map((p) => `${p.label} (${fmtPct(p.ach, 0)}، مانده ${byNet ? `${fmtMoney(p.gap, unit)} ${UNITS[unit].label}` : `${fmtInt(p.gap)} عدد`})`).join('، ')}
            </div>
          )}
        </Card>

        <Card title="به تفکیک مدیر مناطق" className="span2"
          subtitle="بر اساس مناطق تعریف‌شده در پورسانت‌ها (زهرا زارعی و سهیلا داغستانی)؛ تارگت هر مدیر منطقه برابر جمع تارگت ویزیتورهای شعب اوست">
          <DataTable rows={managers} columns={managerCols} unit={unit} search={false} pageSize={10}
            exportName={`contest-${contest.name}-managers`}
            onRowClick={(r) => setF((x) => ({ ...x, region_manager: [r.label] }))}
            totals={groupTotals} />
        </Card>

        <Card title="به تفکیک سرپرست" className="span2"
          subtitle="تارگت هر سرپرست برابر جمع تارگت ویزیتورهای اوست؛ شعب بدون سرپرست در این جدول نمی‌آیند"
          actions={tierFilter(supTier, setSupTier)}>
          <DataTable rows={supRows} columns={supCols} unit={unit} pageSize={30}
            exportName={`contest-${contest.name}-supervisors`}
            onRowClick={(r) => setF((x) => ({ ...x, supervisor: [r.label] }))}
            totals={groupTotals} />
        </Card>

        <Card title="به تفکیک هیبرید" className="span2" actions={tierFilter(brTier, setBrTier)}>
          <DataTable rows={brRows} columns={branchCols} unit={unit} pageSize={30} exportName={`contest-${contest.name}-hybrid`}
            defaultSort={{ key: 'qty', dir: 'desc' }}
            onRowClick={(r) => setF((x) => ({ ...x, branch: [r.key] }))}
            totals={(rs) => ({ label: 'جمع', qty: sum(rs, 'qty'), net: sum(rs, 'net'), target: sum(rs, 'target'),
              sellers: sum(rs, 'sellers'), active: sum(rs, 'active'), done: sum(rs, 'done'),
              ach: sum(rs, 'target') ? sum(rs, 'full') / sum(rs, 'target') : null })} />
        </Card>

        <Card title="به تفکیک ویزیتور" className="span2"
          actions={<>
            {tierFilter(psTier, setPsTier)}
            {view === 'sku' && <Tabs value={skuVal} onChange={setSkuVal} tabs={[{ value: 'qty', label: 'تعداد' }, { value: 'net', label: 'مبلغ' }]} />}
            <Tabs value={view} onChange={setView} tabs={[{ value: 'people', label: 'خلاصه و تارگت' }, { value: 'sku', label: 'ماتریس SKU' }, { value: 'lines', label: 'ریز سطرها' }]} />
          </>}>
          {view === 'people' && (
            <DataTable rows={psRows} columns={personCols} unit={unit} pageSize={30} exportName={`contest-${contest.name}-visitors`}
              totals={(rs) => ({ label: 'جمع', sale_qty: sum(rs, 'sale_qty'), ret_qty: sum(rs, 'ret_qty'), qty: sum(rs, 'qty'),
                net: sum(rs, 'net'), target: sum(rs, 'target'), excess: sum(rs, 'excess'), gap: sum(rs, 'gap') })} />
          )}
          {view === 'sku' && <SkuMatrix persons={psRows} rows={lineRows} val={skuVal} unit={unit} name={contest.name} />}
          {view === 'lines' && (
            <DataTable rows={lineRows.map((r, i) => ({ ...r, key: i }))} columns={lineCols} unit={unit} pageSize={30}
              exportName={`contest-${contest.name}-lines`} defaultSort={{ key: 'qty', dir: 'desc' }}
              totals={(rs) => ({ seller: 'جمع', sale_qty: sum(rs, 'sale_qty'), ret_qty: sum(rs, 'ret_qty'), qty: sum(rs, 'qty'), net: sum(rs, 'net'), invoices: sum(rs, 'invoices') })} />
          )}
        </Card>
      </div>
    </>
  )
}

// ---------------------------------------------------------------- بازه روزانه داخل مسابقه
const WEEK = ['شنبه', 'یکشنبه', 'دوشنبه', 'سه‌شنبه', 'چهارشنبه', 'پنجشنبه', 'جمعه']
const dayName = (s) => {
  const d = parseDate(s)
  return d ? `${faDigits(d.jd)} ${MONTH_NAMES[d.jm - 1]} · ${WEEK[weekIndex(toJdn(d.jy, d.jm, d.jd))]}` : s
}

/** بازهٔ نمایش؛ پایان خالی از تاریخ پایان مؤثر مسابقه پیروی می‌کند. */
function DayRange({ contest, value, onChange, today }) {
  const days = useMemo(() => {
    const out = []
    for (let s = contest.date_from; s <= contest.date_to; s = addDays(s, 1)) out.push(s)
    return out
  }, [contest.date_from, contest.date_to])
  const from = value.date_from || ''
  const to = value.date_to || ''
  return (<>
    <label className="unit-select">
      <span className="ms-label">شروع از روز</span>
      <select value={from} onChange={(e) => onChange({ ...value, date_from: e.target.value })}>
        <option value="">شروع مسابقه ({dayName(contest.date_from)})</option>
        {days.filter((d) => !to || d <= to).map((d) => <option key={d} value={d}>{dayName(d)}{d === today ? ' (امروز)' : ''}</option>)}
      </select>
    </label>
    <label className="unit-select">
      <span className="ms-label">پایان تا روز</span>
      <select value={to} onChange={(e) => onChange({ ...value, date_to: e.target.value })}>
        <option value="">پیش‌فرض ({dayName(contest.date_to)})</option>
        {days.filter((d) => !from || d >= from).map((d) => <option key={d} value={d}>{dayName(d)}{d === today ? ' (امروز)' : ''}</option>)}
      </select>
    </label>
  </>)
}

/** خلاصه بازه به شکل برچسب: «مسابقه: ۱ آبان تا ۳۰ آبان» · «نمایش: فقط ۱۰ آبان · شنبه» · «آخرین فاکتور» · «تعداد کالا» */
function PeriodNote({ contest, period, lastDate, rule }) {
  const short = (s) => { const d = parseDate(s); return d ? `${faDigits(d.jd)} ${MONTH_NAMES[d.jm - 1]}` : faDigits(s) }
  const span = (a, b) => (a === b ? `فقط ${dayName(a)}` : `${short(a)} تا ${short(b)}`)
  const chip = { padding: '3px 10px', borderRadius: 999, background: 'var(--surface-2)', whiteSpace: 'nowrap' }
  return (
    <span className="small" style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
      <span style={chip} className="muted">مسابقه: {span(contest.date_from, contest.date_to)}</span>
      {period && <span style={{ ...chip, background: 'var(--accent)', color: '#fff' }}>نمایش: {span(period.from, period.to)}</span>}
      <span style={chip} className="muted">{lastDate ? `آخرین فاکتور: ${short(lastDate)}` : 'در این بازه فاکتوری نیست'}</span>
      <span style={chip} className="muted">{fmtInt(contest.products.length)} کالا</span>
      {rule?.on && <span style={chip} className="muted"
        title="فقط فاکتورهایی حساب می‌شوند که تاریخ ثبت درخواست و تاریخ فاکتور آن‌ها در همین بازه باشد">
        فقط با درخواست و فاکتور در بازه</span>}
      {rule?.exc_qty > 0 && <span style={chip} className="muted"
        title="درخواست‌های قبل از شروع بازه (از شروع مسابقه) آخوندی حمید در هیبرید مرکزی که داخل بازه فاکتور شده‌اند">
        شامل {fmtInt(rule.exc_qty)} عدد استثنای هیبرید مرکزی (آخوندی حمید)</span>}
      {rule?.error && <span style={{ ...chip, background: 'var(--warn-bg, var(--surface-2))' }} title={rule.error}>
        فیلتر تاریخ درخواست اعمال نشد (کارآمد در دسترس نبود)</span>}
    </span>
  )
}

function Podium({ rows, by, unit, byNet }) {
  const medal = ['🥇', '🥈', '🥉']
  const max = Math.max(...rows.map((r) => r[by] || 0), 1e-9)
  return (
    <div style={{ display: 'grid', gap: 6 }}>
      {rows.map((r, i) => (
        <div key={r.key} style={{ display: 'grid', gridTemplateColumns: '36px minmax(140px, 1.3fr) 2fr auto', alignItems: 'center', gap: 10 }}>
          <b style={{ fontSize: i < 3 ? 20 : 14, textAlign: 'center' }}>{medal[i] || faDigits(i + 1)}</b>
          <div style={{ minWidth: 0 }}>
            <div className="ellipsis"><b>{r.label}</b></div>
            <div className="muted small ellipsis">{r.sublabel || `${r.branch} · گروه ${r.tier}`}</div>
          </div>
          <div style={{ background: 'var(--surface-2)', borderRadius: 6, height: 12, overflow: 'hidden' }}>
            <div style={{ width: `${Math.max(0, Math.min(1, (r[by] || 0) / max)) * 100}%`, height: '100%', background: 'var(--accent)' }} />
          </div>
          <div className="small" style={{ whiteSpace: 'nowrap', textAlign: 'left' }}>
            {by === 'excess' ? <b>{byNet ? `${fmtMoney(r.excess, unit)} ${UNITS[unit].label}` : `${fmtInt(r.excess)} عدد`} مازاد</b>
              : by === 'ach' ? <b>{fmtPct(r.ach, 0)}</b> : by === 'qty' ? <b>{fmtInt(r.qty)} عدد</b> : <b>{fmtMoney(r.net, unit)} {UNITS[unit].label}</b>}
            <span className="muted"> · {by === 'ach' || by === 'excess' ? `تحقق ${fmtPct(r.ach, 0)}` : by === 'qty' ? `${fmtMoney(r.net, unit)} ${UNITS[unit].label}` : `${fmtInt(r.qty)} عدد`}
              {r.target ? ` · تارگت ${byNet ? fmtMoney(r.target, unit) : fmtInt(r.target)}` : ''}</span>
          </div>
        </div>
      ))}
    </div>
  )
}

/** ویزیتور × SKU: هر کالا یک ستون (تعداد خالص یا مبلغ خالص) */
function SkuMatrix({ persons, rows, val, unit, name }) {
  const { cols, data } = useMemo(() => {
    const prods = new Map()
    for (const r of rows) {
      const p = prods.get(r.product_code) || { code: r.product_code, label: r.product, total: 0 }
      p.total += r.qty
      prods.set(r.product_code, p)
    }
    const list = [...prods.values()].sort((a, b) => b.total - a.total)
    const cell = new Map(rows.map((r) => [`${r.seller_key}|${r.product_code}`, r]))
    const data = persons.map((p) => {
      const o = { key: p.key, rank: p.rank, label: p.seller, branch: p.branch, tier: p.tier, total: val === 'qty' ? p.qty : p.net }
      for (const c of list) o[`p_${c.code}`] = cell.get(`${p.key}|${c.code}`)?.[val] ?? null
      return o
    })
    const type = val === 'qty' ? 'int' : 'money'
    const cols = [
      { key: 'rank', label: 'رتبه', type: 'int', sticky: true }, { key: 'label', label: 'ویزیتور', sticky: true },
      { key: 'branch', label: 'هیبرید' }, { key: 'tier', label: 'گروه' },
      { key: 'total', label: val === 'qty' ? 'جمع تعداد' : 'جمع مبلغ', type },
      ...list.map((c) => ({ key: `p_${c.code}`, label: c.label, type, hint: `کد ${c.code}` })),
    ]
    return { cols, data }
  }, [persons, rows, val])
  if (!data.length) return <Empty />
  return (
    <DataTable rows={data} columns={cols} unit={unit} pageSize={30} dense exportName={`contest-${name}-sku-${val}`}
      totals={(rs) => Object.fromEntries([['label', 'جمع'], ...cols.filter((c) => c.type && c.key !== 'rank').map((c) => [c.key, sum(rs, c.key)])])} />
  )
}
