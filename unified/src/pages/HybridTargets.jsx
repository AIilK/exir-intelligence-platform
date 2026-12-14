import { Fragment, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useApp } from '@sales/lib.jsx'
import { buildXlsx } from '@sales/xlsx.js'
import {
  useJson, qs, faDigits, n0, pct, signedPct, isNum,
  moneyText, mtLabel, dayOfYear,
} from '../data.js'
import { useSalesSet, NETWORK_URL } from '../hooks.js'
import { hybridRows, normName } from '../model.js'
import { hybridPath } from '../HybridTable.jsx'
import { Th, sorter } from '../fileTabs.jsx'
import { PageHead, Card, Pending, Kpi, Bar, Mt } from '../ui.jsx'

const STORAGE_KEY = 'exir.hybridTargets.v3'

const DEFAULT_WEIGHTS = { recent: 60, ytd: 25, cap: 15 }

const DEFAULT_PREFS = {
  targetAmount: '',
  targetUnit: 'billion', // 'billion' | 'million'
  groupGrowthPct: '10',
  weights: { ...DEFAULT_WEIGHTS },
  clamp20: true,
}

const TARGET_TABS = [
  { id: 'branches', label: 'تارگت شعب (با ریز افراد)' },
  { id: 'people', label: 'ریز تارگت همه افراد' },
]
const TARGET_TAB_IDS = TARGET_TABS.map((t) => t.id)

const TARGET_GROUPS = [
  { key: 'رنگ مو', field: 'qtyColor', label: 'رنگ مو' },
  { key: 'اکسیدان', field: 'qtyOxidant', label: 'اکسیدان' },
  { key: 'اسپری مو', field: 'qtySpray', label: 'چسب مو/اسپری مو' },
  { key: 'پودر دکلره', field: 'qtyBleach', label: 'پودر دکلره' },
]

const branchKey = (b) => normName(b)
  .replace(/^هیبریدی(?= )/, 'هیبرید')
  .replace(/^هیبرید اذربایجان/, 'هیبرید آذربایجان')

function loadPrefs() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || localStorage.getItem('exir.hybridTargets.v2') || 'null')
    if (!raw || typeof raw !== 'object') return DEFAULT_PREFS
    const hasV3 = localStorage.getItem(STORAGE_KEY) != null
    return {
      targetAmount: hasV3 && typeof raw.targetAmount === 'string' ? raw.targetAmount : '',
      targetUnit: raw.targetUnit === 'million' ? 'million' : 'billion',
      groupGrowthPct: typeof raw.groupGrowthPct === 'string' ? raw.groupGrowthPct : DEFAULT_PREFS.groupGrowthPct,
      weights: {
        recent: isNum(Number(raw.weights?.recent)) ? Math.max(0, Number(raw.weights.recent)) : DEFAULT_WEIGHTS.recent,
        ytd: isNum(Number(raw.weights?.ytd)) ? Math.max(0, Number(raw.weights.ytd)) : DEFAULT_WEIGHTS.ytd,
        cap: isNum(Number(raw.weights?.cap)) ? Math.max(0, Number(raw.weights.cap)) : DEFAULT_WEIGHTS.cap,
      },
      clamp20: raw.clamp20 !== false,
    }
  } catch {
    return DEFAULT_PREFS
  }
}

function parseNumericInput(text) {
  const cleaned = String(text ?? '')
    .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
    .replace(/[٫,٬،\s]/g, (ch) => (ch === '٫' ? '.' : ''))
    .replace(/[^0-9.]/g, '')
  const parts = cleaned.split('.')
  const normalized = parts.length > 1 ? `${parts[0]}.${parts.slice(1).join('')}` : cleaned
  const n = Number(normalized)
  return Number.isFinite(n) && n >= 0 ? n : 0
}

function parseSignedPercent(text) {
  const s = String(text ?? '')
    .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
    .replace(/[−–—]/g, '-')
    .replace(/٫/g, '.')
    .replace(/[^0-9.-]/g, '')
  if (!s || s === '-') return 0
  const neg = s.startsWith('-')
  const unsigned = s.replace(/-/g, '')
  const parts = unsigned.split('.')
  const normalized = parts.length > 1 ? `${parts[0]}.${parts.slice(1).join('')}` : unsigned
  const n = Number((neg ? '-' : '') + normalized)
  return Number.isFinite(n) ? Math.max(-90, Math.min(500, n)) : 0
}

function formatInputFromRial(rial, unit) {
  if (!isNum(rial) || rial <= 0) return ''
  if (unit === 'billion') {
    const val = Math.round((rial / 1e10) * 10) / 10
    return String(val)
  }
  return String(Math.round(rial / 1e7))
}

function computeGroupBenchmarks(visitors, fallback) {
  let totGross = 0
  let totQty = 0
  const groupQty = Object.fromEntries(TARGET_GROUPS.map((g) => [g.key, 0]))
  for (const v of visitors || []) {
    const g = Number(v.gross) || 0
    const q = Math.max(0, Number(v.qty) || 0)
    if (g > 0 && q > 0) {
      totGross += g
      totQty += q
    } else if (q > 0) {
      totQty += q
    }
    const gm = new Map((v.groups || []).map((x) => [x.key, x]))
    for (const tg of TARGET_GROUPS) {
      groupQty[tg.key] += Math.max(0, Number(gm.get(tg.key)?.qty) || 0)
    }
  }
  const unitPrice = totGross > 0 && totQty > 0 ? totGross / totQty : (fallback?.unitPrice || 1e7)
  const groupMix = {}
  for (const tg of TARGET_GROUPS) {
    groupMix[tg.key] = totQty > 0 && groupQty[tg.key] > 0
      ? groupQty[tg.key] / totQty
      : (fallback?.groupMix?.[tg.key] || 0)
  }
  return { unitPrice, groupMix }
}

function allocatePeopleInBranch(branchTargetRial, branchName, visitors, {
  shFromMonth,
  curMonth,
  monthsSinceShahrivar,
  weights,
  clamp20,
  totalTargetRial,
  globalBenchmarks,
  groupGrowthPct,
  resolvePersonShahrivar,
}) {
  if (!visitors?.length) return []

  const branchBench = computeGroupBenchmarks(visitors, globalBenchmarks)

  const rawList = visitors.map((v) => {
    const shahrivarGrossRaw = Object.entries(v.gross_by_month || {}).reduce((acc, [m, val]) => (
      m >= shFromMonth && m <= curMonth ? acc + (Number(val) || 0) : acc
    ), 0)
    const shahrivarGross = Math.max(0, shahrivarGrossRaw)
    const ytdGross = Math.max(0, Number(v.gross_ytd) || 0)
    const curGross = Number(v.gross) || 0
    const curQty = Math.max(0, Number(v.qty) || 0)
    const customers = Math.max(0, Number(v.customers) || 0)
    const avgMonthlyRial = shahrivarGross > 0 ? shahrivarGross / monthsSinceShahrivar : 0
    const existingTargetRial = isNum(v.target_rial) && v.target_rial > 0 ? v.target_rial : null
    const gMap = new Map((v.groups || []).map((x) => [x.key, x]))
    const shHist = resolvePersonShahrivar(v)
    const shahrivarQty = Math.max(curQty, Number(shHist?.qty) || 0)
    return {
      id: v.id,
      name: v.name || '—',
      branchName,
      branchKey: branchKey(branchName),
      supervisor: v.supervisor || '',
      type: v.type || '',
      typeLabel: v.type_label || (v.type === 'employed' ? 'استخدامی' : v.type === 'commission' ? 'پورسانتی' : ''),
      shahrivarGross,
      shahrivarQty,
      ytdGross,
      curGross,
      curQty,
      customers,
      avgMonthlyRial,
      existingTargetRial,
      gMap,
      shGroups: shHist?.groups || null,
    }
  })

  const totRecent = rawList.reduce((a, p) => a + p.shahrivarGross, 0)
  const totYtd = rawList.reduce((a, p) => a + p.ytdGross, 0)
  const totCust = rawList.reduce((a, p) => a + p.customers, 0)
  const totExisting = rawList.reduce((a, p) => a + (p.existingTargetRial || 0), 0)
  const wSum = weights.recent + weights.ytd + weights.cap
  const groupFactor = Math.max(0, 1 + groupGrowthPct / 100)

  const withShares = rawList.map((p) => {
    let share
    if (totRecent > 0) {
      const sRecent = p.shahrivarGross / totRecent
      const sYtd = totYtd > 0 ? p.ytdGross / totYtd : sRecent
      const sCap = totCust > 0 ? p.customers / totCust : sRecent
      share = wSum > 0
        ? (weights.recent * sRecent + weights.ytd * sYtd + weights.cap * sCap) / wSum
        : sRecent
      if (clamp20 && p.shahrivarGross > 0) {
        share = Math.max(sRecent * 0.8, Math.min(sRecent * 1.2, share))
      }
    } else if (totExisting > 0) {
      share = (p.existingTargetRial || 0) / totExisting
    } else if (totYtd > 0) {
      share = p.ytdGross / totYtd
    } else {
      share = 1 / rawList.length
    }
    return { ...p, _share: Math.max(0, share) }
  })

  const sumShare = withShares.reduce((a, p) => a + p._share, 0) || 1
  return withShares
    .map((p) => {
      const branchShare = p._share / sumShare
      const targetRial = branchTargetRial * branchShare
      const branchSharePct = branchShare * 100
      const totalSharePct = totalTargetRial > 0 ? (targetRial / totalTargetRial) * 100 : 0
      const unitPrice = p.shahrivarGross > 0 && p.shahrivarQty > 0
        ? p.shahrivarGross / p.shahrivarQty
        : p.curGross > 0 && p.curQty > 0
          ? p.curGross / p.curQty
          : branchBench.unitPrice
      const targetQty = targetRial > 0 && unitPrice > 0 ? Math.round(targetRial / unitPrice) : 0

      const groupFields = {}
      const groupMeta = {}
      for (const tg of TARGET_GROUPS) {
        const gm = p.gMap.get(tg.key)
        const curGroupQty = Math.max(0, Number(gm?.qty) || 0)
        const totalQty = Math.max(curGroupQty, Number(p.shGroups?.[tg.key]) || 0)
        const avgQty = totalQty > 0 ? totalQty / monthsSinceShahrivar : 0
        const val = avgQty > 0 ? Math.max(0, Math.round(avgQty * groupFactor)) : 0
        groupFields[tg.field] = val
        groupMeta[tg.key] = { totalQty, avgQty, curGroupQty }
      }

      return {
        ...p,
        branchShare,
        branchSharePct,
        totalSharePct,
        targetRial,
        targetQty,
        ...groupFields,
        groupMeta,
      }
    })
    .sort((a, b) => b.targetRial - a.targetRial)
}

function exportTargetsXlsx(rows, totalTargetRial, shahrivarFrom, today, periodLabel) {
  const num = (v) => (isNum(v) ? v : null)
  const frac = (v) => (isNum(v) ? v / 100 : null)
  const cols = [
    ['شعبه', 'text', (r) => r.name || ''],
    ['تارگت پیشنهادی ناخالص ماه (ریال)', 'money', (r) => Math.round(r.targetRial)],
    ['سهم از تارگت کل', 'pct', (r) => frac(r.finalSharePct)],
    ['تعداد افراد', 'int', (r) => r.peopleCount ?? 0],
    [`فروش ناخالص ${periodLabel} (ریال)`, 'money', (r) => num(r.shahrivarGross)],
    ['میانگین ماهانه ناخالص (ریال)', 'money', (r) => Math.round(r.avgMonthlyRial)],
    ['تفاوت تارگت با میانگین ماهانه', 'pct', (r) => frac(r.vsAvgPct)],
    ['فروش ناخالص این ماه تا امروز (ریال)', 'money', (r) => num(r.curGross)],
    ['فروش ناخالص سال تا امروز (ریال)', 'money', (r) => num(r.ytdGross)],
    ['سهم سالانه', 'pct', (r) => frac(r.ytdSharePct)],
    ['سهم ظرفیت اجرایی', 'pct', (r) => frac(r.capSharePct)],
  ]
  const data = rows.map((r) => cols.map(([, , fn]) => fn(r)))
  const total = cols.map(([, kind], idx) => {
    if (idx === 0) return `جمع کل (${faDigits(shahrivarFrom)} تا ${faDigits(today)})`
    if (idx === 1) return Math.round(totalTargetRial)
    if (kind === 'money' || kind === 'int') return data.reduce((a, row) => a + (row[idx] || 0), 0)
    if (idx === 2 || idx === 9 || idx === 10) return 1
    return null
  })
  const blob = buildXlsx(
    cols.map(([label, kind]) => ({ label, kind })),
    [...data, total],
    'تارگت شعب هیبرید',
    { filterRows: data.length, freezeCol: 1 },
  )
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `hybrid-targets-${String(today || '').replace(/\//g, '-') || 'month'}.xlsx`
  a.click()
  URL.revokeObjectURL(a.href)
}

function exportPeopleXlsx(people, totalTargetRial, shahrivarFrom, today, periodLabel) {
  const num = (v) => (isNum(v) ? v : null)
  const frac = (v) => (isNum(v) ? v / 100 : null)
  const cols = [
    ['نام فرد', 'text', (p) => p.name || ''],
    ['شعبه هیبرید', 'text', (p) => p.branchName || ''],
    ['نوع همکاری', 'text', (p) => p.typeLabel || ''],
    ['سرپرست', 'text', (p) => p.supervisor || ''],
    ['تارگت ریالی ماه (ریال)', 'money', (p) => Math.round(p.targetRial)],
    ['تارگت تعدادی (عدد)', 'int', (p) => num(p.targetQty)],
    ...TARGET_GROUPS.map((tg) => [`${tg.label} (عدد)`, 'int', (p) => num(p[tg.field])]),
    ['سهم از شعبه', 'pct', (p) => frac(p.branchSharePct)],
    ['سهم از کل تارگت', 'pct', (p) => frac(p.totalSharePct)],
    [`فروش ناخالص ${periodLabel} (ریال)`, 'money', (p) => num(p.shahrivarGross)],
    ['میانگین ماهانه ناخالص (ریال)', 'money', (p) => Math.round(p.avgMonthlyRial)],
    ['فروش ناخالص این ماه تا امروز (ریال)', 'money', (p) => num(p.curGross)],
    ['فروش ناخالص سال تا امروز (ریال)', 'money', (p) => num(p.ytdGross)],
    ['تارگت فعلی پورسانت (ریال)', 'money', (p) => num(p.existingTargetRial)],
  ]
  const data = people.map((p) => cols.map(([, , fn]) => fn(p)))
  const total = cols.map(([, kind], idx) => {
    if (idx === 0) return `جمع کل (${faDigits(people.length)} نفر · ${faDigits(shahrivarFrom)} تا ${faDigits(today)})`
    if (idx === 4) return Math.round(totalTargetRial)
    if (kind === 'money' || kind === 'int') return data.reduce((a, row) => a + (row[idx] || 0), 0)
    if (idx === 11) return 1
    return null
  })
  const blob = buildXlsx(
    cols.map(([label, kind]) => ({ label, kind })),
    [...data, total],
    'ریز تارگت افراد هیبرید',
    { filterRows: data.length, freezeCol: 2 },
  )
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `hybrid-people-targets-${String(today || '').replace(/\//g, '-') || 'month'}.xlsx`
  a.click()
  URL.revokeObjectURL(a.href)
}

export default function HybridTargets() {
  const S = useSalesSet()
  const { P, Y } = S
  const { vat } = useApp()
  const network = useJson(NETWORK_URL)

  const shahrivarFrom = Y ? `${Y.year}/06/01` : null
  const shahrivar = useJson(
    Y && `/api/hybrid?${qs({ date_from: shahrivarFrom, date_to: Y.today, vat: vat ? 1 : 0 })}`,
  )
  const commission = useJson(P?.month ? `/api/commission?${qs({ month: P.month })}` : '/api/commission')

  const [prefs, setPrefs] = useState(loadPrefs)
  const [pastCommData, setPastCommData] = useState([])
  const [pastCommLoading, setPastCommLoading] = useState(false)
  const [showFormula, setShowFormula] = useState(false)
  const [tab, setTab] = useState('branches')
  const [expanded, setExpanded] = useState(() => new Set())
  const [sort, setSort] = useState({ key: 'targetRial', dir: -1 })
  const [peopleSort, setPeopleSort] = useState({ key: 'targetRial', dir: -1 })
  const [personQuery, setPersonQuery] = useState('')
  const [branchFilter, setBranchFilter] = useState('')

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs))
    } catch { /* storage unavailable */ }
  }, [prefs])

  const pastCommMonths = useMemo(() => {
    const curMonth = P?.month || Y?.today?.slice(0, 7)
    if (!Y?.year || !curMonth) return []
    const curM = Number(curMonth.slice(5, 7))
    if (!Number.isFinite(curM) || curM <= 6) return []
    const out = []
    for (let m = 6; m < curM; m++) {
      out.push(`${Y.year}/${String(m).padStart(2, '0')}`)
    }
    return out
  }, [Y?.year, Y?.today, P?.month])

  useEffect(() => {
    if (!pastCommMonths.length) {
      setPastCommData([])
      setPastCommLoading(false)
      return undefined
    }
    let cancelled = false
    setPastCommLoading(true)
    Promise.all(
      pastCommMonths.map((m) => (
        fetch(`/api/commission?${qs({ month: m })}`)
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null)
      )),
    ).then((list) => {
      if (cancelled) return
      setPastCommData(list.filter(Boolean))
      setPastCommLoading(false)
    })
    return () => { cancelled = true }
  }, [pastCommMonths])

  const monthsSinceShahrivar = useMemo(() => {
    if (!Y?.today || !shahrivarFrom) return 1
    const days = Math.max(1, dayOfYear(Y.today) - dayOfYear(shahrivarFrom) + 1)
    return Math.max(1, days / 30)
  }, [Y?.today, shahrivarFrom])

  const model = useMemo(() => {
    if (!network.data || !S.cur.data || !shahrivar.data) return null
    const baseRows = hybridRows({
      network: network.data,
      salesCur: S.cur.data,
      salesPrev: S.prev.data,
      ytd: S.ytd.data,
      ytdPrev: S.ytdPrev.data,
      fullPrev: S.fullPrev.data,
      today: P?.today,
    })

    const shMap = new Map(
      (shahrivar.data.branches || []).map((b) => [normName(b.key), b]),
    )
    const ytdMap = new Map(
      (S.ytd.data?.branches || []).map((b) => [normName(b.key), b]),
    )
    const curMap = new Map(
      (S.cur.data?.branches || []).map((b) => [normName(b.key), b]),
    )

    const excludedBranches = new Set([normName('هیبرید قم')])
    const enriched = baseRows
      .filter((r) => !excludedBranches.has(r.key))
      .map((r) => {
        const sh = shMap.get(r.key)
        const shahrivarGross = sh?.gross ?? 0
        const ytdGross = ytdMap.get(r.key)?.gross ?? 0
        const curGross = curMap.get(r.key)?.gross ?? 0
        const shahrivarInvoices = sh?.invoices ?? 0
        const isHybrid = r.key.startsWith('هیبرید')
        return {
          ...r,
          branchCanonKey: branchKey(r.name),
          isHybrid,
          shahrivarGross,
          ytdGross,
          curGross,
          shahrivarInvoices,
          avgMonthlyRial: shahrivarGross > 0 ? shahrivarGross / monthsSinceShahrivar : 0,
        }
      })

    const eligible = enriched.filter((r) => r.isHybrid && r.shahrivarGross > 0)

    const totRecent = eligible.reduce((a, r) => a + r.shahrivarGross, 0)
    const totYtdPos = eligible.reduce((a, r) => a + Math.max(0, r.ytdGross || 0), 0)
    const totInvoices = eligible.reduce((a, r) => a + Math.max(0, r.shahrivarInvoices || 0), 0)
    const totTeam = eligible.reduce((a, r) => a + Math.max(1, r.people?.length || 0), 0)
    const totAvgMonthly = eligible.reduce((a, r) => a + r.avgMonthlyRial, 0)

    const withComponents = eligible.map((r) => {
      const sRecent = totRecent > 0 ? r.shahrivarGross / totRecent : 1 / Math.max(1, eligible.length)
      const sYtd = totYtdPos > 0 ? Math.max(0, r.ytdGross || 0) / totYtdPos : sRecent
      const invShare = totInvoices > 0 ? Math.max(0, r.shahrivarInvoices || 0) / totInvoices : sRecent
      const teamShare = totTeam > 0 ? Math.max(1, r.people?.length || 0) / totTeam : sRecent
      const sCap = (invShare + teamShare) / 2
      return { ...r, sRecent, sYtd, sCap }
    })

    const w = prefs.weights
    const wSum = w.recent + w.ytd + w.cap

    const withRawShare = withComponents.map((r) => {
      let share = wSum > 0
        ? (w.recent * r.sRecent + w.ytd * r.sYtd + w.cap * r.sCap) / wSum
        : r.sRecent
      if (prefs.clamp20) {
        share = Math.max(r.sRecent * 0.8, Math.min(r.sRecent * 1.2, share))
      }
      return { ...r, _share: share }
    })

    const shareSum = withRawShare.reduce((a, r) => a + r._share, 0) || 1
    const finalized = withRawShare.map((r) => {
      const finalShare = r._share / shareSum
      return {
        ...r,
        finalShare,
        finalSharePct: finalShare * 100,
        ytdSharePct: r.sYtd * 100,
        capSharePct: r.sCap * 100,
      }
    })

    return {
      rows: finalized,
      totRecent,
      totAvgMonthly,
      curMonthSales: eligible.reduce((a, r) => a + Math.max(0, r.curGross || 0), 0),
    }
  }, [network.data, S.cur.data, S.prev.data, S.ytd.data, S.ytdPrev.data, S.fullPrev.data, P?.today, shahrivar.data, monthsSinceShahrivar, prefs.weights, prefs.clamp20])

  const { visitorsByBranch, globalBenchmarks, resolvePersonShahrivar } = useMemo(() => {
    const map = new Map()
    const allRoster = []
    for (const v of commission.data?.visitors || []) {
      if (v.auto) continue
      if ((Number(v.gross) || 0) <= 0) continue
      allRoster.push(v)
      const bk = branchKey(v.branch)
      if (!bk) continue
      if (!map.has(bk)) map.set(bk, [])
      map.get(bk).push(v)
    }

    const bySeller = new Map()
    const byId = new Map()
    const byName = new Map()
    for (const payload of [...pastCommData, commission.data]) {
      for (const v of payload?.visitors || []) {
        if (v.auto) continue
        const sk = v.seller_key ? String(v.seller_key) : null
        const vid = v.id ? String(v.id) : null
        const nk = `${branchKey(v.branch)}|${normName(v.name)}`
        let acc = (sk && bySeller.get(sk)) || (vid && byId.get(vid)) || byName.get(nk)
        if (!acc) {
          acc = {
            qty: 0,
            groups: Object.fromEntries(TARGET_GROUPS.map((tg) => [tg.key, 0])),
          }
        }
        if (sk) bySeller.set(sk, acc)
        if (vid) byId.set(vid, acc)
        byName.set(nk, acc)

        acc.qty += Math.max(0, Number(v.qty) || 0)
        const gMap = new Map((v.groups || []).map((x) => [x.key, x]))
        for (const tg of TARGET_GROUPS) {
          acc.groups[tg.key] += Math.max(0, Number(gMap.get(tg.key)?.qty) || 0)
        }
      }
    }

    const resolvePersonShahrivar = (v) => (
      (v.seller_key && bySeller.get(String(v.seller_key)))
      || (v.id && byId.get(String(v.id)))
      || byName.get(`${branchKey(v.branch)}|${normName(v.name)}`)
      || null
    )

    return {
      visitorsByBranch: map,
      globalBenchmarks: computeGroupBenchmarks(allRoster, { unitPrice: 1e7, groupMix: {} }),
      resolvePersonShahrivar,
    }
  }, [commission.data, pastCommData])

  const defaultTargetRial = model ? Math.round(model.totAvgMonthly * 1.1) : 0

  useEffect(() => {
    if (!model || prefs.targetAmount !== '') return
    if (model.totAvgMonthly <= 0) return
    setPrefs((p) => (p.targetAmount === '' ? {
      ...p,
      targetAmount: formatInputFromRial(model.totAvgMonthly * 1.1, p.targetUnit),
    } : p))
  }, [model, prefs.targetAmount])

  const enteredNum = parseNumericInput(prefs.targetAmount)
  const multiplier = prefs.targetUnit === 'billion' ? 1e10 : 1e7
  const totalTargetRial = prefs.targetAmount === '' ? defaultTargetRial : enteredNum * multiplier
  const groupGrowthPct = parseSignedPercent(prefs.groupGrowthPct)

  const allocatedRows = useMemo(() => {
    if (!model) return []
    const shFromMonth = Y ? `${Y.year}/06` : '1405/06'
    const curMonth = P?.month || Y?.today?.slice(0, 7) || '1405/09'
    return model.rows.map((r) => {
      const targetRial = totalTargetRial * r.finalShare
      const vsAvgPct = r.avgMonthlyRial > 0 ? ((targetRial - r.avgMonthlyRial) / r.avgMonthlyRial) * 100 : null
      const visitors = visitorsByBranch.get(r.branchCanonKey) || []
      const branchPeople = allocatePeopleInBranch(targetRial, r.name, visitors, {
        shFromMonth,
        curMonth,
        monthsSinceShahrivar,
        weights: prefs.weights,
        clamp20: prefs.clamp20,
        totalTargetRial,
        globalBenchmarks,
        groupGrowthPct,
        resolvePersonShahrivar,
      })
      return {
        ...r,
        targetRial,
        vsAvgPct,
        branchPeople,
        peopleCount: branchPeople.length,
      }
    })
  }, [model, totalTargetRial, visitorsByBranch, globalBenchmarks, groupGrowthPct, resolvePersonShahrivar, Y, P?.month, monthsSinceShahrivar, prefs.weights, prefs.clamp20])

  const allPeople = useMemo(
    () => allocatedRows.flatMap((r) => r.branchPeople),
    [allocatedRows],
  )

  const filteredPeople = useMemo(() => {
    const q = normName(personQuery)
    return allPeople
      .filter((p) => (!branchFilter || p.branchKey === branchFilter)
        && (!q || normName(`${p.name} ${p.branchName} ${p.supervisor} ${p.typeLabel}`).includes(q)))
      .sort(sorter(peopleSort))
  }, [allPeople, branchFilter, personQuery, peopleSort])

  const sortedRows = useMemo(() => [...allocatedRows].sort(sorter(sort)), [allocatedRows, sort])
  const maxTarget = useMemo(() => Math.max(1, ...allocatedRows.map((r) => r.targetRial)), [allocatedRows])
  const maxPersonTarget = useMemo(() => Math.max(1, ...allPeople.map((p) => p.targetRial)), [allPeople])

  const top4SharePct = useMemo(
    () => [...allocatedRows]
      .sort((a, b) => b.targetRial - a.targetRial)
      .slice(0, 4)
      .reduce((a, r) => a + r.finalSharePct, 0),
    [allocatedRows],
  )

  const sp = { sort, setSort }
  const psp = { sort: peopleSort, setSort: setPeopleSort }
  const setTargetRial = (rial) => {
    setPrefs((p) => ({ ...p, targetAmount: formatInputFromRial(rial, p.targetUnit) }))
  }
  const changeUnit = (nextUnit) => {
    if (nextUnit === prefs.targetUnit) return
    setPrefs((p) => {
      const curRial = parseNumericInput(p.targetAmount) * (p.targetUnit === 'billion' ? 1e10 : 1e7)
      return {
        ...p,
        targetUnit: nextUnit,
        targetAmount: curRial > 0 ? formatInputFromRial(curRial, nextUnit) : p.targetAmount,
      }
    })
  }
  const setWeight = (k, val) => {
    const n = Math.max(0, Math.min(100, Number(val) || 0))
    setPrefs((p) => ({ ...p, weights: { ...p.weights, [k]: n } }))
  }
  const toggleBranch = (key) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }
  const allExpanded = sortedRows.length > 0 && sortedRows.every((r) => expanded.has(r.key))
  const toggleAllExpanded = () => {
    if (allExpanded) setExpanded(new Set())
    else setExpanded(new Set(sortedRows.map((r) => r.key)))
  }

  const loading = !model && (network.loading || S.cur.loading || shahrivar.loading)
  const rawForecast = S.cur.data?.kpis?.forecast
  const curNetKpi = S.cur.data?.kpis?.net
  const forecastGrossRial = isNum(rawForecast) && rawForecast > 0 && curNetKpi > 0 && model?.curMonthSales > 0
    ? rawForecast * (model.curMonthSales / curNetKpi)
    : null
  const wTotal = prefs.weights.recent + prefs.weights.ytd + prefs.weights.cap
  const normW = (v) => (wTotal > 0 ? Math.round((v / wTotal) * 100) : 0)
  const periodLabel = `شهریور تا ${P?.curLabel || 'آذر'}`
  const avgTargetPerPerson = allPeople.length > 0 ? totalTargetRial / allPeople.length : 0

  return (
    <div className="u-page">
      <PageHead
        crumb="فروش / کارآمد (شعب هیبرید)"
        title="تارگت شعب هیبرید"
        desc={`تخصیص هوشمند تارگت ماهانه روی شعب هیبرید و افراد هر شعبه (فهرست تحقق و پورسانت) بر اساس فروش ناخالص ${periodLabel}`}
      >
        <button
          type="button"
          className="u-btn ghost"
          onClick={() => setShowFormula((v) => !v)}
        >
          {showFormula ? 'بستن تنظیم فرمول ▴' : 'تنظیم وزن‌های فرمول ▾'}
        </button>
        <button
          type="button"
          className="u-btn ghost"
          disabled={!allPeople.length || totalTargetRial <= 0}
          onClick={() => exportPeopleXlsx(allPeople, totalTargetRial, shahrivarFrom, Y?.today, periodLabel)}
        >
          خروجی اکسل ریز افراد
        </button>
        <button
          type="button"
          className="u-btn primary"
          disabled={!sortedRows.length || totalTargetRial <= 0}
          onClick={() => exportTargetsXlsx(sortedRows, totalTargetRial, shahrivarFrom, Y?.today, periodLabel)}
        >
          خروجی اکسل شعب
        </button>
      </PageHead>

      <Card
        title="تنظیم تارگت کل ماه (فروش ناخالص)"
        sub={Y ? `بازه مبنا: ${periodLabel} (${faDigits(shahrivarFrom)} تا ${faDigits(Y.today)} · ${faDigits(monthsSinceShahrivar.toFixed(1))} ماه · مبنا: فروش ناخالص ${vat ? 'با ارزش افزوده' : 'بدون ارزش افزوده'})` : 'در حال خواندن بازه زمانی…'}
      >
        <div className="u-ht-controls">
          <div className="u-ht-input-block">
            <label htmlFor="u-ht-target-input">تارگت کل ماه مورد نظر شما</label>
            <div className="u-ht-input-row">
              <input
                id="u-ht-target-input"
                className="u-ht-input"
                inputMode="decimal"
                dir="ltr"
                value={prefs.targetAmount}
                onChange={(e) => setPrefs((p) => ({ ...p, targetAmount: e.target.value }))}
                placeholder={prefs.targetUnit === 'billion' ? 'مثلاً 150' : 'مثلاً 150000'}
              />
              <div className="u-ht-seg" role="group" aria-label="واحد تارگت">
                <button
                  type="button"
                  className={prefs.targetUnit === 'billion' ? 'on' : ''}
                  aria-pressed={prefs.targetUnit === 'billion'}
                  onClick={() => changeUnit('billion')}
                >
                  میلیارد تومان
                </button>
                <button
                  type="button"
                  className={prefs.targetUnit === 'million' ? 'on' : ''}
                  aria-pressed={prefs.targetUnit === 'million'}
                  onClick={() => changeUnit('million')}
                >
                  میلیون تومان
                </button>
              </div>
            </div>
            <small className="u-ht-exact">
              معادل دقیق: <b>{moneyText(totalTargetRial)}</b>
            </small>
          </div>

          <div className="u-ht-side-controls">
            {model && (
              <div className="u-ht-presets" aria-label="پیشنهاد سریع تارگت">
                <span>پیشنهاد سریع:</span>
                <button type="button" className="u-filter-pill" onClick={() => setTargetRial(model.totAvgMonthly)}>
                  میانگین ماهانه ({moneyText(model.totAvgMonthly)})
                </button>
                <button type="button" className="u-filter-pill" onClick={() => setTargetRial(model.totAvgMonthly * 1.1)}>
                  +۱۰٪ رشد ({moneyText(model.totAvgMonthly * 1.1)})
                </button>
                <button type="button" className="u-filter-pill" onClick={() => setTargetRial(model.totAvgMonthly * 1.2)}>
                  +۲۰٪ رشد ({moneyText(model.totAvgMonthly * 1.2)})
                </button>
                {isNum(forecastGrossRial) && forecastGrossRial > 0 && (
                  <button type="button" className="u-filter-pill" onClick={() => setTargetRial(forecastGrossRial)}>
                    برآورد پایان ماه ناخالص ({moneyText(forecastGrossRial)})
                  </button>
                )}
              </div>
            )}
            <div className="u-ht-pct-row">
              <label htmlFor="u-ht-group-pct">درصد رشد ۴ گروه کالایی افراد (رنگ مو، اکسیدان، اسپری/چسب مو، پودر دکلره):</label>
              <div className="u-ht-pct-box">
                <input
                  id="u-ht-group-pct"
                  className="u-ht-pct-input"
                  inputMode="decimal"
                  dir="ltr"
                  value={prefs.groupGrowthPct}
                  onChange={(e) => setPrefs((p) => ({ ...p, groupGrowthPct: e.target.value }))}
                  placeholder="10"
                />
                <span>٪</span>
              </div>
              <div className="u-ht-presets">
                {['0', '10', '15', '20', '30'].map((val) => (
                  <button
                    key={val}
                    type="button"
                    className={`u-filter-pill${String(groupGrowthPct) === val ? ' on' : ''}`}
                    onClick={() => setPrefs((p) => ({ ...p, groupGrowthPct: val }))}
                  >
                    {val === '0' ? '۰٪ (میانگین)' : `+${faDigits(val)}٪`}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>

        <div className="u-ht-formula-bar">
          <span>
            فرمول فعال (مبنای ناخالص): <b>{pct(normW(prefs.weights.recent))}</b> فروش ناخالص دوره مبنا + <b>{pct(normW(prefs.weights.ytd))}</b> سهم ناخالص سال + <b>{pct(normW(prefs.weights.cap))}</b> ظرفیت
            {prefs.clamp20 && ' · با سقف و کف ±۲۰٪'}
            {' · '}تارگت ۴ گروه افراد: <b>میانگین ماهانه {periodLabel} {groupGrowthPct >= 0 ? `+ ${pct(groupGrowthPct)}` : `− ${pct(Math.abs(groupGrowthPct))}`}</b>
            {pastCommLoading && ' (در حال بارگذاری ماه‌های قبل…)'}
          </span>
        </div>

        {showFormula && (
          <div className="u-ht-weights">
            {[
              ['recent', `وزن فروش ناخالص دوره مبنا (${periodLabel})`, 'پیشنهادی: ۶۰'],
              ['ytd', 'وزن پایداری فروش ناخالص کل سال ۱۴۰۵', 'پیشنهادی: ۲۵'],
              ['cap', 'وزن ظرفیت اجرایی (شعب: فاکتور و ویزیتور / افراد: مشتری فعال)', 'پیشنهادی: ۱۵'],
            ].map(([k, label, hint]) => (
              <div key={k} className="u-ht-weight-item">
                <div className="u-ht-weight-head">
                  <span>{label}</span>
                  <b>{faDigits(prefs.weights[k])} ({pct(normW(prefs.weights[k]))})</b>
                </div>
                <input
                  type="range"
                  min="0"
                  max="100"
                  step="5"
                  value={prefs.weights[k]}
                  onChange={(e) => setWeight(k, e.target.value)}
                />
                <small>{hint}</small>
              </div>
            ))}
            <div className="u-ht-weight-actions">
              <label className="u-ht-check">
                <input
                  type="checkbox"
                  checked={prefs.clamp20}
                  onChange={(e) => setPrefs((p) => ({ ...p, clamp20: e.target.checked }))}
                />
                <span>سقف و کف تعادلی ±۲۰٪ نسبت به سهم پایه (جلوگیری از جهش غیرواقعی تارگت)</span>
              </label>
              <button
                type="button"
                className="u-btn ghost"
                onClick={() => setPrefs((p) => ({ ...p, weights: { ...DEFAULT_WEIGHTS }, clamp20: true }))}
              >
                بازنشانی فرمول پیشنهادی
              </button>
            </div>
          </div>
        )}
      </Card>

      {loading ? <Pending state={shahrivar} label={`داده‌های فروش ${periodLabel} شعب هیبرید`} height={240} />
        : shahrivar.error ? <Pending state={shahrivar} label={`فروش ${periodLabel}`} />
          : model && (
            <>
              <div className="u-kpis">
                <Kpi
                  label="تارگت کل ماه (ناخالص)"
                  rial={totalTargetRial}
                  domain="فروش"
                  delta={model.totAvgMonthly > 0 ? signedPct(((totalTargetRial - model.totAvgMonthly) / model.totAvgMonthly) * 100) : undefined}
                  deltaTone={totalTargetRial >= model.totAvgMonthly ? 'good' : 'warn'}
                  note={model.totAvgMonthly > 0 ? `نسبت به میانگین ماهانه ناخالص (${moneyText(model.totAvgMonthly)})` : 'مبلغ واردشده توسط شما'}
                />
                <Kpi
                  label={`فروش ناخالص ${periodLabel}`}
                  rial={model.totRecent}
                  domain="فروش"
                  note={`میانگین ماهانه ناخالص: ${moneyText(model.totAvgMonthly)}`}
                />
                <Kpi
                  label="شعب هدف و تمرکز پارتو"
                  value={faDigits(allocatedRows.length)}
                  unit="شعبه"
                  delta={`${pct(top4SharePct, 1)} در ۴ شعبه برتر`}
                  deltaTone="flat"
                  note="شعب هیبرید فعال در دوره مبنا"
                />
                <Kpi
                  label="افراد در فهرست پورسانت"
                  value={commission.loading && !commission.data ? '…' : faDigits(allPeople.length)}
                  unit={allPeople.length ? 'نفر' : undefined}
                  domain="فروش"
                  note={avgTargetPerPerson > 0 ? `میانگین سرانه هر نفر: ${moneyText(avgTargetPerPerson)}` : 'منبع: فهرست ویزیتورهای تحقق و پورسانت'}
                />
              </div>

              <div className="u-tabs" role="tablist" aria-label="نمای تارگت شعب و افراد">
                {TARGET_TABS.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    role="tab"
                    aria-selected={tab === t.id}
                    className={tab === t.id ? 'on' : ''}
                    onClick={() => setTab(t.id)}
                  >
                    {t.label}
                    {t.id === 'people' && allPeople.length > 0 && (
                      <span className="u-pill muted">{faDigits(allPeople.length)} نفر</span>
                    )}
                  </button>
                ))}
              </div>

              {tab === 'branches' ? (
                  <Card
                    title={`جدول تقسیم تارگت ماهانه (${faDigits(sortedRows.length)} شعبه)`}
                    sub={`مبالغ جدول به ${mtLabel()} · برای دیدن ریز تارگت افراد روی دکمه نفرات هر شعبه بزنید`}
                    action={(
                      <button type="button" className="u-btn ghost" onClick={toggleAllExpanded}>
                        {allExpanded ? 'بستن همه ریز افراد ▴' : 'باز کردن همه ریز افراد ▾'}
                      </button>
                    )}
                  >
                    <div className="u-table-wrap">
                      <table className="u-table">
                        <thead>
                          <tr>
                            <th>#</th>
                            <Th k="name" {...sp}>شعبه</Th>
                            <Th k="peopleCount" {...sp}>ریز افراد</Th>
                            <Th k="targetRial" unit={mtLabel()} {...sp}>تارگت ناخالص ماه</Th>
                            <Th k="finalSharePct" {...sp}>سهم تارگت</Th>
                            <Th k="shahrivarGross" unit={mtLabel()} {...sp}>فروش ناخالص {periodLabel}</Th>
                            <Th k="avgMonthlyRial" unit={mtLabel()} {...sp}>میانگین ماهانه</Th>
                            <Th k="vsAvgPct" {...sp}>نسبت به میانگین</Th>
                            <Th k="curGross" unit={mtLabel()} {...sp}>فروش ناخالص این ماه</Th>
                          </tr>
                        </thead>
                        <tbody>
                          {sortedRows.map((r, i) => {
                            const isOpen = expanded.has(r.key)
                            return (
                              <Fragment key={r.key}>
                                <tr>
                                  <td className="t-muted">{faDigits(i + 1)}</td>
                                  <td>
                                    <Link className="u-row-link" to={hybridPath(r.name)}>
                                      {r.name} <span>←</span>
                                    </Link>
                                  </td>
                                  <td>
                                    <button
                                      type="button"
                                      className={`u-ht-exp-btn${isOpen ? ' on' : ''}`}
                                      aria-expanded={isOpen}
                                      onClick={() => toggleBranch(r.key)}
                                    >
                                      {commission.loading && !commission.data
                                        ? '…'
                                        : `${faDigits(r.peopleCount)} نفر`} {isOpen ? '▴' : '▾'}
                                    </button>
                                  </td>
                                  <td className="u-ht-bar-cell">
                                    <b><Mt rial={r.targetRial} /></b>
                                    <Bar value={r.targetRial} max={maxTarget} tone="sales" />
                                  </td>
                                  <td>
                                    <b>{pct(r.finalSharePct, 2)}</b>
                                    <small className="u-sub" title="سهم سال / ظرفیت اجرایی">
                                      سال {pct(r.ytdSharePct, 1)} · ظرفیت {pct(r.capSharePct, 1)}
                                    </small>
                                  </td>
                                  <td><Mt rial={r.shahrivarGross} /></td>
                                  <td><Mt rial={r.avgMonthlyRial} /></td>
                                  <td className={isNum(r.vsAvgPct) ? (r.vsAvgPct >= 0 ? 't-good' : 't-bad') : 't-muted'}>
                                    {signedPct(r.vsAvgPct)}
                                  </td>
                                  <td><Mt rial={r.curGross} /></td>
                                </tr>
                                {isOpen && (
                                  <tr className="u-ht-subrow">
                                    <td colSpan={9}>
                                      {commission.loading && !commission.data ? (
                                        <Pending state={commission} label={`افراد ${r.name} از تحقق و پورسانت`} height={72} />
                                      ) : commission.error ? (
                                        <Pending state={commission} label="تحقق و پورسانت" height={72} />
                                      ) : !r.branchPeople.length ? (
                                        <div className="u-ht-empty">در فهرست تحقق و پورسانت فردی برای این شعبه ثبت نشده است.</div>
                                      ) : (
                                        <div className="u-ht-subbox">
                                          <div className="u-ht-subhead">
                                            <b>ریز تارگت افراد {r.name} ({faDigits(r.branchPeople.length)} نفر)</b>
                                            <span>جمع تارگت افراد دقیقاً برابر {moneyText(r.targetRial)}</span>
                                          </div>
                                          <div className="u-table-wrap">
                                            <table className="u-table u-ht-subtable">
                                              <thead>
                                                <tr>
                                                  <th>نام فرد</th>
                                                  <th>تارگت ریالی ({mtLabel()})</th>
                                                  <th>تارگت تعدادی</th>
                                                  {TARGET_GROUPS.map((tg) => (
                                                    <th key={tg.field}>{tg.label}</th>
                                                  ))}
                                                  <th>سهم از شعبه</th>
                                                  <th>فروش ناخالص {periodLabel} ({mtLabel()})</th>
                                                  <th>فروش ناخالص این ماه ({mtLabel()})</th>
                                                  <th>تارگت فعلی پورسانت ({mtLabel()})</th>
                                                </tr>
                                              </thead>
                                              <tbody>
                                                {r.branchPeople.map((p) => (
                                                  <tr key={`${r.key}:${p.id}`}>
                                                    <td>
                                                      <b>{p.name}</b>
                                                      <small className="u-sub">
                                                        {[p.typeLabel, p.supervisor && `سرپرست ${p.supervisor}`].filter(Boolean).join(' · ') || '—'}
                                                      </small>
                                                    </td>
                                                    <td className="u-ht-bar-cell">
                                                      <b><Mt rial={p.targetRial} /></b>
                                                      <Bar value={p.targetRial} max={Math.max(1, r.branchPeople[0]?.targetRial || 1)} tone="fin" />
                                                    </td>
                                                    <td><b>{n0(p.targetQty)}</b></td>
                                                    {TARGET_GROUPS.map((tg) => {
                                                      const meta = p.groupMeta?.[tg.key]
                                                      const title = meta
                                                        ? `جمع ${periodLabel}: ${n0(meta.totalQty)} عدد · میانگین ماهانه: ${faDigits(meta.avgQty.toFixed(1))} عدد · اعمال ${groupGrowthPct >= 0 ? `+${faDigits(groupGrowthPct)}٪` : `-${faDigits(Math.abs(groupGrowthPct))}٪`}`
                                                        : undefined
                                                      return <td key={tg.field} title={title}>{n0(p[tg.field])}</td>
                                                    })}
                                                    <td><b>{pct(p.branchSharePct, 1)}</b></td>
                                                    <td><Mt rial={p.shahrivarGross} /></td>
                                                    <td><Mt rial={p.curGross} /></td>
                                                    <td className="t-muted">{p.existingTargetRial ? <Mt rial={p.existingTargetRial} /> : '—'}</td>
                                                  </tr>
                                                ))}
                                              </tbody>
                                              <tfoot>
                                                <tr className="u-ht-foot-row">
                                                  <td><b>جمع شعبه</b></td>
                                                  <td><b><Mt rial={r.branchPeople.reduce((a, p) => a + p.targetRial, 0)} /></b></td>
                                                  <td><b>{n0(r.branchPeople.reduce((a, p) => a + p.targetQty, 0))}</b></td>
                                                  {TARGET_GROUPS.map((tg) => (
                                                    <td key={tg.field}><b>{n0(r.branchPeople.reduce((a, p) => a + (p[tg.field] || 0), 0))}</b></td>
                                                  ))}
                                                  <td><b>{pct(100, 0)}</b></td>
                                                  <td><b><Mt rial={r.branchPeople.reduce((a, p) => a + p.shahrivarGross, 0)} /></b></td>
                                                  <td><b><Mt rial={r.branchPeople.reduce((a, p) => a + p.curGross, 0)} /></b></td>
                                                  <td><b><Mt rial={r.branchPeople.reduce((a, p) => a + (p.existingTargetRial || 0), 0)} /></b></td>
                                                </tr>
                                              </tfoot>
                                            </table>
                                          </div>
                                        </div>
                                      )}
                                    </td>
                                  </tr>
                                )}
                              </Fragment>
                            )
                          })}
                        </tbody>
                        <tfoot>
                          <tr className="u-ht-foot-row">
                            <td />
                            <td><b>جمع کل ({faDigits(sortedRows.length)} شعبه)</b></td>
                            <td><b>{faDigits(allPeople.length)} نفر</b></td>
                            <td><b><Mt rial={totalTargetRial} /></b></td>
                            <td><b>{pct(100, 0)}</b></td>
                            <td><b><Mt rial={model.totRecent} /></b></td>
                            <td><b><Mt rial={model.totAvgMonthly} /></b></td>
                            <td className={totalTargetRial >= model.totAvgMonthly ? 't-good' : 't-bad'}>
                              <b>{model.totAvgMonthly > 0 ? signedPct(((totalTargetRial - model.totAvgMonthly) / model.totAvgMonthly) * 100) : '—'}</b>
                            </td>
                            <td><b><Mt rial={model.curMonthSales} /></b></td>
                          </tr>
                        </tfoot>
                      </table>
                    </div>
                  </Card>
                ) : (
                  <Card
                    title={`جدول ریز تارگت همه افراد (${faDigits(filteredPeople.length)} نفر)`}
                    sub={`ویزیتورهای فعال «تحقق و پورسانت» (با فروش در ${P?.curLabel || 'آذر'}) در شعب هیبرید · مبالغ به ${mtLabel()}`}
                    action={(
                      <div className="u-ht-people-tools">
                        <label className="u-search">
                          <span>جستجو</span>
                          <input
                            value={personQuery}
                            onChange={(e) => setPersonQuery(e.target.value)}
                            placeholder="نام فرد، سرپرست یا شعبه…"
                          />
                        </label>
                        <select
                          className="u-ht-select"
                          value={branchFilter}
                          onChange={(e) => setBranchFilter(e.target.value)}
                          aria-label="فیلتر شعبه"
                        >
                          <option value="">همه شعب هیبرید ({faDigits(allocatedRows.length)})</option>
                          {allocatedRows.map((r) => (
                            <option key={r.branchCanonKey} value={r.branchCanonKey}>
                              {r.name} ({faDigits(r.peopleCount)} نفر)
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                  >
                    {commission.loading && !commission.data ? (
                      <Pending state={commission} label="فهرست افراد از تحقق و پورسانت" height={200} />
                    ) : commission.error ? (
                      <Pending state={commission} label="تحقق و پورسانت" height={140} />
                    ) : (
                      <div className="u-table-wrap">
                        <table className="u-table">
                          <thead>
                            <tr>
                              <th>#</th>
                              <Th k="name" {...psp}>نام فرد</Th>
                              <Th k="branchName" {...psp}>شعبه</Th>
                              <Th k="targetRial" unit={mtLabel()} {...psp}>تارگت ریالی</Th>
                              <Th k="targetQty" unit="عدد" {...psp}>تارگت تعدادی</Th>
                              {TARGET_GROUPS.map((tg) => (
                                <Th key={tg.field} k={tg.field} unit="عدد" {...psp}>{tg.label}</Th>
                              ))}
                              <Th k="branchSharePct" {...psp}>سهم از شعبه</Th>
                              <Th k="shahrivarGross" unit={mtLabel()} {...psp}>فروش ناخالص {periodLabel}</Th>
                              <Th k="curGross" unit={mtLabel()} {...psp}>فروش ناخالص این ماه</Th>
                              <Th k="existingTargetRial" unit={mtLabel()} {...psp}>تارگت فعلی پورسانت</Th>
                            </tr>
                          </thead>
                          <tbody>
                            {filteredPeople.map((p, i) => (
                              <tr key={`${p.branchKey}:${p.id}`}>
                                <td className="t-muted">{faDigits(i + 1)}</td>
                                <td>
                                  <b>{p.name}</b>
                                  <small className="u-sub">
                                    {[p.typeLabel, p.supervisor && `سرپرست ${p.supervisor}`].filter(Boolean).join(' · ') || '—'}
                                  </small>
                                </td>
                                <td>
                                  <Link className="u-row-link" to={hybridPath(p.branchName)}>
                                    {p.branchName} <span>←</span>
                                  </Link>
                                </td>
                                <td className="u-ht-bar-cell">
                                  <b><Mt rial={p.targetRial} /></b>
                                  <Bar value={p.targetRial} max={maxPersonTarget} tone="sales" />
                                </td>
                                <td><b>{n0(p.targetQty)}</b></td>
                                {TARGET_GROUPS.map((tg) => {
                                  const meta = p.groupMeta?.[tg.key]
                                  const title = meta
                                    ? `جمع ${periodLabel}: ${n0(meta.totalQty)} عدد · میانگین ماهانه: ${faDigits(meta.avgQty.toFixed(1))} عدد · اعمال ${groupGrowthPct >= 0 ? `+${faDigits(groupGrowthPct)}٪` : `-${faDigits(Math.abs(groupGrowthPct))}٪`}`
                                    : undefined
                                  return <td key={tg.field} title={title}>{n0(p[tg.field])}</td>
                                })}
                                <td><b>{pct(p.branchSharePct, 1)}</b></td>
                                <td><Mt rial={p.shahrivarGross} /></td>
                                <td><Mt rial={p.curGross} /></td>
                                <td className="t-muted">{p.existingTargetRial ? <Mt rial={p.existingTargetRial} /> : '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                          <tfoot>
                            <tr className="u-ht-foot-row">
                              <td />
                              <td><b>جمع نمایش‌داده‌شده ({faDigits(filteredPeople.length)} نفر)</b></td>
                              <td />
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + p.targetRial, 0)} /></b></td>
                              <td><b>{n0(filteredPeople.reduce((a, p) => a + p.targetQty, 0))}</b></td>
                              {TARGET_GROUPS.map((tg) => (
                                <td key={tg.field}><b>{n0(filteredPeople.reduce((a, p) => a + (p[tg.field] || 0), 0))}</b></td>
                              ))}
                              <td />
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + p.shahrivarGross, 0)} /></b></td>
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + p.curGross, 0)} /></b></td>
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + (p.existingTargetRial || 0), 0)} /></b></td>
                            </tr>
                          </tfoot>
                        </table>
                      </div>
                    )}
                  </Card>
                )}
            </>
          )}
    </div>
  )
}
