import React, { useCallback, useEffect, useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  GitBranch,
  Plus,
  Save,
  Settings2,
  Trash2,
} from 'lucide-react'
import {
  addWorkflowStatus,
  addWorkflowTransition,
  deleteWorkflowStatus,
  deleteWorkflowTransition,
  getWorkflow,
  updateDepartmentSla,
  updateWorkflowStatus,
} from '../api'
import { formatNumberFa } from '../jalali'

const CATEGORY_LABELS = {
  todo: 'صف انتظار',
  in_progress: 'در حال انجام',
  approval: 'در انتظار تایید',
  done: 'تکمیل‌شده',
}

const ROLE_LABELS = {
  '': 'همه نقش‌ها',
  admin: 'ادمین',
  executive: 'مدیرعامل / اجرایی',
  dept_manager: 'مدیر دپارتمان',
  member: 'کارشناس',
}

export default function WorkflowSettingsView({
  departments = [],
  activeDeptId,
  currentUser,
  onRefresh,
  onToast,
}) {
  const [selectedDeptId, setSelectedDeptId] = useState(
    activeDeptId || departments[0]?.id || ''
  )
  const [workflow, setWorkflow] = useState(null)
  const [slaHours, setSlaHours] = useState(48)
  const [loading, setLoading] = useState(false)
  const [savingSla, setSavingSla] = useState(false)

  const [newStatus, setNewStatus] = useState({
    name_fa: '',
    key: '',
    category: 'in_progress',
    color: '#0D6E6E',
    wip_limit: '',
  })

  const [newTrans, setNewTrans] = useState({
    from_status_id: '',
    to_status_id: '',
    name_fa: '',
    required_role: '',
    requires_approval: false,
    requires_comment: false,
  })

  useEffect(() => {
    if (!selectedDeptId && departments.length > 0) {
      setSelectedDeptId(departments[0].id)
    }
  }, [departments, selectedDeptId])

  const selectedDept = departments.find((d) => Number(d.id) === Number(selectedDeptId))

  useEffect(() => {
    if (selectedDept) {
      setSlaHours(selectedDept.sla_default_hours ?? 48)
    }
  }, [selectedDept])

  const loadWorkflow = useCallback(async () => {
    if (!selectedDeptId) return
    setLoading(true)
    try {
      const wf = await getWorkflow(selectedDeptId)
      setWorkflow(wf)
      const statuses = wf?.statuses || []
      if (statuses.length >= 2) {
        setNewTrans((prev) => ({
          ...prev,
          from_status_id: prev.from_status_id || statuses[0].id,
          to_status_id: prev.to_status_id || statuses[1].id,
        }))
      }
    } catch (err) {
      onToast?.(err.message || 'خطا در دریافت گردش کار', 'error')
    } finally {
      setLoading(false)
    }
  }, [selectedDeptId, onToast])

  useEffect(() => {
    loadWorkflow()
  }, [loadWorkflow])

  const canEdit =
    !currentUser || ['admin', 'executive', 'dept_manager'].includes(currentUser.role)

  const handleSaveSla = async () => {
    if (!selectedDeptId) return
    setSavingSla(true)
    try {
      await updateDepartmentSla(selectedDeptId, Number(slaHours) || 48)
      onToast?.('ساعت SLA پیش‌فرض دپارتمان ذخیره شد', 'success')
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در ذخیره SLA', 'error')
    } finally {
      setSavingSla(false)
    }
  }

  const handleAddStatus = async (e) => {
    e.preventDefault()
    if (!workflow?.id || !newStatus.name_fa.trim()) return
    const key =
      newStatus.key.trim() ||
      `st_${Date.now().toString(36)}`
    try {
      await addWorkflowStatus(workflow.id, {
        key,
        name_fa: newStatus.name_fa.trim(),
        category: newStatus.category,
        color: newStatus.color,
        wip_limit: newStatus.wip_limit ? Number(newStatus.wip_limit) : null,
        position: (workflow.statuses?.length || 0) + 1,
      })
      onToast?.('وضعیت جدید به گردش کار اضافه شد', 'success')
      setNewStatus({
        name_fa: '',
        key: '',
        category: 'in_progress',
        color: '#0D6E6E',
        wip_limit: '',
      })
      await loadWorkflow()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در افزودن وضعیت', 'error')
    }
  }

  const handleMoveStatus = async (idx, dir) => {
    const statuses = [...(workflow?.statuses || [])]
    const targetIdx = idx + dir
    if (targetIdx < 0 || targetIdx >= statuses.length) return
    const current = statuses[idx]
    const swapWith = statuses[targetIdx]
    try {
      await updateWorkflowStatus(current.id, { position: swapWith.position ?? targetIdx + 1 })
      await updateWorkflowStatus(swapWith.id, { position: current.position ?? idx + 1 })
      await loadWorkflow()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در جابه‌جایی وضعیت', 'error')
    }
  }

  const handleUpdateWip = async (st, wipVal) => {
    try {
      await updateWorkflowStatus(st.id, {
        wip_limit: wipVal === '' ? null : Number(wipVal),
      })
      onToast?.('محدودیت WIP بروزرسانی شد', 'success')
      await loadWorkflow()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در بروزرسانی WIP', 'error')
    }
  }

  const handleDeleteStatus = async (statusId) => {
    try {
      await deleteWorkflowStatus(statusId)
      onToast?.('وضعیت حذف شد', 'info')
      await loadWorkflow()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'امکان حذف وضعیت دارای تسک وجود ندارد', 'error')
    }
  }

  const handleAddTransition = async (e) => {
    e.preventDefault()
    if (!workflow?.id || !newTrans.from_status_id || !newTrans.to_status_id) return
    try {
      await addWorkflowTransition(workflow.id, {
        from_status_id: Number(newTrans.from_status_id),
        to_status_id: Number(newTrans.to_status_id),
        name_fa: newTrans.name_fa.trim() || 'انتقال مرحله',
        required_role: newTrans.required_role || null,
        requires_approval: newTrans.requires_approval ? 1 : 0,
        requires_comment: newTrans.requires_comment ? 1 : 0,
      })
      onToast?.('قانون انتقال جدید ثبت شد', 'success')
      setNewTrans((prev) => ({ ...prev, name_fa: '' }))
      await loadWorkflow()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در افزودن انتقال', 'error')
    }
  }

  const handleDeleteTransition = async (transId) => {
    try {
      await deleteWorkflowTransition(transId)
      onToast?.('قانون انتقال حذف شد', 'info')
      await loadWorkflow()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در حذف انتقال', 'error')
    }
  }

  const statuses = workflow?.statuses || []
  const transitions = workflow?.transitions || []

  return (
    <div className="space-y-5 max-w-[1400px] mx-auto">
      {/* Header + Department Selector */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center"
            style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
          >
            <Settings2 className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold">تنظیمات گردش کار و SLA دپارتمان‌ها</h1>
            <p className="text-xs" style={{ color: 'var(--text-soft)' }}>
              مدیریت ستون‌ها، محدودیت WIP، قوانین انتقال مرحله و مهلت SLA پیش‌فرض
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedDeptId}
            onChange={(e) => setSelectedDeptId(e.target.value)}
            className="ops-input w-56 text-xs font-medium"
          >
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name_fa.includes(d.key) ? d.name_fa : `${d.name_fa} (${d.key})`}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* SLA Setting Card */}
      <div className="ops-card p-4 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="text-sm font-bold">
            مهلت SLA پیش‌فرض برای دپارتمان {selectedDept?.name_fa || ''}
          </div>
          <div className="text-xs" style={{ color: 'var(--text-soft)' }}>
            کارهای جدید این دپارتمان در صورت نبود زمان‌بندی دستی، این مهلت را دریافت می‌کنند.
          </div>
        </div>
        <div className="flex items-center gap-2">
          <input
            type="number"
            min={1}
            max={720}
            value={slaHours}
            disabled={!canEdit}
            onChange={(e) => setSlaHours(e.target.value)}
            className="ops-input w-24 text-xs tabular-nums"
          />
          <span className="text-xs" style={{ color: 'var(--text-muted)' }}>ساعت</span>
          {canEdit && (
            <button
              type="button"
              disabled={savingSla}
              onClick={handleSaveSla}
              className="ops-btn ops-btn-primary text-xs"
            >
              <Save className="w-3.5 h-3.5" />
              ذخیره SLA
            </button>
          )}
        </div>
      </div>

      {loading && !workflow ? (
        <div className="ops-card p-10 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
          در حال بارگذاری گردش کار...
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Statuses */}
          <div className="ops-card p-5 lg:col-span-6 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold">مراحل / ستون‌های گردش کار</h2>
              <span className="text-xs tabular-nums" style={{ color: 'var(--text-soft)' }}>
                {formatNumberFa(statuses.length)} وضعیت
              </span>
            </div>

            <div className="space-y-2">
              {statuses.map((st, idx) => (
                <div
                  key={st.id}
                  className="p-2.5 rounded-lg border flex items-center justify-between gap-2 text-xs"
                  style={{ borderColor: 'var(--border-hairline)' }}
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className="w-3 h-3 rounded-full shrink-0"
                      style={{ backgroundColor: st.color || '#64748B' }}
                    />
                    <div className="min-w-0">
                      <div className="font-bold truncate">{st.name_fa}</div>
                      <div className="text-[11px]" style={{ color: 'var(--text-soft)' }}>
                        {CATEGORY_LABELS[st.category] || st.category} •{' '}
                        <span className="font-mono">{st.key}</span>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    <label className="text-[11px]" style={{ color: 'var(--text-soft)' }}>
                      WIP:
                    </label>
                    <input
                      type="number"
                      min={1}
                      defaultValue={st.wip_limit ?? ''}
                      disabled={!canEdit}
                      onBlur={(e) => {
                        const val = e.target.value
                        if (String(st.wip_limit ?? '') !== val) {
                          handleUpdateWip(st, val)
                        }
                      }}
                      placeholder="∞"
                      className="ops-input w-14 py-1 px-2 text-xs tabular-nums"
                    />
                    {canEdit && (
                      <>
                        <button
                          type="button"
                          disabled={idx === 0}
                          onClick={() => handleMoveStatus(idx, -1)}
                          className="ops-btn ops-btn-ghost p-1"
                          title="بالا"
                        >
                          <ArrowUp className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={idx === statuses.length - 1}
                          onClick={() => handleMoveStatus(idx, 1)}
                          className="ops-btn ops-btn-ghost p-1"
                          title="پایین"
                        >
                          <ArrowDown className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteStatus(st.id)}
                          className="ops-btn ops-btn-ghost p-1"
                          title="حذف وضعیت"
                        >
                          <Trash2 className="w-3.5 h-3.5" style={{ color: 'var(--danger)' }} />
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {canEdit && (
              <form
                onSubmit={handleAddStatus}
                className="pt-3 border-t space-y-2.5 text-xs"
                style={{ borderColor: 'var(--border-hairline)' }}
              >
                <div className="font-semibold">افزودن وضعیت جدید</div>
                <div className="grid grid-cols-2 gap-2">
                  <input
                    type="text"
                    required
                    value={newStatus.name_fa}
                    onChange={(e) => setNewStatus({ ...newStatus, name_fa: e.target.value })}
                    placeholder="نام فارسی وضعیت"
                    className="ops-input"
                  />
                  <select
                    value={newStatus.category}
                    onChange={(e) => setNewStatus({ ...newStatus, category: e.target.value })}
                    className="ops-input"
                  >
                    {Object.entries(CATEGORY_LABELS).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-center">
                  <input
                    type="text"
                    value={newStatus.key}
                    onChange={(e) => setNewStatus({ ...newStatus, key: e.target.value })}
                    placeholder="کلید (اختیاری)"
                    className="ops-input font-mono"
                    dir="ltr"
                  />
                  <input
                    type="number"
                    min={1}
                    value={newStatus.wip_limit}
                    onChange={(e) => setNewStatus({ ...newStatus, wip_limit: e.target.value })}
                    placeholder="حد WIP"
                    className="ops-input tabular-nums"
                  />
                  <div className="flex items-center gap-2">
                    <input
                      type="color"
                      value={newStatus.color}
                      onChange={(e) => setNewStatus({ ...newStatus, color: e.target.value })}
                      className="w-8 h-8 rounded border cursor-pointer"
                    />
                    <button type="submit" className="ops-btn ops-btn-primary flex-1 text-xs">
                      <Plus className="w-3.5 h-3.5" />
                      افزودن
                    </button>
                  </div>
                </div>
              </form>
            )}
          </div>

          {/* Transitions */}
          <div className="ops-card p-5 lg:col-span-6 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <GitBranch className="w-4 h-4" style={{ color: 'var(--accent)' }} />
                <h2 className="text-sm font-bold">قوانین انتقال بین مراحل</h2>
              </div>
              <span className="text-xs tabular-nums" style={{ color: 'var(--text-soft)' }}>
                {formatNumberFa(transitions.length)} قانون
              </span>
            </div>

            <div className="space-y-2 max-h-[380px] overflow-y-auto">
              {transitions.map((tr) => {
                const fromSt = statuses.find((s) => s.id === tr.from_status_id)
                const toSt = statuses.find((s) => s.id === tr.to_status_id)
                return (
                  <div
                    key={tr.id}
                    className="p-2.5 rounded-lg border flex items-center justify-between gap-2 text-xs"
                    style={{ borderColor: 'var(--border-hairline)' }}
                  >
                    <div className="space-y-1 min-w-0">
                      <div className="font-semibold flex items-center gap-1.5 flex-wrap">
                        <span>{fromSt?.name_fa || tr.from_status_id}</span>
                        <span style={{ color: 'var(--accent)' }}>←</span>
                        <span>{toSt?.name_fa || tr.to_status_id}</span>
                        {tr.name_fa && (
                          <span className="text-[11px]" style={{ color: 'var(--text-soft)' }}>
                            ({tr.name_fa})
                          </span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {tr.required_role && (
                          <span className="ops-badge" style={{ backgroundColor: 'var(--info-soft)', color: 'var(--info)' }}>
                            نقش: {ROLE_LABELS[tr.required_role] || tr.required_role}
                          </span>
                        )}
                        {Boolean(tr.requires_approval) && (
                          <span className="ops-badge" style={{ backgroundColor: 'var(--warn-soft)', color: 'var(--warn)' }}>
                            نیازمند تایید مدیر
                          </span>
                        )}
                        {Boolean(tr.requires_comment) && (
                          <span className="ops-badge" style={{ backgroundColor: 'var(--bg-subtle)', color: 'var(--text-muted)' }}>
                            نیازمند یادداشت
                          </span>
                        )}
                      </div>
                    </div>

                    {canEdit && (
                      <button
                        type="button"
                        onClick={() => handleDeleteTransition(tr.id)}
                        className="ops-btn ops-btn-ghost p-1 shrink-0"
                        title="حذف قانون"
                      >
                        <Trash2 className="w-3.5 h-3.5" style={{ color: 'var(--danger)' }} />
                      </button>
                    )}
                  </div>
                )
              })}
            </div>

            {canEdit && statuses.length >= 2 && (
              <form
                onSubmit={handleAddTransition}
                className="pt-3 border-t space-y-2.5 text-xs"
                style={{ borderColor: 'var(--border-hairline)' }}
              >
                <div className="font-semibold">افزودن قانون انتقال</div>
                <div className="grid grid-cols-2 gap-2">
                  <select
                    value={newTrans.from_status_id}
                    onChange={(e) => setNewTrans({ ...newTrans, from_status_id: e.target.value })}
                    className="ops-input"
                  >
                    {statuses.map((s) => (
                      <option key={s.id} value={s.id}>
                        از: {s.name_fa}
                      </option>
                    ))}
                  </select>
                  <select
                    value={newTrans.to_status_id}
                    onChange={(e) => setNewTrans({ ...newTrans, to_status_id: e.target.value })}
                    className="ops-input"
                  >
                    {statuses.map((s) => (
                      <option key={s.id} value={s.id}>
                        به: {s.name_fa}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <input
                    type="text"
                    value={newTrans.name_fa}
                    onChange={(e) => setNewTrans({ ...newTrans, name_fa: e.target.value })}
                    placeholder="عنوان انتقال (مثلاً: ارسال برای تایید)"
                    className="ops-input"
                  />
                  <select
                    value={newTrans.required_role}
                    onChange={(e) => setNewTrans({ ...newTrans, required_role: e.target.value })}
                    className="ops-input"
                  >
                    {Object.entries(ROLE_LABELS).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-4">
                    <label className="inline-flex items-center gap-1.5 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={newTrans.requires_approval}
                        onChange={(e) =>
                          setNewTrans({ ...newTrans, requires_approval: e.target.checked })
                        }
                      />
                      <span>نیازمند تایید مدیر</span>
                    </label>
                    <label className="inline-flex items-center gap-1.5 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={newTrans.requires_comment}
                        onChange={(e) =>
                          setNewTrans({ ...newTrans, requires_comment: e.target.checked })
                        }
                      />
                      <span>نیازمند یادداشت</span>
                    </label>
                  </div>
                  <button type="submit" className="ops-btn ops-btn-primary text-xs">
                    <Plus className="w-3.5 h-3.5" />
                    ثبت قانون
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
