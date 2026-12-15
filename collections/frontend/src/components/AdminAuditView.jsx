import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { formatIsoToJalali, formatMoney, toFaDigits } from '../jalali'

const EVENT_BADGES = {
  followup_edited: { label: 'ویرایش پیگیری', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40' },
  followup_deleted: { label: 'حذف پیگیری', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' },
  followup_restored: { label: 'بازیابی پیگیری', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
  case_deleted: { label: 'پاک کردن وضعیت پرونده', cls: 'bg-red-500/15 text-red-300 border-red-500/40' },
  case_restored: { label: 'بازیابی پرونده', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
}

function summarizeSnapshot(val) {
  if (!val) return null
  const parts = []
  if (val.customer_name) parts.push(`مشتری: ${val.customer_name}`)
  if (val.workflow_status_after || val.workflow_status) {
    parts.push(`وضعیت: ${val.workflow_status_after || val.workflow_status}`)
  }
  if (Array.isArray(val.outcomes) && val.outcomes.length > 0) {
    parts.push(`نتایج: ${val.outcomes.map((o) => o.outcome_label || o.outcome_code).join('، ')}`)
  }
  if (val.note) parts.push(`یادداشت: ${val.note}`)
  return parts.join(' · ')
}

export default function AdminAuditView({ unit, refreshTrigger, onRestored, onOpenCase }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [busyKey, setBusyKey] = useState('')

  async function loadHistory() {
    setLoading(true)
    setError('')
    try {
      const res = await api.adminAuditHistory(200)
      setData(res)
    } catch (err) {
      setError(err.message || 'خطا در دریافت تاریخچه ویرایش و حذف')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadHistory()
  }, [refreshTrigger])

  async function handleRestoreCase(caseId) {
    setBusyKey(`case-${caseId}`)
    setError('')
    setMsg('')
    try {
      await api.restoreCase(caseId)
      setMsg('پرونده و پیگیری‌های آن با موفقیت بازیابی شد.')
      await loadHistory()
      onRestored?.()
    } catch (err) {
      setError(err.message || 'خطا در بازیابی پرونده')
    } finally {
      setBusyKey('')
    }
  }

  async function handleRestoreAction(actionId) {
    setBusyKey(`act-${actionId}`)
    setError('')
    setMsg('')
    try {
      await api.restoreAction(actionId)
      setMsg('پیگیری حذف‌شده با موفقیت بازیابی شد.')
      await loadHistory()
      onRestored?.()
    } catch (err) {
      setError(err.message || 'خطا در بازیابی پیگیری')
    } finally {
      setBusyKey('')
    }
  }

  const deletedCases = data?.deleted_cases || []
  const deletedActions = data?.deleted_actions || []
  const events = data?.events || []

  return (
    <div className="space-y-6">
      <div className="ui-card rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-base font-bold text-[#eef6f7]">ردیابی ویرایش و حذف (ویژه مدیر سیستم)</h2>
          <p className="text-xs text-[#93acb6] mt-1">
            تمام ویرایش‌ها، حذف پیگیری‌ها و پاک کردن وضعیت پرونده‌ها در این بخش ذخیره می‌شوند، قابل بازیابی هستند و برای مدیر مالی نمایش داده نمی‌شوند.
          </p>
        </div>
        <button
          type="button"
          onClick={loadHistory}
          className="rounded-xl border border-[#294453] bg-[#0d1d2a] hover:bg-[#162d3d] px-4 py-2 text-xs text-[#b8cdd4] cursor-pointer"
        >
          بروزرسانی ↻
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}
      {msg && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
          {msg}
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="ui-card rounded-2xl p-4">
          <div className="text-xs text-[#93acb6]">پرونده‌های پاک‌شده (قابل بازیابی)</div>
          <div className="text-2xl font-extrabold text-red-300 mt-1 num-fa">
            {toFaDigits(deletedCases.length)} پرونده
          </div>
        </div>
        <div className="ui-card rounded-2xl p-4">
          <div className="text-xs text-[#93acb6]">پیگیری‌های حذف‌شده (قابل بازیابی)</div>
          <div className="text-2xl font-extrabold text-amber-300 mt-1 num-fa">
            {toFaDigits(deletedActions.length)} پیگیری
          </div>
        </div>
        <div className="ui-card rounded-2xl p-4">
          <div className="text-xs text-[#93acb6]">کل رویدادهای ثبت‌شده</div>
          <div className="text-2xl font-extrabold text-teal-300 mt-1 num-fa">
            {toFaDigits(events.length)} رویداد
          </div>
        </div>
      </div>

      {loading ? (
        <div className="ui-card rounded-2xl p-10 text-center text-sm text-[#93acb6]">
          در حال دریافت سوابق مدیر سیستم...
        </div>
      ) : (
        <>
          {deletedCases.length > 0 && (
            <div className="ui-card rounded-2xl overflow-hidden">
              <div className="px-5 py-3.5 border-b border-[#1f3a4a] bg-[#0b1925] text-sm font-bold text-red-200">
                پرونده‌های پاک‌شده ({toFaDigits(deletedCases.length)})
              </div>
              <div className="divide-y divide-[#1f3a4a]">
                {deletedCases.map((c) => (
                  <div key={c.id} className="p-4 flex flex-wrap items-center justify-between gap-3 text-sm">
                    <div className="space-y-1">
                      <div className="font-bold text-[#eef6f7]">
                        {c.customer_name}
                        {c.branch_name && (
                          <span className="mr-2 text-xs font-normal text-[#93acb6]">({c.branch_name})</span>
                        )}
                      </div>
                      <div className="text-xs text-[#93acb6] num-fa">
                        کد: {toFaDigits(c.customer_code || '—')} · بدهی زمان ثبت:{' '}
                        {formatMoney(c.last_debt_rial || 0, unit)} · حذف توسط:{' '}
                        <strong className="text-[#eef6f7]">{c.deleted_by_name || c.deleted_by_username}</strong> ·{' '}
                        {formatIsoToJalali(c.deleted_at, true)}
                      </div>
                      {c.delete_reason && (
                        <div className="text-xs text-amber-200">علت: {c.delete_reason}</div>
                      )}
                    </div>
                    <button
                      type="button"
                      disabled={busyKey === `case-${c.id}`}
                      onClick={() => handleRestoreCase(c.id)}
                      className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 px-3.5 py-2 text-xs font-semibold text-emerald-200 cursor-pointer"
                    >
                      {busyKey === `case-${c.id}` ? 'در حال بازیابی...' : 'بازیابی پرونده ↺'}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {deletedActions.length > 0 && (
            <div className="ui-card rounded-2xl overflow-hidden">
              <div className="px-5 py-3.5 border-b border-[#1f3a4a] bg-[#0b1925] text-sm font-bold text-amber-200">
                پیگیری‌های حذف‌شده ({toFaDigits(deletedActions.length)})
              </div>
              <div className="divide-y divide-[#1f3a4a]">
                {deletedActions.map((a) => (
                  <div key={a.id} className="p-4 flex flex-wrap items-center justify-between gap-3 text-sm">
                    <div className="space-y-1">
                      <div className="font-bold text-[#eef6f7]">
                        {a.customer_name}
                        {a.branch_name && (
                          <span className="mr-2 text-xs font-normal text-[#93acb6]">({a.branch_name})</span>
                        )}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {(a.outcomes || []).map((o, i) => (
                          <span
                            key={i}
                            className="text-xs px-2 py-0.5 rounded bg-[#112534] border border-[#294453] text-teal-200"
                          >
                            {o.outcome_label}
                            {o.custom_title ? `: ${o.custom_title}` : ''}
                          </span>
                        ))}
                      </div>
                      {a.note && <div className="text-xs text-[#b8cdd4]">یادداشت: {a.note}</div>}
                      <div className="text-xs text-[#93acb6] num-fa">
                        ثبت اولیه: {a.created_by_name} · حذف توسط:{' '}
                        <strong className="text-[#eef6f7]">{a.deleted_by_name || a.deleted_by_username}</strong> ·{' '}
                        {formatIsoToJalali(a.deleted_at, true)}
                        {a.delete_reason ? ` · علت: ${a.delete_reason}` : ''}
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={busyKey === `act-${a.id}`}
                      onClick={() => handleRestoreAction(a.id)}
                      className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 px-3.5 py-2 text-xs font-semibold text-emerald-200 cursor-pointer"
                    >
                      {busyKey === `act-${a.id}` ? 'در حال بازیابی...' : 'بازیابی پیگیری ↺'}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="ui-card rounded-2xl overflow-hidden">
            <div className="px-5 py-3.5 border-b border-[#1f3a4a] bg-[#0b1925] text-sm font-bold text-[#eef6f7]">
              گزارش کامل ویرایش‌ها و حذف‌ها ({toFaDigits(events.length)})
            </div>
            {events.length === 0 ? (
              <div className="p-8 text-center text-sm text-[#93acb6]">
                هنوز هیچ ویرایش یا حذفی ثبت نشده است.
              </div>
            ) : (
              <div className="divide-y divide-[#1f3a4a]">
                {events.map((ev) => {
                  const badge = EVENT_BADGES[ev.event_type] || {
                    label: ev.event_type,
                    cls: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
                  }
                  const oldTxt = summarizeSnapshot(ev.old_value)
                  const newTxt = summarizeSnapshot(ev.new_value)
                  return (
                    <div key={ev.id} className="p-4 space-y-2 text-sm">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className={`text-xs px-2.5 py-0.5 rounded-full border font-medium ${badge.cls}`}>
                            {badge.label}
                          </span>
                          <span className="font-bold text-[#eef6f7]">{ev.customer_name}</span>
                          {ev.branch_name && <span className="text-xs text-[#93acb6]">({ev.branch_name})</span>}
                        </div>
                        <div className="flex items-center gap-2.5 text-xs text-[#93acb6] num-fa">
                          <span>توسط: {ev.actor_name}</span>
                          <span>{formatIsoToJalali(ev.created_at, true)}</span>
                          {!ev.case_is_deleted && (
                            <button
                              type="button"
                              onClick={() => onOpenCase?.(ev.case_id)}
                              className="rounded-lg border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-2.5 py-1 text-teal-200 cursor-pointer"
                            >
                              مشاهده پرونده
                            </button>
                          )}
                        </div>
                      </div>
                      {ev.reason && <div className="text-xs text-amber-200">علت / شرح: {ev.reason}</div>}
                      {(oldTxt || newTxt) && (
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs">
                          {oldTxt && (
                            <div className="rounded-lg border border-[#1f3a4a] bg-[#081622] px-3 py-2 text-[#93acb6]">
                              <strong className="text-[#b8cdd4]">قبل:</strong> {oldTxt}
                            </div>
                          )}
                          {newTxt && (
                            <div className="rounded-lg border border-[#1f3a4a] bg-[#081622] px-3 py-2 text-teal-200/90">
                              <strong className="text-teal-300">بعد:</strong> {newTxt}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
