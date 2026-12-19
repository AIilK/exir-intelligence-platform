import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { formatIsoToJalali, formatMoney, toFaDigits } from '../jalali'

const TABS = [
  { id: 'overdue', label: 'معوق' },
  { id: 'today', label: 'امروز' },
  { id: 'upcoming', label: 'آینده' },
  { id: 'pending_finance_review', label: 'منتظر بررسی مالی' },
  { id: 'promises', label: 'تعهدات پرداخت' },
]

export default function WorklistView({ unit, onOpenCase, refreshTrigger, initialJump = null, onTaskChanged }) {
  const [tab, setTab] = useState(initialJump?.tab || 'overdue')
  const [onlyMine, setOnlyMine] = useState(Boolean(initialJump?.onlyMine))
  const [data, setData] = useState(null)
  const [summaryRes, setSummaryRes] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!initialJump?.seq) return
    if (initialJump.tab) setTab(initialJump.tab)
    if (typeof initialJump.onlyMine === 'boolean') setOnlyMine(initialJump.onlyMine)
  }, [initialJump?.seq])

  async function load() {
    setLoading(true)
    setError('')
    try {
      const [res, sum] = await Promise.all([
        api.worklist(tab, onlyMine),
        api.receivablesSummary().catch(() => null),
      ])
      setData(res)
      if (sum) setSummaryRes(sum)
    } catch (err) {
      setError(err.message || 'خطا در دریافت کارتابل')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [tab, onlyMine, refreshTrigger])

  async function completeTask(taskId) {
    try {
      await api.patchTask(taskId, { status: 'done' })
      load()
      onTaskChanged?.()
    } catch (err) {
      setError(err.message)
    }
  }

  async function updatePromise(promiseId, status, amount) {
    try {
      await api.patchPromise(promiseId, {
        status,
        fulfilled_amount_rial: status === 'fulfilled' ? amount : undefined,
      })
      load()
    } catch (err) {
      setError(err.message)
    }
  }

  const counts = data?.counts || {}
  const items = data?.items || []
  const finance = summaryRes?.finance || {}
  const totals = finance.totals || {}
  const sync = summaryRes?.sync
  const karamad = finance.karamad || {}
  const rahkaran = finance.rahkaran || {}
  const karamadNet = totals.karamad_net_rial ?? (karamad.open_account_receivable_rial || 0)
  const karamadBalance = totals.karamad_balance_rial ?? (karamad.balance_rial || 0)
  const karamadReturned = totals.karamad_returned_rial ?? (karamad.returned_rial || 0)
  const karamadCredit = totals.karamad_credit_rial ?? (karamad.customer_credit_rial || 0)
  const rahkaranTotal =
    totals.rahkaran_total_rial ?? ((rahkaran.balance_rial || 0) + (rahkaran.returned_rial || 0))
  const rahkaranBalance = totals.rahkaran_balance_rial ?? (rahkaran.balance_rial || 0)
  const rahkaranReturned = totals.rahkaran_returned_rial ?? (rahkaran.returned_rial || 0)
  const grandTotal = totals.grand_total_rial ?? (karamadNet + rahkaranTotal)

  return (
    <div className="space-y-5">
      {/* Updated receivables summary strip */}
      {summaryRes?.finance && (
        <div className="ui-card rounded-2xl p-5 space-y-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <div className="font-bold text-[#eef6f7]">
              خلاصه مطالبات به‌روز (مبنای کارتابل · بدون اینترنتی و زنجیره‌ای)
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <span
                className={`px-2.5 py-0.5 rounded-full border text-xs ${
                  sync?.is_stale
                    ? 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                    : 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                }`}
              >
                {sync?.is_stale ? 'کش قدیمی' : 'زنده از مالی'}
              </span>
              {sync?.fetched_at && (
                <span className="text-xs text-[#93acb6]">
                  آخرین خواندن: {formatIsoToJalali(sync.fetched_at, true)}
                </span>
              )}
              <button
                type="button"
                onClick={load}
                className="rounded-xl border border-[#294453] bg-[#112534] hover:bg-[#162d3d] px-3 py-1.5 text-xs text-[#eef6f7] cursor-pointer"
              >
                به‌روزرسانی ارقام ↻
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3.5 text-sm">
            <div className="rounded-xl border border-[#1f3a4a] bg-[#081622] px-4 py-3">
              <div className="text-xs text-[#93acb6]">کل مطالبات خالص سازمان</div>
              <div className="text-xl font-bold text-emerald-300 mt-1 num-fa">{formatMoney(grandTotal, unit)}</div>
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#081622] px-4 py-3">
              <div className="text-xs text-[#93acb6]">خالص کارآمد (هیبرید)</div>
              <div className="text-xl font-bold text-teal-300 mt-1 num-fa">{formatMoney(karamadNet, unit)}</div>
              <div className="text-xs text-[#93acb6] mt-1 num-fa">
                مانده: {formatMoney(karamadBalance, unit)} · برگشتی داخل دفتر: {formatMoney(karamadReturned, unit)}
              </div>
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#081622] px-4 py-3">
              <div className="text-xs text-[#93acb6]">مطالبات باز راهکاران</div>
              <div className="text-xl font-bold text-sky-300 mt-1 num-fa">{formatMoney(rahkaranTotal, unit)}</div>
              <div className="text-xs text-[#93acb6] mt-1 num-fa">
                مانده: {formatMoney(rahkaranBalance, unit)} · برگشتی: {formatMoney(rahkaranReturned, unit)}
              </div>
            </div>
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`rounded-xl border px-4 py-2.5 text-sm transition cursor-pointer flex items-center gap-2 ${
                tab === t.id
                  ? 'border-teal-400 bg-teal-500/15 text-teal-200 font-bold'
                  : 'border-[#1f3a4a] bg-[#0d1d2a] text-[#b8cdd4]'
              }`}
            >
              <span>{t.label}</span>
              <span className="rounded-full bg-[#081622] px-2.5 py-0.5 text-xs num-fa">
                {toFaDigits(counts[t.id] || 0)}
              </span>
            </button>
          ))}
        </div>

        <label className="flex items-center gap-2 text-sm text-[#b8cdd4] cursor-pointer">
          <input
            type="checkbox"
            checked={onlyMine}
            onChange={(e) => setOnlyMine(e.target.checked)}
            className="accent-teal-400 w-4 h-4"
          />
          <span>فقط پرونده‌های من</span>
        </label>
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}

      <div className="ui-card rounded-2xl overflow-hidden">
        {loading ? (
          <div className="p-12 text-center text-sm text-[#93acb6]">در حال بارگذاری کارتابل...</div>
        ) : items.length === 0 ? (
          <div className="p-12 text-center text-sm text-[#93acb6]">موردی در این بخش وجود ندارد.</div>
        ) : tab === 'pending_finance_review' ? (
          <div className="divide-y divide-[#1f3a4a]">
            {items.map((c) => (
              <div key={c.id} className="p-5 flex flex-wrap items-center justify-between gap-3 text-sm">
                <div>
                  <div className="font-bold text-[#eef6f7] text-base">{c.customer_name}</div>
                  <div className="text-xs text-[#93acb6] mt-1 num-fa">
                    {c.branch_name || c.source_system} · مانده: {formatMoney(c.last_debt_rial, unit)} · مسئول:{' '}
                    {c.assignee_name || '—'}
                  </div>
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    {(c.latest_outcomes || []).map((o, i) => (
                      <span
                        key={i}
                        className="px-2.5 py-0.5 rounded-lg bg-purple-500/15 border border-purple-500/30 text-purple-200 text-xs"
                      >
                        {o.outcome_label}
                      </span>
                    ))}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => onOpenCase(c.id)}
                  className="rounded-xl bg-teal-500/15 border border-teal-500/40 px-4 py-2 text-xs text-teal-200 font-semibold cursor-pointer"
                >
                  باز کردن پرونده
                </button>
              </div>
            ))}
          </div>
        ) : tab === 'promises' ? (
          <div className="divide-y divide-[#1f3a4a]">
            {items.map((p) => (
              <div key={p.id} className="p-5 flex flex-wrap items-center justify-between gap-3 text-sm">
                <div>
                  <div className="font-bold text-[#eef6f7] text-base num-fa">
                    {p.customer_name} — {formatMoney(p.amount_rial, unit)}
                  </div>
                  <div className="text-xs text-[#93acb6] mt-1">
                    سررسید: {formatIsoToJalali(p.due_date)} · ثبت‌کننده: {p.created_by_name}
                    {p.note ? ` · ${p.note}` : ''}
                  </div>
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => updatePromise(p.id, 'fulfilled', p.amount_rial)}
                    className="rounded-xl bg-emerald-500/15 border border-emerald-500/30 px-3 py-1.5 text-emerald-300 cursor-pointer"
                  >
                    محقق شد
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenCase(p.case_id)}
                    className="rounded-xl bg-teal-500/15 border border-teal-500/40 px-3.5 py-1.5 text-teal-200 cursor-pointer"
                  >
                    پرونده
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="divide-y divide-[#1f3a4a]">
            {items.map((t) => (
              <div key={t.id} className="p-5 flex flex-wrap items-center justify-between gap-3 text-sm">
                <div>
                  <div className="font-bold text-[#eef6f7] text-base">{t.title}</div>
                  <div className="text-xs text-[#93acb6] mt-1 num-fa">
                    مشتری: <span className="text-[#eef6f7]">{t.customer_name}</span> · مانده:{' '}
                    {formatMoney(t.last_debt_rial, unit)} · موعد: {formatIsoToJalali(t.due_date)}
                  </div>
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => completeTask(t.id)}
                    className="rounded-xl bg-emerald-500/15 border border-emerald-500/30 px-3.5 py-2 text-emerald-300 cursor-pointer"
                  >
                    انجام شد ✓
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenCase(t.case_id)}
                    className="rounded-xl bg-teal-500/15 border border-teal-500/40 px-3.5 py-2 text-teal-200 cursor-pointer"
                  >
                    باز کردن پرونده
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
