import React, { useCallback, useEffect, useState } from 'react'
import {
  CheckCircle2,
  Clock,
  ExternalLink,
  RefreshCw,
  ShieldCheck,
  ThumbsDown,
  ThumbsUp,
  XCircle,
} from 'lucide-react'
import { approveItem, listApprovals, rejectItem } from '../api'
import { formatJalali, formatNumberFa } from '../jalali'

const ROLE_CAN_APPROVE = new Set(['admin', 'executive', 'dept_manager'])

const TABS = [
  { key: 'pending', label: 'در انتظار تایید' },
  { key: 'approved', label: 'تایید شده' },
  { key: 'rejected', label: 'رد شده' },
  { key: '', label: 'همه' },
]

const STATUS_BADGES = {
  pending: { label: 'در انتظار', bg: 'var(--warn-soft)', color: 'var(--warn)' },
  approved: { label: 'تایید شده', bg: 'var(--ok-soft)', color: 'var(--ok)' },
  rejected: { label: 'رد شده', bg: 'var(--danger-soft)', color: 'var(--danger)' },
}

const SLA_BADGES = {
  ok: { label: 'عادی', bg: 'var(--ok-soft)', color: 'var(--ok)' },
  warning: { label: 'نزدیک به سررسید', bg: 'var(--warn-soft)', color: 'var(--warn)' },
  breached: { label: 'نقض SLA', bg: 'var(--danger-soft)', color: 'var(--danger)' },
  paused: { label: 'متوقف', bg: 'var(--bg-subtle)', color: 'var(--text-muted)' },
}

export default function ApprovalsView({
  departments = [],
  users = [],
  currentUser,
  onSelectItem,
  onRefresh,
  onToast,
}) {
  const [statusFilter, setStatusFilter] = useState('pending')
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [notes, setNotes] = useState({})
  const [busyId, setBusyId] = useState(null)

  const canApprove = currentUser && ROLE_CAN_APPROVE.has(currentUser.role)

  const loadApprovals = useCallback(async () => {
    setLoading(true)
    try {
      const res = await listApprovals(statusFilter)
      setItems(Array.isArray(res) ? res : res?.items || [])
    } catch (err) {
      onToast?.(err.message || 'خطا در دریافت صف تاییدیه‌ها', 'error')
    } finally {
      setLoading(false)
    }
  }, [statusFilter, onToast])

  useEffect(() => {
    loadApprovals()
  }, [loadApprovals])

  const handleDecision = async (itemId, approve) => {
    setBusyId(itemId)
    const note = (notes[itemId] || '').trim()
    try {
      if (approve) {
        await approveItem(itemId, note)
        onToast?.('درخواست تایید شد', 'success')
      } else {
        await rejectItem(itemId, note)
        onToast?.('درخواست رد شد', 'info')
      }
      setNotes((prev) => {
        const next = { ...prev }
        delete next[itemId]
        return next
      })
      await loadApprovals()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در ثبت تاییدیه', 'error')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-5 max-w-[1400px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center"
            style={{ backgroundColor: 'var(--info-soft)', color: 'var(--info)' }}
          >
            <ShieldCheck className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold">صف تاییدیه‌های مدیریتی</h1>
            <p className="text-xs" style={{ color: 'var(--text-soft)' }}>
              بررسی و تصمیم‌گیری درباره درخواست‌های نیازمند تایید مدیر دپارتمان یا مدیرعامل
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={loadApprovals}
          disabled={loading}
          className="ops-btn ops-btn-secondary text-xs"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          بروزرسانی
        </button>
      </div>

      {/* Filter Tabs */}
      <div className="flex flex-wrap items-center gap-2 border-b pb-3" style={{ borderColor: 'var(--border-hairline)' }}>
        {TABS.map((t) => {
          const active = statusFilter === t.key
          return (
            <button
              key={t.key || 'all'}
              type="button"
              onClick={() => setStatusFilter(t.key)}
              className={`ops-btn text-xs ${active ? 'ops-btn-primary' : 'ops-btn-secondary'}`}
            >
              {t.label}
            </button>
          )
        })}
        <span className="mr-auto text-xs tabular-nums" style={{ color: 'var(--text-soft)' }}>
          {formatNumberFa(items.length)} مورد
        </span>
      </div>

      {/* List */}
      {loading && items.length === 0 ? (
        <div className="ops-card p-10 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
          در حال بارگذاری تاییدیه‌ها...
        </div>
      ) : items.length === 0 ? (
        <div className="ops-card p-10 text-center space-y-2">
          <CheckCircle2 className="w-8 h-8 mx-auto" style={{ color: 'var(--ok)' }} />
          <div className="text-sm font-medium">موردی در این وضعیت وجود ندارد</div>
          <div className="text-xs" style={{ color: 'var(--text-soft)' }}>
            تمامی تاییدیه‌های این بخش رسیدگی شده‌اند.
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const dept = departments.find((d) => d.id === item.department_id)
            const reporter = users.find((u) => u.id === item.reporter_id)
            const approver = users.find((u) => u.id === item.approved_by_id)
            const stBadge = STATUS_BADGES[item.approval_status] || STATUS_BADGES.pending
            const slaBadge = SLA_BADGES[item.sla_status] || SLA_BADGES.ok
            const isPending = item.approval_status === 'pending'
            const isBusy = busyId === item.id

            return (
              <div key={item.id} className="ops-card p-4 space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1 min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="font-mono text-xs font-bold px-2 py-0.5 rounded"
                        style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
                      >
                        {item.key}
                      </span>
                      <button
                        type="button"
                        onClick={() => onSelectItem?.(item.id)}
                        className="text-sm font-bold hover:underline cursor-pointer text-right"
                      >
                        {item.title}
                      </button>
                      <span className="ops-badge" style={{ backgroundColor: stBadge.bg, color: stBadge.color }}>
                        {stBadge.label}
                      </span>
                      <span className="ops-badge" style={{ backgroundColor: slaBadge.bg, color: slaBadge.color }}>
                        <Clock className="w-3 h-3" />
                        {slaBadge.label}
                      </span>
                    </div>

                    {item.description && (
                      <p className="text-xs line-clamp-2" style={{ color: 'var(--text-muted)' }}>
                        {item.description}
                      </p>
                    )}

                    <div className="flex flex-wrap items-center gap-4 text-[11px] pt-1" style={{ color: 'var(--text-soft)' }}>
                      <span>دپارتمان: <strong style={{ color: 'var(--text-ink)' }}>{item.department_name_fa || dept?.name_fa || '—'}</strong></span>
                      <span>درخواست‌کننده: <strong style={{ color: 'var(--text-ink)' }}>{item.reporter_name || reporter?.full_name || 'سیستم'}</strong></span>
                      {item.due_date_jalali && (
                        <span>سررسید: <strong className="tabular-nums" style={{ color: 'var(--text-ink)' }}>{formatJalali(item.due_date_jalali, 'short')}</strong></span>
                      )}
                      {item.entity_title && (
                        <span
                          className="ops-badge"
                          style={{ backgroundColor: 'var(--bg-subtle)', color: 'var(--text-ink)' }}
                        >
                          موجودیت اکسیر: {item.entity_title}
                        </span>
                      )}
                      {!isPending && (approver || item.approved_at) && (
                        <span>
                          تصمیم‌گیرنده: <strong style={{ color: 'var(--text-ink)' }}>{approver?.full_name || item.approved_by_name || 'مدیر'}</strong>
                          {item.approved_at ? ` (${formatJalali(item.approved_at, 'short')})` : ''}
                        </span>
                      )}
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => onSelectItem?.(item.id)}
                    className="ops-btn ops-btn-ghost text-xs shrink-0"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    جزئیات
                  </button>
                </div>

                {isPending && canApprove && (
                  <div
                    className="pt-3 border-t flex flex-wrap items-center gap-2.5"
                    style={{ borderColor: 'var(--border-hairline)' }}
                  >
                    <input
                      type="text"
                      value={notes[item.id] || ''}
                      onChange={(e) => setNotes((prev) => ({ ...prev, [item.id]: e.target.value }))}
                      placeholder="یادداشت اختیاری برای تایید یا رد..."
                      className="ops-input flex-1 min-w-[220px] py-1.5 text-xs"
                    />
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleDecision(item.id, true)}
                      className="ops-btn text-xs"
                      style={{ backgroundColor: 'var(--ok)', color: '#fff' }}
                    >
                      <ThumbsUp className="w-3.5 h-3.5" />
                      تایید نهایی
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleDecision(item.id, false)}
                      className="ops-btn ops-btn-danger text-xs"
                    >
                      <ThumbsDown className="w-3.5 h-3.5" />
                      رد درخواست
                    </button>
                  </div>
                )}

                {isPending && !canApprove && (
                  <div className="text-[11px] flex items-center gap-1.5 pt-1" style={{ color: 'var(--text-soft)' }}>
                    <XCircle className="w-3.5 h-3.5" />
                    فقط مدیر دپارتمان، مدیرعامل یا ادمین امکان ثبت تاییدیه را دارد.
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
