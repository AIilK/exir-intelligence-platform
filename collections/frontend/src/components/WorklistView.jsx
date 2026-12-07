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

export default function WorklistView({ unit, onOpenCase, refreshTrigger }) {
  const [tab, setTab] = useState('overdue')
  const [onlyMine, setOnlyMine] = useState(false)
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  async function load() {
    setLoading(true)
    setError('')
    try {
      const res = await api.worklist(tab, onlyMine)
      setData(res)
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

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`rounded-xl border px-3.5 py-2 text-xs transition cursor-pointer flex items-center gap-2 ${
                tab === t.id
                  ? 'border-teal-400 bg-teal-500/15 text-teal-200 font-bold'
                  : 'border-[#1f3a4a] bg-[#0d1d2a] text-[#a9bec6]'
              }`}
            >
              <span>{t.label}</span>
              <span className="rounded-full bg-[#081622] px-2 py-0.5 text-[11px]">{toFaDigits(counts[t.id] || 0)}</span>
            </button>
          ))}
        </div>

        <label className="flex items-center gap-2 text-xs text-[#a9bec6] cursor-pointer">
          <input
            type="checkbox"
            checked={onlyMine}
            onChange={(e) => setOnlyMine(e.target.checked)}
            className="accent-teal-400"
          />
          <span>فقط پرونده‌های من</span>
        </label>
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-2.5 text-xs text-red-300">
          {error}
        </div>
      )}

      <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] overflow-hidden">
        {loading ? (
          <div className="p-10 text-center text-xs text-[#8ea5af]">در حال بارگذاری کارتابل...</div>
        ) : items.length === 0 ? (
          <div className="p-10 text-center text-xs text-[#8ea5af]">موردی در این بخش وجود ندارد.</div>
        ) : tab === 'pending_finance_review' ? (
          <div className="divide-y divide-[#1f3a4a]">
            {items.map((c) => (
              <div key={c.id} className="p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div>
                  <div className="font-bold text-[#e7f3f3] text-sm">{c.customer_name}</div>
                  <div className="text-[#8ea5af] mt-0.5">
                    {c.branch_name || c.source_system} · مانده: {formatMoney(c.last_debt_rial, unit)} · مسئول:{' '}
                    {c.assignee_name || '—'}
                  </div>
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    {(c.latest_outcomes || []).map((o, i) => (
                      <span
                        key={i}
                        className="px-2 py-0.5 rounded bg-purple-500/15 border border-purple-500/30 text-purple-200"
                      >
                        {o.outcome_label}
                      </span>
                    ))}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => onOpenCase(c.id)}
                  className="rounded-lg bg-teal-500/15 border border-teal-500/40 px-3.5 py-1.5 text-teal-200 font-semibold cursor-pointer"
                >
                  باز کردن پرونده
                </button>
              </div>
            ))}
          </div>
        ) : tab === 'promises' ? (
          <div className="divide-y divide-[#1f3a4a]">
            {items.map((p) => (
              <div key={p.id} className="p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div>
                  <div className="font-bold text-[#e7f3f3] text-sm">
                    {p.customer_name} — {formatMoney(p.amount_rial, unit)}
                  </div>
                  <div className="text-[#8ea5af] mt-0.5">
                    سررسید: {formatIsoToJalali(p.due_date)} · ثبت‌کننده: {p.created_by_name}
                    {p.note ? ` · ${p.note}` : ''}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => updatePromise(p.id, 'fulfilled', p.amount_rial)}
                    className="rounded-lg bg-emerald-500/15 border border-emerald-500/30 px-2.5 py-1 text-emerald-300 cursor-pointer"
                  >
                    محقق شد
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenCase(p.case_id)}
                    className="rounded-lg bg-teal-500/15 border border-teal-500/40 px-3 py-1 text-teal-200 cursor-pointer"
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
              <div key={t.id} className="p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div>
                  <div className="font-bold text-[#e7f3f3] text-sm">{t.title}</div>
                  <div className="text-[#8ea5af] mt-0.5">
                    مشتری: <span className="text-[#e7f3f3]">{t.customer_name}</span> · مانده:{' '}
                    {formatMoney(t.last_debt_rial, unit)} · موعد: {formatIsoToJalali(t.due_date)}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => completeTask(t.id)}
                    className="rounded-lg bg-emerald-500/15 border border-emerald-500/30 px-3 py-1.5 text-emerald-300 cursor-pointer"
                  >
                    انجام شد ✓
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenCase(t.case_id)}
                    className="rounded-lg bg-teal-500/15 border border-teal-500/40 px-3 py-1.5 text-teal-200 cursor-pointer"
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
