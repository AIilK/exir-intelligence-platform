import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { JALALI_MONTHS, formatIsoToJalali, formatMoney, toFaDigits } from '../jalali'

function formatMonthLabel(monthKey) {
  if (!monthKey || monthKey === 'نامشخص') return 'مانده اول دوره / غیرفاکتوری'
  const parts = String(monthKey).split('/')
  if (parts.length === 2) {
    const mIdx = Number(parts[1])
    if (mIdx >= 1 && mIdx <= 12) {
      return `${JALALI_MONTHS[mIdx - 1]} ${toFaDigits(parts[0])}`
    }
  }
  return toFaDigits(monthKey)
}

function formatShortMonthLabel(monthKey) {
  const parts = String(monthKey || '').split('/')
  if (parts.length === 2) {
    const mIdx = Number(parts[1])
    if (mIdx >= 1 && mIdx <= 12) return JALALI_MONTHS[mIdx - 1]
  }
  return toFaDigits(monthKey)
}

const STATUS_BADGE = {
  untracked: { label: 'ثبت‌نشده', cls: 'bg-slate-500/15 text-slate-300 border-slate-500/30' },
  open: { label: 'باز', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
  in_progress: { label: 'در حال پیگیری', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30' },
  pending_finance_review: { label: 'منتظر بررسی مالی', cls: 'bg-purple-500/15 text-purple-300 border-purple-500/30' },
  closed: { label: 'بسته', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' },
}

const PRIORITY_BADGE = {
  critical: { label: 'فوری', cls: 'bg-red-500/20 text-red-200 border-red-500/50' },
  high: { label: 'بالا', cls: 'bg-amber-500/20 text-amber-200 border-amber-500/50' },
  medium: { label: 'متوسط', cls: 'bg-sky-500/20 text-sky-200 border-sky-500/50' },
  low: { label: 'پایین', cls: 'bg-slate-500/15 text-slate-300 border-slate-500/35' },
}

function SortableTh({ label, ascKey, descKey, currentSort, onSort, className = '' }) {
  const isAsc = currentSort === ascKey
  const isDesc = currentSort === descKey
  const active = isAsc || isDesc
  return (
    <th
      onClick={() => onSort(isDesc ? ascKey : descKey)}
      title="برای مرتب‌سازی کلیک کنید"
      className={`px-3.5 py-3.5 cursor-pointer select-none whitespace-nowrap transition hover:text-teal-300 ${
        active ? 'text-teal-300 font-bold' : ''
      } ${className}`}
    >
      <span className="inline-flex items-center gap-1">
        <span>{label}</span>
        <span className="text-[11px] opacity-80">{isDesc ? '↓' : isAsc ? '↑' : '⇅'}</span>
      </span>
    </th>
  )
}

export default function ReceivablesView({ unit, outcomesCatalog, onOpenCase, refreshTrigger }) {
  const [summaryRes, setSummaryRes] = useState(null)
  const [summaryLoading, setSummaryLoading] = useState(true)
  const [summaryError, setSummaryError] = useState('')

  const [sourceTab, setSourceTab] = useState('karamad') // karamad | rahkaran
  const [selectedBranchId, setSelectedBranchId] = useState('all')

  const [tableData, setTableData] = useState(null)
  const [tableLoading, setTableLoading] = useState(false)
  const [tableError, setTableError] = useState('')
  const [showMonthlyPanel, setShowMonthlyPanel] = useState(true)
  const [expandedSummaryMonth, setExpandedSummaryMonth] = useState(null)
  const loadReqIdRef = useRef(0)
  const lastScopeRef = useRef(`${sourceTab}:${selectedBranchId}`)

  // Filters
  const [search, setSearch] = useState('')
  const [visitor, setVisitor] = useState('')
  const [workflowStatus, setWorkflowStatus] = useState('')
  const [outcomeCode, setOutcomeCode] = useState('')
  const [priority, setPriority] = useState('')
  const [hasReturnedCheque, setHasReturnedCheque] = useState(false)
  const [sort, setSort] = useState('priority_desc')
  const [visibleCount, setVisibleCount] = useState(80)
  const topScrollRef = useRef(null)
  const tableScrollRef = useRef(null)
  const tableElRef = useRef(null)
  const syncingScrollRef = useRef(null)
  const [tableScrollWidth, setTableScrollWidth] = useState(0)

  // Reset progressive scroll position when filters or branch change
  const setPage = () => {
    setVisibleCount(80)
    if (tableScrollRef.current) tableScrollRef.current.scrollTop = 0
  }

  async function loadSummary(forceRefresh = false) {
    setSummaryLoading(true)
    setSummaryError('')
    try {
      const data = await api.receivablesSummary(forceRefresh)
      setSummaryRes(data)
    } catch (err) {
      setSummaryError(err.message || 'خطا در دریافت خلاصه مطالبات')
    } finally {
      setSummaryLoading(false)
    }
  }

  async function loadCustomers(forceRefresh = false) {
    const reqId = ++loadReqIdRef.current
    const currentScope = `${sourceTab}:${selectedBranchId}`
    if (lastScopeRef.current !== currentScope) {
      lastScopeRef.current = currentScope
      setTableData(null)
      setExpandedSummaryMonth(null)
    }
    setTableLoading(true)
    setTableError('')
    try {
      const params = {
        search,
        visitor: sourceTab === 'karamad' ? visitor : '',
        workflow_status: workflowStatus,
        outcome_code: outcomeCode,
        priority,
        has_returned_cheque: hasReturnedCheque,
        sort,
        refresh: forceRefresh ? 'true' : undefined,
        paginate: 'false',
      }
      const data =
        sourceTab === 'karamad'
          ? selectedBranchId === 'all'
            ? await api.karamadAll(params)
            : await api.karamadBranch(selectedBranchId, params)
          : await api.rahkaranCustomers(params)
      if (reqId !== loadReqIdRef.current) return
      setTableData(data)
      setVisibleCount(80)
      if (tableScrollRef.current) tableScrollRef.current.scrollTop = 0
    } catch (err) {
      if (reqId !== loadReqIdRef.current) return
      setTableData(null)
      setTableError(err.message || 'خطا در دریافت لیست مشتریان')
    } finally {
      if (reqId === loadReqIdRef.current) {
        setTableLoading(false)
      }
    }
  }

  useEffect(() => {
    loadSummary()
  }, [refreshTrigger])

  useEffect(() => {
    loadCustomers()
  }, [sourceTab, selectedBranchId, search, visitor, workflowStatus, outcomeCode, priority, hasReturnedCheque, sort, refreshTrigger])

  function handleSortChange(nextSort) {
    setSort(nextSort)
    setPage(1)
  }

  function handleResetFilters() {
    setSearch('')
    setVisitor('')
    setWorkflowStatus('')
    setOutcomeCode('')
    setPriority('')
    setHasReturnedCheque(false)
    setSort('priority_desc')
    setPage(1)
  }

  function handleExportExcel() {
    const url = api.receivablesExportUrl({
      source: sourceTab,
      branch_id: sourceTab === 'karamad' ? selectedBranchId : 'all',
      unit,
      search,
      visitor: sourceTab === 'karamad' ? visitor : '',
      workflow_status: workflowStatus,
      outcome_code: outcomeCode,
      priority,
      has_returned_cheque: hasReturnedCheque,
      sort,
    })
    window.location.assign(url)
  }

  function handleExportMonthlyExcel() {
    const url = api.monthlyExportUrl({
      source: sourceTab,
      branch_id: sourceTab === 'karamad' ? selectedBranchId : 'all',
      unit,
      search,
      visitor: sourceTab === 'karamad' ? visitor : '',
      workflow_status: workflowStatus,
      outcome_code: outcomeCode,
      priority,
      has_returned_cheque: hasReturnedCheque,
      sort,
    })
    window.location.assign(url)
  }

  const hasActiveFilters = Boolean(search || visitor || workflowStatus || outcomeCode || priority || hasReturnedCheque)

  async function handleSelectCustomer(row, initialTab = 'log') {
    const branches = summaryRes?.finance?.karamad?.branches || []
    const branchObj = branches.find((b) => b.branch_id === (row.branch_id ?? selectedBranchId))
    try {
      const opened = await api.openCase({
        source_system: row.source_system,
        external_ref: String(row.external_ref),
        customer_code: row.customer_code || null,
        customer_name: row.customer_name,
        branch_id: row.branch_id ?? null,
        branch_name: row.branch_name || branchObj?.branch_name || null,
        visitor_name: row.visitor_name || null,
        debt_rial: row.debt_rial || 0,
        returned_rial: row.returned_cheque_rial || 0,
        debt_at: tableData?.sync?.fetched_at || summaryRes?.sync?.fetched_at || null,
      })
      onOpenCase(opened.case.id, tableData?.sync || summaryRes?.sync, row, initialTab)
    } catch (err) {
      setTableError(err.message || 'خطا در باز کردن پرونده')
    }
  }

  const finance = summaryRes?.finance || {}
  const karamad = finance.karamad || {}
  const rahkaran = finance.rahkaran || {}
  const totals = finance.totals || {}
  const cSummary = summaryRes?.collections_summary || {}
  const branches = karamad.branches || []
  const selectedBranch = branches.find((b) => b.branch_id === selectedBranchId) || null
  const sync = summaryRes?.sync
  const activeSync = tableData?.sync || sync
  const systems = sync?.systems || tableData?.sync?.systems || {}
  const karamadSys = systems.karamad || null
  const rahkaranSys = systems.rahkaran || null
  const hasSystemBreakdown = Boolean(karamadSys || rahkaranSys)
  const cachedSystems = [
    karamadSys?.source === 'cache'
      ? `کارآمد (هیبرید) — آخرین ذخیره: ${formatIsoToJalali(karamadSys.fetched_at, true)}`
      : null,
    rahkaranSys?.source === 'cache'
      ? `راهکاران — آخرین ذخیره: ${formatIsoToJalali(rahkaranSys.fetched_at, true)}`
      : null,
  ].filter(Boolean)

  function renderSystemPill(label, sysInfo) {
    if (!sysInfo) return null
    const src = sysInfo.source
    const timeText = sysInfo.fetched_at ? formatIsoToJalali(sysInfo.fetched_at, true) : ''
    if (src === 'live') {
      return (
        <span className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 text-emerald-300 text-xs font-medium">
          <span className="w-2 h-2 rounded-full bg-emerald-400" />
          <span>{label}: زنده</span>
          {timeText && <span className="opacity-80">({timeText})</span>}
        </span>
      )
    }
    if (src === 'cache') {
      return (
        <span
          title={sysInfo.error || ''}
          className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-amber-500/40 bg-amber-500/15 text-amber-300 text-xs font-medium"
        >
          <span className="w-2 h-2 rounded-full bg-amber-400" />
          <span>
            {label}: از کش{timeText ? ` (آخرین ذخیره: ${timeText})` : ''}
          </span>
        </span>
      )
    }
    return (
      <span
        title={sysInfo.error || ''}
        className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-red-500/40 bg-red-500/15 text-red-300 text-xs font-medium"
      >
        <span className="w-2 h-2 rounded-full bg-red-400" />
        <span>{label}: در دسترس نیست</span>
      </span>
    )
  }

  const karamadNetRial = totals.karamad_net_rial ?? (karamad.open_account_receivable_rial || 0)
  const karamadGrossRial = totals.karamad_gross_rial ?? (karamad.gross_open_account_receivable_rial ?? karamadNetRial)
  const karamadDebitRial = totals.karamad_total_debit_rial ?? (karamad.total_debit_rial ?? karamadNetRial)
  const karamadCreditRial = totals.karamad_credit_rial ?? (karamad.customer_credit_rial || 0)
  const karamadBalanceRial = totals.karamad_balance_rial ?? (karamad.balance_rial || 0)
  const karamadReturnedRial = totals.karamad_returned_rial ?? (karamad.returned_rial || 0)
  const karamadReturnedOutsideRial =
    totals.karamad_returned_outside_ledger_rial ?? (karamad.returned_outside_ledger_rial || 0)

  const rahkaranBalanceRial = totals.rahkaran_balance_rial ?? (rahkaran.balance_rial || 0)
  const rahkaranReturnedRial = totals.rahkaran_returned_rial ?? (rahkaran.returned_rial || 0)
  const rahkaranTotalRial = totals.rahkaran_total_rial ?? (rahkaranBalanceRial + rahkaranReturnedRial)
  const grandTotalRial = totals.grand_total_rial ?? (karamadNetRial + rahkaranTotalRial)
  const grandDebitTotalRial = totals.grand_total_with_karamad_debit_rial ?? (karamadDebitRial + rahkaranTotalRial)

  const monthColumns = sourceTab === 'karamad' ? tableData?.monthly_summary || [] : []
  const allItems = tableData?.items || []
  const visibleItems = allItems.slice(0, visibleCount)

  useEffect(() => {
    const el = tableElRef.current
    if (!el) return
    const syncWidth = () => setTableScrollWidth(el.scrollWidth || 0)
    syncWidth()
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(syncWidth)
      ro.observe(el)
      return () => ro.disconnect()
    }
  }, [tableData, visibleCount, sourceTab, monthColumns.length])

  function handleTopScroll() {
    if (syncingScrollRef.current === 'table') return
    syncingScrollRef.current = 'top'
    if (tableScrollRef.current && topScrollRef.current) {
      tableScrollRef.current.scrollLeft = topScrollRef.current.scrollLeft
    }
    requestAnimationFrame(() => {
      if (syncingScrollRef.current === 'top') syncingScrollRef.current = null
    })
  }

  function handleTableScroll(e) {
    const el = e.currentTarget
    if (syncingScrollRef.current !== 'top') {
      syncingScrollRef.current = 'table'
      if (topScrollRef.current) {
        topScrollRef.current.scrollLeft = el.scrollLeft
      }
      requestAnimationFrame(() => {
        if (syncingScrollRef.current === 'table') syncingScrollRef.current = null
      })
    }
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 300) {
      setVisibleCount((prev) => (prev < allItems.length ? Math.min(allItems.length, prev + 80) : prev))
    }
  }

  return (
    <div className="space-y-6">
      {/* Sync status bar */}
      <div className="ui-card flex flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-3.5 text-sm">
        <div className="flex flex-wrap items-center gap-2.5">
          {hasSystemBreakdown ? (
            <>
              {renderSystemPill('کارآمد (هیبرید)', karamadSys)}
              {renderSystemPill('راهکاران', rahkaranSys)}
            </>
          ) : (
            <>
              <span
                className={`inline-flex items-center gap-2 px-3 py-1 rounded-full border text-xs font-medium ${
                  activeSync?.is_stale
                    ? 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                    : 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                }`}
              >
                <span className={`w-2 h-2 rounded-full ${activeSync?.is_stale ? 'bg-amber-400' : 'bg-emerald-400'}`} />
                {activeSync?.source === 'live'
                  ? 'اتصال زنده و فقط‌خواندنی به بک‌اند مالی (پورت ۸۰۱۰)'
                  : activeSync?.source === 'cache' || activeSync?.source === 'partial_cache'
                  ? 'نمایش آخرین داده کش‌شده (قدیمی) — دسترسی لحظه‌ای به مالی برقرار نیست'
                  : 'داده مالی در دسترس نیست'}
              </span>
              {activeSync?.fetched_at && (
                <span className="text-xs text-[#93acb6]">
                  آخرین خواندن موفق: {formatIsoToJalali(activeSync.fetched_at, true)}
                </span>
              )}
            </>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={handleExportExcel}
            className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 px-4 py-2 text-xs font-bold text-emerald-200 cursor-pointer flex items-center gap-1.5"
          >
            <span>📥 خروجی اکسل (Excel)</span>
          </button>
          <button
            type="button"
            onClick={() => {
              loadSummary(true)
              loadCustomers(true)
            }}
            className="rounded-xl border border-[#294453] bg-[#112534] hover:bg-[#162d3d] px-4 py-2 text-xs font-semibold text-[#eef6f7] cursor-pointer"
          >
            به‌روزرسانی ارقام از مالی ↻
          </button>
        </div>
      </div>

      {cachedSystems.length > 0 && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200 flex flex-wrap items-center justify-between gap-2">
          <span>
            ⚠️ دسترسی زنده به {cachedSystems.join(' | ')} موقتاً قطع است و ارقام آن از آخرین کش نمایش داده می‌شود؛ ثبت پیگیری و کارتابل بدون وقفه فعال است.
          </span>
        </div>
      )}

      {summaryError && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {summaryError}
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="ui-card rounded-2xl p-5">
          <div className="text-sm text-[#93acb6]">کل مطالبات (بدون اینترنتی و زنجیره‌ای)</div>
          <div className="text-2xl font-bold text-emerald-300 mt-1.5 num-fa">
            {summaryLoading ? '...' : formatMoney(grandDebitTotalRial, unit)}
          </div>
          <div className="text-xs text-[#93acb6] mt-2 num-fa">
            کارآمد: {formatMoney(karamadDebitRial, unit)} · راهکاران: {formatMoney(rahkaranTotalRial, unit)}
          </div>
        </div>

        <div className="ui-card rounded-2xl p-5">
          <div className="text-sm text-[#93acb6]">مطالبات کارآمد (هیبرید)</div>
          <div className="text-2xl font-bold text-teal-300 mt-1.5 num-fa">
            {summaryLoading ? '...' : formatMoney(karamadDebitRial, unit)}
          </div>
          <div className="text-xs text-[#93acb6] mt-2 num-fa">
            چک برگشتی (در دفتر): {formatMoney(karamadReturnedRial, unit)}
          </div>
          {karamadReturnedOutsideRial > 0 && (
            <div className="text-xs text-amber-300 mt-1 num-fa">
              چک برگشتی خارج از دفتر کل: {formatMoney(karamadReturnedOutsideRial, unit)}
            </div>
          )}
        </div>

        <div className="ui-card rounded-2xl p-5">
          <div className="text-sm text-[#93acb6]">مطالبات باز راهکاران</div>
          <div className="text-2xl font-bold text-sky-300 mt-1.5 num-fa">
            {summaryLoading ? '...' : formatMoney(rahkaranTotalRial, unit)}
          </div>
          <div className="text-xs text-[#93acb6] mt-2 num-fa">
            مانده حساب: {formatMoney(rahkaranBalanceRial, unit)} · چک برگشتی:{' '}
            {formatMoney(rahkaranReturnedRial, unit)}
          </div>
        </div>

        <div className="ui-card rounded-2xl p-5">
          <div className="text-sm text-[#93acb6]">عملیات وصول</div>
          <div className="text-2xl font-bold text-[#eef6f7] mt-1.5 num-fa">
            {toFaDigits(cSummary.active_cases || 0)} پرونده فعال
          </div>
          <div className="text-xs text-[#93acb6] mt-2">
            منتظر بررسی مالی:{' '}
            <span className="text-purple-300 font-semibold">
              {toFaDigits(cSummary.pending_finance_review || 0)}
            </span>{' '}
            · کارهای معوق:{' '}
            <span className="text-amber-300 font-semibold">{toFaDigits(cSummary.overdue_tasks || 0)}</span>
          </div>
          <div className="text-xs text-[#93acb6] mt-1">
            کل پرونده‌ها: {toFaDigits(cSummary.total_cases || 0)} · کل پیگیری‌ها:{' '}
            {toFaDigits(cSummary.total_actions || 0)}
          </div>
        </div>
      </div>

      {/* System Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-1 text-sm">
          <button
            type="button"
            onClick={() => {
              setSourceTab('karamad')
              setPage(1)
            }}
            className={`px-5 py-2 rounded-lg transition cursor-pointer ${
              sourceTab === 'karamad' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#b8cdd4]'
            }`}
          >
            شعب کارآمد (هیبرید)
          </button>
          <button
            type="button"
            onClick={() => {
              setSourceTab('rahkaran')
              setPage(1)
            }}
            className={`px-5 py-2 rounded-lg transition cursor-pointer ${
              sourceTab === 'rahkaran' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#b8cdd4]'
            }`}
          >
            مشتریان راهکاران
          </button>
        </div>

        <span className="text-xs text-[#93acb6] rounded-full border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-1.5">
          بخش‌های اینترنتی و زنجیره‌ای از لیست مطالبات حذف شده‌اند
        </span>
      </div>

      {/* Karamad Branches Strip */}
      {sourceTab === 'karamad' && (
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3">
          <button
            type="button"
            onClick={() => {
              setSelectedBranchId('all')
              setVisitor('')
              setPage(1)
            }}
            className={`text-right rounded-2xl border p-4 transition cursor-pointer ${
              selectedBranchId === 'all'
                ? 'border-teal-400 bg-teal-500/15 shadow-md'
                : 'border-[#1f3a4a] bg-[#0d1d2a] hover:border-[#2e5266]'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-base text-teal-200">همه شعب هیبرید</span>
              <span className="text-xs text-[#93acb6] num-fa">
                {toFaDigits(branches.reduce((s, b) => s + (b.debtor_count || 0), 0))} بدهکار
              </span>
            </div>
            <div className="text-base font-bold text-teal-300 mt-1.5 num-fa">
              بدهکار: {formatMoney(karamadDebitRial, unit)}
            </div>
            <div className="text-xs text-[#b8cdd4] mt-1 num-fa">
              چک برگشتی: <span className="text-amber-300">{formatMoney(karamadReturnedRial, unit)}</span>
            </div>
          </button>

          {branches.map((b) => {
            const active = b.branch_id === selectedBranchId
            return (
              <button
                key={b.branch_id}
                type="button"
                onClick={() => {
                  setSelectedBranchId(b.branch_id)
                  setVisitor('')
                  setPage(1)
                }}
                className={`text-right rounded-2xl border p-4 transition cursor-pointer ${
                  active
                    ? 'border-teal-400 bg-teal-500/15 shadow-md'
                    : 'border-[#1f3a4a] bg-[#0d1d2a] hover:border-[#2e5266]'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-base text-[#eef6f7]">{b.branch_name}</span>
                  <span className="text-xs text-[#93acb6] num-fa">{toFaDigits(b.debtor_count)} بدهکار</span>
                </div>
                <div className="text-base font-bold text-teal-300 mt-1.5 num-fa">
                  بدهکار: {formatMoney(b.total_debit_rial ?? b.debt_rial, unit)}
                </div>
                <div className="text-xs text-[#b8cdd4] mt-1 num-fa">
                  چک برگشتی: <span className="text-amber-300">{formatMoney(b.returned_rial, unit)}</span>
                </div>
              </button>
            )
          })}
        </div>
      )}

      {/* Scope-level Monthly Breakdown */}
      {(tableData?.monthly_summary || []).length > 0 && (() => {
        const isLedgerMonthly = tableData.monthly_summary.some((m) => m.source === 'ledger')
        return (
        <div className="ui-card rounded-2xl overflow-hidden">
          <div className="px-5 py-3.5 border-b border-[#1f3a4a] flex flex-wrap items-center justify-between gap-3 bg-[#0b1925]">
            <div className="flex flex-wrap items-center gap-2.5">
              <h3 className="text-sm font-bold text-[#eef6f7]">
                تفکیک ماه به ماه مطالبات ۱۴۰۵:{' '}
                <span className="text-teal-300">
                  {sourceTab === 'rahkaran'
                    ? 'مشتریان راهکاران'
                    : selectedBranchId === 'all'
                    ? 'همه شعب هیبرید'
                    : (tableData?.branch?.branch_id === selectedBranchId
                        ? tableData.branch.branch_name
                        : selectedBranch?.branch_name) || 'شعبه منتخب'}
                </span>
              </h3>
              <span className="text-xs px-2.5 py-0.5 rounded-full bg-[#112534] border border-[#294453] text-[#93acb6] num-fa">
                {toFaDigits(tableData.monthly_summary.length)} دوره ماهانه
              </span>
              <span className="text-xs text-[#93acb6]">
                (برای مشاهده ریز مشتریان هر ماه، روی ردیف آن کلیک کنید)
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleExportMonthlyExcel}
                className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 px-3 py-1.5 text-xs font-medium text-emerald-200 cursor-pointer"
              >
                خروجی اکسل ماهانه 📊
              </button>
              <button
                type="button"
                onClick={() => setShowMonthlyPanel((v) => !v)}
                className="rounded-xl border border-[#294453] bg-[#0d1d2a] hover:bg-[#162d3d] px-3 py-1.5 text-xs text-[#b8cdd4] cursor-pointer"
              >
                {showMonthlyPanel ? 'جمع کردن ▲' : 'نمایش جدول ماهانه ▼'}
              </button>
            </div>
          </div>

          {showMonthlyPanel && (
            <div className="overflow-x-auto">
              <table className="w-full text-right text-sm">
                <thead className="bg-[#112534] text-[#b8cdd4] border-b border-[#1f3a4a] text-xs">
                  <tr>
                    <th className="px-4 py-3">ماه</th>
                    <th className="px-4 py-3">تعداد مشتریان</th>
                    {!isLedgerMonthly && (
                      <>
                        <th className="px-4 py-3">فاکتورهای باز</th>
                        <th className="px-4 py-3">چک برگشتی</th>
                      </>
                    )}
                    <th className="px-4 py-3">
                      {isLedgerMonthly ? 'مبلغ مطالبات ماه (دفتر کل)' : 'جمع کل ماه'}
                    </th>
                    <th className="px-4 py-3 w-48">سهم از کل</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1f3a4a]">
                  {tableData.monthly_summary.map((m) => {
                    const monthCustomers = m.customers || []
                    const isExpanded = expandedSummaryMonth === m.month_key
                    const showBranchCol = sourceTab === 'karamad' && selectedBranchId === 'all'
                    return (
                      <React.Fragment key={m.month_key}>
                        <tr
                          onClick={() =>
                            setExpandedSummaryMonth((prev) => (prev === m.month_key ? null : m.month_key))
                          }
                          className="hover:bg-[#112534]/60 transition cursor-pointer select-none"
                        >
                          <td className="px-4 py-2.5 font-bold text-[#eef6f7] whitespace-nowrap">
                            <span className="ml-2 text-teal-300 text-xs">{isExpanded ? '▾' : '◂'}</span>
                            {formatMonthLabel(m.month_key)}
                            {m.month_key !== 'نامشخص' && (
                              <span className="mr-2 text-xs font-normal text-[#93acb6] num-fa">
                                ({toFaDigits(m.month_key)})
                              </span>
                            )}
                          </td>
                          <td className="px-4 py-2.5 text-[#b8cdd4] num-fa">
                            {toFaDigits(m.customer_count || 0)} مشتری
                          </td>
                          {!isLedgerMonthly && (
                            <>
                              <td className="px-4 py-2.5 text-[#eef6f7] num-fa">
                                {formatMoney(m.invoice_rial, unit)}
                              </td>
                              <td className="px-4 py-2.5 text-amber-300 num-fa">
                                {m.returned_cheque_rial > 0 ? formatMoney(m.returned_cheque_rial, unit) : '—'}
                              </td>
                            </>
                          )}
                          <td className="px-4 py-2.5 font-bold text-teal-300 num-fa">
                            {formatMoney(m.total_rial, unit)}
                          </td>
                          <td className="px-4 py-2.5">
                            <div className="flex items-center gap-2 text-xs num-fa">
                              <div className="flex-1 h-2 rounded-full bg-[#081622] overflow-hidden">
                                <div
                                  className="h-full bg-teal-400 rounded-full"
                                  style={{ width: `${Math.min(100, Math.max(2, Number(m.share_pct || 0)))}%` }}
                                />
                              </div>
                              <span className="w-12 text-left text-[#b8cdd4]">
                                {toFaDigits(m.share_pct ?? 0)}٪
                              </span>
                            </div>
                          </td>
                        </tr>
                        {isExpanded && (
                          <tr className="bg-[#081622]">
                            <td colSpan={isLedgerMonthly ? 4 : 6} className="px-4 py-3">
                              {monthCustomers.length > 0 ? (
                                <div className="max-h-80 overflow-y-auto rounded-xl border border-[#1f3a4a] bg-[#0b1925]">
                                  <table className="w-full text-right text-xs">
                                    <thead className="sticky top-0 bg-[#112534] text-[#93acb6] border-b border-[#1f3a4a]">
                                      <tr>
                                        <th className="px-3 py-2.5 w-12">ردیف</th>
                                        <th className="px-3 py-2.5">نام مشتری</th>
                                        {showBranchCol && <th className="px-3 py-2.5">شعبه</th>}
                                        <th className="px-3 py-2.5">ویزیتور</th>
                                        <th className="px-3 py-2.5">مطالبات این ماه</th>
                                        <th className="px-3 py-2.5">کل مطالبات مشتری</th>
                                      </tr>
                                    </thead>
                                    <tbody className="divide-y divide-[#1f3a4a]/60">
                                      {monthCustomers.map((cust, cIdx) => (
                                        <tr
                                          key={`${cust.source_system}-${cust.external_ref}-${cIdx}`}
                                          className="hover:bg-[#112534]/50 transition"
                                        >
                                          <td className="px-3 py-2 text-[#93acb6] num-fa">
                                            {toFaDigits(cIdx + 1)}
                                          </td>
                                          <td className="px-3 py-2">
                                            <div className="font-semibold text-[#eef6f7]">
                                              {cust.customer_name || '—'}
                                            </div>
                                            {cust.customer_code && (
                                              <div className="text-[11px] text-[#93acb6] num-fa">
                                                کد: {toFaDigits(cust.customer_code)}
                                              </div>
                                            )}
                                          </td>
                                          {showBranchCol && (
                                            <td className="px-3 py-2 text-[#b8cdd4]">
                                              {cust.branch_name || '—'}
                                            </td>
                                          )}
                                          <td className="px-3 py-2 text-[#b8cdd4]">
                                            {cust.visitor_name || '—'}
                                          </td>
                                          <td className="px-3 py-2 font-bold text-teal-300 num-fa">
                                            {formatMoney(cust.month_amount_rial, unit)}
                                          </td>
                                          <td className="px-3 py-2 text-[#eef6f7] num-fa">
                                            {formatMoney(cust.debt_rial, unit)}
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              ) : (
                                <div className="text-center py-3 text-xs text-[#93acb6]">
                                  مشتری‌ای برای این ماه ثبت نشده است.
                                </div>
                              )}
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    )
                  })}
                </tbody>
                <tfoot className="bg-[#0b1925] border-t border-[#294453] font-bold text-sm">
                  <tr>
                    <td className="px-4 py-3 text-[#eef6f7]">جمع کل</td>
                    <td className="px-4 py-3 text-[#93acb6] num-fa">—</td>
                    {!isLedgerMonthly && (
                      <>
                        <td className="px-4 py-3 text-[#eef6f7] num-fa">
                          {formatMoney(
                            tableData.monthly_summary.reduce((s, m) => s + Number(m.invoice_rial || 0), 0),
                            unit,
                          )}
                        </td>
                        <td className="px-4 py-3 text-amber-300 num-fa">
                          {formatMoney(
                            tableData.monthly_summary.reduce((s, m) => s + Number(m.returned_cheque_rial || 0), 0),
                            unit,
                          )}
                        </td>
                      </>
                    )}
                    <td className="px-4 py-3 text-teal-300 num-fa">
                      {formatMoney(
                        tableData.monthly_summary.reduce((s, m) => s + Number(m.total_rial || 0), 0),
                        unit,
                      )}
                    </td>
                    <td className="px-4 py-3 text-xs text-[#93acb6] num-fa">۱۰۰٪</td>
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
        </div>
        )
      })()}

      {/* Filters */}
      <div className="ui-card rounded-2xl p-4 space-y-3 text-sm">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <input
            type="text"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value)
              setPage(1)
            }}
            placeholder="جستجوی نام، کد، تلفن، شعبه یا شناسه..."
            className="rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
          />

          <select
            value={priority}
            onChange={(e) => {
              setPriority(e.target.value)
              setPage(1)
            }}
            className="rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
          >
            <option value="">همه اولویت‌ها (خودکار)</option>
            <option value="critical">🔴 فوری (قدیمی یا مبلغ بالا)</option>
            <option value="high">🟠 بالا</option>
            <option value="medium">🔵 متوسط</option>
            <option value="low">⚪ پایین</option>
          </select>

          {sourceTab === 'karamad' && (
            <select
              value={visitor}
              onChange={(e) => {
                setVisitor(e.target.value)
                setPage(1)
              }}
              className="rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
            >
              <option value="">همه ویزیتورها</option>
              {(tableData?.branch_meta?.visitors || []).map((v) => (
                <option key={v.visitor_name} value={v.visitor_name}>
                  {v.visitor_name} ({toFaDigits(v.customer_count)})
                </option>
              ))}
            </select>
          )}

          <select
            value={workflowStatus}
            onChange={(e) => {
              setWorkflowStatus(e.target.value)
              setPage(1)
            }}
            className="rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
          >
            <option value="">همه وضعیت‌های پرونده</option>
            <option value="untracked">ثبت‌نشده</option>
            <option value="open">باز</option>
            <option value="in_progress">در حال پیگیری</option>
            <option value="pending_finance_review">منتظر بررسی مالی</option>
            <option value="closed">بسته</option>
          </select>

          <select
            value={outcomeCode}
            onChange={(e) => {
              setOutcomeCode(e.target.value)
              setPage(1)
            }}
            className="rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
          >
            <option value="">همه نتایج پیگیری</option>
            {(outcomesCatalog || []).map((o) => (
              <option key={o.code} value={o.code}>
                {o.label}
              </option>
            ))}
          </select>

          <select
            value={sort}
            onChange={(e) => handleSortChange(e.target.value)}
            className="rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
          >
            <option value="priority_desc">مرتب‌سازی: اولویت (فوری به پایین)</option>
            <option value="debt_desc">بیشترین بدهی</option>
            <option value="debt_asc">کمترین بدهی</option>
            <option value="returned_desc">بیشترین چک برگشتی</option>
            <option value="oldest_date_asc">قدیمی‌ترین بدهی</option>
            <option value="last_invoice_desc">جدیدترین آخرین فاکتور</option>
            <option value="last_invoice_asc">قدیمی‌ترین آخرین فاکتور</option>
            {sourceTab === 'karamad' && <option value="last_payment_desc">جدیدترین آخرین پرداخت</option>}
            {sourceTab === 'karamad' && <option value="last_payment_asc">قدیمی‌ترین آخرین پرداخت</option>}
            <option value="name_asc">حروف الفبا</option>
          </select>

          <label className="flex items-center gap-2 rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#b8cdd4] cursor-pointer">
            <input
              type="checkbox"
              checked={hasReturnedCheque}
              onChange={(e) => {
                setHasReturnedCheque(e.target.checked)
                setPage(1)
              }}
              className="accent-teal-400 w-4 h-4"
            />
            <span>فقط دارای چک برگشتی</span>
          </label>

          {hasActiveFilters && (
            <button
              type="button"
              onClick={handleResetFilters}
              className="rounded-xl border border-amber-500/40 bg-amber-500/10 hover:bg-amber-500/20 px-3.5 py-2.5 text-xs font-semibold text-amber-200 cursor-pointer"
            >
              پاک کردن همه فیلترها ✕
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#93acb6] pt-1 border-t border-[#1f3a4a]/60">
          <span>
            💡 راهنما: روی هر ردیف مشتری کلیک کنید تا <strong className="text-[#eef6f7]">شماره تماس و ثبت پیگیری</strong> باز شود.
          </span>
          <span>برای مرتب‌سازی سریع، روی عنوان ستون‌های دارای فلش کلیک کنید.</span>
        </div>
      </div>

      {/* Table */}
      <div className="ui-card rounded-2xl overflow-hidden">
        {tableError && (
          <div className="p-4 text-sm text-red-300 bg-red-500/10 border-b border-red-500/30">{tableError}</div>
        )}
        {/* Top synced horizontal scrollbar */}
        {tableScrollWidth > 0 && (
          <div
            ref={topScrollRef}
            onScroll={handleTopScroll}
            className="overflow-x-auto overflow-y-hidden border-b border-[#1f3a4a] bg-[#0b1925]"
            style={{ height: '14px' }}
          >
            <div style={{ width: `${tableScrollWidth}px`, height: '1px' }} />
          </div>
        )}
        <div
          ref={tableScrollRef}
          onScroll={handleTableScroll}
          className="max-h-[68vh] overflow-auto relative"
        >
          <table ref={tableElRef} className="w-full text-right text-sm border-collapse">
            <thead className="sticky top-0 z-20 bg-[#112534] text-[#b8cdd4] border-b border-[#1f3a4a] text-xs shadow-sm">
              <tr>
                <th className="sticky right-0 z-30 bg-[#112534] border-l border-[#1f3a4a] px-3 py-3 min-w-[190px]">
                  مشتری / شناسه
                </th>
                <SortableTh
                  label="اولویت"
                  ascKey="priority_asc"
                  descKey="priority_desc"
                  currentSort={sort}
                  onSort={handleSortChange}
                />
                <th className="px-2.5 py-3 whitespace-nowrap">شماره تماس</th>
                {sourceTab === 'karamad' && <th className="px-2.5 py-3 whitespace-nowrap">شعبه</th>}
                {sourceTab === 'karamad' && <th className="px-2.5 py-3 whitespace-nowrap">ویزیتور</th>}
                <SortableTh
                  label="کل مطالبات"
                  ascKey="debt_asc"
                  descKey="debt_desc"
                  currentSort={sort}
                  onSort={handleSortChange}
                />
                <SortableTh
                  label="چک برگشتی"
                  ascKey="returned_asc"
                  descKey="returned_desc"
                  currentSort={sort}
                  onSort={handleSortChange}
                />
                {monthColumns.map((m) => {
                  const ascKey = `month:${m.month_key}:asc`
                  const descKey = `month:${m.month_key}:desc`
                  const isAsc = sort === ascKey
                  const isDesc = sort === descKey
                  const active = isAsc || isDesc
                  return (
                    <th
                      key={m.month_key}
                      onClick={() => handleSortChange(isDesc ? ascKey : descKey)}
                      title="برای مرتب‌سازی بر اساس بدهی این ماه کلیک کنید"
                      className={`px-2.5 py-3 whitespace-nowrap text-center cursor-pointer select-none transition hover:text-teal-300 ${
                        active ? 'text-teal-300 font-bold bg-teal-500/10' : 'text-teal-200/90'
                      }`}
                    >
                      <div className="inline-flex items-center gap-1">
                        <span>{formatShortMonthLabel(m.month_key)}</span>
                        <span className="text-[11px] opacity-80">{isDesc ? '↓' : isAsc ? '↑' : '⇅'}</span>
                      </div>
                      <div className="text-[10px] font-normal text-[#93acb6] num-fa">
                        {toFaDigits(String(m.month_key || '').split('/')[0] || '1405')}
                      </div>
                    </th>
                  )
                })}
                {sourceTab === 'karamad' && (
                  <SortableTh
                    label="قدیمی‌ترین بدهی"
                    ascKey="oldest_date_asc"
                    descKey="oldest_date_desc"
                    currentSort={sort}
                    onSort={handleSortChange}
                  />
                )}
                <SortableTh
                  label="آخرین فاکتور"
                  ascKey="last_invoice_asc"
                  descKey="last_invoice_desc"
                  currentSort={sort}
                  onSort={handleSortChange}
                />
                {sourceTab === 'karamad' && (
                  <SortableTh
                    label="آخرین پرداخت"
                    ascKey="last_payment_asc"
                    descKey="last_payment_desc"
                    currentSort={sort}
                    onSort={handleSortChange}
                  />
                )}
                <th className="px-2.5 py-3 whitespace-nowrap">وضعیت پرونده</th>
                <th className="px-2.5 py-3 whitespace-nowrap">آخرین نتیجه / مسئول</th>
                <th className="sticky left-0 z-30 bg-[#112534] border-r border-[#1f3a4a] px-3 py-3 text-center whitespace-nowrap">
                  عملیات
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1f3a4a]">
              {tableLoading ? (
                <tr>
                  <td
                    colSpan={sourceTab === 'karamad' ? 13 + monthColumns.length : 9}
                    className="px-4 py-12 text-center text-sm text-[#93acb6]"
                  >
                    در حال دریافت اطلاعات مشتریان...
                  </td>
                </tr>
              ) : visibleItems.length === 0 ? (
                <tr>
                  <td
                    colSpan={sourceTab === 'karamad' ? 13 + monthColumns.length : 9}
                    className="px-4 py-12 text-center text-sm text-[#93acb6]"
                  >
                    موردی با فیلترهای فعلی یافت نشد.
                  </td>
                </tr>
              ) : (
                visibleItems.map((row) => {
                  const st = STATUS_BADGE[row.workflow_status] || STATUS_BADGE.untracked
                  const pb = PRIORITY_BADGE[row.auto_priority] || PRIORITY_BADGE.low
                  const reasons = row.priority_reasons || []
                  const monthMap = Object.fromEntries(
                    (row.monthly_breakdown || []).map((mb) => [mb.month_key, Number(mb.total_rial || 0)]),
                  )
                  const debtDatesTooltip = (row.debt_by_date || [])
                    .map(
                      (d) =>
                        `${d.kind === 'returned_cheque' ? 'برگشتی' : 'فاکتور'} ${toFaDigits(d.date_jalali || '—')}: ${formatMoney(d.amount_rial, unit)}`,
                    )
                    .join('\n')
                  return (
                    <tr
                      key={`${row.source_system}-${row.external_ref}`}
                      onClick={() => handleSelectCustomer(row)}
                      className="group hover:bg-[#112534]/80 transition cursor-pointer"
                    >
                      <td className="sticky right-0 z-10 bg-[#0b1925] group-hover:bg-[#112534] border-l border-[#1f3a4a] px-3 py-2.5 min-w-[190px]">
                        <div className="font-bold text-[#eef6f7] text-sm leading-snug">{row.customer_name}</div>
                        <div className="text-[11px] text-[#93acb6] mt-0.5">
                          کد: {toFaDigits(row.customer_code || '—')} · شناسه: {toFaDigits(row.external_ref)}
                        </div>
                      </td>
                      <td
                        className="px-2.5 py-2.5 whitespace-nowrap"
                        title={`امتیاز اولویت: ${toFaDigits(row.priority_score || 0)} از ۱۰۰${reasons.length ? '\nدلایل: ' + reasons.join('، ') : ''}`}
                      >
                        <span className={`inline-block px-2.5 py-0.5 rounded-full border text-xs font-bold ${pb.cls}`}>
                          {row.auto_priority_label || pb.label}
                        </span>
                        {reasons[0] && (
                          <div className="text-[11px] text-[#93acb6] mt-1">{reasons[0]}</div>
                        )}
                      </td>
                      <td className="px-2.5 py-2.5 whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                        {row.mobile || row.tel ? (
                          <div className="space-y-0.5 text-xs num-fa" dir="ltr">
                            {row.mobile && (
                              <div>
                                <a
                                  href={`tel:${row.mobile}`}
                                  className="text-teal-300 hover:underline font-medium"
                                >
                                  {toFaDigits(row.mobile)}
                                </a>
                              </div>
                            )}
                            {row.tel && (
                              <div className="text-[#b8cdd4]">
                                <a href={`tel:${row.tel}`} className="hover:underline">
                                  {toFaDigits(row.tel)}
                                </a>
                              </div>
                            )}
                          </div>
                        ) : (
                          <span className="text-[#93acb6]">—</span>
                        )}
                      </td>
                      {sourceTab === 'karamad' && (
                        <td className="px-2.5 py-2.5 whitespace-nowrap">
                          <span className="px-2 py-0.5 rounded-lg bg-[#112534] border border-[#294453] text-xs text-[#eef6f7]">
                            {row.branch_name || '—'}
                          </span>
                        </td>
                      )}
                      {sourceTab === 'karamad' && (
                        <td className="px-2.5 py-2.5 text-[#b8cdd4] text-xs whitespace-nowrap">{row.visitor_name || '—'}</td>
                      )}
                      <td className="px-2.5 py-2.5 font-bold text-teal-300 num-fa whitespace-nowrap">
                        {formatMoney(row.debt_rial, unit)}
                      </td>
                      <td className="px-2.5 py-2.5 text-amber-300 num-fa whitespace-nowrap">
                        {row.returned_cheque_rial > 0 ? formatMoney(row.returned_cheque_rial, unit) : '—'}
                      </td>
                      {monthColumns.map((m) => {
                        const amt = monthMap[m.month_key] || 0
                        return (
                          <td key={m.month_key} className="px-2.5 py-2.5 whitespace-nowrap num-fa text-xs text-center">
                            {amt > 0 ? (
                              <span className="text-teal-200 font-medium">{formatMoney(amt, unit)}</span>
                            ) : (
                              <span className="text-[#4a6675]">—</span>
                            )}
                          </td>
                        )
                      })}
                      {sourceTab === 'karamad' && (
                        <td className="px-2.5 py-2.5 whitespace-nowrap num-fa" title={debtDatesTooltip || undefined}>
                          {row.oldest_unpaid_invoice_date_jalali ? (
                            <div>
                              <div className="text-xs font-semibold text-amber-200">
                                {toFaDigits(row.oldest_unpaid_invoice_date_jalali)}
                              </div>
                              {row.debt_age_days != null && (
                                <div className="text-[11px] text-[#93acb6] mt-0.5">
                                  {toFaDigits(row.debt_age_days)} روز پیش
                                </div>
                              )}
                            </div>
                          ) : (
                            <span className="text-[#93acb6]">—</span>
                          )}
                        </td>
                      )}
                      <td className="px-2.5 py-2.5 whitespace-nowrap text-xs text-[#eef6f7] num-fa">
                        {row.last_invoice_date_jalali ? toFaDigits(row.last_invoice_date_jalali) : <span className="text-[#93acb6]">—</span>}
                      </td>
                      {sourceTab === 'karamad' && (
                        <td className="px-2.5 py-2.5 whitespace-nowrap text-xs text-[#b8cdd4] num-fa">
                          {row.last_payment_date_jalali ? toFaDigits(row.last_payment_date_jalali) : <span className="text-[#93acb6]">—</span>}
                        </td>
                      )}
                      <td className="px-2.5 py-2.5 whitespace-nowrap">
                        <span className={`inline-block px-2.5 py-0.5 rounded-full border text-xs ${st.cls}`}>
                          {st.label}
                        </span>
                      </td>
                      <td className="px-2.5 py-2.5 text-xs whitespace-nowrap">
                        {(row.latest_outcomes || []).length > 0 ? (
                          <div className="flex flex-wrap gap-1 mb-1">
                            {row.latest_outcomes.slice(0, 2).map((o, idx) => (
                              <span
                                key={idx}
                                className="px-2 py-0.5 rounded-lg bg-teal-500/10 border border-teal-500/25 text-teal-200 text-[11px]"
                              >
                                {o.custom_title ? `${o.outcome_label}: ${o.custom_title}` : o.outcome_label}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        <div className="text-[#b8cdd4]">{row.assignee_name || 'تخصیص‌نیافته'}</div>
                        {row.next_action_at && (
                          <div className="text-[11px] text-[#93acb6] mt-0.5">{formatIsoToJalali(row.next_action_at)}</div>
                        )}
                      </td>
                      <td
                        className="sticky left-0 z-10 bg-[#0b1925] group-hover:bg-[#112534] border-r border-[#1f3a4a] px-3 py-2.5 text-center whitespace-nowrap"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="flex items-center justify-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => handleSelectCustomer(row, 'log')}
                            className="rounded-xl bg-teal-500/15 hover:bg-teal-500/25 border border-teal-500/40 px-2.5 py-1.5 text-xs text-teal-200 font-semibold cursor-pointer"
                          >
                            {row.case_id ? 'ثبت پیگیری' : 'شروع پیگیری'}
                          </button>
                          <button
                            type="button"
                            disabled={!row.case_id}
                            onClick={() => row.case_id && handleSelectCustomer(row, 'history')}
                            title={row.case_id ? 'ویرایش / حذف پیگیری یا پاک کردن وضعیت' : 'ابتدا پیگیری ثبت شود'}
                            className={`rounded-xl border px-2.5 py-1.5 text-xs font-semibold ${
                              row.case_id
                                ? 'bg-sky-500/15 hover:bg-sky-500/25 border-sky-500/40 text-sky-200 cursor-pointer'
                                : 'bg-slate-500/10 border-slate-600/30 text-slate-400 opacity-45 cursor-not-allowed'
                            }`}
                          >
                            ویرایش
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Scroll Status Footer (no page-by-page pagination) */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3 border-t border-[#1f3a4a] bg-[#0b1925] text-xs text-[#b8cdd4]">
          <span>
            نمایش {toFaDigits(visibleItems.length)} از {toFaDigits(tableData?.total || 0)} مشتری (اسکرول عمودی و افقی داخل باکس)
          </span>
          {visibleItems.length < allItems.length && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setVisibleCount((prev) => Math.min(allItems.length, prev + 200))}
                className="rounded-xl border border-[#294453] hover:bg-[#162d3d] px-3 py-1 text-teal-200 cursor-pointer"
              >
                بارگذاری ۲۰۰ ردیف بیشتر +
              </button>
              <button
                type="button"
                onClick={() => setVisibleCount(allItems.length)}
                className="rounded-xl border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-3 py-1 text-teal-200 cursor-pointer"
              >
                نمایش همه ({toFaDigits(allItems.length)})
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
