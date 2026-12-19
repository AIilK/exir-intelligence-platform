import React, { useCallback, useEffect, useState } from 'react'
import {
  CalendarClock,
  CheckSquare,
  Play,
  Plus,
  Power,
  RefreshCw,
  X,
} from 'lucide-react'
import {
  createRecurring,
  listRecurring,
  runRecurring,
  updateRecurring,
} from '../api'
import { formatJalali, formatNumberFa, toPersianDigits } from '../jalali'

const CADENCE_LABELS = {
  daily: 'روزانه',
  weekly: 'هفتگی',
  monthly_jalali: 'ماهانه (شمسی)',
}

const PRIORITY_LABELS = {
  critical: 'بحرانی',
  high: 'بالا',
  medium: 'متوسط',
  low: 'پایین',
}

export default function RecurringView({
  departments = [],
  users = [],
  currentUser,
  onSelectItem,
  onRefresh,
  onToast,
}) {
  const [templates, setTemplates] = useState([])
  const [loading, setLoading] = useState(true)
  const [runningId, setRunningId] = useState(null)
  const [togglingId, setTogglingId] = useState(null)
  const [showModal, setShowModal] = useState(false)

  const [form, setForm] = useState({
    department_id: departments[0]?.id || '',
    title: '',
    description: '',
    item_type: 'task',
    priority: 'high',
    assignee_id: '',
    cadence: 'monthly_jalali',
    day_of_month: 25,
    sla_hours: 48,
    next_run_jalali: '',
    checklist_text: '',
  })

  useEffect(() => {
    if (!form.department_id && departments.length > 0) {
      setForm((prev) => ({ ...prev, department_id: departments[0].id }))
    }
  }, [departments, form.department_id])

  const loadTemplates = useCallback(async () => {
    setLoading(true)
    try {
      const res = await listRecurring()
      setTemplates(Array.isArray(res) ? res : res?.templates || [])
    } catch (err) {
      onToast?.(err.message || 'خطا در دریافت الگوهای تکرارشونده', 'error')
    } finally {
      setLoading(false)
    }
  }, [onToast])

  useEffect(() => {
    loadTemplates()
  }, [loadTemplates])

  const handleToggleActive = async (tpl) => {
    setTogglingId(tpl.id)
    try {
      const nextActive = tpl.is_active ? 0 : 1
      await updateRecurring(tpl.id, { is_active: nextActive })
      onToast?.(
        nextActive ? 'الگو فعال شد' : 'الگو غیرفعال شد',
        'info'
      )
      await loadTemplates()
    } catch (err) {
      onToast?.(err.message || 'خطا در تغییر وضعیت الگو', 'error')
    } finally {
      setTogglingId(null)
    }
  }

  const handleRunNow = async (tpl) => {
    setRunningId(tpl.id)
    try {
      const created = await runRecurring(tpl.id)
      const itemId = created?.id || created?.work_item?.id
      const itemKey = created?.key || created?.work_item?.key || ''
      onToast?.(`تسک دوره‌ای ${itemKey} با موفقیت ایجاد شد`, 'success')
      await loadTemplates()
      onRefresh?.()
      if (itemId) {
        onSelectItem?.(itemId)
      }
    } catch (err) {
      onToast?.(err.message || 'خطا در اجرای دستی الگو', 'error')
    } finally {
      setRunningId(null)
    }
  }

  const handleCreate = async (e) => {
    e.preventDefault()
    if (!form.title.trim() || !form.department_id) {
      onToast?.('عنوان و دپارتمان الزامی است', 'error')
      return
    }
    const checklist = form.checklist_text
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean)

    try {
      await createRecurring({
        department_id: Number(form.department_id),
        title: form.title.trim(),
        description: form.description.trim(),
        item_type: form.item_type,
        priority: form.priority,
        assignee_id: form.assignee_id ? Number(form.assignee_id) : null,
        cadence: form.cadence,
        day_of_month:
          form.cadence === 'monthly_jalali' ? Number(form.day_of_month) || 1 : null,
        sla_hours: Number(form.sla_hours) || 48,
        next_run_jalali: form.next_run_jalali.trim() || undefined,
        checklist_items: checklist,
      })
      onToast?.('الگوی تکرارشونده جدید ایجاد شد', 'success')
      setShowModal(false)
      setForm((prev) => ({
        ...prev,
        title: '',
        description: '',
        checklist_text: '',
      }))
      await loadTemplates()
    } catch (err) {
      onToast?.(err.message || 'خطا در ایجاد الگوی تکرارشونده', 'error')
    }
  }

  const canManage =
    !currentUser ||
    ['admin', 'executive', 'dept_manager', 'member'].includes(currentUser.role)

  return (
    <div className="space-y-5 max-w-[1400px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center"
            style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
          >
            <CalendarClock className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold">کارهای تکرارشونده و بستن حساب ماهانه (شمسی)</h1>
            <p className="text-xs" style={{ color: 'var(--text-soft)' }}>
              مدیریت چک‌لیست‌های دوره‌ای مالی، حقوق، انبار و اجرای دستی فوری
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={loadTemplates}
            disabled={loading}
            className="ops-btn ops-btn-secondary text-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            بروزرسانی
          </button>
          {canManage && (
            <button
              type="button"
              onClick={() => setShowModal(true)}
              className="ops-btn ops-btn-primary text-xs"
            >
              <Plus className="w-4 h-4" />
              الگوی جدید
            </button>
          )}
        </div>
      </div>

      {/* Templates Grid */}
      {loading && templates.length === 0 ? (
        <div className="ops-card p-10 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
          در حال بارگذاری الگوهای دوره‌ای...
        </div>
      ) : templates.length === 0 ? (
        <div className="ops-card p-10 text-center space-y-3">
          <div className="text-xs" style={{ color: 'var(--text-soft)' }}>
            هنوز الگوی تکرارشونده‌ای ثبت نشده است.
          </div>
          {canManage && (
            <button
              type="button"
              onClick={() => setShowModal(true)}
              className="ops-btn ops-btn-primary text-xs mx-auto"
            >
              <Plus className="w-4 h-4" />
              ایجاد اولین الگو
            </button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {templates.map((tpl) => {
            const dept = departments.find((d) => d.id === tpl.department_id)
            const assignee = users.find((u) => u.id === tpl.assignee_id)
            let checklist = []
            if (Array.isArray(tpl.checklist_items)) {
              checklist = tpl.checklist_items
            } else if (typeof tpl.checklist_json === 'string') {
              try {
                checklist = JSON.parse(tpl.checklist_json)
              } catch {
                checklist = []
              }
            }
            const isActive = Boolean(tpl.is_active)

            return (
              <div
                key={tpl.id}
                className="ops-card p-4 flex flex-col justify-between gap-3"
                style={{ opacity: isActive ? 1 : 0.72 }}
              >
                <div className="space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className="ops-badge"
                          style={{
                            backgroundColor: isActive ? 'var(--ok-soft)' : 'var(--bg-subtle)',
                            color: isActive ? 'var(--ok)' : 'var(--text-soft)',
                          }}
                        >
                          {isActive ? 'فعال' : 'غیرفعال'}
                        </span>
                        <span
                          className="ops-badge"
                          style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
                        >
                          {CADENCE_LABELS[tpl.cadence] || tpl.cadence}
                          {tpl.cadence === 'monthly_jalali' && tpl.day_of_month
                            ? ` • روز ${toPersianDigits(tpl.day_of_month)}`
                            : ''}
                        </span>
                        <span
                          className="ops-badge"
                          style={{ backgroundColor: 'var(--bg-subtle)', color: 'var(--text-muted)' }}
                        >
                          {PRIORITY_LABELS[tpl.priority] || tpl.priority}
                        </span>
                      </div>
                      <h3 className="text-sm font-bold">{tpl.title}</h3>
                    </div>

                    <button
                      type="button"
                      disabled={togglingId === tpl.id}
                      onClick={() => handleToggleActive(tpl)}
                      className="ops-btn ops-btn-ghost p-1.5"
                      title={isActive ? 'غیرفعال کردن' : 'فعال کردن'}
                    >
                      <Power
                        className="w-4 h-4"
                        style={{ color: isActive ? 'var(--ok)' : 'var(--text-soft)' }}
                      />
                    </button>
                  </div>

                  {tpl.description && (
                    <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                      {tpl.description}
                    </p>
                  )}

                  {checklist.length > 0 && (
                    <div
                      className="rounded-lg p-2.5 space-y-1 border"
                      style={{
                        borderColor: 'var(--border-hairline)',
                        backgroundColor: 'var(--bg-canvas)',
                      }}
                    >
                      <div className="text-[11px] font-semibold flex items-center gap-1.5" style={{ color: 'var(--text-muted)' }}>
                        <CheckSquare className="w-3.5 h-3.5" />
                        چک‌لیست پیش‌فرض ({formatNumberFa(checklist.length)} مورد)
                      </div>
                      <ul className="space-y-0.5 text-[11px] pr-4 list-disc" style={{ color: 'var(--text-soft)' }}>
                        {checklist.slice(0, 4).map((c, i) => (
                          <li key={i}>{typeof c === 'string' ? c : c.title}</li>
                        ))}
                        {checklist.length > 4 && (
                          <li>و {formatNumberFa(checklist.length - 4)} مورد دیگر...</li>
                        )}
                      </ul>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-3 text-[11px]" style={{ color: 'var(--text-soft)' }}>
                    <span>دپارتمان: <strong style={{ color: 'var(--text-ink)' }}>{dept?.name_fa || '—'}</strong></span>
                    {assignee && (
                      <span>مسئول: <strong style={{ color: 'var(--text-ink)' }}>{assignee.full_name}</strong></span>
                    )}
                    <span>
                      اجرای بعدی:{' '}
                      <strong className="tabular-nums" style={{ color: 'var(--accent)' }}>
                        {tpl.next_run_jalali ? formatJalali(tpl.next_run_jalali, 'long') : '—'}
                      </strong>
                    </span>
                  </div>
                </div>

                <div
                  className="pt-3 border-t flex items-center justify-between gap-2"
                  style={{ borderColor: 'var(--border-hairline)' }}
                >
                  <span className="text-[11px] tabular-nums" style={{ color: 'var(--text-soft)' }}>
                    SLA پیش‌فرض: {formatNumberFa(tpl.sla_hours || 48)} ساعت
                  </span>
                  <button
                    type="button"
                    disabled={runningId === tpl.id}
                    onClick={() => handleRunNow(tpl)}
                    className="ops-btn ops-btn-primary text-xs"
                  >
                    <Play className="w-3.5 h-3.5" />
                    {runningId === tpl.id ? 'در حال اجرا...' : 'اجرای دستی اکنون'}
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* Create Modal */}
      {showModal && (
        <div className="ops-drawer-backdrop flex items-center justify-center p-4">
          <div
            className="ops-card w-full max-w-lg p-5 space-y-4 max-h-[90vh] overflow-y-auto"
            style={{ backgroundColor: 'var(--bg-surface)' }}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold">ایجاد الگوی کار تکرارشونده</h2>
              <button
                type="button"
                onClick={() => setShowModal(false)}
                className="ops-btn ops-btn-ghost p-1"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleCreate} className="space-y-3 text-xs">
              <div>
                <label className="block mb-1 font-medium">عنوان الگو *</label>
                <input
                  type="text"
                  required
                  value={form.title}
                  onChange={(e) => setForm({ ...form, title: e.target.value })}
                  placeholder="مثلاً: بستن حساب‌های ماهانه و مغایرت بانکی"
                  className="ops-input"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mb-1 font-medium">دپارتمان *</label>
                  <select
                    value={form.department_id}
                    onChange={(e) => setForm({ ...form, department_id: e.target.value })}
                    className="ops-input"
                  >
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name_fa}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block mb-1 font-medium">مسئول پیش‌فرض</label>
                  <select
                    value={form.assignee_id}
                    onChange={(e) => setForm({ ...form, assignee_id: e.target.value })}
                    className="ops-input"
                  >
                    <option value="">انتخاب نشده</option>
                    {users.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.full_name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="block mb-1 font-medium">دوره تکرار</label>
                  <select
                    value={form.cadence}
                    onChange={(e) => setForm({ ...form, cadence: e.target.value })}
                    className="ops-input"
                  >
                    <option value="monthly_jalali">ماهانه (شمسی)</option>
                    <option value="weekly">هفتگی</option>
                    <option value="daily">روزانه</option>
                  </select>
                </div>
                <div>
                  <label className="block mb-1 font-medium">روز ماه شمسی</label>
                  <input
                    type="number"
                    min={1}
                    max={31}
                    disabled={form.cadence !== 'monthly_jalali'}
                    value={form.day_of_month}
                    onChange={(e) => setForm({ ...form, day_of_month: e.target.value })}
                    className="ops-input tabular-nums"
                  />
                </div>
                <div>
                  <label className="block mb-1 font-medium">اولویت</label>
                  <select
                    value={form.priority}
                    onChange={(e) => setForm({ ...form, priority: e.target.value })}
                    className="ops-input"
                  >
                    <option value="critical">بحرانی</option>
                    <option value="high">بالا</option>
                    <option value="medium">متوسط</option>
                    <option value="low">پایین</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mb-1 font-medium">تاریخ اجرای بعدی (شمسی)</label>
                  <input
                    type="text"
                    value={form.next_run_jalali}
                    onChange={(e) => setForm({ ...form, next_run_jalali: e.target.value })}
                    placeholder="مثلاً 1405/09/25 (اختیاری)"
                    className="ops-input tabular-nums"
                    dir="ltr"
                  />
                </div>
                <div>
                  <label className="block mb-1 font-medium">مهلت SLA (ساعت)</label>
                  <input
                    type="number"
                    min={1}
                    value={form.sla_hours}
                    onChange={(e) => setForm({ ...form, sla_hours: e.target.value })}
                    className="ops-input tabular-nums"
                  />
                </div>
              </div>

              <div>
                <label className="block mb-1 font-medium">توضیحات</label>
                <textarea
                  rows={2}
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                  className="ops-input"
                />
              </div>

              <div>
                <label className="block mb-1 font-medium">آیتم‌های چک‌لیست (هر مورد در یک خط)</label>
                <textarea
                  rows={4}
                  value={form.checklist_text}
                  onChange={(e) => setForm({ ...form, checklist_text: e.target.value })}
                  placeholder={'بستن حساب‌های بانکی\nتطبیق فاکتورهای هیبرید\nارسال گزارش تراز آزمایشی'}
                  className="ops-input"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowModal(false)}
                  className="ops-btn ops-btn-secondary"
                >
                  انصراف
                </button>
                <button type="submit" className="ops-btn ops-btn-primary">
                  ذخیره الگو
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
