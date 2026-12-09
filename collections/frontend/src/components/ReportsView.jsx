import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { formatMoney, toFaDigits } from '../jalali'

export default function ReportsView({ unit, refreshTrigger }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let alive = true
    setLoading(true)
    api
      .reports()
      .then((res) => {
        if (alive) setData(res)
      })
      .catch((err) => {
        if (alive) setError(err.message || 'خطا در دریافت گزارش‌ها')
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [refreshTrigger])

  if (loading) return <div className="text-center py-12 text-sm text-[#93acb6]">در حال تهیه گزارش‌ها...</div>
  if (error) {
    return (
      <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>
    )
  }

  const maxActions = Math.max(1, ...(data?.by_outcome || []).map((x) => x.action_count || 0))

  return (
    <div className="space-y-6">
      <div className="rounded-2xl border border-amber-500/30 bg-amber-500/10 px-5 py-3.5 text-sm text-amber-200">
        {data?.note}
      </div>

      {/* Outcome breakdown */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="ui-card rounded-2xl p-5 space-y-4">
          <h3 className="text-base font-bold text-[#eef6f7]">فراوانی نتایج پیگیری (۸ حالت + سایر + سفارشی)</h3>
          {(data?.by_outcome || []).length === 0 ? (
            <div className="text-sm text-[#93acb6]">هنوز نتیجه‌ای ثبت نشده است.</div>
          ) : (
            <div className="space-y-3.5">
              {data.by_outcome.map((item) => (
                <div key={item.outcome_code} className="space-y-1.5">
                  <div className="flex items-center justify-between text-sm">
                    <span className="text-[#eef6f7] font-medium">{item.outcome_label}</span>
                    <span className="text-xs text-[#93acb6] num-fa">
                      {toFaDigits(item.action_count)} ثبت · {toFaDigits(item.case_count)} پرونده (
                      {formatMoney(item.distinct_case_debt_rial, unit)})
                    </span>
                  </div>
                  <div className="h-2.5 rounded-full bg-[#081622] overflow-hidden">
                    <div
                      className="h-full bg-teal-400 rounded-full"
                      style={{ width: `${Math.round(((item.action_count || 0) / maxActions) * 100)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Status breakdown */}
        <div className="ui-card rounded-2xl p-5 space-y-4">
          <h3 className="text-base font-bold text-[#eef6f7]">توزیع وضعیت پرونده‌های وصول</h3>
          {(data?.by_status || []).length === 0 ? (
            <div className="text-sm text-[#93acb6]">پرونده‌ای ثبت نشده است.</div>
          ) : (
            <div className="space-y-2.5">
              {data.by_status.map((s) => (
                <div
                  key={s.workflow_status}
                  className="rounded-xl border border-[#1f3a4a] bg-[#081622] px-4 py-3 flex items-center justify-between text-sm"
                >
                  <span className="font-bold text-[#eef6f7]">{s.workflow_status_label}</span>
                  <div className="text-[#b8cdd4] num-fa">
                    {toFaDigits(s.case_count)} پرونده · {formatMoney(s.total_debt_rial, unit)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Officer performance */}
      <div className="ui-card rounded-2xl overflow-hidden">
        <div className="px-5 py-4 border-b border-[#1f3a4a]">
          <h3 className="text-base font-bold text-[#eef6f7]">گزارش عملکرد کارشناسان وصول</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-right text-sm">
            <thead className="bg-[#112534] text-[#b8cdd4] text-xs">
              <tr>
                <th className="px-4 py-3.5">کارشناس</th>
                <th className="px-4 py-3.5">مشتریان پیگیری‌شده</th>
                <th className="px-4 py-3.5">تعداد اقدامات</th>
                <th className="px-4 py-3.5">تعهدات ثبت‌شده</th>
                <th className="px-4 py-3.5">تعهدات محقق‌شده</th>
                <th className="px-4 py-3.5">تعهدات معوق</th>
                <th className="px-4 py-3.5">مبلغ تعهدات</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1f3a4a]">
              {(data?.by_officer || []).length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-sm text-[#93acb6]">
                    داده‌ای برای نمایش وجود ندارد.
                  </td>
                </tr>
              ) : (
                data.by_officer.map((o) => (
                  <tr key={o.username}>
                    <td className="px-4 py-3.5 font-bold text-[#eef6f7]">{o.full_name}</td>
                    <td className="px-4 py-3.5 num-fa">{toFaDigits(o.followed_cases)}</td>
                    <td className="px-4 py-3.5 num-fa">{toFaDigits(o.total_actions)}</td>
                    <td className="px-4 py-3.5 num-fa">{toFaDigits(o.total_promises)}</td>
                    <td className="px-4 py-3.5 text-emerald-300 num-fa">{toFaDigits(o.fulfilled_promises)}</td>
                    <td className="px-4 py-3.5 text-amber-300 num-fa">{toFaDigits(o.overdue_promises)}</td>
                    <td className="px-4 py-3.5 text-teal-300 num-fa">{formatMoney(o.promised_amount_rial, unit)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
