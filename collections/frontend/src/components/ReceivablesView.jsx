import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { formatIsoToJalali, formatMoney, toFaDigits } from '../jalali'

const STATUS_BADGE = {
  untracked: { label: 'ثبت‌نشده', cls: 'bg-slate-500/15 text-slate-300 border-slate-500/30' },
  open: { label: 'باز', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
  in_progress: { label: 'در حال پیگیری', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30' },
  pending_finance_review: { label: 'منتظر بررسی مالی', cls: 'bg-purple-500/15 text-purple-300 border-purple-500/30' },
  closed: { label: 'بسته', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' },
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

  // Filters
  const [search, setSearch] = useState('')
  const [visitor, setVisitor] = useState('')
  const [workflowStatus, setWorkflowStatus] = useState('')
  const [outcomeCode, setOutcomeCode] = useState('')
  const [hasReturnedCheque, setHasReturnedCheque] = useState(false)
  const [sort, setSort] = useState('debt_desc')
  const [page, setPage] = useState(1)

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
    setTableLoading(true)
    setTableError('')
    try {
      const params = {
        search,
        visitor: sourceTab === 'karamad' ? visitor : '',
        workflow_status: workflowStatus,
        outcome_code: outcomeCode,
        has_returned_cheque: hasReturnedCheque,
        sort,
        refresh: forceRefresh ? 'true' : undefined,
        page,
        page_size: 25,
      }
      const data =
        sourceTab === 'karamad'
          ? selectedBranchId === 'all'
            ? await api.karamadAll(params)
            : await api.karamadBranch(selectedBranchId, params)
          : await api.rahkaranCustomers(params)
      setTableData(data)
    } catch (err) {
      setTableError(err.message || 'خطا در دریافت لیست مشتریان')
    } finally {
      setTableLoading(false)
    }
  }

  useEffect(() => {
    loadSummary()
  }, [refreshTrigger])

  useEffect(() => {
    loadCustomers()
  }, [sourceTab, selectedBranchId, search, visitor, workflowStatus, outcomeCode, hasReturnedCheque, sort, page, refreshTrigger])

  async function handleSelectCustomer(row) {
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
      onOpenCase(opened.case.id, tableData?.sync || summaryRes?.sync, {
        mobile: row.mobile || '',
        tel: row.tel || '',
      })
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

  const karamadNetRial = totals.karamad_net_rial ?? (karamad.open_account_receivable_rial || 0)
  const karamadGrossRial = totals.karamad_gross_rial ?? (karamad.gross_open_account_receivable_rial ?? karamadNetRial)
  const karamadCreditRial = totals.karamad_credit_rial ?? (karamad.customer_credit_rial || 0)
  const karamadBalanceRial = totals.karamad_balance_rial ?? (karamad.balance_rial || 0)
  const karamadReturnedRial = totals.karamad_returned_rial ?? (karamad.returned_rial || 0)
  const karamadReturnedOutsideRial =
    totals.karamad_returned_outside_ledger_rial ?? (karamad.returned_outside_ledger_rial || 0)

  const rahkaranBalanceRial = totals.rahkaran_balance_rial ?? (rahkaran.balance_rial || 0)
  const rahkaranReturnedRial = totals.rahkaran_returned_rial ?? (rahkaran.returned_rial || 0)
  const rahkaranTotalRial = totals.rahkaran_total_rial ?? (rahkaranBalanceRial + rahkaranReturnedRial)
  const grandTotalRial = totals.grand_total_rial ?? (karamadNetRial + rahkaranTotalRial)

  const totalPages = tableData ? Math.max(1, Math.ceil((tableData.total || 0) / (tableData.page_size || 25))) : 1

  return (
    <div className="space-y-6">
      {/* Sync status bar */}
      <div className="ui-card flex flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-3.5 text-sm">
        <div className="flex flex-wrap items-center gap-3">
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
              : activeSync?.source === 'cache'
              ? 'نمایش آخرین داده کش‌شده (قدیمی) — دسترسی لحظه‌ای به مالی برقرار نیست'
              : 'داده مالی در دسترس نیست'}
          </span>
          {activeSync?.fetched_at && (
            <span className="text-xs text-[#93acb6]">
              آخرین خواندن موفق: {formatIsoToJalali(activeSync.fetched_at, true)}
            </span>
          )}
        </div>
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

      {summaryError && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {summaryError}
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="ui-card rounded-2xl p-5">
          <div className="text-sm text-[#93acb6]">کل مطالبات خالص (بدون اینترنتی و زنجیره‌ای)</div>
          <div className="text-2xl font-bold text-emerald-300 mt-1.5 num-fa">
            {summaryLoading ? '...' : formatMoney(grandTotalRial, unit)}
          </div>
          <div className="text-xs text-[#93acb6] mt-2 num-fa">
            کارآمد: {formatMoney(karamadNetRial, unit)} · راهکاران: {formatMoney(rahkaranTotalRial, unit)}
          </div>
        </div>

        <div className="ui-card rounded-2xl p-5">
          <div className="text-sm text-[#93acb6]">خالص مطالبات کارآمد (هیبرید)</div>
          <div className="text-2xl font-bold text-teal-300 mt-1.5 num-fa">
            {summaryLoading ? '...' : formatMoney(karamadNetRial, unit)}
          </div>
          <div className="text-xs text-[#93acb6] mt-2 num-fa">
            مانده حساب: {formatMoney(karamadBalanceRial, unit)} · چک برگشتی (در دفتر):{' '}
            {formatMoney(karamadReturnedRial, unit)}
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
              خالص: {formatMoney(karamadNetRial, unit)}
            </div>
            <div className="text-xs text-[#b8cdd4] mt-1 num-fa">
              مانده حساب: {formatMoney(karamadBalanceRial, unit)} · برگشتی:{' '}
              <span className="text-amber-300">{formatMoney(karamadReturnedRial, unit)}</span>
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
                  خالص: {formatMoney(b.debt_rial, unit)}
                </div>
                <div className="text-xs text-[#b8cdd4] mt-1 num-fa">
                  مانده حساب: {formatMoney(b.balance_rial, unit)} · برگشتی:{' '}
                  <span className="text-amber-300">{formatMoney(b.returned_rial, unit)}</span>
                </div>
              </button>
            )
          })}
        </div>
      )}

      {/* Filters */}
      <div className="ui-card rounded-2xl p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3 text-sm">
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
          onChange={(e) => {
            setSort(e.target.value)
            setPage(1)
          }}
          className="rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
        >
          <option value="debt_desc">بیشترین بدهی</option>
          <option value="returned_desc">بیشترین چک برگشتی</option>
          <option value="oldest_date_asc">قدیمی‌ترین تاریخ بدهی</option>
          <option value="debt_asc">کمترین بدهی</option>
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
      </div>

      {/* Table */}
      <div className="ui-card rounded-2xl overflow-hidden">
        {tableError && (
          <div className="p-4 text-sm text-red-300 bg-red-500/10 border-b border-red-500/30">{tableError}</div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-right text-sm">
            <thead className="bg-[#112534] text-[#b8cdd4] border-b border-[#1f3a4a] text-xs">
              <tr>
                <th className="px-4 py-3.5">مشتری / شناسه</th>
                <th className="px-4 py-3.5">شماره تماس</th>
                {sourceTab === 'karamad' && <th className="px-4 py-3.5">شعبه</th>}
                {sourceTab === 'karamad' && <th className="px-4 py-3.5">ویزیتور</th>}
                <th className="px-4 py-3.5">کل مطالبات دفتر کل</th>
                <th className="px-4 py-3.5">سهم چک برگشتی</th>
                <th className="px-4 py-3.5">تاریخ مطالبات</th>
                <th className="px-4 py-3.5">وضعیت پرونده</th>
                <th className="px-4 py-3.5">آخرین نتیجه ثبت‌شده</th>
                <th className="px-4 py-3.5">مسئول / اقدام بعدی</th>
                <th className="px-4 py-3.5 text-center">عملیات</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1f3a4a]">
              {tableLoading ? (
                <tr>
                  <td colSpan={sourceTab === 'karamad' ? 11 : 9} className="px-4 py-12 text-center text-sm text-[#93acb6]">
                    در حال دریافت اطلاعات مشتریان...
                  </td>
                </tr>
              ) : (tableData?.items || []).length === 0 ? (
                <tr>
                  <td colSpan={sourceTab === 'karamad' ? 11 : 9} className="px-4 py-12 text-center text-sm text-[#93acb6]">
                    موردی با فیلترهای فعلی یافت نشد.
                  </td>
                </tr>
              ) : (
                tableData.items.map((row) => {
                  const st = STATUS_BADGE[row.workflow_status] || STATUS_BADGE.untracked
                  const debtDatesTooltip = (row.debt_by_date || [])
                    .map(
                      (d) =>
                        `${d.kind === 'returned_cheque' ? 'برگشتی' : 'فاکتور'} ${toFaDigits(d.date_jalali || '—')}: ${formatMoney(d.amount_rial, unit)}`,
                    )
                    .join('\n')
                  return (
                    <tr key={`${row.source_system}-${row.external_ref}`} className="hover:bg-[#112534]/65 transition">
                      <td className="px-4 py-3.5">
                        <div className="font-bold text-[#eef6f7] text-sm">{row.customer_name}</div>
                        <div className="text-xs text-[#93acb6] mt-0.5">
                          کد: {toFaDigits(row.customer_code || '—')} · شناسه: {toFaDigits(row.external_ref)}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 whitespace-nowrap">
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
                        <td className="px-4 py-3.5 whitespace-nowrap">
                          <span className="px-2.5 py-1 rounded-lg bg-[#112534] border border-[#294453] text-xs text-[#eef6f7]">
                            {row.branch_name || '—'}
                          </span>
                        </td>
                      )}
                      {sourceTab === 'karamad' && (
                        <td className="px-4 py-3.5 text-[#b8cdd4]">{row.visitor_name || '—'}</td>
                      )}
                      <td className="px-4 py-3.5 font-bold text-teal-300 num-fa">{formatMoney(row.debt_rial, unit)}</td>
                      <td className="px-4 py-3.5 text-amber-300 num-fa">
                        {row.returned_cheque_rial > 0 ? formatMoney(row.returned_cheque_rial, unit) : '—'}
                      </td>
                      <td className="px-4 py-3.5 whitespace-nowrap" title={debtDatesTooltip || undefined}>
                        {sourceTab === 'karamad' ? (
                          row.oldest_unpaid_invoice_date_jalali || row.last_invoice_date_jalali || row.last_payment_date_jalali ? (
                            <div className="space-y-0.5 text-xs num-fa">
                              {row.oldest_unpaid_invoice_date_jalali ? (
                                <div className="text-amber-200 font-semibold">
                                  قدیمی‌ترین: {toFaDigits(row.oldest_unpaid_invoice_date_jalali)}
                                </div>
                              ) : (
                                <div className="text-[#eef6f7]">
                                  آخرین فاکتور: {toFaDigits(row.last_invoice_date_jalali)}
                                </div>
                              )}
                              {row.oldest_unpaid_invoice_date_jalali &&
                                row.last_invoice_date_jalali &&
                                row.last_invoice_date_jalali !== row.oldest_unpaid_invoice_date_jalali && (
                                  <div className="text-[#b8cdd4]">
                                    آخرین فاکتور: {toFaDigits(row.last_invoice_date_jalali)}
                                  </div>
                                )}
                              {row.last_payment_date_jalali && (
                                <div className="text-[#93acb6]">
                                  آخرین پرداخت: {toFaDigits(row.last_payment_date_jalali)}
                                </div>
                              )}
                            </div>
                          ) : (
                            <span className="text-[#93acb6]">—</span>
                          )
                        ) : row.last_invoice_date_jalali ? (
                          <div className="text-xs text-[#eef6f7] num-fa">
                            آخرین فاکتور: {toFaDigits(row.last_invoice_date_jalali)}
                          </div>
                        ) : (
                          <span className="text-[#93acb6]">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3.5">
                        <span className={`inline-block px-2.5 py-1 rounded-full border text-xs ${st.cls}`}>
                          {st.label}
                        </span>
                      </td>
                      <td className="px-4 py-3.5">
                        {(row.latest_outcomes || []).length === 0 ? (
                          <span className="text-[#93acb6]">—</span>
                        ) : (
                          <div className="flex flex-wrap gap-1.5">
                            {row.latest_outcomes.map((o, idx) => (
                              <span
                                key={idx}
                                className="px-2.5 py-0.5 rounded-lg bg-teal-500/10 border border-teal-500/25 text-teal-200 text-xs"
                              >
                                {o.custom_title ? `${o.outcome_label}: ${o.custom_title}` : o.outcome_label}
                              </span>
                            ))}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3.5 text-[#b8cdd4]">
                        <div>{row.assignee_name || 'تخصیص‌نیافته'}</div>
                        {row.next_action_at && (
                          <div className="text-xs text-[#93acb6] mt-0.5">{formatIsoToJalali(row.next_action_at)}</div>
                        )}
                      </td>
                      <td className="px-4 py-3.5 text-center">
                        <button
                          type="button"
                          onClick={() => handleSelectCustomer(row)}
                          className="rounded-xl bg-teal-500/15 hover:bg-teal-500/25 border border-teal-500/40 px-3.5 py-2 text-xs text-teal-200 font-semibold cursor-pointer"
                        >
                          {row.case_id ? 'پرونده و پیگیری' : 'شروع پیگیری'}
                        </button>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        <div className="flex items-center justify-between px-5 py-3.5 border-t border-[#1f3a4a] bg-[#0b1925] text-sm text-[#b8cdd4]">
          <span>
            نمایش صفحه {toFaDigits(page)} از {toFaDigits(totalPages)} (کل: {toFaDigits(tableData?.total || 0)} مشتری)
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="rounded-xl border border-[#294453] px-3.5 py-1.5 text-xs disabled:opacity-40 cursor-pointer"
            >
              قبلی
            </button>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="rounded-xl border border-[#294453] px-3.5 py-1.5 text-xs disabled:opacity-40 cursor-pointer"
            >
              بعدی
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
