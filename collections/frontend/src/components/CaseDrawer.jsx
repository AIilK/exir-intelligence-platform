import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { addDaysIso, formatIsoToJalali, formatMoney, toFaDigits, todayIso } from '../jalali'

const STATUS_BADGE = {
  open: { label: 'باز', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
  in_progress: { label: 'در حال پیگیری', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30' },
  pending_finance_review: { label: 'منتظر بررسی مالی', cls: 'bg-purple-500/15 text-purple-300 border-purple-500/30' },
  closed: { label: 'بسته', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' },
}

const CHANNEL_LABELS = {
  call: 'تماس تلفنی',
  whatsapp: 'واتساپ',
  in_person: 'حضوری',
  sms: 'پیامک',
  internal: 'پیگیری داخلی',
}

const PROMISE_TYPE_LABELS = {
  cash_transfer: 'واریز / حواله نقدی',
  cheque: 'تحویل چک',
  sayadi_registration: 'ثبت صیادی چک',
  return_settlement: 'تعیین تکلیف مرجوعی',
  other: 'سایر',
}

const PROMISE_STATUS_LABELS = {
  pending: 'در انتظار',
  fulfilled: 'محقق شد',
  partial: 'پرداخت جزئی',
  overdue: 'معوق',
  cancelled: 'لغو شد',
  renewed: 'تمدید شد',
}

function newIdempotencyKey() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  return `act-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export default function CaseDrawer({ caseId, syncInfo, unit, outcomesCatalog, onClose, onUpdated }) {
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [activeTab, setActiveTab] = useState('log') // log | history | promises | audit

  // Case metadata edit
  const [workflowStatus, setWorkflowStatus] = useState('open')
  const [priority, setPriority] = useState('normal')
  const [assigneeName, setAssigneeName] = useState('')
  const [savingMeta, setSavingMeta] = useState(false)

  // New follow-up form
  const [channel, setChannel] = useState('call')
  const [note, setNote] = useState('')
  const [selectedCodes, setSelectedCodes] = useState([])
  const [detailsByCode, setDetailsByCode] = useState({})
  const [statusAfter, setStatusAfter] = useState('')

  // Optional promise
  const [hasPromise, setHasPromise] = useState(false)
  const [promiseType, setPromiseType] = useState('cash_transfer')
  const [promiseAmountInput, setPromiseAmountInput] = useState('')
  const [promiseDueDate, setPromiseDueDate] = useState(addDaysIso(3))
  const [promiseNote, setPromiseNote] = useState('')

  // Optional next task
  const [hasTask, setHasTask] = useState(false)
  const [taskTitle, setTaskTitle] = useState('')
  const [taskDueDate, setTaskDueDate] = useState(addDaysIso(2))

  const [submitting, setSubmitting] = useState(false)
  const [formMsg, setFormMsg] = useState('')
  const [idempKey, setIdempKey] = useState(newIdempotencyKey)

  const outcomeMap = useMemo(() => {
    const m = {}
    ;(outcomesCatalog || []).forEach((o) => {
      m[o.code] = o
    })
    return m
  }, [outcomesCatalog])

  async function loadCase() {
    setLoading(true)
    setError('')
    try {
      const data = await api.getCase(caseId)
      setDetail(data)
      setWorkflowStatus(data.case.workflow_status)
      setPriority(data.case.priority)
      setAssigneeName(data.case.assignee_name || '')
    } catch (err) {
      setError(err.message || 'خطا در دریافت پرونده')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (caseId) loadCase()
  }, [caseId])

  function toggleOutcome(code) {
    setSelectedCodes((prev) => (prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]))
  }

  function updateField(code, key, val) {
    setDetailsByCode((prev) => ({
      ...prev,
      [code]: { ...(prev[code] || {}), [key]: val },
    }))
  }

  async function handleSaveMeta() {
    if (!detail) return
    setSavingMeta(true)
    setError('')
    try {
      const updated = await api.patchCase(caseId, {
        version: detail.case.version,
        workflow_status: workflowStatus,
        priority,
        assignee_name: assigneeName.trim() || null,
        reason: 'ویرایش دستی وضعیت یا مسئول پرونده',
      })
      setDetail(updated)
      onUpdated?.()
    } catch (err) {
      setError(err.message || 'خطا در به‌روزرسانی پرونده')
    } finally {
      setSavingMeta(false)
    }
  }

  async function handleSubmitAction(e) {
    e.preventDefault()
    if (selectedCodes.length === 0) {
      setError('لطفاً حداقل یک نتیجه پیگیری را انتخاب کنید.')
      return
    }
    setSubmitting(true)
    setError('')
    setFormMsg('')

    try {
      const outcomes = selectedCodes.map((code) => {
        const raw = { ...(detailsByCode[code] || {}) }
        // Convert amount_rial if user entered in Toman mode when unit === 'toman'? Keep explicit Rial input or convert cleanly:
        // All money fields in forms are labeled clearly in Rial or converted if needed. We keep numeric Rial input.
        if (raw.amount_rial !== undefined && raw.amount_rial !== '') {
          raw.amount_rial = Number(raw.amount_rial)
        }
        return {
          outcome_code: code,
          custom_title: code === 'other' ? raw.custom_title || '' : undefined,
          custom_description: code === 'other' ? raw.custom_description || '' : undefined,
          details: raw,
        }
      })

      const payload = {
        idempotency_key: idempKey,
        channel,
        note: note.trim() || null,
        workflow_status_after: statusAfter || null,
        observed_debt_rial: detail?.case?.last_debt_rial ?? null,
        observed_returned_rial: detail?.case?.last_returned_rial ?? null,
        observed_data_at: syncInfo?.fetched_at || detail?.case?.last_debt_at || null,
        outcomes,
        promise: hasPromise
          ? {
              promise_type: promiseType,
              amount_rial: Number(promiseAmountInput || 0) * (unit === 'toman' ? 10 : 1),
              due_date: promiseDueDate || todayIso(),
              note: promiseNote.trim() || null,
            }
          : null,
        next_task: hasTask
          ? {
              title: taskTitle.trim() || 'پیگیری مجدد پرونده',
              due_date: taskDueDate || addDaysIso(1),
            }
          : null,
      }

      const res = await api.createAction(caseId, payload)
      setDetail(res.detail)
      setWorkflowStatus(res.detail.case.workflow_status)
      setSelectedCodes([])
      setDetailsByCode({})
      setNote('')
      setStatusAfter('')
      setHasPromise(false)
      setPromiseAmountInput('')
      setPromiseNote('')
      setHasTask(false)
      setTaskTitle('')
      setIdempKey(newIdempotencyKey())
      setFormMsg('پیگیری با موفقیت در پایگاه مستقل وصول ثبت شد (مانده رسمی مالی تغییری نکرد).')
      setActiveTab('history')
      onUpdated?.()
    } catch (err) {
      setError(err.message || 'خطا در ثبت پیگیری')
    } finally {
      setSubmitting(false)
    }
  }

  async function handlePromiseStatus(promiseId, nextStatus, amountRial) {
    try {
      await api.patchPromise(promiseId, {
        status: nextStatus,
        fulfilled_amount_rial: nextStatus === 'fulfilled' ? amountRial : undefined,
      })
      await loadCase()
      onUpdated?.()
    } catch (err) {
      setError(err.message)
    }
  }

  async function handleTaskStatus(taskId, nextStatus) {
    try {
      await api.patchTask(taskId, { status: nextStatus })
      await loadCase()
      onUpdated?.()
    } catch (err) {
      setError(err.message)
    }
  }

  const c = detail?.case
  const badge = c ? STATUS_BADGE[c.workflow_status] || STATUS_BADGE.open : STATUS_BADGE.open

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/65 backdrop-blur-xs" onClick={onClose}>
      <div
        className="w-full max-w-4xl h-full bg-[#081622] border-r border-[#1f3a4a] flex flex-col shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-[#1f3a4a] bg-[#0d1d2a] px-6 py-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-bold text-[#e7f3f3]">
                {c ? c.customer_name : 'در حال بارگذاری پرونده...'}
              </h2>
              {c && (
                <span className={`text-xs px-2.5 py-0.5 rounded-full border ${badge.cls}`}>{badge.label}</span>
              )}
              {c && (
                <span className="text-xs px-2 py-0.5 rounded-md bg-[#162d3d] text-[#a9bec6] border border-[#294453]">
                  {c.source_system === 'karamad' ? 'کارآمد (هیبرید)' : 'راهکاران'} · شناسه{' '}
                  {toFaDigits(c.external_ref)}
                </span>
              )}
            </div>
            {c && (
              <p className="text-xs text-[#8ea5af] mt-1">
                کد مشتری: {toFaDigits(c.customer_code || '—')} · شعبه: {c.branch_name || '—'} · ویزیتور:{' '}
                {c.visitor_name || '—'}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-[#294453] px-3 py-1.5 text-xs text-[#a9bec6] hover:bg-[#162d3d] cursor-pointer"
          >
            بستن ✕
          </button>
        </div>

        {/* Financial banner */}
        {c && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 border-b border-[#1f3a4a] bg-[#0b1925] px-6 py-3">
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5">
              <div className="text-[11px] text-[#8ea5af]">کل مطالبات دفتر کل (فقط‌خواندنی از مالی)</div>
              <div className="text-base font-bold text-teal-300 mt-0.5">{formatMoney(c.last_debt_rial, unit)}</div>
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5">
              <div className="text-[11px] text-[#8ea5af]">سهم چک برگشتی (تفکیکی از بدهی کل)</div>
              <div className="text-base font-bold text-amber-300 mt-0.5">
                {formatMoney(c.last_returned_rial, unit)}
              </div>
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5 flex flex-col justify-between">
              <div className="text-[11px] text-[#8ea5af]">وضعیت داده مالی</div>
              <div className="flex items-center gap-2 mt-0.5">
                <span
                  className={`text-xs font-medium ${
                    syncInfo?.is_stale ? 'text-amber-300' : 'text-emerald-300'
                  }`}
                >
                  {syncInfo?.is_stale ? 'قدیمی (از کش)' : 'زنده از بک‌اند مالی'}
                </span>
                <span className="text-[11px] text-[#8ea5af]">
                  {formatIsoToJalali(syncInfo?.fetched_at || c.last_debt_at, true)}
                </span>
              </div>
            </div>
          </div>
        )}

        {/* Quick workflow bar */}
        {c && (
          <div className="flex flex-wrap items-center gap-3 border-b border-[#1f3a4a] px-6 py-2.5 bg-[#081622] text-xs">
            <label className="flex items-center gap-1.5 text-[#a9bec6]">
              <span>وضعیت پرونده:</span>
              <select
                value={workflowStatus}
                onChange={(e) => setWorkflowStatus(e.target.value)}
                className="rounded-lg border border-[#294453] bg-[#0d1d2a] px-2.5 py-1 text-xs text-[#e7f3f3]"
              >
                <option value="open">باز</option>
                <option value="in_progress">در حال پیگیری</option>
                <option value="pending_finance_review">منتظر بررسی مالی</option>
                <option value="closed">بسته</option>
              </select>
            </label>

            <label className="flex items-center gap-1.5 text-[#a9bec6]">
              <span>اولویت:</span>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                className="rounded-lg border border-[#294453] bg-[#0d1d2a] px-2.5 py-1 text-xs text-[#e7f3f3]"
              >
                <option value="critical">بحرانی</option>
                <option value="high">بالا</option>
                <option value="normal">عادی</option>
                <option value="low">پایین</option>
              </select>
            </label>

            <label className="flex items-center gap-1.5 text-[#a9bec6]">
              <span>مسئول پیگیری:</span>
              <input
                type="text"
                value={assigneeName}
                onChange={(e) => setAssigneeName(e.target.value)}
                placeholder="نام کارشناس"
                className="w-36 rounded-lg border border-[#294453] bg-[#0d1d2a] px-2.5 py-1 text-xs text-[#e7f3f3]"
              />
            </label>

            <button
              type="button"
              disabled={savingMeta}
              onClick={handleSaveMeta}
              className="rounded-lg border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-3 py-1 text-teal-200 cursor-pointer"
            >
              {savingMeta ? 'در حال ذخیره...' : 'ذخیره مشخصات پرونده'}
            </button>
          </div>
        )}

        {/* Drawer Tabs */}
        <div className="flex items-center gap-2 border-b border-[#1f3a4a] px-6 pt-2.5 bg-[#0a1824] text-xs">
          {[
            { id: 'log', label: 'ثبت پیگیری جدید' },
            { id: 'history', label: `تاریخچه پیگیری‌ها (${toFaDigits(detail?.actions?.length || 0)})` },
            {
              id: 'promises',
              label: `تعهدات و کارها (${toFaDigits((detail?.promises?.length || 0) + (detail?.tasks?.length || 0))})`,
            },
            { id: 'audit', label: 'لاگ تغییرات' },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`px-3.5 py-2 rounded-t-lg border-b-2 transition cursor-pointer ${
                activeTab === t.id
                  ? 'border-teal-400 text-teal-300 bg-[#0d1d2a] font-bold'
                  : 'border-transparent text-[#8ea5af] hover:text-[#e7f3f3]'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-6 space-y-4">
          {error && (
            <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-2.5 text-xs text-red-300">
              {error}
            </div>
          )}
          {formMsg && (
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-300">
              {formMsg}
            </div>
          )}

          {loading ? (
            <div className="text-center py-12 text-sm text-[#8ea5af]">در حال دریافت اطلاعات پرونده...</div>
          ) : (
            <>
              {activeTab === 'log' && (
                <form onSubmit={handleSubmitAction} className="space-y-5">
                  {/* Channel & status */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div>
                      <label className="block text-xs text-[#a9bec6] mb-1.5">کانال ارتباطی</label>
                      <select
                        value={channel}
                        onChange={(e) => setChannel(e.target.value)}
                        className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#e7f3f3]"
                      >
                        {Object.entries(CHANNEL_LABELS).map(([k, v]) => (
                          <option key={k} value={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs text-[#a9bec6] mb-1.5">
                        تغییر وضعیت پرونده پس از ثبت (اختیاری)
                      </label>
                      <select
                        value={statusAfter}
                        onChange={(e) => setStatusAfter(e.target.value)}
                        className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#e7f3f3]"
                      >
                        <option value="">تشخیص خودکار بر اساس نتیجه انتخاب‌شده</option>
                        <option value="open">باز</option>
                        <option value="in_progress">در حال پیگیری</option>
                        <option value="pending_finance_review">منتظر بررسی مالی</option>
                        <option value="closed">بسته</option>
                      </select>
                    </div>
                  </div>

                  {/* Multi-select outcomes */}
                  <div>
                    <div className="flex items-center justify-between mb-2">
                      <label className="text-xs font-bold text-[#e7f3f3]">
                        انتخاب وضعیت / نتیجه پیگیری (امکان انتخاب چند مورد همزمان):
                      </label>
                      <span className="text-[11px] text-[#8ea5af]">
                        {toFaDigits(selectedCodes.length)} مورد انتخاب شده
                      </span>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      {(outcomesCatalog || []).map((o) => {
                        const checked = selectedCodes.includes(o.code)
                        return (
                          <button
                            key={o.code}
                            type="button"
                            onClick={() => toggleOutcome(o.code)}
                            className={`text-right rounded-xl border px-3.5 py-2.5 text-xs transition cursor-pointer flex items-center justify-between gap-2 ${
                              checked
                                ? 'border-teal-400 bg-teal-500/15 text-teal-200 font-semibold'
                                : 'border-[#1f3a4a] bg-[#0d1d2a] text-[#a9bec6] hover:border-[#2e5266]'
                            }`}
                          >
                            <span>{o.label}</span>
                            <span
                              className={`w-4 h-4 rounded flex items-center justify-center border text-[10px] ${
                                checked ? 'border-teal-300 bg-teal-400 text-[#052023]' : 'border-[#294453]'
                              }`}
                            >
                              {checked ? '✓' : ''}
                            </span>
                          </button>
                        )
                      })}
                    </div>
                  </div>

                  {/* Dynamic fields for selected outcomes */}
                  {selectedCodes.length > 0 && (
                    <div className="space-y-3">
                      {selectedCodes.map((code) => {
                        const defn = outcomeMap[code]
                        if (!defn) return null
                        const valMap = detailsByCode[code] || {}
                        return (
                          <div
                            key={code}
                            className="rounded-xl border border-teal-500/30 bg-[#0d1d2a] p-4 space-y-3"
                          >
                            <div className="text-xs font-bold text-teal-300">{defn.label}</div>
                            {(!defn.fields || defn.fields.length === 0) && (
                              <div className="text-xs text-[#8ea5af]">فیلد اضافه‌ای تعریف نشده است.</div>
                            )}
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                              {(defn.fields || []).map((f) => (
                                <div key={f.key} className={f.type === 'textarea' ? 'sm:col-span-2' : ''}>
                                  <label className="block text-[11px] text-[#a9bec6] mb-1">
                                    {f.label}
                                    {f.required && <span className="text-red-400 mr-1">*</span>}
                                  </label>
                                  {f.type === 'select' ? (
                                    <select
                                      value={valMap[f.key] || (f.options?.[0] ?? '')}
                                      onChange={(e) => updateField(code, f.key, e.target.value)}
                                      className="w-full rounded-lg border border-[#294453] bg-[#081622] px-3 py-1.5 text-xs text-[#e7f3f3]"
                                    >
                                      {(f.options || []).map((opt) => (
                                        <option key={opt} value={opt}>
                                          {opt}
                                        </option>
                                      ))}
                                    </select>
                                  ) : f.type === 'textarea' ? (
                                    <textarea
                                      rows={2}
                                      required={Boolean(f.required)}
                                      value={valMap[f.key] || ''}
                                      onChange={(e) => updateField(code, f.key, e.target.value)}
                                      className="w-full rounded-lg border border-[#294453] bg-[#081622] px-3 py-1.5 text-xs text-[#e7f3f3]"
                                      placeholder={f.label}
                                    />
                                  ) : (
                                    <input
                                      type={f.type === 'date' ? 'date' : f.type === 'money' ? 'number' : 'text'}
                                      required={Boolean(f.required)}
                                      value={valMap[f.key] || ''}
                                      onChange={(e) => updateField(code, f.key, e.target.value)}
                                      className="w-full rounded-lg border border-[#294453] bg-[#081622] px-3 py-1.5 text-xs text-[#e7f3f3]"
                                      placeholder={f.type === 'money' ? 'مبلغ به ریال' : f.label}
                                    />
                                  )}
                                </div>
                              ))}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}

                  {/* General note */}
                  <div>
                    <label className="block text-xs text-[#a9bec6] mb-1.5">توضیحات تکمیلی تماس / پیگیری</label>
                    <textarea
                      rows={2}
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="خلاصه مکالمه با مشتری یا نکات برای واحد مالی..."
                      className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3.5 py-2 text-xs text-[#e7f3f3]"
                    />
                  </div>

                  {/* Collapsible Promise & Next Task */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-3.5 space-y-3">
                      <label className="flex items-center gap-2 text-xs font-bold text-[#e7f3f3] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={hasPromise}
                          onChange={(e) => setHasPromise(e.target.checked)}
                          className="accent-teal-400"
                        />
                        <span>ثبت تعهد / قول پرداخت</span>
                      </label>
                      {hasPromise && (
                        <div className="space-y-2.5 pt-1">
                          <select
                            value={promiseType}
                            onChange={(e) => setPromiseType(e.target.value)}
                            className="w-full rounded-lg border border-[#294453] bg-[#081622] px-2.5 py-1.5 text-xs"
                          >
                            {Object.entries(PROMISE_TYPE_LABELS).map(([k, v]) => (
                              <option key={k} value={k}>
                                {v}
                              </option>
                            ))}
                          </select>
                          <input
                            type="number"
                            min="0"
                            value={promiseAmountInput}
                            onChange={(e) => setPromiseAmountInput(e.target.value)}
                            placeholder={`مبلغ تعهد (${unit === 'toman' ? 'تومان' : 'ریال'})`}
                            className="w-full rounded-lg border border-[#294453] bg-[#081622] px-2.5 py-1.5 text-xs"
                          />
                          <div>
                            <span className="block text-[11px] text-[#8ea5af] mb-1">تاریخ سررسید تعهد:</span>
                            <input
                              type="date"
                              value={promiseDueDate}
                              onChange={(e) => setPromiseDueDate(e.target.value)}
                              className="w-full rounded-lg border border-[#294453] bg-[#081622] px-2.5 py-1.5 text-xs"
                            />
                          </div>
                          <input
                            type="text"
                            value={promiseNote}
                            onChange={(e) => setPromiseNote(e.target.value)}
                            placeholder="یادداشت تعهد"
                            className="w-full rounded-lg border border-[#294453] bg-[#081622] px-2.5 py-1.5 text-xs"
                          />
                        </div>
                      )}
                    </div>

                    <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-3.5 space-y-3">
                      <label className="flex items-center gap-2 text-xs font-bold text-[#e7f3f3] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={hasTask}
                          onChange={(e) => setHasTask(e.target.checked)}
                          className="accent-teal-400"
                        />
                        <span>ایجاد یادآور / کار بعدی در کارتابل</span>
                      </label>
                      {hasTask && (
                        <div className="space-y-2.5 pt-1">
                          <input
                            type="text"
                            value={taskTitle}
                            onChange={(e) => setTaskTitle(e.target.value)}
                            placeholder="مثلاً: پیگیری ثبت صیادی یا تماس مجدد"
                            className="w-full rounded-lg border border-[#294453] bg-[#081622] px-2.5 py-1.5 text-xs"
                          />
                          <div>
                            <span className="block text-[11px] text-[#8ea5af] mb-1">موعد انجام:</span>
                            <input
                              type="date"
                              value={taskDueDate}
                              onChange={(e) => setTaskDueDate(e.target.value)}
                              className="w-full rounded-lg border border-[#294453] bg-[#081622] px-2.5 py-1.5 text-xs"
                            />
                          </div>
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center justify-end gap-3 pt-2">
                    <button
                      type="submit"
                      disabled={submitting}
                      className="rounded-xl bg-teal-500 hover:bg-teal-400 disabled:opacity-60 text-[#052023] font-bold px-6 py-2.5 text-sm cursor-pointer"
                    >
                      {submitting ? 'در حال ثبت...' : 'ثبت پیگیری در سامانه وصول'}
                    </button>
                  </div>
                </form>
              )}

              {activeTab === 'history' && (
                <div className="space-y-3">
                  {(detail?.actions || []).length === 0 ? (
                    <div className="text-center py-10 text-xs text-[#8ea5af]">
                      هنوز هیچ پیگیری برای این مشتری ثبت نشده است.
                    </div>
                  ) : (
                    detail.actions.map((a) => (
                      <div key={a.id} className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 space-y-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <div className="flex items-center gap-2">
                            <span className="font-bold text-[#e7f3f3]">{a.created_by_name}</span>
                            <span className="px-2 py-0.5 rounded bg-[#162d3d] text-[#a9bec6]">
                              {CHANNEL_LABELS[a.channel] || a.channel}
                            </span>
                          </div>
                          <span className="text-[#8ea5af]">{formatIsoToJalali(a.occurred_at, true)}</span>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {(a.outcomes || []).map((o) => (
                            <div
                              key={o.id}
                              className="rounded-lg border border-teal-500/30 bg-teal-500/10 px-2.5 py-1 text-xs text-teal-200"
                            >
                              <span className="font-semibold">{o.outcome_label}</span>
                              {o.custom_title && <span className="mr-1 text-amber-200">— {o.custom_title}</span>}
                              {o.custom_description && (
                                <div className="text-[11px] text-[#a9bec6] mt-0.5">{o.custom_description}</div>
                              )}
                              {o.details && Object.keys(o.details).length > 0 && (
                                <div className="flex flex-wrap gap-2 mt-1 text-[11px] text-[#a9bec6]">
                                  {Object.entries(o.details)
                                    .filter(([k, v]) => v && k !== 'custom_title' && k !== 'custom_description')
                                    .map(([k, v]) => (
                                      <span key={k} className="bg-[#081622] px-1.5 py-0.5 rounded">
                                        {k === 'amount_rial' ? formatMoney(v, unit) : toFaDigits(String(v))}
                                      </span>
                                    ))}
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                        {a.note && <p className="text-xs text-[#e7f3f3] bg-[#081622] rounded-lg p-2.5">{a.note}</p>}
                        {a.observed_debt_rial != null && (
                          <div className="text-[11px] text-[#8ea5af]">
                            مانده مشاهده‌شده در زمان ثبت: {formatMoney(a.observed_debt_rial, unit)}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>
              )}

              {activeTab === 'promises' && (
                <div className="space-y-5">
                  <div>
                    <h3 className="text-xs font-bold text-[#e7f3f3] mb-2">تعهدات پرداخت</h3>
                    {(detail?.promises || []).length === 0 ? (
                      <div className="text-xs text-[#8ea5af]">تعهدی ثبت نشده است.</div>
                    ) : (
                      <div className="space-y-2">
                        {detail.promises.map((p) => (
                          <div
                            key={p.id}
                            className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs"
                          >
                            <div>
                              <div className="font-bold text-[#e7f3f3]">
                                {PROMISE_TYPE_LABELS[p.promise_type] || p.promise_type} —{' '}
                                {formatMoney(p.amount_rial, unit)}
                              </div>
                              <div className="text-[#8ea5af] mt-0.5">
                                سررسید: {formatIsoToJalali(p.due_date)} · وضعیت:{' '}
                                <span className="text-teal-300">
                                  {PROMISE_STATUS_LABELS[p.status] || p.status}
                                </span>
                                {p.note ? ` · ${p.note}` : ''}
                              </div>
                            </div>
                            {p.status === 'pending' && (
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() => handlePromiseStatus(p.id, 'fulfilled', p.amount_rial)}
                                  className="px-2.5 py-1 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 cursor-pointer"
                                >
                                  محقق شد
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handlePromiseStatus(p.id, 'overdue')}
                                  className="px-2.5 py-1 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/30 cursor-pointer"
                                >
                                  معوق
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handlePromiseStatus(p.id, 'cancelled')}
                                  className="px-2.5 py-1 rounded-lg bg-red-500/20 text-red-300 border border-red-500/30 cursor-pointer"
                                >
                                  لغو
                                </button>
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div>
                    <h3 className="text-xs font-bold text-[#e7f3f3] mb-2">کارهای کارتابل</h3>
                    {(detail?.tasks || []).length === 0 ? (
                      <div className="text-xs text-[#8ea5af]">کاری ثبت نشده است.</div>
                    ) : (
                      <div className="space-y-2">
                        {detail.tasks.map((t) => (
                          <div
                            key={t.id}
                            className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-3.5 flex items-center justify-between gap-3 text-xs"
                          >
                            <div>
                              <div className="font-bold text-[#e7f3f3]">{t.title}</div>
                              <div className="text-[#8ea5af] mt-0.5">
                                موعد: {formatIsoToJalali(t.due_date)} · مسئول: {t.assignee_name || '—'}
                              </div>
                            </div>
                            {t.status === 'open' ? (
                              <button
                                type="button"
                                onClick={() => handleTaskStatus(t.id, 'done')}
                                className="px-3 py-1 rounded-lg bg-teal-500/20 text-teal-200 border border-teal-500/30 cursor-pointer"
                              >
                                انجام شد ✓
                              </button>
                            ) : (
                              <span className="text-emerald-300">انجام شده</span>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {activeTab === 'audit' && (
                <div className="space-y-2">
                  {(detail?.audit_log || []).map((a) => (
                    <div
                      key={a.id}
                      className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5 text-xs flex items-center justify-between gap-2"
                    >
                      <div>
                        <span className="font-bold text-[#e7f3f3]">{a.actor_name}</span>
                        <span className="text-[#a9bec6] mr-2">{a.reason || a.event_type}</span>
                      </div>
                      <span className="text-[#8ea5af]">{formatIsoToJalali(a.created_at, true)}</span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
