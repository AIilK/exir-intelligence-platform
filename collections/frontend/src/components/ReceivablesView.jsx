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
  const [selectedBranchId, setSelectedBranchId] = useState(null)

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

  async function loadSummary() {
    setSummaryLoading(true)
    setSummaryError('')
    try {
      const data = await api.receivablesSummary()
      setSummaryRes(data)
      const branches = data?.finance?.karamad?.branches || []
      if (branches.length > 0 && !selectedBranchId) {
        setSelectedBranchId(branches[0].branch_id)
      }
    } catch (err) {
      setSummaryError(err.message || 'خطا در دریافت خلاصه مطالبات')
    } finally {
      setSummaryLoading(false)
    }
  }

  async function loadCustomers() {
    if (sourceTab === 'karamad' && !selectedBranchId) return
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
        page,
        page_size: 25,
      }
      const data =
        sourceTab === 'karamad'
          ? await api.karamadBranch(selectedBranchId, params)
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
    const branchObj = branches.find((b) => b.branch_id === selectedBranchId)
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
      onOpenCase(opened.case.id, tableData?.sync || summaryRes?.sync)
    } catch (err) {
      setTableError(err.message || 'خطا در باز کردن پرونده')
    }
  }

  const finance = summaryRes?.finance || {}
  const karamad = finance.karamad || {}
  const rahkaran = finance.rahkaran || {}
  const cSummary = summaryRes?.collections_summary || {}
  const branches = karamad.branches || []
  const sync = summaryRes?.sync
  const activeSync = tableData?.sync || sync

  const totalPages = tableData ? Math.max(1, Math.ceil((tableData.total || 0) / (tableData.page_size || 25))) : 1

  return (
    <div className="space-y-5">
      {/* Sync status bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] px-4 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border ${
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
            <span className="text-[#8ea5af]">
              آخرین خواندن موفق: {formatIsoToJalali(activeSync.fetched_at, true)}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => {
            loadSummary()
            loadCustomers()
          }}
          className="rounded-lg border border-[#294453] bg-[#112534] hover:bg-[#162d3d] px-3 py-1.5 text-[#e7f3f3] cursor-pointer"
        >
          به‌روزرسانی ارقام از مالی ↻
        </button>
      </div>

      {summaryError && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-xs text-red-300">
          {summaryError}
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
        <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-4">
          <div className="text-xs text-[#8ea5af]">کل مطالبات دفتر کل کارآمد (هیبرید)</div>
          <div className="text-lg font-bold text-teal-300 mt-1">
            {summaryLoading ? '...' : formatMoney(karamad.open_account_receivable_rial, unit)}
          </div>
          <div className="text-[11px] text-[#8ea5af] mt-1">
            شامل سهم چک برگشتی: {formatMoney(karamad.returned_rial, unit)}
          </div>
        </div>

        <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-4">
          <div className="text-xs text-[#8ea5af]">مطالبات باز راهکاران</div>
          <div className="text-lg font-bold text-sky-300 mt-1">
            {summaryLoading ? '...' : formatMoney((rahkaran.balance_rial || 0) + (rahkaran.returned_rial || 0), unit)}
          </div>
          <div className="text-[11px] text-[#8ea5af] mt-1">
            مانده حساب: {formatMoney(rahkaran.balance_rial, unit)} · برگشتی: {formatMoney(rahkaran.returned_rial, unit)}
          </div>
        </div>

        <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-4">
          <div className="text-xs text-[#8ea5af]">پرونده‌های وصول فعال</div>
          <div className="text-lg font-bold text-[#e7f3f3] mt-1">{toFaDigits(cSummary.active_cases || 0)}</div>
          <div className="text-[11px] text-[#8ea5af] mt-1">کل پرونده‌ها: {toFaDigits(cSummary.total_cases || 0)}</div>
        </div>

        <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-4">
          <div className="text-xs text-[#8ea5af]">منتظر بررسی مالی</div>
          <div className="text-lg font-bold text-purple-300 mt-1">
            {toFaDigits(cSummary.pending_finance_review || 0)}
          </div>
          <div className="text-[11px] text-[#8ea5af] mt-1">حواله / چک تحویلی / مرجوعی</div>
        </div>

        <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-4">
          <div className="text-xs text-[#8ea5af]">کارهای معوق کارتابل</div>
          <div className="text-lg font-bold text-amber-300 mt-1">{toFaDigits(cSummary.overdue_tasks || 0)}</div>
          <div className="text-[11px] text-[#8ea5af] mt-1">کل پیگیری‌های ثبت‌شده: {toFaDigits(cSummary.total_actions || 0)}</div>
        </div>
      </div>

      {/* System Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-1 text-xs">
          <button
            type="button"
            onClick={() => {
              setSourceTab('karamad')
              setPage(1)
            }}
            className={`px-4 py-2 rounded-lg transition cursor-pointer ${
              sourceTab === 'karamad' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#a9bec6]'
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
            className={`px-4 py-2 rounded-lg transition cursor-pointer ${
              sourceTab === 'rahkaran' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#a9bec6]'
            }`}
          >
            مشتریان راهکاران
          </button>
        </div>
      </div>

      {/* Karamad Branches Strip */}
      {sourceTab === 'karamad' && (
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-2.5">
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
                className={`text-right rounded-xl border p-3.5 transition cursor-pointer ${
                  active
                    ? 'border-teal-400 bg-teal-500/15'
                    : 'border-[#1f3a4a] bg-[#0d1d2a] hover:border-[#294453]'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-sm text-[#e7f3f3]">{b.branch_name}</span>
                  <span className="text-[11px] text-[#8ea5af]">{toFaDigits(b.debtor_count)} بدهکار</span>
                </div>
                <div className="text-sm font-bold text-teal-300 mt-1.5">{formatMoney(b.debt_rial, unit)}</div>
                <div className="text-[11px] text-amber-300/90 mt-0.5">
                  سهم برگشتی: {formatMoney(b.returned_rial, unit)}
                </div>
              </button>
            )
          })}
        </div>
      )}

      {/* Filters */}
      <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3 text-xs">
        <input
          type="text"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setPage(1)
          }}
          placeholder="جستجوی نام، کد یا شناسه تفصیلی..."
          className="rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
        />

        {sourceTab === 'karamad' && (
          <select
            value={visitor}
            onChange={(e) => {
              setVisitor(e.target.value)
              setPage(1)
            }}
            className="rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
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
          className="rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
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
          className="rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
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
          className="rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
        >
          <option value="debt_desc">بیشترین بدهی</option>
          <option value="returned_desc">بیشترین چک برگشتی</option>
          <option value="debt_asc">کمترین بدهی</option>
          <option value="name_asc">حروف الفبا</option>
        </select>

        <label className="flex items-center gap-2 rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#a9bec6] cursor-pointer">
          <input
            type="checkbox"
            checked={hasReturnedCheque}
            onChange={(e) => {
              setHasReturnedCheque(e.target.checked)
              setPage(1)
            }}
            className="accent-teal-400"
          />
          <span>فقط دارای چک برگشتی</span>
        </label>
      </div>

      {/* Table */}
      <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] overflow-hidden">
        {tableError && (
          <div className="p-4 text-xs text-red-300 bg-red-500/10 border-b border-red-500/30">{tableError}</div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-right text-xs">
            <thead className="bg-[#112534] text-[#a9bec6] border-b border-[#1f3a4a]">
              <tr>
                <th className="px-4 py-3">مشتری / شناسه</th>
                {sourceTab === 'karamad' && <th className="px-4 py-3">ویزیتور</th>}
                <th className="px-4 py-3">کل مطالبات دفتر کل</th>
                <th className="px-4 py-3">سهم چک برگشتی</th>
                <th className="px-4 py-3">وضعیت پرونده</th>
                <th className="px-4 py-3">آخرین نتیجه ثبت‌شده</th>
                <th className="px-4 py-3">مسئول / اقدام بعدی</th>
                <th className="px-4 py-3 text-center">عملیات</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1f3a4a]">
              {tableLoading ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-[#8ea5af]">
                    در حال دریافت اطلاعات مشتریان...
                  </td>
                </tr>
              ) : (tableData?.items || []).length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-[#8ea5af]">
                    موردی با فیلترهای فعلی یافت نشد.
                  </td>
                </tr>
              ) : (
                tableData.items.map((row) => {
                  const st = STATUS_BADGE[row.workflow_status] || STATUS_BADGE.untracked
                  return (
                    <tr key={`${row.source_system}-${row.external_ref}`} className="hover:bg-[#112534]/60">
                      <td className="px-4 py-3">
                        <div className="font-bold text-[#e7f3f3]">{row.customer_name}</div>
                        <div className="text-[11px] text-[#8ea5af]">
                          کد: {toFaDigits(row.customer_code || '—')} · شناسه: {toFaDigits(row.external_ref)}
                        </div>
                      </td>
                      {sourceTab === 'karamad' && (
                        <td className="px-4 py-3 text-[#a9bec6]">{row.visitor_name || '—'}</td>
                      )}
                      <td className="px-4 py-3 font-bold text-teal-300">{formatMoney(row.debt_rial, unit)}</td>
                      <td className="px-4 py-3 text-amber-300">
                        {row.returned_cheque_rial > 0 ? formatMoney(row.returned_cheque_rial, unit) : '—'}
                      </td>
                      <td className="px-4 py-3">
                        <span className={`inline-block px-2 py-0.5 rounded-full border text-[11px] ${st.cls}`}>
                          {st.label}
                        </span>
                      </td>
                      <td className="px-4 py-3">
                        {(row.latest_outcomes || []).length === 0 ? (
                          <span className="text-[#8ea5af]">—</span>
                        ) : (
                          <div className="flex flex-wrap gap-1">
                            {row.latest_outcomes.map((o, idx) => (
                              <span
                                key={idx}
                                className="px-2 py-0.5 rounded bg-teal-500/10 border border-teal-500/25 text-teal-200 text-[11px]"
                              >
                                {o.custom_title ? `${o.outcome_label}: ${o.custom_title}` : o.outcome_label}
                              </span>
                            ))}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 text-[#a9bec6]">
                        <div>{row.assignee_name || 'تخصیص‌نیافته'}</div>
                        {row.next_action_at && (
                          <div className="text-[11px] text-[#8ea5af]">{formatIsoToJalali(row.next_action_at)}</div>
                        )}
                      </td>
                      <td className="px-4 py-3 text-center">
                        <button
                          type="button"
                          onClick={() => handleSelectCustomer(row)}
                          className="rounded-lg bg-teal-500/15 hover:bg-teal-500/25 border border-teal-500/40 px-3 py-1.5 text-teal-200 font-semibold cursor-pointer"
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
        <div className="flex items-center justify-between px-4 py-3 border-t border-[#1f3a4a] bg-[#0b1925] text-xs text-[#a9bec6]">
          <span>
            نمایش صفحه {toFaDigits(page)} از {toFaDigits(totalPages)} (کل: {toFaDigits(tableData?.total || 0)} مشتری)
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="rounded-lg border border-[#294453] px-3 py-1 disabled:opacity-40 cursor-pointer"
            >
              قبلی
            </button>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="rounded-lg border border-[#294453] px-3 py-1 disabled:opacity-40 cursor-pointer"
            >
              بعدی
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
