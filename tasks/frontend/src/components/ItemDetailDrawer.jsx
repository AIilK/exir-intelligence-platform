import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  CheckSquare,
  Clock,
  Database,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  GitBranch,
  History,
  Lock,
  MessageSquare,
  ChevronLeft,
  Paperclip,
  Plus,
  Send,
  ShieldAlert,
  Trash2,
  Upload,
  X,
  XCircle,
} from 'lucide-react'
import {
  addChecklist,
  addComment,
  approveItem,
  createItem,
  deleteChecklist,
  deleteItem,
  getAttachmentUrl,
  getItem,
  rejectItem,
  routeAdvanceItem,
  toggleChecklist,
  toggleWatch,
  transitionItem,
  updateItem,
  uploadAttachment,
} from '../api.js'
import { formatJalali, toPersianDigits } from '../jalali.js'
import JalaliDatePicker from './JalaliDatePicker.jsx'
import ImagePreviewModal from './ImagePreviewModal.jsx'

const TYPE_LABELS = {
  epic: 'اپیک',
  task: 'تسک',
  bug: 'مغایرت',
  request: 'درخواست',
  approval: 'تاییدیه',
  subtask: 'زیرتسک',
}

const PRIORITY_OPTIONS = [
  { value: 'critical', label: 'بحرانی', color: 'var(--danger)' },
  { value: 'high', label: 'بالا', color: 'var(--warn)' },
  { value: 'medium', label: 'متوسط', color: 'var(--info)' },
  { value: 'low', label: 'پایین', color: 'var(--text-soft)' },
]

const ACTION_LABELS = {
  created: 'ایجاد کار',
  updated: 'ویرایش مشخصات',
  transitioned: 'تغییر وضعیت',
  approved: 'تایید مدیر',
  rejected: 'رد درخواست',
  commented: 'ثبت نظر',
  checklist_added: 'افزودن چک‌لیست',
  checklist_toggled: 'تغییر وضعیت چک‌لیست',
  attachment_added: 'پیوست فایل',
  escalated: 'ارجاع خودکار SLA',
}

const ENTITY_TYPE_LABELS = {
  returned_cheque: 'چک برگشتی',
  due_cheque: 'چک سررسید',
  bank_reconciliation: 'مغایرت بانک',
  hybrid_invoice: 'مغایرت فاکتور هیبرید',
  overdue_customer: 'مشتری معوق',
  b2b_order: 'سفارش B2B',
  mrp_shortage: 'کسری مواد اولیه MRP',
  staff_contract: 'قرارداد همکار',
}

const ENTITY_META_LABELS = {
  cheque_no: 'شماره چک',
  sayadi_id: 'شناسه صیادی',
  bank: 'بانک',
  drawer: 'صادرکننده',
  amount_irr: 'مبلغ (ریال)',
  due_date_jalali: 'سررسید',
  reason: 'علت',
  customer_name: 'مشتری',
  branch: 'شعبه',
  invoice_no: 'شماره فاکتور',
  sku: 'کد کالا',
  shortage_qty: 'میزان کسری',
  supplier: 'تامین‌کننده',
  employee_name: 'نام همکار',
  expiry_date_jalali: 'تاریخ انقضا',
}

function parseMetaJson(raw) {
  if (!raw) return {}
  if (typeof raw === 'object') return raw
  try {
    return JSON.parse(raw)
  } catch {
    return {}
  }
}

function renderCommentWithMentions(body) {
  if (!body) return null
  const parts = String(body).split(/(@[a-zA-Z0-9_.-]+)/g)
  return parts.map((part, idx) => {
    if (part.startsWith('@') && part.length > 1) {
      return (
        <span
          key={idx}
          className="inline-block px-1.5 py-0.5 rounded text-xs font-semibold mx-0.5"
          style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
        >
          {part}
        </span>
      )
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>
  })
}

export default function ItemDetailDrawer({
  itemId,
  departments = [],
  users = [],
  workflowsByDept = {},
  currentUser,
  onClose,
  onUpdated,
  onSelectItem,
  onToast,
}) {
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [activeTab, setActiveTab] = useState('comments') // comments | history

  // Edit title/description
  const [editingHeader, setEditingHeader] = useState(false)
  const [editTitle, setEditTitle] = useState('')
  const [editDesc, setEditDesc] = useState('')
  const [savingHeader, setSavingHeader] = useState(false)

  // Transition comment prompt
  const [pendingTransition, setPendingTransition] = useState(null)
  const [transitionComment, setTransitionComment] = useState('')

  // Approval note
  const [approvalNote, setApprovalNote] = useState('')
  const [approvalBusy, setApprovalBusy] = useState(false)

  // Cross-department Routing Manager Action state
  const [routePriority, setRoutePriority] = useState('medium')
  const [routeDeadline, setRouteDeadline] = useState('')
  const [routeAssigneeId, setRouteAssigneeId] = useState('')
  const [routeComment, setRouteComment] = useState('')
  const [routeBusy, setRouteBusy] = useState(false)

  // Subtask inline add
  const [newSubtaskTitle, setNewSubtaskTitle] = useState('')
  const [addingSubtask, setAddingSubtask] = useState(false)

  // Checklist inline add
  const [newChecklistTitle, setNewChecklistTitle] = useState('')

  // Comment + @mention
  const [commentBody, setCommentBody] = useState('')
  const [mentionQuery, setMentionQuery] = useState(null)
  const [postingComment, setPostingComment] = useState(false)

  // Attachment upload & preview
  const fileInputRef = useRef(null)
  const [uploadingFile, setUploadingFile] = useState(false)
  const [previewImage, setPreviewImage] = useState(null)

  const loadDetail = useCallback(async () => {
    if (!itemId) return
    setLoading(true)
    setError('')
    try {
      const data = await getItem(itemId)
      setDetail(data)
      const it = data?.item || data
      setEditTitle(it?.title || '')
      setEditDesc(it?.description || '')
      setRoutePriority(it?.priority || 'medium')
      setRouteDeadline(it?.due_date_jalali || '')
      setRouteAssigneeId(it?.assignee_id ? String(it.assignee_id) : '')
      setRouteComment('')
    } catch (err) {
      setError(err?.message || 'خطا در دریافت اطلاعات کار')
    } finally {
      setLoading(false)
    }
  }, [itemId])

  useEffect(() => {
    loadDetail()
  }, [loadDetail])

  useEffect(() => {
    if (!itemId || previewImage) return undefined
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        if (editingHeader) {
          e.preventDefault()
          setEditingHeader(false)
          const it = detail?.item || detail
          setEditTitle(it?.title || '')
          setEditDesc(it?.description || '')
          return
        }
        onClose?.()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [itemId, onClose, editingHeader, detail, previewImage])

  const usersById = useMemo(() => {
    const map = {}
    users.forEach((u) => {
      map[u.id] = u
    })
    return map
  }, [users])

  const deptsById = useMemo(() => {
    const map = {}
    departments.forEach((d) => {
      map[d.id] = d
    })
    return map
  }, [departments])

  if (!itemId) return null

  const item = detail?.item || detail
  const checklists = detail?.checklists ?? item?.checklists ?? []
  const comments = detail?.comments ?? item?.comments ?? []
  const attachments = detail?.attachments ?? item?.attachments ?? []
  const watchers = detail?.watchers ?? item?.watchers ?? []
  const history = detail?.history ?? item?.history ?? []
  const subtasks = detail?.subtasks ?? item?.subtasks ?? []

  const wf = item ? workflowsByDept[item.department_id] : null
  const wfStatuses = wf?.statuses || []
  const wfTransitions = wf?.transitions || []

  const currentStatus = wfStatuses.find((s) => Number(s.id) === Number(item?.status_id))
  const availableTransitions = item
    ? (detail?.allowed_transitions ||
        wfTransitions
          .filter((t) => Number(t.from_status_id) === Number(item.status_id))
          .map((t) => ({
            ...t,
            to_status: wfStatuses.find((s) => Number(s.id) === Number(t.to_status_id)),
          }))
      ).filter((t) => t.to_status || t.to_status_name_fa || t.name_fa)
    : []

  const isWatching = Boolean(
    currentUser &&
      watchers.some((w) => Number(w.user_id ?? w.id ?? w) === Number(currentUser.id)),
  )

  const canApprove =
    currentUser && ['admin', 'executive', 'dept_manager'].includes(currentUser.role)
  const canDelete =
    currentUser &&
    (currentUser.role === 'admin' ||
      currentUser.role === 'dept_manager' ||
      Number(item?.reporter_id) === Number(currentUser.id))

  const routeSteps = (() => {
    if (!item) return []
    if (Array.isArray(item.route_steps)) return item.route_steps
    try {
      const parsed = JSON.parse(item.route_steps_json || '[]')
      return Array.isArray(parsed) ? parsed : []
    } catch {
      return []
    }
  })()
  const currentRouteIndex = Number(item?.current_route_index ?? 0)
  const activeRouteStep = routeSteps[currentRouteIndex] || null
  const isRouteApprover = Boolean(
    item &&
      item.current_approver_id &&
      currentUser &&
      currentStatus?.category !== 'done' &&
      (Number(item.current_approver_id) === Number(currentUser.id) ||
        currentUser.role === 'admin' ||
        currentUser.role === 'executive'),
  )

  const sourceDept = item ? deptsById[item.source_department_id || item.department_id] : null
  const targetDept = item ? deptsById[item.department_id] : null
  const isAdminOrExec = Boolean(
    currentUser && (currentUser.role === 'admin' || currentUser.role === 'executive'),
  )
  const canEditPriority = Boolean(
    isAdminOrExec ||
      (currentUser && sourceDept && Number(sourceDept.manager_user_id) === Number(currentUser.id)),
  )
  const canEditDeadline = Boolean(
    isAdminOrExec ||
      (currentUser && targetDept && Number(targetDept.manager_user_id) === Number(currentUser.id)),
  )
  const canEditAssignee = Boolean(
    isAdminOrExec ||
      (currentUser && targetDept && Number(targetDept.manager_user_id) === Number(currentUser.id)),
  )
  const targetDeptUsers = item
    ? users.filter(
        (u) =>
          u.is_active !== 0 &&
          (Number(u.department_id) === Number(item.department_id) ||
            u.role === 'admin' ||
            u.role === 'executive'),
      )
    : users
  const targetDeptMembersOnly = item
    ? users.filter(
        (u) => u.is_active !== 0 && Number(u.department_id) === Number(item.department_id),
      )
    : []

  const checkDone = checklists.filter((c) => c.is_done).length
  const checkTotal = checklists.length
  const entityMeta = parseMetaJson(item?.entity_meta_json)

  const mentionCandidates =
    mentionQuery === null
      ? []
      : users
          .filter((u) => {
            const q = mentionQuery.toLowerCase()
            return (
              (u.username || '').toLowerCase().includes(q) ||
              (u.full_name || '').toLowerCase().includes(q)
            )
          })
          .slice(0, 6)

  async function handleSaveHeader(e) {
    e.preventDefault()
    if (!editTitle.trim()) {
      onToast?.('عنوان نمی‌تواند خالی باشد', 'error')
      return
    }
    setSavingHeader(true)
    try {
      await updateItem(item.id, { title: editTitle.trim(), description: editDesc })
      setEditingHeader(false)
      onToast?.('تغییرات ذخیره شد', 'success')
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'ذخیره تغییرات انجام نشد', 'error')
    } finally {
      setSavingHeader(false)
    }
  }

  async function handleFieldUpdate(patch) {
    try {
      await updateItem(item.id, patch)
      onToast?.('به‌روزرسانی انجام شد', 'success')
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'خطا در به‌روزرسانی', 'error')
    }
  }

  async function handleTransitionClick(tr, comment = '') {
    const toStatusId = tr.to_status_id ?? tr.to_status?.id
    if (!comment && tr.requires_comment) {
      setPendingTransition(tr)
      setTransitionComment('')
      return
    }
    try {
      await transitionItem(item.id, toStatusId, comment)
      setPendingTransition(null)
      setTransitionComment('')
      onToast?.('وضعیت تغییر کرد', 'success')
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      const msg = err?.message || 'تغییر وضعیت مجاز نیست'
      if (!comment && (msg.includes('توضیح') || msg.includes('comment'))) {
        setPendingTransition(tr)
        setTransitionComment('')
      } else {
        onToast?.(msg, 'error')
      }
    }
  }

  async function handleApproval(approve) {
    setApprovalBusy(true)
    try {
      if (approve) {
        await approveItem(item.id, approvalNote)
        onToast?.('درخواست تایید شد', 'success')
      } else {
        await rejectItem(item.id, approvalNote)
        onToast?.('درخواست رد شد', 'info')
      }
      setApprovalNote('')
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'عملیات تایید انجام نشد', 'error')
    } finally {
      setApprovalBusy(false)
    }
  }

  async function handleRouteAdvance(action) {
    if (
      action === 'approve' &&
      activeRouteStep?.can_assign_executor &&
      !routeAssigneeId
    ) {
      onToast?.('لطفاً انجام‌دهنده را از اعضای بخش مقصد انتخاب کنید', 'error')
      return
    }
    setRouteBusy(true)
    try {
      const payload = {
        action,
        comment: routeComment.trim(),
      }
      if (action === 'approve') {
        if (activeRouteStep?.can_set_priority && routePriority) {
          payload.priority = routePriority
        }
        if (activeRouteStep?.can_set_deadline && routeDeadline) {
          payload.due_date_jalali = routeDeadline
        }
        if (activeRouteStep?.can_assign_executor && routeAssigneeId) {
          payload.assignee_id = Number(routeAssigneeId)
        }
      }
      await routeAdvanceItem(item.id, payload)
      onToast?.(
        action === 'approve'
          ? activeRouteStep?.can_assign_executor
            ? 'کار تایید و به انجام‌دهنده ارجاع شد'
            : 'تایید و به مرحله بعد ارسال شد'
          : 'درخواست برگشت داده شد',
        action === 'approve' ? 'success' : 'info',
      )
      setRouteComment('')
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'عملیات ارجاع انجام نشد', 'error')
    } finally {
      setRouteBusy(false)
    }
  }

  async function handleAddSubtask(e) {
    e.preventDefault()
    if (!newSubtaskTitle.trim()) return
    setAddingSubtask(true)
    try {
      await createItem({
        department_id: item.department_id,
        parent_id: item.id,
        item_type: 'subtask',
        title: newSubtaskTitle.trim(),
        priority: 'medium',
      })
      setNewSubtaskTitle('')
      onToast?.('زیرتسک اضافه شد', 'success')
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'افزودن زیرتسک انجام نشد', 'error')
    } finally {
      setAddingSubtask(false)
    }
  }

  async function handleAddChecklist(e) {
    e.preventDefault()
    if (!newChecklistTitle.trim()) return
    try {
      await addChecklist(item.id, { title: newChecklistTitle.trim() })
      setNewChecklistTitle('')
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'خطا در افزودن مورد چک‌لیست', 'error')
    }
  }

  async function handleToggleChecklist(c) {
    try {
      await toggleChecklist(c.id, !c.is_done)
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'خطا در تغییر چک‌لیست', 'error')
    }
  }

  async function handleDeleteChecklist(cId) {
    try {
      await deleteChecklist(cId)
      await loadDetail()
      await onUpdated?.()
    } catch (err) {
      onToast?.(err?.message || 'حذف انجام نشد', 'error')
    }
  }

  async function handleUploadFile(e) {
    const file = e.target.files?.[0]
    if (!file) return
    setUploadingFile(true)
    try {
      await uploadAttachment(item.id, file)
      onToast?.('فایل پیوست شد', 'success')
      await loadDetail()
    } catch (err) {
      onToast?.(err?.message || 'آپلود فایل ناموفق بود', 'error')
    } finally {
      setUploadingFile(false)
      e.target.value = ''
    }
  }

  async function handleToggleWatch() {
    try {
      await toggleWatch(item.id)
      await loadDetail()
    } catch (err) {
      onToast?.(err?.message || 'خطا در تغییر وضعیت پیگیری', 'error')
    }
  }

  async function handleDeleteItem() {
    if (!window.confirm(`آیا از حذف «${item.key}» مطمئن هستید؟`)) return
    try {
      await deleteItem(item.id)
      onToast?.('کار حذف شد', 'info')
      await onUpdated?.()
      onClose?.()
    } catch (err) {
      onToast?.(err?.message || 'حذف مجاز نیست', 'error')
    }
  }

  function handleCommentChange(val) {
    setCommentBody(val)
    const match = val.match(/(?:^|\s)@([a-zA-Z0-9_.-]*)$/)
    if (match) {
      setMentionQuery(match[1])
    } else {
      setMentionQuery(null)
    }
  }

  function insertMention(username) {
    const updated = commentBody.replace(/@([a-zA-Z0-9_.-]*)$/, `@${username} `)
    setCommentBody(updated)
    setMentionQuery(null)
  }

  async function handlePostComment(e) {
    e.preventDefault()
    if (!commentBody.trim()) return
    setPostingComment(true)
    try {
      await addComment(item.id, commentBody.trim())
      setCommentBody('')
      setMentionQuery(null)
      await loadDetail()
    } catch (err) {
      onToast?.(err?.message || 'ثبت نظر ناموفق بود', 'error')
    } finally {
      setPostingComment(false)
    }
  }

  return (
    <div className="ops-drawer-backdrop" onClick={onClose}>
      <aside
        className="ops-drawer-panel w-full max-w-[680px]"
        onClick={(e) => e.stopPropagation()}
        aria-label="جزئیات کار"
      >
        {/* Top Bar */}
        <div
          className="px-5 py-3.5 border-b flex items-center justify-between gap-3 shrink-0"
          style={{ borderColor: 'var(--border-hairline)' }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <span
              className="text-xs font-bold tabular-nums px-2 py-0.5 rounded"
              style={{ backgroundColor: 'var(--bg-subtle)', color: 'var(--text-ink)' }}
            >
              {item?.key || '...'}
            </span>
            {item && (
              <span
                className="ops-badge"
                style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
              >
                {TYPE_LABELS[item.item_type] || item.item_type}
              </span>
            )}
            {item && deptsById[item.department_id] && (
              <span className="text-xs truncate" style={{ color: 'var(--text-muted)' }}>
                {deptsById[item.department_id].name_fa}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            {item && (
              <button
                type="button"
                onClick={handleToggleWatch}
                className="ops-btn ops-btn-ghost text-xs px-2.5 py-1.5"
                title={isWatching ? 'توقف پیگیری' : 'پیگیری تغییرات'}
              >
                {isWatching ? <EyeOff size={15} /> : <Eye size={15} />}
                <span className="tabular-nums">{toPersianDigits(watchers.length)}</span>
              </button>
            )}

            {item && canDelete && (
              <button
                type="button"
                onClick={handleDeleteItem}
                className="ops-btn ops-btn-ghost p-1.5"
                style={{ color: 'var(--danger)' }}
                title="حذف کار"
              >
                <Trash2 size={15} />
              </button>
            )}

            <button
              type="button"
              onClick={onClose}
              className="ops-btn ops-btn-ghost p-1.5"
              aria-label="بستن"
            >
              <X size={18} />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {loading && !item ? (
            <div className="py-12 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
              در حال بارگذاری جزئیات...
            </div>
          ) : error ? (
            <div
              className="p-4 rounded-xl text-sm flex items-center gap-2"
              style={{ backgroundColor: 'var(--danger-soft)', color: 'var(--danger)' }}
            >
              <AlertTriangle size={16} />
              {error}
            </div>
          ) : item ? (
            <>
              {/* Cross-Department Routing Stepper */}
              {routeSteps.length > 0 && (
                <div
                  className="ops-card p-3.5 space-y-2.5"
                  style={{ borderColor: 'var(--border-strong)' }}
                >
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-1.5 text-xs font-bold" style={{ color: 'var(--text-ink)' }}>
                      <GitBranch size={14} style={{ color: 'var(--accent)' }} />
                      مسیر ارجاع و تایید
                    </div>
                    {sourceDept && targetDept && sourceDept.id !== targetDept.id && (
                      <span
                        className="ops-badge"
                        style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
                      >
                        {sourceDept.name_fa} ← {targetDept.name_fa}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {routeSteps.map((step, idx) => {
                      const isDone = idx < currentRouteIndex || currentStatus?.category === 'done'
                      const isActive = idx === currentRouteIndex && currentStatus?.category !== 'done'
                      const stepUser = step.user_id ? usersById[step.user_id] : null
                      const roleType = step.role_type || step.role || ''
                      const stepPersonName =
                        step.user_name ||
                        stepUser?.full_name ||
                        (roleType === 'execute' && item.assignee_id
                          ? usersById[item.assignee_id]?.full_name
                          : '')
                      const stepLabel = step.label_fa || step.role_label || ''

                      return (
                        <React.Fragment key={step.step_key || step.id || idx}>
                          <div
                            className="px-2.5 py-1.5 rounded-lg border text-[11px] flex items-center gap-1.5"
                            style={{
                              borderColor: isActive
                                ? 'var(--accent)'
                                : isDone
                                  ? 'var(--ok)'
                                  : 'var(--border-hairline)',
                              backgroundColor: isActive
                                ? 'var(--accent-soft)'
                                : isDone
                                  ? 'var(--ok-soft)'
                                  : 'var(--bg-subtle)',
                              color: isActive
                                ? 'var(--accent)'
                                : isDone
                                  ? 'var(--ok)'
                                  : 'var(--text-muted)',
                            }}
                          >
                            {isDone ? (
                              <CheckCircle2 size={12} className="shrink-0" />
                            ) : isActive ? (
                              <Clock size={12} className="shrink-0" />
                            ) : null}
                            <div className="flex flex-col leading-tight">
                              <span className="font-bold">
                                {stepPersonName || stepLabel}
                              </span>
                              {stepPersonName && stepLabel && !stepLabel.includes(stepPersonName) && (
                                <span className="text-[10px] opacity-80">{stepLabel}</span>
                              )}
                            </div>
                          </div>
                          {idx < routeSteps.length - 1 && (
                            <ChevronLeft
                              size={14}
                              className="shrink-0"
                              style={{ color: 'var(--text-soft)' }}
                            />
                          )}
                        </React.Fragment>
                      )
                    })}
                  </div>
                </div>
              )}

              {/* Manager Action Panel for Active Route Approver */}
              {isRouteApprover && (
                <div
                  className="p-3.5 rounded-xl border space-y-3"
                  style={{
                    backgroundColor: 'var(--accent-soft)',
                    borderColor: 'var(--accent)',
                  }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold" style={{ color: 'var(--accent)' }}>
                      اقدام مدیر: {activeRouteStep?.label_fa || 'بررسی و تایید مرحله'}
                    </span>
                    <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      در انتظار تصمیم شما
                    </span>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {activeRouteStep?.can_set_priority && (
                      <div className="space-y-1">
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--text-ink)' }}>
                          تعیین اولویت (مدیر مبدا)
                        </label>
                        <select
                          value={routePriority}
                          onChange={(e) => setRoutePriority(e.target.value)}
                          className="ops-input text-xs !py-1.5"
                        >
                          {PRIORITY_OPTIONS.map((p) => (
                            <option key={p.value} value={p.value}>
                              {p.label}
                            </option>
                          ))}
                        </select>
                      </div>
                    )}

                    {activeRouteStep?.can_set_deadline && (
                      <div className="space-y-1">
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--text-ink)' }}>
                          تعیین ددلاین (مدیر مقصد)
                        </label>
                        <JalaliDatePicker
                          value={routeDeadline}
                          onChange={(val) => setRouteDeadline(val)}
                        />
                      </div>
                    )}

                    {activeRouteStep?.can_assign_executor && (
                      <div className="space-y-1 sm:col-span-2">
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--text-ink)' }}>
                          انتخاب انجام‌دهنده از اعضای {targetDept?.name_fa || 'بخش مقصد'}
                        </label>
                        <select
                          value={routeAssigneeId}
                          onChange={(e) => setRouteAssigneeId(e.target.value)}
                          className="ops-input text-xs !py-1.5"
                        >
                          <option value="">انتخاب عضو تیم...</option>
                          {(targetDeptMembersOnly.length > 0 ? targetDeptMembersOnly : targetDeptUsers).map((u) => (
                            <option key={u.id} value={u.id}>
                              {u.full_name}
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                  </div>

                  <input
                    type="text"
                    value={routeComment}
                    onChange={(e) => setRouteComment(e.target.value)}
                    placeholder="توضیح یا دستورالعمل مدیر (اختیاری)..."
                    className="ops-input text-xs !py-1.5"
                  />

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={routeBusy}
                      onClick={() => handleRouteAdvance('approve')}
                      className="ops-btn ops-btn-primary text-xs !py-1.5"
                    >
                      <CheckCircle2 size={14} />
                      {activeRouteStep?.can_assign_executor
                        ? 'تایید و ارجاع به انجام‌دهنده'
                        : 'تایید و ارسال به مرحله بعد'}
                    </button>
                    <button
                      type="button"
                      disabled={routeBusy}
                      onClick={() => handleRouteAdvance('reject')}
                      className="ops-btn ops-btn-danger text-xs !py-1.5"
                    >
                      <XCircle size={14} />
                      برگشت / رد درخواست
                    </button>
                  </div>
                </div>
              )}

              {/* Approval Banner */}
              {!isRouteApprover && item.approval_status === 'pending' && (
                <div
                  className="p-3.5 rounded-xl border space-y-2.5"
                  style={{
                    backgroundColor: 'var(--warn-soft)',
                    borderColor: 'var(--warn)',
                  }}
                >
                  <div className="flex items-center gap-2 text-xs font-bold" style={{ color: 'var(--warn)' }}>
                    <ShieldAlert size={16} />
                    این کار در انتظار تایید مدیر است
                  </div>
                  {canApprove ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        value={approvalNote}
                        onChange={(e) => setApprovalNote(e.target.value)}
                        placeholder="یادداشت تایید یا رد (اختیاری)..."
                        className="ops-input flex-1 min-w-[180px] !py-1.5 text-xs"
                      />
                      <button
                        type="button"
                        disabled={approvalBusy}
                        onClick={() => handleApproval(true)}
                        className="ops-btn ops-btn-primary text-xs !py-1.5"
                      >
                        <CheckCircle2 size={14} />
                        تایید
                      </button>
                      <button
                        type="button"
                        disabled={approvalBusy}
                        onClick={() => handleApproval(false)}
                        className="ops-btn ops-btn-danger text-xs !py-1.5"
                      >
                        <XCircle size={14} />
                        رد
                      </button>
                    </div>
                  ) : (
                    <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                      تنها مدیر دپارتمان یا مدیر ارشد می‌تواند این مرحله را تایید کند.
                    </p>
                  )}
                </div>
              )}

              {/* Parent breadcrumb */}
              {item.parent_id && (
                <button
                  type="button"
                  onClick={() => onSelectItem?.(item.parent_id)}
                  className="inline-flex items-center gap-1.5 text-xs font-medium hover:underline"
                  style={{ color: 'var(--accent)' }}
                >
                  <ArrowRight size={13} />
                  بازگشت به پروژه / سرفصل مرتبط
                </button>
              )}

              {/* Editable Title & Description */}
              {editingHeader ? (
                <form onSubmit={handleSaveHeader} className="space-y-2.5">
                  <input
                    type="text"
                    value={editTitle}
                    onChange={(e) => setEditTitle(e.target.value)}
                    className="ops-input text-base font-bold"
                    autoFocus
                  />
                  <textarea
                    rows={4}
                    value={editDesc}
                    onChange={(e) => setEditDesc(e.target.value)}
                    placeholder="توضیحات تکمیلی..."
                    className="ops-input text-sm"
                  />
                  <div className="flex items-center gap-2">
                    <button
                      type="submit"
                      disabled={savingHeader}
                      className="ops-btn ops-btn-primary text-xs"
                    >
                      <Check size={14} />
                      ذخیره تغییرات
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setEditingHeader(false)
                        setEditTitle(item.title || '')
                        setEditDesc(item.description || '')
                      }}
                      className="ops-btn ops-btn-secondary text-xs"
                    >
                      انصراف
                    </button>
                  </div>
                </form>
              ) : (
                <div
                  onClick={() => setEditingHeader(true)}
                  className="group cursor-pointer rounded-xl p-2 -m-2 hover:bg-[var(--bg-subtle)] transition-colors"
                  title="برای ویرایش کلیک کنید"
                >
                  <h2 className="text-base font-bold leading-snug mb-1.5" style={{ color: 'var(--text-ink)' }}>
                    {item.title}
                  </h2>
                  <p
                    className="text-sm leading-relaxed whitespace-pre-wrap"
                    style={{ color: item.description ? 'var(--text-muted)' : 'var(--text-soft)' }}
                  >
                    {item.description || 'توضیحی ثبت نشده است — برای افزودن توضیح کلیک کنید.'}
                  </p>
                </div>
              )}

              {/* Workflow Transitions */}
              <div className="ops-card p-3.5 space-y-2.5">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
                      وضعیت فعلی:
                    </span>
                    <span
                      className="ops-badge"
                      style={{
                        backgroundColor: 'var(--bg-subtle)',
                        color: 'var(--text-ink)',
                        border: '1px solid var(--border-strong)',
                      }}
                    >
                      <span
                        className="w-2 h-2 rounded-full"
                        style={{ backgroundColor: currentStatus?.color || 'var(--accent)' }}
                      />
                      {currentStatus?.name_fa || item.status_name_fa || 'نامشخص'}
                    </span>
                  </div>

                  {item.approval_status === 'approved' && (
                    <span className="ops-badge" style={{ backgroundColor: 'var(--ok-soft)', color: 'var(--ok)' }}>
                      تایید شده
                    </span>
                  )}
                  {item.approval_status === 'rejected' && (
                    <span className="ops-badge" style={{ backgroundColor: 'var(--danger-soft)', color: 'var(--danger)' }}>
                      رد شده
                    </span>
                  )}
                </div>

                {availableTransitions.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <span className="text-xs" style={{ color: 'var(--text-soft)' }}>
                      انتقال به:
                    </span>
                    {availableTransitions.map((tr) => {
                      const label =
                        tr.to_status?.name_fa || tr.to_status_name_fa || tr.name_fa
                      return (
                        <button
                          key={tr.id || `${tr.from_status_id}-${tr.to_status_id}`}
                          type="button"
                          onClick={() => handleTransitionClick(tr)}
                          className="ops-btn ops-btn-secondary text-xs !py-1 !px-2.5"
                        >
                          <span
                            className="w-2 h-2 rounded-full"
                            style={{ backgroundColor: tr.to_status?.color || 'var(--accent)' }}
                          />
                          {label}
                        </button>
                      )
                    })}
                  </div>
                )}

                {pendingTransition && (
                  <div
                    className="pt-2 border-t space-y-2"
                    style={{ borderColor: 'var(--border-hairline)' }}
                  >
                    <p className="text-xs font-medium" style={{ color: 'var(--text-ink)' }}>
                      برای انتقال به «{pendingTransition.to_status?.name_fa || pendingTransition.name_fa}» توضیح بنویسید:
                    </p>
                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={transitionComment}
                        onChange={(e) => setTransitionComment(e.target.value)}
                        placeholder="توضیح انتقال..."
                        className="ops-input text-xs flex-1"
                        autoFocus
                      />
                      <button
                        type="button"
                        onClick={() => {
                          if (!transitionComment.trim()) {
                            onToast?.('توضیح الزامی است', 'error')
                            return
                          }
                          handleTransitionClick(pendingTransition, transitionComment.trim())
                        }}
                        className="ops-btn ops-btn-primary text-xs"
                      >
                        تایید انتقال
                      </button>
                      <button
                        type="button"
                        onClick={() => setPendingTransition(null)}
                        className="ops-btn ops-btn-ghost text-xs"
                      >
                        لغو
                      </button>
                    </div>
                  </div>
                )}
              </div>

              {/* Metadata Grid */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                <div className="space-y-1">
                  <label
                    className="text-[11px] font-medium flex items-center gap-1"
                    style={{ color: 'var(--text-muted)' }}
                    title={!canEditAssignee ? 'تخصیص انجام‌دهنده فقط توسط مدیر بخش مقصد مجاز است' : ''}
                  >
                    مسئول انجام
                    {!canEditAssignee && <Lock size={10} style={{ color: 'var(--text-soft)' }} />}
                  </label>
                  <select
                    value={item.assignee_id || ''}
                    disabled={!canEditAssignee}
                    title={!canEditAssignee ? 'تخصیص انجام‌دهنده فقط توسط مدیر بخش مقصد مجاز است' : ''}
                    onChange={(e) =>
                      handleFieldUpdate({
                        assignee_id: e.target.value ? Number(e.target.value) : null,
                      })
                    }
                    className="ops-input text-xs !py-1.5"
                  >
                    <option value="">تخصیص‌نیافته</option>
                    {targetDeptUsers.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.full_name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1">
                  <label
                    className="text-[11px] font-medium flex items-center gap-1"
                    style={{ color: 'var(--text-muted)' }}
                    title={!canEditPriority ? 'تغییر اولویت فقط توسط مدیر بخش مبدا مجاز است' : ''}
                  >
                    اولویت
                    {!canEditPriority && <Lock size={10} style={{ color: 'var(--text-soft)' }} />}
                  </label>
                  <select
                    value={item.priority}
                    disabled={!canEditPriority}
                    title={!canEditPriority ? 'تغییر اولویت فقط توسط مدیر بخش مبدا مجاز است' : ''}
                    onChange={(e) => handleFieldUpdate({ priority: e.target.value })}
                    className="ops-input text-xs !py-1.5"
                  >
                    {PRIORITY_OPTIONS.map((p) => (
                      <option key={p.value} value={p.value}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1">
                  <label
                    className="text-[11px] font-medium flex items-center gap-1"
                    style={{ color: 'var(--text-muted)' }}
                    title={!canEditDeadline ? 'تعیین ددلاین فقط توسط مدیر بخش مقصد مجاز است' : ''}
                  >
                    سررسید (شمسی)
                    {!canEditDeadline && <Lock size={10} style={{ color: 'var(--text-soft)' }} />}
                  </label>
                  <JalaliDatePicker
                    value={item.due_date_jalali || ''}
                    disabled={!canEditDeadline}
                    onChange={(val) => handleFieldUpdate({ due_date_jalali: val || null })}
                  />
                </div>

                <div className="space-y-1">
                  <label className="text-[11px] font-medium" style={{ color: 'var(--text-muted)' }}>
                    سقف SLA (ساعت)
                  </label>
                  <input
                    type="number"
                    min={1}
                    defaultValue={item.sla_hours || ''}
                    key={`sla-${item.id}-${item.sla_hours}`}
                    onBlur={(e) => {
                      const val = e.target.value ? Number(e.target.value) : null
                      if (val !== item.sla_hours) {
                        handleFieldUpdate({ sla_hours: val })
                      }
                    }}
                    className="ops-input text-xs !py-1.5 tabular-nums"
                    dir="ltr"
                  />
                </div>
              </div>

              {/* SLA & Escalation Panel */}
              <div
                className="p-3 rounded-xl border flex flex-wrap items-center justify-between gap-2 text-xs"
                style={{
                  backgroundColor: 'var(--bg-subtle)',
                  borderColor: 'var(--border-hairline)',
                }}
              >
                <div className="flex items-center gap-2">
                  <Clock
                    size={15}
                    style={{
                      color:
                        item.sla_status === 'breached'
                          ? 'var(--danger)'
                          : item.sla_status === 'warning'
                            ? 'var(--warn)'
                            : 'var(--ok)',
                    }}
                  />
                  <span className="font-semibold" style={{ color: 'var(--text-ink)' }}>
                    وضعیت SLA:{' '}
                    {item.sla_status === 'breached'
                      ? 'نقض مهلت'
                      : item.sla_status === 'warning'
                        ? 'نزدیک به اتمام'
                        : item.sla_status === 'paused'
                          ? 'متوقف'
                          : 'در مهلت'}
                  </span>
                </div>

                <div className="flex items-center gap-3 tabular-nums" style={{ color: 'var(--text-muted)' }}>
                  {item.sla_due_at && (
                    <span>مهلت: {formatJalali(item.sla_due_at, 'short')}</span>
                  )}
                  {item.escalated_to_id && (
                    <span className="ops-badge" style={{ backgroundColor: 'var(--danger-soft)', color: 'var(--danger)' }}>
                      ارجاع به {usersById[item.escalated_to_id]?.full_name || 'مدیر'}
                    </span>
                  )}
                </div>
              </div>

              {/* Linked EXIR Live Record */}
              {(item.entity_type || item.entity_title) && (
                <div
                  className="p-3.5 rounded-xl border space-y-2"
                  style={{
                    backgroundColor: 'var(--bg-surface)',
                    borderColor: 'var(--border-strong)',
                  }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Database size={15} style={{ color: 'var(--accent)' }} />
                      <span className="text-xs font-bold" style={{ color: 'var(--text-ink)' }}>
                        رکورد متصل اکسیر
                      </span>
                      <span
                        className="ops-badge"
                        style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
                      >
                        {ENTITY_TYPE_LABELS[item.entity_type] || item.entity_type}
                      </span>
                    </div>

                    {item.entity_url && (
                      <a
                        href={item.entity_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-xs font-medium hover:underline"
                        style={{ color: 'var(--accent)' }}
                      >
                        مشاهده در اکسیر
                        <ExternalLink size={12} />
                      </a>
                    )}
                  </div>

                  <p className="text-sm font-semibold" style={{ color: 'var(--text-ink)' }}>
                    {item.entity_title || `#${item.entity_id}`}
                  </p>

                  {Object.keys(entityMeta).length > 0 && (
                    <div className="flex flex-wrap gap-2 pt-1">
                      {Object.entries(entityMeta).map(([k, v]) => {
                        const label = ENTITY_META_LABELS[k] || k
                        const formattedVal =
                          typeof v === 'number'
                            ? toPersianDigits(v.toLocaleString('en-US'))
                            : toPersianDigits(String(v))
                        return (
                          <span
                            key={k}
                            className="text-[11px] px-2 py-0.5 rounded tabular-nums"
                            style={{
                              backgroundColor: 'var(--bg-subtle)',
                              color: 'var(--text-muted)',
                            }}
                          >
                            {label}: {formattedVal}
                          </span>
                        )
                      })}
                    </div>
                  )}
                </div>
              )}

              {/* Subtasks */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-bold" style={{ color: 'var(--text-ink)' }}>
                    زیرتسک‌ها ({toPersianDigits(subtasks.length)})
                  </h3>
                </div>

                {subtasks.length > 0 && (
                  <div className="space-y-1">
                    {subtasks.map((sub) => (
                      <button
                        key={sub.id}
                        type="button"
                        onClick={() => onSelectItem?.(sub.id)}
                        className="w-full text-right px-3 py-2 rounded-lg border flex items-center justify-between gap-2 hover:bg-[var(--bg-subtle)] transition-colors"
                        style={{ borderColor: 'var(--border-hairline)' }}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className="text-[11px] font-bold tabular-nums shrink-0"
                            style={{ color: 'var(--text-soft)' }}
                          >
                            {sub.key}
                          </span>
                          <span className="text-xs font-medium truncate" style={{ color: 'var(--text-ink)' }}>
                            {sub.title}
                          </span>
                        </div>
                        <span className="text-[11px] shrink-0" style={{ color: 'var(--text-muted)' }}>
                          {sub.status_name_fa || 'باز'}
                        </span>
                      </button>
                    ))}
                  </div>
                )}

                <form onSubmit={handleAddSubtask} className="flex gap-2">
                  <input
                    type="text"
                    value={newSubtaskTitle}
                    onChange={(e) => setNewSubtaskTitle(e.target.value)}
                    placeholder="افزودن زیرتسک جدید..."
                    className="ops-input text-xs flex-1"
                  />
                  <button
                    type="submit"
                    disabled={addingSubtask || !newSubtaskTitle.trim()}
                    className="ops-btn ops-btn-secondary text-xs"
                  >
                    <Plus size={14} />
                    افزودن
                  </button>
                </form>
              </div>

              {/* Interactive Checklist */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-bold flex items-center gap-1.5" style={{ color: 'var(--text-ink)' }}>
                    <CheckSquare size={14} style={{ color: 'var(--accent)' }} />
                    چک‌لیست
                    {checkTotal > 0 && (
                      <span className="tabular-nums font-normal" style={{ color: 'var(--text-muted)' }}>
                        ({toPersianDigits(checkDone)}/{toPersianDigits(checkTotal)})
                      </span>
                    )}
                  </h3>
                </div>

                {checkTotal > 0 && (
                  <div
                    className="w-full h-1.5 rounded-full overflow-hidden"
                    style={{ backgroundColor: 'var(--bg-subtle)' }}
                  >
                    <div
                      className="h-full transition-all"
                      style={{
                        width: `${Math.round((checkDone / checkTotal) * 100)}%`,
                        backgroundColor: 'var(--accent)',
                      }}
                    />
                  </div>
                )}

                <div className="space-y-1">
                  {checklists.map((c) => (
                    <div
                      key={c.id}
                      className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg hover:bg-[var(--bg-subtle)]"
                    >
                      <label className="flex items-center gap-2 cursor-pointer flex-1 min-w-0">
                        <input
                          type="checkbox"
                          checked={Boolean(c.is_done)}
                          onChange={() => handleToggleChecklist(c)}
                          className="accent-[var(--accent)] w-4 h-4 rounded shrink-0"
                        />
                        <span
                          className={`text-xs truncate ${c.is_done ? 'line-through opacity-60' : ''}`}
                          style={{ color: 'var(--text-ink)' }}
                        >
                          {c.title}
                        </span>
                      </label>
                      <button
                        type="button"
                        onClick={() => handleDeleteChecklist(c.id)}
                        className="ops-btn ops-btn-ghost p-1"
                        style={{ color: 'var(--text-soft)' }}
                        title="حذف مورد"
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  ))}
                </div>

                <form onSubmit={handleAddChecklist} className="flex gap-2">
                  <input
                    type="text"
                    value={newChecklistTitle}
                    onChange={(e) => setNewChecklistTitle(e.target.value)}
                    placeholder="افزودن مورد چک‌لیست..."
                    className="ops-input text-xs flex-1"
                  />
                  <button
                    type="submit"
                    disabled={!newChecklistTitle.trim()}
                    className="ops-btn ops-btn-secondary text-xs"
                  >
                    <Plus size={14} />
                    افزودن
                  </button>
                </form>
              </div>

              {/* Attachments */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-bold flex items-center gap-1.5" style={{ color: 'var(--text-ink)' }}>
                    <Paperclip size={14} style={{ color: 'var(--accent)' }} />
                    پیوست‌ها ({toPersianDigits(attachments.length)})
                  </h3>
                  <input
                    ref={fileInputRef}
                    type="file"
                    className="hidden"
                    onChange={handleUploadFile}
                  />
                  <button
                    type="button"
                    disabled={uploadingFile}
                    onClick={() => fileInputRef.current?.click()}
                    className="ops-btn ops-btn-secondary text-xs !py-1"
                  >
                    <Upload size={13} />
                    {uploadingFile ? 'در حال آپلود...' : 'آپلود فایل'}
                  </button>
                </div>

                {attachments.length > 0 && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {attachments.map((att) => {
                      const url = getAttachmentUrl(att.id)
                      const isImg =
                        (att.content_type && att.content_type.startsWith('image/')) ||
                        /\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(att.filename || '')
                      if (isImg) {
                        return (
                          <button
                            key={att.id}
                            type="button"
                            onClick={() =>
                              setPreviewImage({
                                src: url,
                                filename: att.filename,
                                sizeBytes: att.size_bytes,
                              })
                            }
                            className="p-2 rounded-lg border flex items-center justify-between gap-2 hover:bg-[var(--bg-subtle)] transition-colors text-right"
                            style={{ borderColor: 'var(--border-hairline)' }}
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              <img
                                src={url}
                                alt={att.filename}
                                className="w-9 h-9 rounded object-cover shrink-0 border border-black/10"
                              />
                              <div className="min-w-0">
                                <p className="text-xs font-medium truncate" style={{ color: 'var(--text-ink)' }}>
                                  {att.filename}
                                </p>
                                <p className="text-[10px] tabular-nums" style={{ color: 'var(--text-soft)' }}>
                                  پیش‌نمایش و دانلود · {toPersianDigits(Math.max(1, Math.round((att.size_bytes || 0) / 1024)))} کیلوبایت
                                </p>
                              </div>
                            </div>
                            <Eye size={14} style={{ color: 'var(--accent)' }} className="shrink-0" />
                          </button>
                        )
                      }
                      return (
                        <a
                          key={att.id}
                          href={url}
                          target="_blank"
                          rel="noreferrer"
                          download={att.filename || true}
                          className="p-2.5 rounded-lg border flex items-center justify-between gap-2 hover:bg-[var(--bg-subtle)] transition-colors"
                          style={{ borderColor: 'var(--border-hairline)' }}
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <FileText size={15} style={{ color: 'var(--accent)' }} className="shrink-0" />
                            <div className="min-w-0">
                              <p className="text-xs font-medium truncate" style={{ color: 'var(--text-ink)' }}>
                                {att.filename}
                              </p>
                              <p className="text-[10px] tabular-nums" style={{ color: 'var(--text-soft)' }}>
                                {toPersianDigits(Math.max(1, Math.round((att.size_bytes || 0) / 1024)))} کیلوبایت
                              </p>
                            </div>
                          </div>
                          <Download size={14} style={{ color: 'var(--text-muted)' }} className="shrink-0" />
                        </a>
                      )
                    })}
                  </div>
                )}
              </div>

              {/* Comments & Audit History Tabs */}
              <div className="pt-2 border-t space-y-3" style={{ borderColor: 'var(--border-hairline)' }}>
                <div className="flex items-center gap-2 border-b" style={{ borderColor: 'var(--border-hairline)' }}>
                  <button
                    type="button"
                    onClick={() => setActiveTab('comments')}
                    className="pb-2 px-2 text-xs font-bold inline-flex items-center gap-1.5 border-b-2 transition-colors"
                    style={{
                      borderColor: activeTab === 'comments' ? 'var(--accent)' : 'transparent',
                      color: activeTab === 'comments' ? 'var(--accent)' : 'var(--text-muted)',
                    }}
                  >
                    <MessageSquare size={14} />
                    نظرات ({toPersianDigits(comments.length)})
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveTab('history')}
                    className="pb-2 px-2 text-xs font-bold inline-flex items-center gap-1.5 border-b-2 transition-colors"
                    style={{
                      borderColor: activeTab === 'history' ? 'var(--accent)' : 'transparent',
                      color: activeTab === 'history' ? 'var(--accent)' : 'var(--text-muted)',
                    }}
                  >
                    <History size={14} />
                    تاریخچه تغییرات ({toPersianDigits(history.length)})
                  </button>
                </div>

                {activeTab === 'comments' ? (
                  <div className="space-y-3">
                    <form onSubmit={handlePostComment} className="relative space-y-2">
                      <textarea
                        rows={2}
                        value={commentBody}
                        onChange={(e) => handleCommentChange(e.target.value)}
                        placeholder="نظر خود را بنویسید... (برای اشاره به همکار از @ استفاده کنید)"
                        className="ops-input text-xs"
                      />

                      {mentionCandidates.length > 0 && (
                        <div
                          className="ops-card absolute right-0 left-0 z-20 p-1 max-h-40 overflow-y-auto"
                          style={{ boxShadow: 'var(--shadow-md)' }}
                        >
                          {mentionCandidates.map((u) => (
                            <button
                              key={u.id}
                              type="button"
                              onClick={() => insertMention(u.username)}
                              className="w-full text-right px-2.5 py-1.5 rounded-md text-xs flex items-center justify-between hover:bg-[var(--bg-subtle)]"
                            >
                              <span className="font-medium" style={{ color: 'var(--text-ink)' }}>
                                {u.full_name}
                              </span>
                              <span className="text-[11px]" dir="ltr" style={{ color: 'var(--text-soft)' }}>
                                @{u.username}
                              </span>
                            </button>
                          ))}
                        </div>
                      )}

                      <div className="flex justify-end">
                        <button
                          type="submit"
                          disabled={postingComment || !commentBody.trim()}
                          className="ops-btn ops-btn-primary text-xs"
                        >
                          <Send size={13} />
                          ارسال نظر
                        </button>
                      </div>
                    </form>

                    {comments.length === 0 ? (
                      <p className="text-xs text-center py-4" style={{ color: 'var(--text-soft)' }}>
                        هنوز نظری ثبت نشده است.
                      </p>
                    ) : (
                      <div className="space-y-2.5">
                        {comments.map((cm) => {
                          const author = cm.user_id ? usersById[cm.user_id] : null
                          return (
                            <div
                              key={cm.id}
                              className="p-3 rounded-xl border space-y-1"
                              style={{
                                backgroundColor: 'var(--bg-subtle)',
                                borderColor: 'var(--border-hairline)',
                              }}
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-xs font-bold" style={{ color: 'var(--text-ink)' }}>
                                  {author?.full_name || cm.user_name || 'کاربر'}
                                </span>
                                <span className="text-[11px] tabular-nums" style={{ color: 'var(--text-soft)' }}>
                                  {formatJalali(cm.created_at, 'short')}
                                </span>
                              </div>
                              <p className="text-xs leading-relaxed whitespace-pre-wrap" style={{ color: 'var(--text-ink)' }}>
                                {renderCommentWithMentions(cm.body)}
                              </p>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="space-y-2">
                    {history.length === 0 ? (
                      <p className="text-xs text-center py-4" style={{ color: 'var(--text-soft)' }}>
                        تاریخچه‌ای ثبت نشده است.
                      </p>
                    ) : (
                      history.map((h) => {
                        const actor = h.actor_id ? usersById[h.actor_id] : null
                        return (
                          <div
                            key={h.id}
                            className="flex items-start justify-between gap-3 py-2 border-b text-xs"
                            style={{ borderColor: 'var(--border-hairline)' }}
                          >
                            <div className="space-y-0.5">
                              <span className="font-semibold" style={{ color: 'var(--text-ink)' }}>
                                {actor?.full_name || h.actor_name || 'سیستم'}
                              </span>{' '}
                              <span style={{ color: 'var(--text-muted)' }}>
                                {ACTION_LABELS[h.action] || h.action}
                              </span>
                              {(h.old_value || h.new_value) && (
                                <p className="text-[11px]" style={{ color: 'var(--text-soft)' }}>
                                  {h.field_name ? `${h.field_name}: ` : ''}
                                  {h.old_value ? `${h.old_value} ← ` : ''}
                                  {h.new_value}
                                </p>
                              )}
                            </div>
                            <span className="text-[11px] tabular-nums shrink-0" style={{ color: 'var(--text-soft)' }}>
                              {formatJalali(h.created_at, 'short')}
                            </span>
                          </div>
                        )
                      })
                    )}
                  </div>
                )}
              </div>
            </>
          ) : null}
        </div>
      </aside>
      <ImagePreviewModal
        image={previewImage}
        onClose={() => setPreviewImage(null)}
      />
    </div>
  )
}
