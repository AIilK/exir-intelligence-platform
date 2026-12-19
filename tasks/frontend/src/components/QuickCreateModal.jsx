import React, { useState, useEffect, useMemo } from 'react'
import { X, Link2, AlertCircle, ArrowLeft, Lock, GitCommitHorizontal } from 'lucide-react'
import { createItem, listItems, listRoutingGraphs } from '../api'
import { jalaliToIso, toEnglishDigits } from '../jalali'
import JalaliDatePicker from './JalaliDatePicker'

const ITEM_TYPES = [
  { value: 'task', label: 'تسک عملیاتی' },
  { value: 'epic', label: 'اپیک (هدف کلان)' },
  { value: 'bug', label: 'مغایرت / خطا' },
  { value: 'request', label: 'درخواست بین‌واحدی' },
  { value: 'approval', label: 'نیازمند تاییدیه' },
  { value: 'subtask', label: 'زیرتسک' },
]

const PRIORITIES = [
  { value: 'critical', label: 'بحرانی' },
  { value: 'high', label: 'بالا' },
  { value: 'medium', label: 'متوسط' },
  { value: 'low', label: 'پایین' },
]

export default function QuickCreateModal({
  open,
  defaults = {},
  departments = [],
  users = [],
  currentUser = null,
  onClose,
  onCreated,
  onToast,
}) {
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [sourceDeptId, setSourceDeptId] = useState('')
  const [targetDeptId, setTargetDeptId] = useState('')
  const [itemType, setItemType] = useState('task')
  const [priority, setPriority] = useState('medium')
  const [parentId, setParentId] = useState('')
  const [dueDateJalali, setDueDateJalali] = useState('')
  const [slaHours, setSlaHours] = useState('')
  const [epics, setEpics] = useState([])
  const [routingGraphs, setRoutingGraphs] = useState([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    const defaultSource =
      defaults.source_department_id ||
      currentUser?.department_id ||
      departments[0]?.id ||
      ''
    const defaultTarget =
      defaults.department_id ||
      currentUser?.department_id ||
      departments[0]?.id ||
      ''

    setTitle(defaults.title || '')
    setDescription(defaults.description || '')
    setSourceDeptId(defaultSource ? String(defaultSource) : '')
    setTargetDeptId(defaultTarget ? String(defaultTarget) : '')
    setItemType(defaults.item_type || (defaults.parent_id ? 'subtask' : 'task'))
    setPriority(defaults.priority || 'medium')
    setParentId(defaults.parent_id ? String(defaults.parent_id) : '')
    setDueDateJalali(defaults.due_date_jalali || '')
    setSlaHours(defaults.sla_hours ? String(defaults.sla_hours) : '')
    setError('')

    listItems({ item_type: 'epic' })
      .then((res) => setEpics(Array.isArray(res) ? res : res?.items || []))
      .catch(() => setEpics([]))

    listRoutingGraphs()
      .then((res) => setRoutingGraphs(Array.isArray(res) ? res : res?.graphs || []))
      .catch(() => setRoutingGraphs([]))
  }, [open, defaults, departments, currentUser])

  const isAdminOrExec = ['admin', 'executive'].includes(currentUser?.role)

  const sourceDept = useMemo(
    () => departments.find((d) => Number(d.id) === Number(sourceDeptId)) || null,
    [departments, sourceDeptId],
  )
  const targetDept = useMemo(
    () => departments.find((d) => Number(d.id) === Number(targetDeptId)) || null,
    [departments, targetDeptId],
  )

  const canEditPriority = Boolean(
    isAdminOrExec ||
      (sourceDept?.manager_user_id &&
        Number(sourceDept.manager_user_id) === Number(currentUser?.id)),
  )

  const canEditDeadline = Boolean(
    isAdminOrExec ||
      (targetDept?.manager_user_id &&
        Number(targetDept.manager_user_id) === Number(currentUser?.id)),
  )

  const routePreview = useMemo(() => {
    const sId = Number(sourceDeptId) || null
    const tId = Number(targetDeptId) || null
    if (!tId) return []

    const exact = routingGraphs.find(
      (g) =>
        g.is_active !== 0 &&
        g.is_active !== false &&
        Number(g.source_department_id) === sId &&
        Number(g.target_department_id) === tId,
    )
    const fallback = routingGraphs.find(
      (g) =>
        g.is_active !== 0 &&
        g.is_active !== false &&
        (g.source_department_id === null || g.source_department_id === undefined) &&
        Number(g.target_department_id) === tId,
    )
    const matched = exact || fallback

    if (matched) {
      let nodes = matched.nodes
      if (!Array.isArray(nodes) && typeof matched.nodes_json === 'string') {
        try {
          nodes = JSON.parse(matched.nodes_json)
        } catch {
          nodes = []
        }
      }
      if (Array.isArray(nodes) && nodes.length > 0) {
        return nodes
          .filter((n) => n.enabled !== false)
          .map((n) => {
            const u = users.find((x) => Number(x.id) === Number(n.user_id))
            return {
              label: n.label_fa || n.label || n.title || u?.full_name || 'مرحله',
              person: u?.full_name || n.user_name || '',
              role: n.role_type || n.role || n.step_type || '',
            }
          })
      }
    }

    // Fallback visualization if graph not loaded yet
    const steps = [{ label: 'درخواست‌کننده', person: currentUser?.full_name || '' }]
    if (sourceDept && targetDept && sourceDept.id !== targetDept.id && sourceDept.manager_user_id) {
      const sm = users.find((u) => Number(u.id) === Number(sourceDept.manager_user_id))
      steps.push({ label: 'مدیر مبدا', person: sm?.full_name || '' })
    }
    if (targetDept?.manager_user_id) {
      const tm = users.find((u) => Number(u.id) === Number(targetDept.manager_user_id))
      steps.push({ label: 'مدیر مقصد', person: tm?.full_name || '' })
    }
    steps.push({ label: `انجام‌دهنده ${targetDept?.name_fa || ''}`, person: '' })
    return steps
  }, [routingGraphs, sourceDeptId, targetDeptId, sourceDept, targetDept, users, currentUser])

  if (!open) return null

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    if (!title.trim()) {
      setError('عنوان کار الزامی است.')
      return
    }
    if (!targetDeptId) {
      setError('انتخاب دپارتمان انجام‌دهنده الزامی است.')
      return
    }

    const cleanJalali =
      canEditDeadline && dueDateJalali ? toEnglishDigits(dueDateJalali).trim() : ''
    const dueIso = cleanJalali ? jalaliToIso(cleanJalali) : ''

    const payload = {
      title: title.trim(),
      description: description.trim(),
      department_id: Number(targetDeptId),
      ...(sourceDeptId ? { source_department_id: Number(sourceDeptId) } : {}),
      item_type: itemType,
      ...(canEditPriority ? { priority } : {}),
      ...(parentId ? { parent_id: Number(parentId) } : {}),
      ...(cleanJalali
        ? { due_date_jalali: cleanJalali, due_date_iso: dueIso || undefined }
        : {}),
      ...(slaHours ? { sla_hours: Number(slaHours) } : {}),
      ...(defaults.entity_type ? { entity_type: defaults.entity_type } : {}),
      ...(defaults.entity_id ? { entity_id: String(defaults.entity_id) } : {}),
      ...(defaults.entity_title ? { entity_title: defaults.entity_title } : {}),
      ...(defaults.entity_meta_json
        ? { entity_meta_json: defaults.entity_meta_json }
        : {}),
      ...(defaults.entity_url ? { entity_url: defaults.entity_url } : {}),
    }

    setSaving(true)
    try {
      const created = await createItem(payload)
      onToast?.(`کار ${created.key || ''} ثبت شد و وارد مسیر تایید گردید.`, 'success')
      onCreated?.(created)
      onClose()
    } catch (err) {
      setError(err.message || 'ثبت کار ناموفق بود')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="ops-drawer-backdrop flex items-center justify-center p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        className="w-full max-w-2xl ops-card shadow-[var(--shadow-md)] overflow-hidden"
        dir="rtl"
      >
        <div className="px-5 py-3.5 border-b border-[var(--border-hairline)] flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold text-[var(--text-ink)]">
              ثبت کار جدید
            </h2>
            <p className="text-[11px] text-[var(--text-soft)] mt-0.5">
              کار پس از ثبت، به‌صورت خودکار وارد مسیر تایید و ارجاع مدیران می‌شود
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="ops-btn ops-btn-ghost !p-1.5"
            aria-label="بستن"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form
          onSubmit={handleSubmit}
          className="p-5 space-y-4 max-h-[82vh] overflow-y-auto"
        >
          {defaults.entity_title && (
            <div className="flex items-center gap-2 rounded-lg bg-[var(--accent-soft)] border border-[var(--accent)]/25 px-3 py-2 text-xs text-[var(--accent)]">
              <Link2 className="w-4 h-4 shrink-0" />
              <span className="font-semibold">متصل به رکورد اکسیر:</span>
              <span className="truncate">{defaults.entity_title}</span>
            </div>
          )}

          {error && (
            <div className="flex items-center gap-2 rounded-lg bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div>
            <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
              عنوان کار *
            </label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="ops-input"
              placeholder="مثال: طراحی داشبورد تحلیل فروش فصلی یا پیگیری مغایرت فاکتور..."
              autoFocus
            />
          </div>

          {/* Source & Target Departments */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
                دپارتمان درخواست‌کننده (مبدا)
              </label>
              <select
                value={sourceDeptId}
                onChange={(e) => setSourceDeptId(e.target.value)}
                className="ops-input"
              >
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name_fa.includes(d.key) ? d.name_fa : `${d.name_fa} (${d.key})`}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
                دپارتمان انجام‌دهنده (مقصد) *
              </label>
              <select
                value={targetDeptId}
                onChange={(e) => setTargetDeptId(e.target.value)}
                className="ops-input"
              >
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name_fa.includes(d.key) ? d.name_fa : `${d.name_fa} (${d.key})`}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Live Automatic Manager Routing Path Preview */}
          {routePreview.length > 0 && (
            <div className="rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/70 px-3.5 py-2.5">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-muted)] mb-2">
                <GitCommitHorizontal className="w-3.5 h-3.5 text-[var(--accent)]" />
                <span>مسیر خودکار تایید و ارجاع</span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {routePreview.map((step, idx) => (
                  <React.Fragment key={`${step.label}-${idx}`}>
                    <span className="inline-flex items-center gap-1 rounded-lg bg-[var(--bg-surface)] border border-[var(--border-hairline)] px-2.5 py-1 text-[11px] text-[var(--text-ink)]">
                      <span className="font-semibold">{step.label}</span>
                      {step.person && !step.label.includes(step.person) && (
                        <span className="text-[var(--text-soft)]">({step.person})</span>
                      )}
                    </span>
                    {idx < routePreview.length - 1 && (
                      <ArrowLeft className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                    )}
                  </React.Fragment>
                ))}
              </div>
            </div>
          )}

          {/* Type & Parent Project */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
                نوع کار
              </label>
              <select
                value={itemType}
                onChange={(e) => setItemType(e.target.value)}
                className="ops-input"
              >
                {ITEM_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
                پروژه / سرفصل مرتبط
              </label>
              <select
                value={parentId}
                onChange={(e) => setParentId(e.target.value)}
                className="ops-input"
              >
                <option value="">بدون پروژه مرتبط</option>
                {epics.map((ep) => (
                  <option key={ep.id} value={ep.id}>
                    {ep.key} - {ep.title}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Role-Gated Priority & Deadline */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
                اولویت (سطح بحرانی)
              </label>
              {canEditPriority ? (
                <select
                  value={priority}
                  onChange={(e) => setPriority(e.target.value)}
                  className="ops-input"
                >
                  {PRIORITIES.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
              ) : (
                <div className="flex items-start gap-2 rounded-lg border border-dashed border-[var(--border-strong)] bg-[var(--bg-subtle)]/60 px-3 py-2 text-[11px] text-[var(--text-muted)] leading-relaxed">
                  <Lock className="w-3.5 h-3.5 text-[var(--text-soft)] shrink-0 mt-0.5" />
                  <span>تعیین سطح بحرانی/اولویت توسط مدیر بخش مبدا انجام می‌شود</span>
                </div>
              )}
            </div>

            <div>
              <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
                تاریخ سررسید (ددلاین)
              </label>
              {canEditDeadline ? (
                <JalaliDatePicker
                  value={dueDateJalali}
                  onChange={setDueDateJalali}
                />
              ) : (
                <div className="flex items-start gap-2 rounded-lg border border-dashed border-[var(--border-strong)] bg-[var(--bg-subtle)]/60 px-3 py-2 text-[11px] text-[var(--text-muted)] leading-relaxed">
                  <Lock className="w-3.5 h-3.5 text-[var(--text-soft)] shrink-0 mt-0.5" />
                  <span>تعیین ددلاین توسط مدیر بخش انجام‌دهنده پس از تایید انجام می‌شود</span>
                </div>
              )}
            </div>
          </div>

          {canEditDeadline && (
            <div className="sm:w-1/2 sm:pl-1.5">
              <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
                سقف زمان پاسخ SLA (ساعت)
              </label>
              <input
                type="number"
                min="1"
                value={slaHours}
                onChange={(e) => setSlaHours(e.target.value)}
                className="ops-input tabular-nums"
                placeholder="پیش‌فرض دپارتمان مقصد"
              />
            </div>
          )}

          <div>
            <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1">
              توضیحات
            </label>
            <textarea
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="ops-input"
              placeholder="شرح دقیق درخواست، فایل‌ها یا معیارهای تحویل..."
            />
          </div>

          <div className="pt-2 flex items-center justify-end gap-2 border-t border-[var(--border-hairline)]">
            <button
              type="button"
              onClick={onClose}
              className="ops-btn ops-btn-secondary"
            >
              انصراف
            </button>
            <button
              type="submit"
              disabled={saving}
              className="ops-btn ops-btn-primary"
            >
              {saving ? 'در حال ثبت...' : 'ثبت و ارسال به مسیر تایید'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
