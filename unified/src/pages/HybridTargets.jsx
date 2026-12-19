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
import { PageHead, Card, Pending, Bar, Mt } from '../ui.jsx'

const STORAGE_KEY = 'exir.hybridTargets.v3'

const DEFAULT_WEIGHTS = { recent: 60, ytd: 25, cap: 15 }

const TARGET_GROUPS = [
  { key: 'رنگ مو', field: 'qtyColor', label: 'رنگ مو' },
  { key: 'اکسیدان', field: 'qtyOxidant', label: 'اکسیدان' },
  { key: 'اسپری مو', field: 'qtySpray', label: 'چسب مو/اسپری مو' },
  { key: 'پودر دکلره', field: 'qtyBleach', label: 'پودر دکلره' },
]

const DEFAULT_GROUP_GROWTH = Object.fromEntries(TARGET_GROUPS.map((tg) => [tg.key, '10']))

const DEFAULT_PREFS = {
  targetAmount: '',
  targetUnit: 'billion', // 'billion' | 'million'
  groupGrowthPcts: { ...DEFAULT_GROUP_GROWTH },
  weights: { ...DEFAULT_WEIGHTS },
  clamp20: true,
}

const TARGET_TABS = [
  { id: 'branches', label: 'تارگت شعب (با ریز افراد)' },
  { id: 'people', label: 'ریز تارگت همه افراد' },
  { id: 'brands', label: 'تارگت ۴ گروه به تفکیک برند و ریز افراد' },
]

const branchKey = (b) => normName(b)
  .replace(/^هیبریدی(?= )/, 'هیبرید')
  .replace(/^هیبرید اذربایجان/, 'هیبرید آذربایجان')

const normalizeSellerLabel = (name) => normName(name)
  .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
  .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))

const isForceIncludedSeller = (name) => {
  const n = normalizeSellerLabel(name)
  return n === 'هیبرید مازندران 2' || n === 'هیبریدی مازندران 2'
}

const isExcludedSeller = (name, branch) => {
  const bk = branchKey(branch)
  if (bk !== branchKey('هیبرید تهران')) return false
  const n = normalizeSellerLabel(name)
  return /^(?:هیبریدی?\s*)?دفتر\s*1$/.test(n)
}

function loadPrefs() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || localStorage.getItem('exir.hybridTargets.v2') || 'null')
    if (!raw || typeof raw !== 'object') return DEFAULT_PREFS
    const hasV3 = localStorage.getItem(STORAGE_KEY) != null
    const legacyPct = typeof raw.groupGrowthPct === 'string' ? raw.groupGrowthPct : '10'
    const groupGrowthPcts = Object.fromEntries(
      TARGET_GROUPS.map((tg) => [
        tg.key,
        typeof raw.groupGrowthPcts?.[tg.key] === 'string' ? raw.groupGrowthPcts[tg.key] : legacyPct,
      ]),
    )
    return {
      targetAmount: hasV3 && typeof raw.targetAmount === 'string' ? raw.targetAmount : '',
      targetUnit: raw.targetUnit === 'million' ? 'million' : 'billion',
      groupGrowthPcts,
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
  groupGrowthPcts,
  resolvePersonShahrivar,
}) {
  if (!visitors?.length) return []

  const branchBench = computeGroupBenchmarks(visitors, globalBenchmarks)

  const rawList = visitors.map((v) => {
    const shahrivarGrossRaw = v.shahrivar_gross != null
      ? Number(v.shahrivar_gross) || 0
      : Object.entries(v.gross_by_month || {}).reduce((acc, [m, val]) => (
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
    const shahrivarQty = Math.max(curQty, Number(v.shahrivar_qty) || 0, Number(shHist?.qty) || 0)
    return {
      id: v.id,
      sellerKey: v.seller_key ? String(v.seller_key) : '',
      name: v.name || '—',
      branchName,
      branchKey: branchKey(branchName),
      supervisor: v.supervisor || '',
      type: v.type || '',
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
        const pctVal = Number(groupGrowthPcts?.[tg.key]) || 0
        const groupFactor = Math.max(0, 1 + pctVal / 100)
        const val = avgQty > 0 ? Math.max(0, Math.round(avgQty * groupFactor)) : 0
        groupFields[tg.field] = val
        groupMeta[tg.key] = { totalQty, avgQty, curGroupQty, pctVal }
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

function allocateIntByWeights(totalInt, entries, getWeight) {
  const nTotal = Math.max(0, Math.round(Number(totalInt) || 0))
  if (nTotal <= 0 || !entries.length) return entries.map(() => 0)
  const weights = entries.map((e) => Math.max(0, Number(getWeight(e)) || 0))
  const wSum = weights.reduce((a, w) => a + w, 0)
  if (wSum <= 0) return entries.map(() => 0)
  const shares = weights.map((w, idx) => {
    const exact = nTotal * (w / wSum)
    const base = Math.floor(exact)
    return { idx, base, rem: exact - base, w }
  })
  let remLeft = nTotal - shares.reduce((a, s) => a + s.base, 0)
  const byRem = [...shares].sort((a, b) => (b.rem - a.rem) || (b.w - a.w))
  const out = shares.map((s) => s.base)
  for (let i = 0; i < byRem.length && remLeft > 0; i++) {
    if (byRem[i].w <= 0) continue
    out[byRem[i].idx] += 1
    remLeft--
  }
  return out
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

function exportBrandsXlsx(rows, shahrivarFrom, today, periodLabel) {
  const num = (v) => (isNum(v) ? v : null)
  const frac = (v) => (isNum(v) ? v / 100 : null)
  const flat = rows.flatMap((r) => (r.people || []).map((p) => ({
    brand: r.brand,
    name: p.name,
    branchName: p.branchName,
    supervisor: p.supervisor,
    qtyColor: p.qtyColor || 0,
    qtyOxidant: p.qtyOxidant || 0,
    qtySpray: p.qtySpray || 0,
    qtyBleach: p.qtyBleach || 0,
    totalQty: p.totalQty || 0,
    brandSharePct: p.brandSharePct || 0,
  })))
  const cols = [
    ['برند', 'text', (r) => r.brand || ''],
    ['نام فرد', 'text', (r) => r.name || ''],
    ['شعبه هیبرید', 'text', (r) => r.branchName || ''],
    ['سرپرست', 'text', (r) => r.supervisor || ''],
    ...TARGET_GROUPS.map((tg) => [`${tg.label} (عدد)`, 'int', (r) => num(r[tg.field])]),
    ['جمع ۴ گروه (عدد)', 'int', (r) => num(r.totalQty)],
    ['سهم از برند', 'pct', (r) => frac(r.brandSharePct)],
  ]
  const data = flat.map((r) => cols.map(([, , fn]) => fn(r)))
  const total = cols.map(([, kind], idx) => {
    if (idx === 0) return `جمع کل (${faDigits(rows.length)} برند · ${faDigits(flat.length)} ردیف · ${faDigits(shahrivarFrom)} تا ${faDigits(today)} · ${periodLabel})`
    if (kind === 'int') return data.reduce((a, row) => a + (row[idx] || 0), 0)
    return null
  })
  const blob = buildXlsx(
    cols.map(([label, kind]) => ({ label, kind })),
    [...data, total],
    'تارگت برند و افراد هیبرید',
    { filterRows: data.length, freezeCol: 2 },
  )
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `hybrid-brand-people-targets-${String(today || '').replace(/\//g, '-') || 'month'}.xlsx`
  a.click()
  URL.revokeObjectURL(a.href)
}

function exportGroupBrandsXlsx(tg, groupData, shahrivarFrom, today, periodLabel) {
  const num = (v) => (isNum(v) ? v : null)
  const brands = groupData.brands || []
  const people = (groupData.branches || []).flatMap((br) => br.people || [])
  const cols = [
    ['شعبه هیبرید', 'text', (p) => p.branchName || ''],
    ['نام فرد', 'text', (p) => p.name || ''],
    ['سرپرست', 'text', (p) => p.supervisor || ''],
    [`جمع ${tg.label} (عدد)`, 'int', (p) => num(p.totalQty)],
    ...brands.map((b) => [`${b.brand} (عدد)`, 'int', (p) => num(p.byBrand?.[b.brand] || 0)]),
  ]
  const data = people.map((p) => cols.map(([, , fn]) => fn(p)))
  const total = cols.map(([, kind], idx) => {
    if (idx === 0) return `جمع ${tg.label} (${faDigits((groupData.branches || []).length)} شعبه · ${faDigits(people.length)} نفر · ${faDigits(brands.length)} برند · ${faDigits(shahrivarFrom)} تا ${faDigits(today)} · ${periodLabel})`
    if (kind === 'int') return data.reduce((a, row) => a + (row[idx] || 0), 0)
    return null
  })
  const blob = buildXlsx(
    cols.map(([label, kind]) => ({ label, kind })),
    [...data, total],
    `تارگت ${tg.label}`,
    { filterRows: data.length, freezeCol: 2 },
  )
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `hybrid-${tg.field}-branches-brands-${String(today || '').replace(/\//g, '-') || 'month'}.xlsx`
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
  const teamCur = useJson(P && `/api/team?vat=${vat ? 1 : 0}`)
  const teamShahrivar = useJson(
    Y && `/api/team?${qs({ date_from: shahrivarFrom, date_to: Y.today, vat: vat ? 1 : 0 })}`,
  )
  const teamYtd = useJson(
    Y && `/api/team?${qs({ ...Y.cur, vat: vat ? 1 : 0 })}`,
  )
  const commission = useJson(P?.month ? `/api/commission?${qs({ month: P.month })}` : '/api/commission')

  const brandTreeUrl = useMemo(() => {
    if (!Y || !shahrivarFrom || !shahrivar.data?.branches) return null
    const excluded = normName('هیبرید قم')
    const branchKeys = shahrivar.data.branches
      .map((b) => b.key)
      .filter((k) => {
        const nk = normName(k)
        return nk.startsWith('هیبرید') && nk !== excluded
      })
    if (!branchKeys.length) return null
    const sp = new URLSearchParams({
      dims: 'brand,seller,category',
      date_from: shahrivarFrom,
      date_to: Y.today,
      vat: vat ? '1' : '0',
    })
    for (const k of branchKeys) sp.append('branch', k)
    for (const tg of TARGET_GROUPS) sp.append('category', tg.key)
    return `/api/report_tree?${sp.toString()}`
  }, [Y, shahrivarFrom, shahrivar.data, vat])
  const brandTree = useJson(brandTreeUrl)

  const [prefs, setPrefs] = useState(loadPrefs)
  const [showFormula, setShowFormula] = useState(false)
  const [tab, setTab] = useState('branches')
  const [expanded, setExpanded] = useState(() => new Set())
  const [expandedGroupBranches, setExpandedGroupBranches] = useState(() => new Set())
  const [scrollGroupField, setScrollGroupField] = useState(null)
  const [sort, setSort] = useState({ key: 'targetRial', dir: -1 })
  const [peopleSort, setPeopleSort] = useState({ key: 'targetRial', dir: -1 })
  const [personQuery, setPersonQuery] = useState('')
  const [branchFilter, setBranchFilter] = useState('')
  const [brandQuery, setBrandQuery] = useState('')
  const [brandBranchFilter, setBrandBranchFilter] = useState('')

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs))
    } catch { /* storage unavailable */ }
  }, [prefs])

  const monthsSinceShahrivar = useMemo(() => {
    if (!Y?.today || !shahrivarFrom) return 1
    const days = Math.max(1, dayOfYear(Y.today) - dayOfYear(shahrivarFrom) + 1)
    return Math.max(1, days / 30)
  }, [Y?.today, shahrivarFrom])

  const model = useMemo(() => {
    if (!S.cur.data || !shahrivar.data) return null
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
    const curByKey = new Map()
    const curByName = new Map()
    for (const s of teamCur.data?.sellers || []) {
      const sk = s.key != null ? String(s.key) : ''
      const nk = `${branchKey(s.branch)}|${normName(s.label)}`
      if (sk) curByKey.set(sk, s)
      if (!curByName.has(nk)) curByName.set(nk, s)
    }

    const ytdByKey = new Map()
    const ytdByName = new Map()
    for (const s of teamYtd.data?.sellers || []) {
      const sk = s.key != null ? String(s.key) : ''
      const nk = `${branchKey(s.branch)}|${normName(s.label)}`
      if (sk) ytdByKey.set(sk, s)
      if (!ytdByName.has(nk)) ytdByName.set(nk, s)
    }

    const commByKey = new Map()
    const commByName = new Map()
    for (const v of commission.data?.visitors || []) {
      if (v.auto) continue
      const sk = v.seller_key ? String(v.seller_key) : ''
      const nk = `${branchKey(v.branch)}|${normName(v.name)}`
      if (sk) commByKey.set(sk, v)
      if (!commByName.has(nk)) commByName.set(nk, v)
    }

    const bySeller = new Map()
    const byName = new Map()
    const catByNorm = new Map(TARGET_GROUPS.map((tg) => [normName(tg.key), tg]))
    const sellerNodeById = new Map()
    for (const n of brandTree.data?.nodes || []) {
      if (n.level === 1) {
        sellerNodeById.set(n.id, {
          sellerKey: n.key ? String(n.key) : '',
          sellerLabel: String(n.label || n.key || ''),
        })
      }
    }
    for (const n of brandTree.data?.nodes || []) {
      if (n.level !== 2) continue
      const tg = catByNorm.get(normName(n.key || n.label))
      if (!tg) continue
      const qty = Math.max(0, Number(n.qty) || 0)
      if (qty <= 0) continue
      const sInfo = sellerNodeById.get(n.parent)
      if (!sInfo) continue
      const sk = sInfo.sellerKey
      const nk = normName(sInfo.sellerLabel)
      let acc = (sk && bySeller.get(sk)) || byName.get(nk)
      if (!acc) {
        acc = {
          qty: 0,
          groups: Object.fromEntries(TARGET_GROUPS.map((g) => [g.key, 0])),
        }
      }
      if (sk) bySeller.set(sk, acc)
      if (nk) byName.set(nk, acc)
      acc.qty += qty
      acc.groups[tg.key] += qty
    }

    const mergedSellers = []
    const seenSellers = new Set()
    for (const s of [...(teamShahrivar.data?.sellers || []), ...(teamCur.data?.sellers || [])]) {
      const sk = s.key != null ? String(s.key) : ''
      const nk = `${branchKey(s.branch)}|${normName(s.label)}`
      const dedupeKey = sk || nk
      if (!dedupeKey || seenSellers.has(dedupeKey)) continue
      seenSellers.add(dedupeKey)
      mergedSellers.push({ s, sk, nk })
    }

    const map = new Map()
    const allRoster = []
    for (const { s, sk, nk } of mergedSellers) {
      const cur = (sk && curByKey.get(sk)) || curByName.get(nk) || null
      const curGross = Number(cur?.gross) || 0
      const branch = s.branch || cur?.branch || ''
      const name = s.label || cur?.label || ''
      if (isExcludedSeller(name, branch)) continue
      if (curGross <= 0 && !isForceIncludedSeller(name)) continue

      const shRow = (teamShahrivar.data?.sellers?.length ? s : null)
      const ytd = (sk && ytdByKey.get(sk)) || ytdByName.get(nk) || null
      const comm = (sk && commByKey.get(sk)) || commByName.get(nk) || null
      const bk = branchKey(branch)
      if (!bk) continue

      const visitor = {
        id: sk || nk,
        seller_key: sk,
        name: name || '—',
        branch,
        supervisor: cur?.supervisor || s.supervisor || '',
        gross: curGross,
        qty: Math.max(0, Number(cur?.qty) || 0),
        shahrivar_gross: Math.max(0, Number(shRow?.gross) || 0),
        shahrivar_qty: Math.max(0, Number(shRow?.qty) || 0),
        gross_ytd: Math.max(0, Number(ytd?.gross) || 0),
        customers: Math.max(0, Number(shRow?.customers) || Number(cur?.customers) || 0),
        target_rial: comm?.target_rial ?? null,
        groups: [],
      }

      allRoster.push(visitor)
      if (!map.has(bk)) map.set(bk, [])
      map.get(bk).push(visitor)
    }

    const resolvePersonShahrivar = (v) => (
      (v.seller_key && bySeller.get(String(v.seller_key)))
      || byName.get(normName(v.name))
      || null
    )

    return {
      visitorsByBranch: map,
      globalBenchmarks: computeGroupBenchmarks(allRoster, { unitPrice: 1e7, groupMix: {} }),
      resolvePersonShahrivar,
    }
  }, [teamShahrivar.data, teamCur.data, teamYtd.data, commission.data, brandTree.data])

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
  const groupGrowthPctsNum = useMemo(
    () => Object.fromEntries(
      TARGET_GROUPS.map((tg) => [tg.key, parseSignedPercent(prefs.groupGrowthPcts?.[tg.key] ?? '0')]),
    ),
    [prefs.groupGrowthPcts],
  )
  const setGroupGrowthPct = (key, val) => {
    setPrefs((p) => ({
      ...p,
      groupGrowthPcts: { ...(p.groupGrowthPcts || DEFAULT_GROUP_GROWTH), [key]: val },
    }))
  }
  const setAllGroupGrowthPcts = (val) => {
    setPrefs((p) => ({
      ...p,
      groupGrowthPcts: Object.fromEntries(TARGET_GROUPS.map((tg) => [tg.key, val])),
    }))
  }
  const fmtSignedPct = (n) => (n >= 0 ? `+${faDigits(n)}٪` : `−${faDigits(Math.abs(n))}٪`)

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
        groupGrowthPcts: groupGrowthPctsNum,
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
  }, [model, totalTargetRial, visitorsByBranch, globalBenchmarks, groupGrowthPctsNum, resolvePersonShahrivar, Y, P?.month, monthsSinceShahrivar, prefs.weights, prefs.clamp20])

  const allPeople = useMemo(
    () => allocatedRows.flatMap((r) => r.branchPeople),
    [allocatedRows],
  )

  const brandRows = useMemo(() => {
    const nodes = brandTree.data?.nodes
    if (!nodes?.length || !allPeople.length) return []

    const catByNorm = new Map(TARGET_GROUPS.map((tg) => [normName(tg.key), tg]))
    const bySellerKey = new Map()
    const byNormName = new Map()
    const personByUid = new Map()

    for (const p of allPeople) {
      const uid = `${p.branchKey}:${p.id}`
      personByUid.set(uid, p)
      if (p.sellerKey) bySellerKey.set(p.sellerKey, uid)
      const nk = normName(p.name)
      if (!byNormName.has(nk)) byNormName.set(nk, uid)
    }

    const brandById = new Map()
    const sellerById = new Map()
    for (const n of nodes) {
      if (n.level === 0) brandById.set(n.id, String(n.label || n.key || '').trim() || 'نامشخص')
      else if (n.level === 1) {
        sellerById.set(n.id, {
          brand: brandById.get(n.parent) || String(n.parent || '').trim() || 'نامشخص',
          sellerKey: n.key ? String(n.key) : '',
          sellerLabel: String(n.label || n.key || ''),
        })
      }
    }

    const overallBrandRaw = Object.fromEntries(TARGET_GROUPS.map((tg) => [tg.key, new Map()]))
    const personBrandRaw = new Map() // uid -> Map(tgKey -> Map(brand -> qty))

    for (const n of nodes) {
      if (n.level !== 2) continue
      const tg = catByNorm.get(normName(n.key || n.label))
      if (!tg) continue
      const qty = Math.max(0, Number(n.qty) || 0)
      if (qty <= 0) continue
      const sInfo = sellerById.get(n.parent)
      if (!sInfo) continue
      const brand = sInfo.brand

      const ob = overallBrandRaw[tg.key]
      ob.set(brand, (ob.get(brand) || 0) + qty)

      const uid = (sInfo.sellerKey && bySellerKey.get(sInfo.sellerKey))
        || byNormName.get(normName(sInfo.sellerLabel))
      if (!uid) continue

      let pm = personBrandRaw.get(uid)
      if (!pm) {
        pm = new Map()
        personBrandRaw.set(uid, pm)
      }
      let gm = pm.get(tg.key)
      if (!gm) {
        gm = new Map()
        pm.set(tg.key, gm)
      }
      gm.set(brand, (gm.get(brand) || 0) + qty)
    }

    const brandAcc = new Map() // brand -> { brand, peopleMap: Map(uid -> personRow) }
    const ensureBrandPerson = (brand, p, uid) => {
      let bRec = brandAcc.get(brand)
      if (!bRec) {
        bRec = { brand, peopleMap: new Map() }
        brandAcc.set(brand, bRec)
      }
      let pRec = bRec.peopleMap.get(uid)
      if (!pRec) {
        pRec = {
          uid,
          id: p.id,
          name: p.name,
          branchName: p.branchName,
          branchKey: p.branchKey,
          supervisor: p.supervisor,
          qtyColor: 0,
          qtyOxidant: 0,
          qtySpray: 0,
          qtyBleach: 0,
          meta: {},
        }
        bRec.peopleMap.set(uid, pRec)
      }
      return pRec
    }

    for (const p of allPeople) {
      const uid = `${p.branchKey}:${p.id}`
      const pMaps = personBrandRaw.get(uid)
      for (const tg of TARGET_GROUPS) {
        const target = Math.max(0, Number(p[tg.field]) || 0)
        if (target <= 0) continue

        const personalMap = pMaps?.get(tg.key)
        const weightMap = personalMap && personalMap.size > 0 ? personalMap : overallBrandRaw[tg.key]
        const entries = [...weightMap.entries()].filter(([, w]) => w > 0)
        if (!entries.length) continue

        const wSum = entries.reduce((a, [, w]) => a + w, 0)
        const allocs = allocateIntByWeights(target, entries, ([, w]) => w)
        for (let i = 0; i < entries.length; i++) {
          const val = allocs[i]
          if (val <= 0) continue
          const [brand, w] = entries[i]
          const pRec = ensureBrandPerson(brand, p, uid)
          pRec[tg.field] += val
          const pRaw = personalMap?.get(brand) || 0
          pRec.meta[tg.key] = {
            rawQty: pRaw,
            avgMonthly: pRaw / monthsSinceShahrivar,
            personBrandSharePct: wSum > 0 ? (w / wSum) * 100 : 0,
            usedFallback: !(personalMap && personalMap.size > 0),
          }
        }
      }
    }

    const preliminary = [...brandAcc.values()]
      .map((bRec) => {
        const groupSums = Object.fromEntries(TARGET_GROUPS.map((tg) => [tg.field, 0]))
        const rawSums = Object.fromEntries(TARGET_GROUPS.map((tg) => [tg.key, overallBrandRaw[tg.key].get(bRec.brand) || 0]))
        const peopleList = [...bRec.peopleMap.values()]
          .map((pRec) => {
            const totalQty = TARGET_GROUPS.reduce((a, tg) => a + (pRec[tg.field] || 0), 0)
            for (const tg of TARGET_GROUPS) groupSums[tg.field] += pRec[tg.field] || 0
            return { ...pRec, totalQty }
          })
          .filter((pRec) => pRec.totalQty > 0)
          .sort((a, b) => b.totalQty - a.totalQty)

        const totalQty = TARGET_GROUPS.reduce((a, tg) => a + groupSums[tg.field], 0)
        const people = peopleList.map((pRec) => ({
          ...pRec,
          brandSharePct: totalQty > 0 ? (pRec.totalQty / totalQty) * 100 : 0,
        }))

        return {
          brand: bRec.brand,
          ...groupSums,
          totalQty,
          people,
          peopleCount: people.length,
          rawSums,
        }
      })
      .filter((r) => r.totalQty > 0)

    const grandTotalQty = preliminary.reduce((a, r) => a + r.totalQty, 0) || 1
    return preliminary
      .map((r) => ({ ...r, sharePct: (r.totalQty / grandTotalQty) * 100 }))
      .sort((a, b) => b.totalQty - a.totalQty)
  }, [brandTree.data, allPeople, monthsSinceShahrivar])

  const filteredBrandRows = useMemo(() => {
    const q = normName(brandQuery)
    const narrowed = []
    for (const r of brandRows) {
      const branchMatched = brandBranchFilter
        ? r.people.filter((p) => p.branchKey === brandBranchFilter)
        : r.people
      if (!branchMatched.length) continue

      const brandHit = !q || normName(r.brand).includes(q)
      const finalPeople = brandHit
        ? branchMatched
        : branchMatched.filter((p) => normName(`${p.name} ${p.branchName} ${p.supervisor}`).includes(q))
      if (!finalPeople.length) continue

      const isFilteredSubset = Boolean(brandBranchFilter) || !brandHit
      if (!isFilteredSubset) {
        narrowed.push({ ...r, _autoOpen: false })
        continue
      }

      const groupSums = Object.fromEntries(
        TARGET_GROUPS.map((tg) => [tg.field, finalPeople.reduce((a, p) => a + (p[tg.field] || 0), 0)]),
      )
      const totalQty = TARGET_GROUPS.reduce((a, tg) => a + groupSums[tg.field], 0)
      const peopleWithShare = finalPeople.map((p) => ({
        ...p,
        brandSharePct: totalQty > 0 ? (p.totalQty / totalQty) * 100 : 0,
      }))
      narrowed.push({
        ...r,
        ...groupSums,
        totalQty,
        people: peopleWithShare,
        peopleCount: peopleWithShare.length,
        _autoOpen: Boolean(q && !brandHit),
      })
    }
    const visTotal = narrowed.reduce((a, r) => a + r.totalQty, 0) || 1
    const withShare = (brandBranchFilter || q)
      ? narrowed.map((r) => ({ ...r, sharePct: (r.totalQty / visTotal) * 100 }))
      : narrowed
    return withShare.sort((a, b) => b.totalQty - a.totalQty)
  }, [brandRows, brandQuery, brandBranchFilter])

  const groupBrandTables = useMemo(
    () => {
      const q = normName(brandQuery)
      return TARGET_GROUPS.map((tg) => {
        const peopleMap = new Map()
        const brandTotals = new Map()
        const brandRawMap = new Map()

        for (const r of filteredBrandRows) {
          if ((r[tg.field] || 0) <= 0) continue
          brandRawMap.set(r.brand, r.rawSums?.[tg.key] || 0)
          for (const p of r.people || []) {
            const val = p[tg.field] || 0
            if (val <= 0) continue
            let pRec = peopleMap.get(p.uid)
            if (!pRec) {
              pRec = {
                uid: p.uid,
                id: p.id,
                name: p.name,
                branchName: p.branchName,
                branchKey: p.branchKey,
                supervisor: p.supervisor,
                totalQty: 0,
                byBrand: {},
                metaByBrand: {},
              }
              peopleMap.set(p.uid, pRec)
            }
            pRec.totalQty += val
            pRec.byBrand[r.brand] = (pRec.byBrand[r.brand] || 0) + val
            pRec.metaByBrand[r.brand] = p.meta?.[tg.key]
            brandTotals.set(r.brand, (brandTotals.get(r.brand) || 0) + val)
          }
        }

        const people = [...peopleMap.values()]
          .filter((p) => p.totalQty > 0)
          .sort((a, b) => b.totalQty - a.totalQty)
        const brands = [...brandTotals.entries()]
          .filter(([, qVal]) => qVal > 0)
          .map(([brand, totalQty]) => ({
            brand,
            totalQty,
            rawQty: brandRawMap.get(brand) || 0,
          }))
          .sort((a, b) => b.totalQty - a.totalQty)

        const branchMap = new Map()
        for (const p of people) {
          let br = branchMap.get(p.branchKey)
          if (!br) {
            br = {
              branchKey: p.branchKey,
              branchName: p.branchName,
              people: [],
              byBrand: {},
              totalQty: 0,
            }
            branchMap.set(p.branchKey, br)
          }
          br.people.push(p)
          br.totalQty += p.totalQty
          for (const [bName, val] of Object.entries(p.byBrand)) {
            if (val > 0) br.byBrand[bName] = (br.byBrand[bName] || 0) + val
          }
        }

        const brandNameHit = Boolean(q) && brands.some((b) => normName(b.brand).includes(q))
        const branches = [...branchMap.values()]
          .filter((br) => br.totalQty > 0)
          .map((br) => ({
            ...br,
            people: br.people
              .map((p) => ({
                ...p,
                branchSharePct: br.totalQty > 0 ? (p.totalQty / br.totalQty) * 100 : 0,
              }))
              .sort((a, b) => b.totalQty - a.totalQty),
            _autoOpen: Boolean(q && !brandNameHit && !normName(br.branchName).includes(q)),
          }))
          .sort((a, b) => b.totalQty - a.totalQty)

        const totalQty = branches.reduce((a, br) => a + br.totalQty, 0)
        const maxBranchQty = Math.max(1, ...branches.map((br) => br.totalQty))

        return {
          tg,
          branches,
          people,
          brands,
          totalQty,
          maxBranchQty,
        }
      })
    },
    [filteredBrandRows, brandQuery],
  )

  const filteredPeople = useMemo(() => {
    const q = normName(personQuery)
    return allPeople
      .filter((p) => (!branchFilter || p.branchKey === branchFilter)
        && (!q || normName(`${p.name} ${p.branchName} ${p.supervisor}`).includes(q)))
      .sort(sorter(peopleSort))
  }, [allPeople, branchFilter, personQuery, peopleSort])

  const sortedRows = useMemo(() => [...allocatedRows].sort(sorter(sort)), [allocatedRows, sort])
  const maxTarget = useMemo(() => Math.max(1, ...allocatedRows.map((r) => r.targetRial)), [allocatedRows])
  const maxPersonTarget = useMemo(() => Math.max(1, ...allPeople.map((p) => p.targetRial)), [allPeople])

  const sp = { sort, setSort }
  const psp = { sort: peopleSort, setSort: setPeopleSort }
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
  const toggleGroupBranch = (key) => {
    setExpandedGroupBranches((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }
  const allGroupBranchKeys = useMemo(
    () => groupBrandTables.flatMap((g) => g.branches.map((br) => `${g.tg.key}:${br.branchKey}`)),
    [groupBrandTables],
  )
  const allGroupBranchesExpanded = allGroupBranchKeys.length > 0 && allGroupBranchKeys.every((k) => expandedGroupBranches.has(k))
  const toggleAllGroupBranchesExpanded = () => {
    if (allGroupBranchesExpanded) setExpandedGroupBranches(new Set())
    else setExpandedGroupBranches(new Set(allGroupBranchKeys))
  }
  const openGroupBrands = (tg, branchCanonKey = null) => {
    setBrandQuery('')
    setBrandBranchFilter('')
    if (branchCanonKey) {
      setExpandedGroupBranches((prev) => {
        const next = new Set(prev)
        next.add(`${tg.key}:${branchCanonKey}`)
        return next
      })
    }
    setTab('brands')
    setScrollGroupField(tg.field)
  }

  useEffect(() => {
    if (tab !== 'brands' || !scrollGroupField) return undefined
    const raf = requestAnimationFrame(() => {
      document.getElementById(`u-ht-group-card-${scrollGroupField}`)?.scrollIntoView({
        behavior: 'smooth',
        block: 'start',
      })
      setScrollGroupField(null)
    })
    return () => cancelAnimationFrame(raf)
  }, [tab, scrollGroupField])

  const loading = !model && (S.cur.loading || shahrivar.loading)
  const teamLoading = (teamCur.loading && !teamCur.data) || (teamShahrivar.loading && !teamShahrivar.data)
  const teamError = teamCur.error || teamShahrivar.error
  const wTotal = prefs.weights.recent + prefs.weights.ytd + prefs.weights.cap
  const normW = (v) => (wTotal > 0 ? Math.round((v / wTotal) * 100) : 0)
  const periodLabel = `شهریور تا ${P?.curLabel || 'آذر'}`

  return (
    <div className="u-page">
      <PageHead
        crumb="فروش / کارآمد (شعب هیبرید)"
        title="تارگت شعب هیبرید"
        desc={`تخصیص هوشمند تارگت ماهانه روی شعب هیبرید و افراد هر شعبه (بر اساس فروش داشبورد و فعال‌های ماه جاری) در بازه ${periodLabel}`}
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
            <div className="u-ht-pct-section">
              <div className="u-ht-pct-head">
                <span className="u-ht-label">درصد رشد ۴ گروه کالایی افراد:</span>
                <div className="u-ht-presets" aria-label="اعمال یکجا برای هر ۴ گروه">
                  <span>همه:</span>
                  {['0', '10', '15', '20', '30'].map((val) => {
                    const allMatch = TARGET_GROUPS.every((tg) => String(groupGrowthPctsNum[tg.key]) === val)
                    return (
                      <button
                        key={val}
                        type="button"
                        className={`u-filter-pill${allMatch ? ' on' : ''}`}
                        onClick={() => setAllGroupGrowthPcts(val)}
                      >
                        {val === '0' ? '۰٪' : `+${faDigits(val)}٪`}
                      </button>
                    )
                  })}
                </div>
              </div>
              <div className="u-ht-pct-grid">
                {TARGET_GROUPS.map((tg) => (
                  <div key={tg.key} className="u-ht-pct-item">
                    <label htmlFor={`u-ht-gp-${tg.field}`}>{tg.label}</label>
                    <div className="u-ht-pct-box">
                      <input
                        id={`u-ht-gp-${tg.field}`}
                        className="u-ht-pct-input"
                        inputMode="decimal"
                        dir="ltr"
                        value={prefs.groupGrowthPcts?.[tg.key] ?? ''}
                        onChange={(e) => setGroupGrowthPct(tg.key, e.target.value)}
                        placeholder="10"
                      />
                      <span>٪</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>

        <div className="u-ht-formula-bar">
          <span>
            فرمول فعال (مبنای ناخالص): <b>{pct(normW(prefs.weights.recent))}</b> فروش ناخالص دوره مبنا + <b>{pct(normW(prefs.weights.ytd))}</b> سهم ناخالص سال + <b>{pct(normW(prefs.weights.cap))}</b> ظرفیت
            {prefs.clamp20 && ' · با سقف و کف ±۲۰٪'}
            {' · '}تارگت ۴ گروه افراد (میانگین ماهانه {periodLabel}):{' '}
            <b>
              {TARGET_GROUPS.map((tg) => `${tg.label} ${fmtSignedPct(groupGrowthPctsNum[tg.key] ?? 0)}`).join(' · ')}
            </b>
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
                    {t.id === 'brands' && brandRows.length > 0 && (
                      <span className="u-pill muted">{faDigits(brandRows.length)} برند</span>
                    )}
                  </button>
                ))}
              </div>

              <>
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
                      <table className="u-table u-ht-branch-table">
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
                          <tr className="u-ht-foot-row u-ht-total-row">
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
                                      {teamLoading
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
                                      {teamLoading ? (
                                        <Pending state={teamCur.loading ? teamCur : teamShahrivar} label={`فروش افراد ${r.name} از بخش فروش`} height={72} />
                                      ) : teamError ? (
                                        <Pending state={teamCur.error ? teamCur : teamShahrivar} label="بخش فروش افراد" height={72} />
                                      ) : !r.branchPeople.length ? (
                                        <div className="u-ht-empty">در ماه جاری فروشی برای افراد این شعبه ثبت نشده است.</div>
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
                                                    <th key={tg.field}>
                                                      <button
                                                        type="button"
                                                        className="u-ht-group-link"
                                                        title={`مشاهده جدول ${tg.label} به تفکیک برند`}
                                                        onClick={() => openGroupBrands(tg, r.branchCanonKey)}
                                                      >
                                                        {tg.label}
                                                      </button>
                                                    </th>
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
                                                        {p.supervisor ? `سرپرست ${p.supervisor}` : '—'}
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
                                                        ? `جمع ${periodLabel}: ${n0(meta.totalQty)} عدد · میانگین ماهانه: ${faDigits(meta.avgQty.toFixed(1))} عدد · اعمال ${fmtSignedPct(meta.pctVal)} · کلیک برای تفکیک برند`
                                                        : `مشاهده جدول ${tg.label} به تفکیک برند`
                                                      return (
                                                        <td key={tg.field} title={title}>
                                                          <button
                                                            type="button"
                                                            className="u-ht-group-link"
                                                            onClick={() => openGroupBrands(tg, p.branchKey)}
                                                          >
                                                            {n0(p[tg.field])}
                                                          </button>
                                                        </td>
                                                      )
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
                                                    <td key={tg.field}>
                                                      <button
                                                        type="button"
                                                        className="u-ht-group-link"
                                                        title={`مشاهده جدول ${tg.label} برای ${r.name}`}
                                                        onClick={() => openGroupBrands(tg, r.branchCanonKey)}
                                                      >
                                                        <b>{n0(r.branchPeople.reduce((a, p) => a + (p[tg.field] || 0), 0))}</b>
                                                      </button>
                                                    </td>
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
                      </table>
                    </div>
                  </Card>
                ) : tab === 'people' ? (
                  <Card
                    title={`جدول ریز تارگت همه افراد (${faDigits(filteredPeople.length)} نفر)`}
                    sub={`فروشندگان دارای فروش در ماه جاری (${P?.curLabel || 'آذر'}) از بخش فروش داشبورد · مبالغ به ${mtLabel()}`}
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
                    {teamLoading ? (
                      <Pending state={teamCur.loading ? teamCur : teamShahrivar} label="دیتای فروش افراد از داشبورد فروش" height={200} />
                    ) : teamError ? (
                      <Pending state={teamCur.error ? teamCur : teamShahrivar} label="بخش فروش افراد" height={140} />
                    ) : (
                      <div className="u-table-wrap">
                        <table className="u-table u-ht-branch-table">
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
                            <tr className="u-ht-foot-row u-ht-total-row">
                              <td />
                              <td><b>جمع نمایش‌داده‌شده ({faDigits(filteredPeople.length)} نفر)</b></td>
                              <td />
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + p.targetRial, 0)} /></b></td>
                              <td><b>{n0(filteredPeople.reduce((a, p) => a + p.targetQty, 0))}</b></td>
                              {TARGET_GROUPS.map((tg) => (
                                <td key={tg.field}>
                                  <button
                                    type="button"
                                    className="u-ht-group-link"
                                    title={`مشاهده جدول ${tg.label} به تفکیک برند`}
                                    onClick={() => openGroupBrands(tg)}
                                  >
                                    <b>{n0(filteredPeople.reduce((a, p) => a + (p[tg.field] || 0), 0))}</b>
                                  </button>
                                </td>
                              ))}
                              <td />
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + p.shahrivarGross, 0)} /></b></td>
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + p.curGross, 0)} /></b></td>
                              <td><b><Mt rial={filteredPeople.reduce((a, p) => a + (p.existingTargetRial || 0), 0)} /></b></td>
                            </tr>
                          </thead>
                          <tbody>
                            {filteredPeople.map((p, i) => (
                              <tr key={`${p.branchKey}:${p.id}`}>
                                <td className="t-muted">{faDigits(i + 1)}</td>
                                <td>
                                  <b>{p.name}</b>
                                  <small className="u-sub">
                                    {p.supervisor ? `سرپرست ${p.supervisor}` : '—'}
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
                                    ? `جمع ${periodLabel}: ${n0(meta.totalQty)} عدد · میانگین ماهانه: ${faDigits(meta.avgQty.toFixed(1))} عدد · اعمال ${fmtSignedPct(meta.pctVal)} · کلیک برای تفکیک برند`
                                    : `مشاهده جدول ${tg.label} به تفکیک برند`
                                  return (
                                    <td key={tg.field} title={title}>
                                      <button
                                        type="button"
                                        className="u-ht-group-link"
                                        onClick={() => openGroupBrands(tg, p.branchKey)}
                                      >
                                        {n0(p[tg.field])}
                                      </button>
                                    </td>
                                  )
                                })}
                                <td><b>{pct(p.branchSharePct, 1)}</b></td>
                                <td><Mt rial={p.shahrivarGross} /></td>
                                <td><Mt rial={p.curGross} /></td>
                                <td className="t-muted">{p.existingTargetRial ? <Mt rial={p.existingTargetRial} /> : '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </Card>
                ) : (
                  <>
                    <Card
                      title="تارگت ۴ گروه کالایی به تفکیک برند و ریز افراد"
                      sub={`۴ جدول مجزا (شعب با ریز افراد × برندها) بر اساس سهم فروش ${periodLabel}`}
                      action={(
                        <div className="u-ht-people-tools">
                          <label className="u-search">
                            <span>جستجو</span>
                            <input
                              value={brandQuery}
                              onChange={(e) => setBrandQuery(e.target.value)}
                              placeholder="نام شعبه، فرد یا برند…"
                            />
                          </label>
                          <select
                            className="u-ht-select"
                            value={brandBranchFilter}
                            onChange={(e) => setBrandBranchFilter(e.target.value)}
                            aria-label="فیلتر شعبه"
                          >
                            <option value="">همه شعب هیبرید ({faDigits(allocatedRows.length)})</option>
                            {allocatedRows.map((r) => (
                              <option key={r.branchCanonKey} value={r.branchCanonKey}>
                                {r.name} ({faDigits(r.peopleCount)} نفر)
                              </option>
                            ))}
                          </select>
                          <button type="button" className="u-btn ghost" onClick={toggleAllGroupBranchesExpanded}>
                            {allGroupBranchesExpanded ? 'بستن همه ریز افراد ▴' : 'باز کردن همه ریز افراد ▾'}
                          </button>
                          <button
                            type="button"
                            className="u-btn ghost"
                            disabled={!filteredBrandRows.length}
                            onClick={() => exportBrandsXlsx(filteredBrandRows, shahrivarFrom, Y?.today, periodLabel)}
                          >
                            خروجی اکسل همه ۴ گروه
                          </button>
                        </div>
                      )}
                    >
                      {((brandTree.loading && !brandTree.data) || teamLoading) && (
                        <Pending state={brandTree.loading ? brandTree : (teamCur.loading ? teamCur : teamShahrivar)} label="داده‌های برند و افراد" height={200} />
                      )}
                      {brandTree.error && <Pending state={brandTree} label="داده‌های برند و گروه کالایی" height={140} />}
                      {teamError && <Pending state={teamCur.error ? teamCur : teamShahrivar} label="دیتای فروش افراد" height={140} />}
                    </Card>

                    {!((brandTree.loading && !brandTree.data) || teamLoading || brandTree.error || teamError) && (
                      <div className="u-ht-group-grid">
                        {groupBrandTables.map((g) => (
                          <div key={g.tg.key} id={`u-ht-group-card-${g.tg.field}`} className="u-ht-group-anchor">
                          <Card
                            title={`${g.tg.label} (${faDigits(g.branches.length)} شعبه · ${faDigits(g.people.length)} نفر · ${faDigits(g.brands.length)} برند · ${n0(g.totalQty)} عدد)`}
                            sub={`رشد اعمال‌شده: ${fmtSignedPct(groupGrowthPctsNum[g.tg.key] ?? 0)} نسبت به میانگین ماهانه ${periodLabel} · برای دیدن ریز افراد روی دکمه نفرات هر شعبه بزنید`}
                            action={(
                              <button
                                type="button"
                                className="u-btn ghost"
                                disabled={!g.branches.length}
                                onClick={() => exportGroupBrandsXlsx(g.tg, g, shahrivarFrom, Y?.today, periodLabel)}
                              >
                                خروجی اکسل
                              </button>
                            )}
                          >
                            <div className="u-table-wrap u-ht-group-table-wrap">
                              <table className="u-table u-ht-branch-table">
                                <thead>
                                  <tr>
                                    <th>#</th>
                                    <th>شعبه / نام فرد</th>
                                    <th>ریز افراد</th>
                                    <th>جمع {g.tg.label} <small>عدد</small></th>
                                    {g.brands.map((b) => (
                                      <th
                                        key={b.brand}
                                        title={`فروش کل ${b.brand} در ${g.tg.label} (${periodLabel}): ${n0(b.rawQty)} عدد`}
                                      >
                                        {b.brand} <small>عدد</small>
                                      </th>
                                    ))}
                                  </tr>
                                  <tr className="u-ht-foot-row u-ht-total-row">
                                    <td />
                                    <td><b>جمع کل {g.tg.label} ({faDigits(g.branches.length)} شعبه)</b></td>
                                    <td><b>{faDigits(g.people.length)} نفر</b></td>
                                    <td><b>{n0(g.totalQty)}</b></td>
                                    {g.brands.map((b) => (
                                      <td key={b.brand}><b>{n0(b.totalQty)}</b></td>
                                    ))}
                                  </tr>
                                </thead>
                                <tbody>
                                  {g.branches.length === 0 ? (
                                    <tr>
                                      <td colSpan={4 + g.brands.length} className="u-ht-empty">
                                        شعبه، فرد یا برندی در {g.tg.label} با این فیلتر یافت نشد.
                                      </td>
                                    </tr>
                                  ) : g.branches.map((br, i) => {
                                    const expKey = `${g.tg.key}:${br.branchKey}`
                                    const isOpen = br._autoOpen || expandedGroupBranches.has(expKey)
                                    return (
                                      <Fragment key={expKey}>
                                        <tr>
                                          <td className="t-muted">{faDigits(i + 1)}</td>
                                          <td>
                                            <Link className="u-row-link" to={hybridPath(br.branchName)}>
                                              {br.branchName} <span>←</span>
                                            </Link>
                                          </td>
                                          <td>
                                            <button
                                              type="button"
                                              className={`u-ht-exp-btn${isOpen ? ' on' : ''}`}
                                              aria-expanded={isOpen}
                                              onClick={() => toggleGroupBranch(expKey)}
                                            >
                                              {faDigits(br.people.length)} نفر {isOpen ? '▴' : '▾'}
                                            </button>
                                          </td>
                                          <td className="u-ht-bar-cell">
                                            <b>{n0(br.totalQty)}</b>
                                            <Bar value={br.totalQty} max={g.maxBranchQty} tone="sales" />
                                          </td>
                                          {g.brands.map((b) => {
                                            const val = br.byBrand[b.brand] || 0
                                            return (
                                              <td key={b.brand} className={val > 0 ? undefined : 't-muted'}>
                                                {val > 0 ? <b>{n0(val)}</b> : '—'}
                                              </td>
                                            )
                                          })}
                                        </tr>
                                        {isOpen && br.people.map((p) => (
                                          <tr key={`${expKey}:${p.uid}`} className="u-ht-matrix-child">
                                            <td className="t-muted">↳</td>
                                            <td>
                                              <div className="u-ht-matrix-child-name">
                                                <b>{p.name}</b>
                                                <small className="u-sub">
                                                  {p.supervisor ? `سرپرست ${p.supervisor}` : '—'}
                                                </small>
                                              </div>
                                            </td>
                                            <td className="t-muted" title="سهم از همین شعبه">{pct(p.branchSharePct, 1)}</td>
                                            <td><b>{n0(p.totalQty)}</b></td>
                                            {g.brands.map((b) => {
                                              const val = p.byBrand[b.brand] || 0
                                              const m = p.metaByBrand[b.brand]
                                              const title = val > 0 && m
                                                ? (m.usedFallback
                                                  ? `سابقه مستقیم فروش فرد در ${b.brand} ثبت نشده؛ توزیع بر اساس سهم برند در شعب هیبرید (${pct(m.personBrandSharePct, 1)})`
                                                  : `فروش فرد در ${b.brand} (${g.tg.label} · ${periodLabel}): ${n0(m.rawQty)} عدد · سهم از تارگت فرد: ${pct(m.personBrandSharePct, 1)}`)
                                                : undefined
                                              return (
                                                <td key={b.brand} className={val > 0 ? undefined : 't-muted'} title={title}>
                                                  {val > 0 ? n0(val) : '—'}
                                                </td>
                                              )
                                            })}
                                          </tr>
                                        ))}
                                      </Fragment>
                                    )
                                  })}
                                </tbody>
                              </table>
                            </div>
                          </Card>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </>
            </>
          )}
    </div>
  )
}
