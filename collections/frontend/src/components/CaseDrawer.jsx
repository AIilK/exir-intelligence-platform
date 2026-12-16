import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import {
  addDaysIso,
  formatIsoToJalali,
  formatJalaliMonthLabel,
  formatMoney,
  toEnDigits,
  toFaDigits,
  todayIso,
} from '../jalali'
import JalaliDateInput from './JalaliDateInput'

const PRIORITY_BADGE = {
  critical: { label: 'اولویت فوری', cls: 'bg-red-500/20 text-red-200 border-red-500/50' },
  high: { label: 'اولویت بالا', cls: 'bg-amber-500/20 text-amber-200 border-amber-500/50' },
  medium: { label: 'اولویت متوسط', cls: 'bg-sky-500/20 text-sky-200 border-sky-500/50' },
  low: { label: 'اولویت پایین', cls: 'bg-slate-500/15 text-slate-300 border-slate-500/35' },
}

function buildMonthlyFromSlices(slices) {
  const UNMATCHED_LABEL = 'مانده اول دوره / غیرفاکتوری'
  const map = {}
  ;(slices || []).forEach((s) => {
    const amt = Number(s.amount_rial || 0)
    if (!amt) return
    const dStr = toEnDigits(s.date_jalali || '').trim()
    const m = dStr.match(/^(1[34]\d{2})[/.-](\d{1,2})/)
    const key = m ? `${m[1]}/${String(Number(m[2])).padStart(2, '0')}` : UNMATCHED_LABEL
    if (!map[key]) {
      map[key] = { month_key: key, invoice_rial: 0, returned_cheque_rial: 0, total_rial: 0, items: [] }
    }
    if (s.kind === 'returned_cheque') map[key].returned_cheque_rial += amt
    else map[key].invoice_rial += amt
    map[key].total_rial += amt
    map[key].items.push({ kind: s.kind || 'invoice', date_jalali: dStr || '—', amount_rial: amt })
  })
  return Object.values(map).sort((a, b) => {
    if (a.month_key === UNMATCHED_LABEL) return 1
    if (b.month_key === UNMATCHED_LABEL) return -1
    return a.month_key.localeCompare(b.month_key)
  })
}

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

const AUDIT_EVENT_LABELS = {
  case_created: 'باز شدن پرونده وصول',
  case_updated: 'ویرایش مشخصات پرونده',
  followup_logged: 'ثبت پیگیری وصول',
  followup_edited: 'ویرایش پیگیری وصول',
  followup_deleted: 'حذف پیگیری وصول',
  followup_restored: 'بازیابی پیگیری وصول',
  case_deleted: 'پاک کردن وضعیت پرونده',
  case_restored: 'بازیابی پرونده',
  promise_updated: 'به‌روزرسانی وضعیت تعهد پرداخت',
  task_updated: 'به‌روزرسانی کار کارتابل',
  finance_review_approved: 'تأیید مدیر مالی',
  finance_review_rejected: 'برگشت توسط مدیر مالی',
}

function OutcomeSelectorFields({
  outcomesCatalog,
  outcomeMap,
  selectedCodes,
  detailsByCode,
  onToggle,
  onUpdateField,
}) {
  return (
    <div className="space-y-4">
      <div>
        <div className="flex items-center justify-between mb-2.5">
          <label className="text-sm font-bold text-[#eef6f7]">
            انتخاب وضعیت / نتیجه پیگیری (امکان انتخاب چند مورد همزمان):
          </label>
          <span className="text-xs text-[#93acb6]">{toFaDigits(selectedCodes.length)} مورد انتخاب شده</span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {(outcomesCatalog || []).map((o) => {
            const checked = selectedCodes.includes(o.code)
            return (
              <button
                key={o.code}
                type="button"
                onClick={() => onToggle(o.code)}
                className={`text-right rounded-xl border px-4 py-3 text-sm transition cursor-pointer flex items-center justify-between gap-2 ${
                  checked
                    ? 'border-teal-400 bg-teal-500/15 text-teal-200 font-semibold'
                    : 'border-[#1f3a4a] bg-[#0d1d2a] text-[#b8cdd4] hover:border-[#2e5266]'
                }`}
              >
                <span>{o.label}</span>
                <span
                  className={`w-5 h-5 rounded flex items-center justify-center border text-xs ${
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

      {selectedCodes.length > 0 && (
        <div className="space-y-3">
          {selectedCodes.map((code) => {
            const defn = outcomeMap[code]
            if (!defn) return null
            const valMap = detailsByCode[code] || {}
            return (
              <div key={code} className="rounded-xl border border-teal-500/30 bg-[#0d1d2a] p-4 space-y-3">
                <div className="text-sm font-bold text-teal-300">{defn.label}</div>
                {(!defn.fields || defn.fields.length === 0) && (
                  <div className="text-xs text-[#93acb6]">فیلد اضافه‌ای تعریف نشده است.</div>
                )}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {(defn.fields || []).map((f) => (
                    <div key={f.key} className={f.type === 'textarea' ? 'sm:col-span-2' : ''}>
                      <label className="block text-xs text-[#b8cdd4] mb-1">
                        {f.label}
                        {f.required && <span className="text-red-400 mr-1">*</span>}
                      </label>
                      {f.type === 'select' ? (
                        <select
                          value={valMap[f.key] || (f.options?.[0] ?? '')}
                          onChange={(e) => onUpdateField(code, f.key, e.target.value)}
                          className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-sm text-[#eef6f7]"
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
                          onChange={(e) => onUpdateField(code, f.key, e.target.value)}
                          className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-sm text-[#eef6f7]"
                          placeholder={f.label}
                        />
                      ) : f.type === 'date' ? (
                        <JalaliDateInput
                          value={valMap[f.key] || ''}
                          required={Boolean(f.required)}
                          allowClear={!f.required}
                          onChange={(iso) => onUpdateField(code, f.key, iso)}
                        />
                      ) : (
                        <input
                          type={f.type === 'money' ? 'number' : 'text'}
                          required={Boolean(f.required)}
                          value={valMap[f.key] || ''}
                          onChange={(e) => onUpdateField(code, f.key, e.target.value)}
                          className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-sm text-[#eef6f7]"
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
    </div>
  )
}

function newIdempotencyKey() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  return `act-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export default function CaseDrawer({
  caseId,
  initialTab = 'log',
  syncInfo,
  customerSnapshot,
  unit,
  outcomesCatalog,
  currentUser,
  assignees,
  onClose,
  onUpdated,
}) {
  const [detail, setDetail] = useState(null)
  const [financialDetail, setFinancialDetail] = useState(customerSnapshot || null)
  const [financialLoading, setFinancialLoading] = useState(false)
  const [expandedMonth, setExpandedMonth] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [activeTab, setActiveTab] = useState(initialTab || 'log') // log | history | promises | audit

  // Case metadata edit
  const [workflowStatus, setWorkflowStatus] = useState('open')
  const [assigneeUsername, setAssigneeUsername] = useState('')
  const [assigneeName, setAssigneeName] = useState('')
  const [savingMeta, setSavingMeta] = useState(false)

  // Finance manager review
  const [reviewNote, setReviewNote] = useState('')
  const [reviewSubmitting, setReviewSubmitting] = useState(false)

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

  // Edit / clear / soft-delete states
  const [clearCaseOpen, setClearCaseOpen] = useState(false)
  const [clearCaseReason, setClearCaseReason] = useState('')
  const [deletingCase, setDeletingCase] = useState(false)

  const [editingActionId, setEditingActionId] = useState(null)
  const [editChannel, setEditChannel] = useState('call')
  const [editNote, setEditNote] = useState('')
  const [editStatusAfter, setEditStatusAfter] = useState('')
  const [editSelectedCodes, setEditSelectedCodes] = useState([])
  const [editDetailsByCode, setEditDetailsByCode] = useState({})
  const [editReason, setEditReason] = useState('')
  const [editSaving, setEditSaving] = useState(false)

  const [deletingActionId, setDeletingActionId] = useState(null)
  const [deleteActionReason, setDeleteActionReason] = useState('')
  const [deletingActionBusy, setDeletingActionBusy] = useState(false)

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
      setAssigneeUsername(data.case.assignee_username || '')
      setAssigneeName(data.case.assignee_name || '')
    } catch (err) {
      setError(err.message || 'خطا در دریافت پرونده')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (!caseId) return
    setActiveTab(initialTab || 'log')
    setExpandedMonth(null)
    loadCase()
    if (customerSnapshot) {
      setFinancialDetail(customerSnapshot)
    } else {
      setFinancialDetail(null)
      setFinancialLoading(true)
      api
        .caseFinancialDetail(caseId)
        .then((res) => setFinancialDetail(res))
        .catch(() => {})
        .finally(() => setFinancialLoading(false))
    }
  }, [caseId, initialTab, customerSnapshot])

  function toggleOutcome(code) {
    setSelectedCodes((prev) => (prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]))
  }

  function updateField(code, key, val) {
    setDetailsByCode((prev) => ({
      ...prev,
      [code]: { ...(prev[code] || {}), [key]: val },
    }))
  }

  function handleAssigneeChange(uname) {
    setAssigneeUsername(uname)
    const found = (assignees || []).find((a) => a.username === uname)
    setAssigneeName(found ? found.full_name : '')
  }

  async function handleSaveMeta(overrideUsername, overrideName) {
    if (!detail) return
    setSavingMeta(true)
    setError('')
    try {
      const targetUsername = overrideUsername !== undefined ? overrideUsername : assigneeUsername
      const targetName = overrideName !== undefined ? overrideName : assigneeName
      const updated = await api.patchCase(caseId, {
        version: detail.case.version,
        workflow_status: workflowStatus,
        assignee_username: targetUsername || null,
        assignee_name: targetName || null,
        reason: 'ویرایش مشخصات یا مسئول پرونده',
      })
      setDetail(updated)
      setAssigneeUsername(updated.case.assignee_username || '')
      setAssigneeName(updated.case.assignee_name || '')
      setFormMsg('مشخصات پرونده ذخیره شد.')
      onUpdated?.()
    } catch (err) {
      setError(err.message || 'خطا در به‌روزرسانی پرونده')
    } finally {
      setSavingMeta(false)
    }
  }

  async function handleFinanceReview(decision) {
    setReviewSubmitting(true)
    setError('')
    setFormMsg('')
    try {
      const updated = await api.financeReview(caseId, {
        decision,
        note: reviewNote.trim() || null,
      })
      setDetail(updated)
      setWorkflowStatus(updated.case.workflow_status)
      setReviewNote('')
      setFormMsg(
        decision === 'approve'
          ? 'پرونده توسط مدیر مالی تأیید و بسته شد.'
          : 'پرونده جهت پیگیری مجدد به کارشناس وصول برگردانده شد.',
      )
      onUpdated?.()
    } catch (err) {
      setError(err.message || 'خطا در ثبت تصمیم مدیر مالی')
    } finally {
      setReviewSubmitting(false)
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
      setAssigneeUsername(res.detail.case.assignee_username || '')
      setAssigneeName(res.detail.case.assignee_name || '')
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

  function startEditAction(action) {
    setError('')
    setFormMsg('')
    setDeletingActionId(null)
    setEditingActionId(action.id)
    setEditChannel(action.channel || 'call')
    setEditNote(action.note || '')
    setEditStatusAfter(action.workflow_status_after || '')
    const codes = []
    const dets = {}
    ;(action.outcomes || []).forEach((o) => {
      codes.push(o.outcome_code)
      const d = { ...(o.details || {}) }
      if (o.outcome_code === 'other') {
        if (o.custom_title) d.custom_title = o.custom_title
        if (o.custom_description) d.custom_description = o.custom_description
      }
      dets[o.outcome_code] = d
    })
    setEditSelectedCodes(codes)
    setEditDetailsByCode(dets)
    setEditReason('')
  }

  function toggleEditOutcome(code) {
    setEditSelectedCodes((prev) => (prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]))
  }

  function updateEditField(code, key, val) {
    setEditDetailsByCode((prev) => ({
      ...prev,
      [code]: { ...(prev[code] || {}), [key]: val },
    }))
  }

  async function handleSaveEditAction(e) {
    e.preventDefault()
    if (!editingActionId) return
    if (editSelectedCodes.length === 0) {
      setError('لطفاً حداقل یک نتیجه پیگیری را انتخاب کنید.')
      return
    }
    setEditSaving(true)
    setError('')
    setFormMsg('')
    try {
      const outcomes = editSelectedCodes.map((code) => {
        const raw = { ...(editDetailsByCode[code] || {}) }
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
      const updated = await api.editAction(editingActionId, {
        channel: editChannel,
        note: editNote.trim() || null,
        workflow_status_after: editStatusAfter || null,
        outcomes,
        reason: editReason.trim() || null,
      })
      setDetail(updated)
      setWorkflowStatus(updated.case.workflow_status)
      setEditingActionId(null)
      setFormMsg('پیگیری با موفقیت ویرایش شد.')
      onUpdated?.()
    } catch (err) {
      setError(err.message || 'خطا در ویرایش پیگیری')
    } finally {
      setEditSaving(false)
    }
  }

  async function handleConfirmDeleteAction(actionId) {
    setDeletingActionBusy(true)
    setError('')
    setFormMsg('')
    try {
      const updated = await api.deleteAction(actionId, deleteActionReason.trim() || null)
      setDetail(updated)
      setDeletingActionId(null)
      setDeleteActionReason('')
      setFormMsg('پیگیری حذف شد (در سوابق مدیر سیستم قابل بازیابی است).')
      onUpdated?.()
    } catch (err) {
      setError(err.message || 'خطا در حذف پیگیری')
    } finally {
      setDeletingActionBusy(false)
    }
  }

  async function handleConfirmClearCase() {
    setDeletingCase(true)
    setError('')
    try {
      await api.deleteCase(caseId, clearCaseReason.trim() || null)
      onUpdated?.()
      onClose?.()
    } catch (err) {
      setError(err.message || 'خطا در پاک کردن وضعیت پرونده')
    } finally {
      setDeletingCase(false)
    }
  }

  const c = detail?.case
  const badge = c ? STATUS_BADGE[c.workflow_status] || STATUS_BADGE.open : STATUS_BADGE.open
  const fin = financialDetail || {}
  const prioKey = fin.auto_priority || 'low'
  const prioBadge = PRIORITY_BADGE[prioKey] || PRIORITY_BADGE.low
  const monthlyRows = useMemo(() => {
    if (Array.isArray(fin.monthly_breakdown) && fin.monthly_breakdown.length > 0) return fin.monthly_breakdown
    return buildMonthlyFromSlices(fin.debt_by_date)
  }, [fin])
  const isLedgerMonthly = monthlyRows.some((m) => m.source === 'ledger')
  const canEditOrDelete = currentUser?.role === 'admin' || currentUser?.role === 'officer'
  const canFinanceReview =
    c &&
    c.workflow_status === 'pending_finance_review' &&
    (currentUser?.role === 'finance_manager' || currentUser?.role === 'admin')

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/70 backdrop-blur-xs" onClick={onClose}>
      <div
        className="w-full max-w-4xl h-full bg-[#081622] border-r border-[#1f3a4a] flex flex-col shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-[#1f3a4a] bg-[#0d1d2a] px-6 py-4">
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-xl font-bold text-[#eef6f7]">
                {c ? c.customer_name : 'در حال بارگذاری پرونده...'}
              </h2>
              {c && (
                <span className={`text-xs px-3 py-1 rounded-full border font-medium ${badge.cls}`}>{badge.label}</span>
              )}
              {fin.auto_priority && (
                <span
                  title={(fin.priority_reasons || []).join('، ')}
                  className={`text-xs px-3 py-1 rounded-full border font-bold ${prioBadge.cls}`}
                >
                  {prioBadge.label}
                </span>
              )}
              {c && (
                <span className="text-xs px-2.5 py-1 rounded-lg bg-[#162d3d] text-[#b8cdd4] border border-[#294453]">
                  {c.source_system === 'karamad' ? 'کارآمد (هیبرید)' : 'راهکاران'} · شناسه{' '}
                  {toFaDigits(c.external_ref)}
                </span>
              )}
            </div>
            {c && (
              <div className="text-sm text-[#93acb6] mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
                <span>
                  کد مشتری: {toFaDigits(c.customer_code || '—')} · شعبه: {c.branch_name || '—'} · ویزیتور:{' '}
                  {c.visitor_name || '—'}
                </span>
                {(fin.mobile || fin.tel) && (
                  <span className="flex items-center gap-2 text-teal-300 num-fa">
                    {fin.mobile && (
                      <a href={`tel:${fin.mobile}`} className="hover:underline font-semibold" dir="ltr">
                        📱 {toFaDigits(fin.mobile)}
                      </a>
                    )}
                    {fin.tel && (
                      <a href={`tel:${fin.tel}`} className="hover:underline text-[#b8cdd4]" dir="ltr">
                        ☎️ {toFaDigits(fin.tel)}
                      </a>
                    )}
                  </span>
                )}
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-[#294453] px-3.5 py-2 text-sm text-[#b8cdd4] hover:bg-[#162d3d] cursor-pointer"
          >
            بستن ✕
          </button>
        </div>

        {/* Financial & essential info banner */}
        {c && (
          <div className="grid grid-cols-2 md:grid-cols-5 gap-2.5 border-b border-[#1f3a4a] bg-[#0b1925] px-6 py-3">
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5">
              <div className="text-[11px] text-[#93acb6]">کل مطالبات (فقط‌خواندنی)</div>
              <div className="text-base font-bold text-teal-300 mt-0.5 num-fa">
                {formatMoney(c.last_debt_rial, unit)}
              </div>
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5">
              <div className="text-[11px] text-[#93acb6]">سهم چک برگشتی</div>
              <div className="text-base font-bold text-amber-300 mt-0.5 num-fa">
                {formatMoney(c.last_returned_rial, unit)}
              </div>
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5">
              <div className="text-[11px] text-[#93acb6]">قدیمی‌ترین بدهی</div>
              <div className="text-sm font-bold text-amber-200 mt-0.5 num-fa">
                {fin.oldest_unpaid_invoice_date_jalali ? toFaDigits(fin.oldest_unpaid_invoice_date_jalali) : '—'}
              </div>
              {fin.debt_age_days != null && (
                <div className="text-[11px] text-[#93acb6] num-fa">{toFaDigits(fin.debt_age_days)} روز پیش</div>
              )}
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5">
              <div className="text-[11px] text-[#93acb6]">آخرین فاکتور</div>
              <div className="text-sm font-bold text-[#eef6f7] mt-0.5 num-fa">
                {fin.last_invoice_date_jalali ? toFaDigits(fin.last_invoice_date_jalali) : '—'}
              </div>
            </div>
            <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3.5 py-2.5">
              <div className="text-[11px] text-[#93acb6]">آخرین پرداخت</div>
              <div className="text-sm font-bold text-[#eef6f7] mt-0.5 num-fa">
                {fin.last_payment_date_jalali ? toFaDigits(fin.last_payment_date_jalali) : '—'}
              </div>
            </div>
          </div>
        )}

        {/* Quick workflow bar (manual priority removed) */}
        {c && (
          <div className="flex flex-wrap items-center gap-3 border-b border-[#1f3a4a] px-6 py-3 bg-[#081622] text-sm">
            <label className="flex items-center gap-2 text-[#b8cdd4]">
              <span className="text-xs">وضعیت:</span>
              <select
                value={workflowStatus}
                onChange={(e) => setWorkflowStatus(e.target.value)}
                className="rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-1.5 text-sm text-[#eef6f7]"
              >
                <option value="open">باز</option>
                <option value="in_progress">در حال پیگیری</option>
                <option value="pending_finance_review">منتظر بررسی مالی</option>
                <option value="closed">بسته</option>
              </select>
            </label>

            <label className="flex items-center gap-2 text-[#b8cdd4]">
              <span className="text-xs">مسئول پیگیری:</span>
              <select
                value={assigneeUsername}
                onChange={(e) => handleAssigneeChange(e.target.value)}
                className="rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-1.5 text-sm text-[#eef6f7]"
              >
                <option value="">تخصیص‌نیافته</option>
                {(assignees || []).map((a) => (
                  <option key={a.username} value={a.username}>
                    {a.full_name} ({a.role_label})
                  </option>
                ))}
                {assigneeUsername && !(assignees || []).some((a) => a.username === assigneeUsername) && (
                  <option value={assigneeUsername}>{assigneeName || assigneeUsername}</option>
                )}
              </select>
            </label>

            {currentUser?.username && assigneeUsername !== currentUser.username && (
              <button
                type="button"
                disabled={savingMeta}
                onClick={() => handleSaveMeta(currentUser.username, currentUser.full_name)}
                className="rounded-xl border border-sky-500/40 bg-sky-500/10 hover:bg-sky-500/20 px-3 py-1.5 text-xs text-sky-200 cursor-pointer"
              >
                تخصیص به خودم
              </button>
            )}

            <button
              type="button"
              disabled={savingMeta}
              onClick={() => handleSaveMeta()}
              className="rounded-xl border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-3.5 py-1.5 text-xs font-semibold text-teal-200 cursor-pointer"
            >
              {savingMeta ? 'در حال ذخیره...' : 'ذخیره مشخصات'}
            </button>

            {canEditOrDelete && (
              <button
                type="button"
                onClick={() => setClearCaseOpen((v) => !v)}
                className="mr-auto rounded-xl border border-red-500/40 bg-red-500/10 hover:bg-red-500/20 px-3 py-1.5 text-xs font-semibold text-red-200 cursor-pointer"
              >
                پاک کردن وضعیت ✕
              </button>
            )}
          </div>
        )}

        {c && clearCaseOpen && canEditOrDelete && (
          <div className="border-b border-red-500/30 bg-red-500/10 px-6 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
            <span className="text-red-200">
              با پاک کردن وضعیت، پرونده به حالت «ثبت‌نشده» برمی‌گردد (برای مدیر سیستم قابل بازیابی است).
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={clearCaseReason}
                onChange={(e) => setClearCaseReason(e.target.value)}
                placeholder="علت پاک کردن (اختیاری)..."
                className="w-56 rounded-xl border border-red-400/40 bg-[#081622] px-3 py-1.5 text-xs text-[#eef6f7]"
              />
              <button
                type="button"
                disabled={deletingCase}
                onClick={handleConfirmClearCase}
                className="rounded-xl bg-red-500 hover:bg-red-400 text-[#052023] font-bold px-3 py-1.5 cursor-pointer"
              >
                {deletingCase ? 'در حال پاک کردن...' : 'تأیید و پاک کردن'}
              </button>
              <button
                type="button"
                onClick={() => {
                  setClearCaseOpen(false)
                  setClearCaseReason('')
                }}
                className="rounded-xl border border-[#294453] px-3 py-1.5 text-[#b8cdd4] cursor-pointer"
              >
                انصراف
              </button>
            </div>
          </div>
        )}

        {/* Finance Manager Review Panel */}
        {canFinanceReview && (
          <div className="border-b border-purple-500/30 bg-purple-500/10 px-6 py-3.5 flex flex-wrap items-center justify-between gap-3">
            <div className="text-sm text-purple-100">
              <strong className="text-purple-200">بررسی مدیر مالی:</strong> این پرونده در انتظار تأیید مالی است.
            </div>
            <div className="flex flex-wrap items-center gap-2 flex-1 justify-end">
              <input
                type="text"
                value={reviewNote}
                onChange={(e) => setReviewNote(e.target.value)}
                placeholder="یادداشت مدیر مالی (اختیاری)..."
                className="w-60 rounded-xl border border-purple-400/40 bg-[#081622] px-3 py-1.5 text-sm text-[#eef6f7]"
              />
              <button
                type="button"
                disabled={reviewSubmitting}
                onClick={() => handleFinanceReview('approve')}
                className="rounded-xl bg-emerald-500 hover:bg-emerald-400 text-[#052023] font-bold px-3.5 py-1.5 text-xs cursor-pointer"
              >
                تأیید و بستن پرونده ✓
              </button>
              <button
                type="button"
                disabled={reviewSubmitting}
                onClick={() => handleFinanceReview('reject')}
                className="rounded-xl border border-amber-400/50 bg-amber-500/15 hover:bg-amber-500/25 text-amber-200 font-semibold px-3.5 py-1.5 text-xs cursor-pointer"
              >
                برگشت به کارشناس وصول
              </button>
            </div>
          </div>
        )}

        {/* Drawer Tabs */}
        <div className="flex items-center gap-2 overflow-x-auto border-b border-[#1f3a4a] px-6 pt-2.5 bg-[#0a1824] text-sm">
          {[
            { id: 'log', label: 'ثبت پیگیری جدید +' },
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
              className={`px-4 py-2.5 rounded-t-xl border-b-2 transition cursor-pointer ${
                activeTab === t.id
                  ? 'border-teal-400 text-teal-300 bg-[#0d1d2a] font-bold'
                  : 'border-transparent text-[#93acb6] hover:text-[#eef6f7]'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {error && (
            <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
              {error}
            </div>
          )}
          {formMsg && (
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
              {formMsg}
            </div>
          )}

          {loading ? (
            <div className="text-center py-12 text-base text-[#93acb6]">در حال دریافت اطلاعات پرونده...</div>
          ) : (
            <>
              {(fin.priority_reasons || []).length > 0 && (
                <div className="rounded-xl border border-[#1f3a4a] bg-[#0b1925] px-4 py-2.5 flex flex-wrap items-center gap-2 text-xs">
                  <span className="text-[#93acb6]">دلایل اولویت خودکار:</span>
                  {fin.priority_reasons.map((r, idx) => (
                    <span key={idx} className={`px-2.5 py-0.5 rounded-full border ${prioBadge.cls}`}>
                      {r}
                    </span>
                  ))}
                </div>
              )}

              {activeTab === 'log' && (
                <form onSubmit={handleSubmitAction} className="space-y-5">
                  {currentUser && (
                    <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-4 py-2.5 text-sm text-[#b8cdd4] flex items-center justify-between">
                      <span>
                        ثبت پیگیری به‌نام:{' '}
                        <strong className="text-teal-300">{currentUser.full_name || currentUser.username}</strong>
                      </span>
                      <span className="text-xs text-[#93acb6]">{currentUser.role_label}</span>
                    </div>
                  )}

                  {/* Channel & status */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div>
                      <label className="block text-sm text-[#b8cdd4] mb-1.5">کانال ارتباطی</label>
                      <select
                        value={channel}
                        onChange={(e) => setChannel(e.target.value)}
                        className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3.5 py-2.5 text-sm text-[#eef6f7]"
                      >
                        {Object.entries(CHANNEL_LABELS).map(([k, v]) => (
                          <option key={k} value={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block text-sm text-[#b8cdd4] mb-1.5">
                        تغییر وضعیت پرونده پس از ثبت (اختیاری)
                      </label>
                      <select
                        value={statusAfter}
                        onChange={(e) => setStatusAfter(e.target.value)}
                        className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3.5 py-2.5 text-sm text-[#eef6f7]"
                      >
                        <option value="">تشخیص خودکار بر اساس نتیجه انتخاب‌شده</option>
                        <option value="open">باز</option>
                        <option value="in_progress">در حال پیگیری</option>
                        <option value="pending_finance_review">منتظر بررسی مالی</option>
                        <option value="closed">بسته</option>
                      </select>
                    </div>
                  </div>

                  {/* Multi-select outcomes + dynamic fields */}
                  <OutcomeSelectorFields
                    outcomesCatalog={outcomesCatalog}
                    outcomeMap={outcomeMap}
                    selectedCodes={selectedCodes}
                    detailsByCode={detailsByCode}
                    onToggle={toggleOutcome}
                    onUpdateField={updateField}
                  />

                  {/* General note */}
                  <div>
                    <label className="block text-sm text-[#b8cdd4] mb-1.5">توضیحات تکمیلی تماس / پیگیری</label>
                    <textarea
                      rows={2}
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="خلاصه مکالمه با مشتری یا نکات برای واحد مالی..."
                      className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-4 py-2.5 text-sm text-[#eef6f7]"
                    />
                  </div>

                  {/* Collapsible Promise & Next Task */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 space-y-3">
                      <label className="flex items-center gap-2.5 text-sm font-bold text-[#eef6f7] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={hasPromise}
                          onChange={(e) => setHasPromise(e.target.checked)}
                          className="accent-teal-400 w-4 h-4"
                        />
                        <span>ثبت تعهد / قول پرداخت</span>
                      </label>
                      {hasPromise && (
                        <div className="space-y-2.5 pt-1">
                          <select
                            value={promiseType}
                            onChange={(e) => setPromiseType(e.target.value)}
                            className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-sm"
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
                            className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-sm"
                          />
                          <div>
                            <span className="block text-xs text-[#93acb6] mb-1">تاریخ سررسید تعهد (شمسی):</span>
                            <JalaliDateInput
                              value={promiseDueDate}
                              allowClear={false}
                              onChange={(iso) => setPromiseDueDate(iso)}
                            />
                          </div>
                          <input
                            type="text"
                            value={promiseNote}
                            onChange={(e) => setPromiseNote(e.target.value)}
                            placeholder="یادداشت تعهد"
                            className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-sm"
                          />
                        </div>
                      )}
                    </div>

                    <div className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 space-y-3">
                      <label className="flex items-center gap-2.5 text-sm font-bold text-[#eef6f7] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={hasTask}
                          onChange={(e) => setHasTask(e.target.checked)}
                          className="accent-teal-400 w-4 h-4"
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
                            className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-sm"
                          />
                          <div>
                            <span className="block text-xs text-[#93acb6] mb-1">موعد انجام (شمسی):</span>
                            <JalaliDateInput
                              value={taskDueDate}
                              allowClear={false}
                              onChange={(iso) => setTaskDueDate(iso)}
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
                      className="rounded-xl bg-teal-500 hover:bg-teal-400 disabled:opacity-60 text-[#052023] font-bold px-7 py-3 text-base cursor-pointer"
                    >
                      {submitting ? 'در حال ثبت...' : 'ثبت پیگیری در سامانه وصول'}
                    </button>
                  </div>
                </form>
              )}

              {activeTab === 'history' && (
                <div className="space-y-3.5">
                  {(detail?.actions || []).length === 0 ? (
                    <div className="text-center py-10 text-sm text-[#93acb6]">
                      هنوز هیچ پیگیری برای این مشتری ثبت نشده است.
                    </div>
                  ) : (
                    detail.actions.map((a) => (
                      <div key={a.id} className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 space-y-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-bold text-[#eef6f7]">{a.created_by_name}</span>
                            <span className="px-2.5 py-0.5 rounded-lg bg-[#162d3d] text-xs text-[#b8cdd4]">
                              {CHANNEL_LABELS[a.channel] || a.channel}
                            </span>
                            {a.edited_at && (
                              <span className="px-2 py-0.5 rounded-lg bg-sky-500/15 border border-sky-500/30 text-[11px] text-sky-300">
                                ویرایش‌شده توسط {a.edited_by_name}
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-2">
                            <span className="text-xs text-[#93acb6]">{formatIsoToJalali(a.occurred_at, true)}</span>
                            {canEditOrDelete && editingActionId !== a.id && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => startEditAction(a)}
                                  className="rounded-lg border border-sky-500/40 bg-sky-500/10 hover:bg-sky-500/20 px-2.5 py-1 text-xs text-sky-200 cursor-pointer"
                                >
                                  ویرایش
                                </button>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setEditingActionId(null)
                                    setDeletingActionId(deletingActionId === a.id ? null : a.id)
                                    setDeleteActionReason('')
                                  }}
                                  className="rounded-lg border border-red-500/40 bg-red-500/10 hover:bg-red-500/20 px-2.5 py-1 text-xs text-red-200 cursor-pointer"
                                >
                                  حذف
                                </button>
                              </>
                            )}
                          </div>
                        </div>

                        {deletingActionId === a.id && canEditOrDelete && (
                          <div className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                            <span className="text-red-200">این پیگیری حذف و برای مدیر سیستم نگهداری شود؟</span>
                            <div className="flex flex-wrap items-center gap-2">
                              <input
                                type="text"
                                value={deleteActionReason}
                                onChange={(e) => setDeleteActionReason(e.target.value)}
                                placeholder="علت حذف (اختیاری)..."
                                className="w-48 rounded-lg border border-red-400/40 bg-[#081622] px-2.5 py-1 text-[#eef6f7]"
                              />
                              <button
                                type="button"
                                disabled={deletingActionBusy}
                                onClick={() => handleConfirmDeleteAction(a.id)}
                                className="rounded-lg bg-red-500 hover:bg-red-400 text-[#052023] font-bold px-3 py-1 cursor-pointer"
                              >
                                {deletingActionBusy ? '...' : 'تأیید حذف'}
                              </button>
                              <button
                                type="button"
                                onClick={() => setDeletingActionId(null)}
                                className="rounded-lg border border-[#294453] px-2.5 py-1 text-[#b8cdd4] cursor-pointer"
                              >
                                انصراف
                              </button>
                            </div>
                          </div>
                        )}

                        {editingActionId === a.id ? (
                          <form onSubmit={handleSaveEditAction} className="rounded-xl border border-sky-500/30 bg-[#081622] p-4 space-y-4">
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                              <div>
                                <label className="block text-xs text-[#b8cdd4] mb-1">کانال ارتباطی</label>
                                <select
                                  value={editChannel}
                                  onChange={(e) => setEditChannel(e.target.value)}
                                  className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#eef6f7]"
                                >
                                  {Object.entries(CHANNEL_LABELS).map(([k, v]) => (
                                    <option key={k} value={k}>
                                      {v}
                                    </option>
                                  ))}
                                </select>
                              </div>
                              <div>
                                <label className="block text-xs text-[#b8cdd4] mb-1">وضعیت پرونده</label>
                                <select
                                  value={editStatusAfter}
                                  onChange={(e) => setEditStatusAfter(e.target.value)}
                                  className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#eef6f7]"
                                >
                                  <option value="open">باز</option>
                                  <option value="in_progress">در حال پیگیری</option>
                                  <option value="pending_finance_review">منتظر بررسی مالی</option>
                                  <option value="closed">بسته</option>
                                </select>
                              </div>
                            </div>

                            <OutcomeSelectorFields
                              outcomesCatalog={outcomesCatalog}
                              outcomeMap={outcomeMap}
                              selectedCodes={editSelectedCodes}
                              detailsByCode={editDetailsByCode}
                              onToggle={toggleEditOutcome}
                              onUpdateField={updateEditField}
                            />

                            <div>
                              <label className="block text-xs text-[#b8cdd4] mb-1">توضیحات پیگیری</label>
                              <textarea
                                rows={2}
                                value={editNote}
                                onChange={(e) => setEditNote(e.target.value)}
                                className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#eef6f7]"
                              />
                            </div>

                            <div>
                              <label className="block text-xs text-[#b8cdd4] mb-1">علت ویرایش (اختیاری)</label>
                              <input
                                type="text"
                                value={editReason}
                                onChange={(e) => setEditReason(e.target.value)}
                                placeholder="مثلاً اصلاح مبلغ یا وضعیت اشتباه"
                                className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#eef6f7]"
                              />
                            </div>

                            <div className="flex items-center justify-end gap-2">
                              <button
                                type="button"
                                onClick={() => setEditingActionId(null)}
                                className="rounded-xl border border-[#294453] px-4 py-2 text-xs text-[#b8cdd4] cursor-pointer"
                              >
                                انصراف
                              </button>
                              <button
                                type="submit"
                                disabled={editSaving}
                                className="rounded-xl bg-teal-500 hover:bg-teal-400 text-[#052023] font-bold px-5 py-2 text-xs cursor-pointer"
                              >
                                {editSaving ? 'در حال ذخیره...' : 'ذخیره تغییرات'}
                              </button>
                            </div>
                          </form>
                        ) : (
                          <>
                            <div className="flex flex-wrap gap-2">
                              {(a.outcomes || []).map((o) => (
                                <div
                                  key={o.id}
                                  className="rounded-lg border border-teal-500/30 bg-teal-500/10 px-3 py-1.5 text-sm text-teal-200"
                                >
                                  <span className="font-semibold">{o.outcome_label}</span>
                                  {o.custom_title && <span className="mr-1.5 text-amber-200">— {o.custom_title}</span>}
                                  {o.custom_description && (
                                    <div className="text-xs text-[#b8cdd4] mt-0.5">{o.custom_description}</div>
                                  )}
                                  {o.details && Object.keys(o.details).length > 0 && (
                                    <div className="flex flex-wrap gap-2 mt-1.5 text-xs text-[#b8cdd4]">
                                      {Object.entries(o.details)
                                        .filter(([k, v]) => v && k !== 'custom_title' && k !== 'custom_description')
                                        .map(([k, v]) => {
                                          const strVal = String(v)
                                          const isIsoDate = k.endsWith('_date') || /^\d{4}-\d{2}-\d{2}$/.test(strVal)
                                          return (
                                            <span key={k} className="bg-[#081622] px-2 py-0.5 rounded num-fa">
                                              {k === 'amount_rial'
                                                ? formatMoney(v, unit)
                                                : isIsoDate
                                                ? formatIsoToJalali(strVal)
                                                : toFaDigits(strVal)}
                                            </span>
                                          )
                                        })}
                                    </div>
                                  )}
                                </div>
                              ))}
                            </div>
                            {a.note && <p className="text-sm text-[#eef6f7] bg-[#081622] rounded-lg p-3">{a.note}</p>}
                            {a.observed_debt_rial != null && (
                              <div className="text-xs text-[#93acb6] num-fa">
                                مانده مشاهده‌شده در زمان ثبت: {formatMoney(a.observed_debt_rial, unit)}
                              </div>
                            )}
                          </>
                        )}
                      </div>
                    ))
                  )}
                </div>
              )}

              {activeTab === 'promises' && (
                <div className="space-y-5">
                  <div>
                    <h3 className="text-sm font-bold text-[#eef6f7] mb-2.5">تعهدات پرداخت</h3>
                    {(detail?.promises || []).length === 0 ? (
                      <div className="text-sm text-[#93acb6]">تعهدی ثبت نشده است.</div>
                    ) : (
                      <div className="space-y-2.5">
                        {detail.promises.map((p) => (
                          <div
                            key={p.id}
                            className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 flex flex-wrap items-center justify-between gap-3 text-sm"
                          >
                            <div>
                              <div className="font-bold text-[#eef6f7] num-fa">
                                {PROMISE_TYPE_LABELS[p.promise_type] || p.promise_type} —{' '}
                                {formatMoney(p.amount_rial, unit)}
                              </div>
                              <div className="text-xs text-[#93acb6] mt-1">
                                سررسید: {formatIsoToJalali(p.due_date)} · وضعیت:{' '}
                                <span className="text-teal-300">
                                  {PROMISE_STATUS_LABELS[p.status] || p.status}
                                </span>
                                {p.note ? ` · ${p.note}` : ''}
                              </div>
                            </div>
                            {p.status === 'pending' && (
                              <div className="flex items-center gap-2 text-xs">
                                <button
                                  type="button"
                                  onClick={() => handlePromiseStatus(p.id, 'fulfilled', p.amount_rial)}
                                  className="px-3 py-1.5 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 cursor-pointer"
                                >
                                  محقق شد
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handlePromiseStatus(p.id, 'overdue')}
                                  className="px-3 py-1.5 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/30 cursor-pointer"
                                >
                                  معوق
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handlePromiseStatus(p.id, 'cancelled')}
                                  className="px-3 py-1.5 rounded-lg bg-red-500/20 text-red-300 border border-red-500/30 cursor-pointer"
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
                    <h3 className="text-sm font-bold text-[#eef6f7] mb-2.5">کارهای کارتابل</h3>
                    {(detail?.tasks || []).length === 0 ? (
                      <div className="text-sm text-[#93acb6]">کاری ثبت نشده است.</div>
                    ) : (
                      <div className="space-y-2.5">
                        {detail.tasks.map((t) => (
                          <div
                            key={t.id}
                            className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 flex items-center justify-between gap-3 text-sm"
                          >
                            <div>
                              <div className="font-bold text-[#eef6f7]">{t.title}</div>
                              <div className="text-xs text-[#93acb6] mt-1">
                                موعد: {formatIsoToJalali(t.due_date)} · مسئول: {t.assignee_name || '—'}
                              </div>
                            </div>
                            {t.status === 'open' ? (
                              <button
                                type="button"
                                onClick={() => handleTaskStatus(t.id, 'done')}
                                className="px-3.5 py-1.5 rounded-lg bg-teal-500/20 text-teal-200 border border-teal-500/30 text-xs cursor-pointer"
                              >
                                انجام شد ✓
                              </button>
                            ) : (
                              <span className="text-xs text-emerald-300">انجام شده</span>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {activeTab === 'audit' && (
                <div className="space-y-2.5">
                  {(detail?.audit_log || []).map((a) => (
                    <div
                      key={a.id}
                      className="rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-4 py-3 text-sm flex items-center justify-between gap-2"
                    >
                      <div>
                        <span className="font-bold text-[#eef6f7]">{a.actor_name}</span>
                        <span className="text-teal-300/90 mr-2 text-xs">
                          [{AUDIT_EVENT_LABELS[a.event_type] || a.event_type}]
                        </span>
                        <span className="text-[#b8cdd4] mr-2">{a.reason || ''}</span>
                      </div>
                      <span className="text-xs text-[#93acb6]">{formatIsoToJalali(a.created_at, true)}</span>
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
