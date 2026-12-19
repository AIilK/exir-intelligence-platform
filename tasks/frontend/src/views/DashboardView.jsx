import React, { useEffect, useState, useCallback } from 'react'
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Clock,
  Layers,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  ThumbsDown,
  ThumbsUp,
  Users,
  ArrowUpLeft,
} from 'lucide-react'
import { approveItem, getDashboard, rejectItem } from '../api'
import { formatJalali, formatNumberFa, toPersianDigits } from '../jalali'

const ROLE_CAN_APPROVE = new Set(['admin', 'executive', 'dept_manager'])

const PRIORITY_LABELS = {
  critical: 'بحرانی',
  high: 'بالا',
  medium: 'متوسط',
  low: 'پایین',
}

const PRIORITY_BADGE_STYLES = {
  critical: { background: 'var(--danger-soft)', color: 'var(--danger)' },
  high: { background: 'var(--warn-soft)', color: 'var(--warn)' },
  medium: { background: 'var(--info-soft)', color: 'var(--info)' },
  low: { background: 'var(--bg-subtle)', color: 'var(--text-muted)' },
}

export default function DashboardView({
  departments = [],
  users = [],
  activeDeptId,
  currentUser,
  onSelectItem,
  onNavigate,
  onRefresh,
  onToast,
}) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState(null)

  const canApprove = currentUser && ROLE_CAN_APPROVE.has(currentUser.role)

  const loadDashboard = useCallback(async () => {
    setLoading(true)
    try {
      const res = await getDashboard(activeDeptId || '')
      setData(res)
    } catch (err) {
      onToast?.(err.message || 'خطا در دریافت اطلاعات داشبورد', 'error')
    } finally {
      setLoading(false)
    }
  }, [activeDeptId, onToast])

  useEffect(() => {
    loadDashboard()
  }, [loadDashboard])

  const handleQuickApprove = async (itemId, approve) => {
    setBusyId(itemId)
    try {
      if (approve) {
        await approveItem(itemId, 'تایید سریع از داشبورد')
        onToast?.('آیتم با موفقیت تایید شد', 'success')
      } else {
        await rejectItem(itemId, 'رد سریع از داشبورد')
        onToast?.('آیتم رد شد', 'info')
      }
      await loadDashboard()
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در ثبت تصمیم تاییدیه', 'error')
    } finally {
      setBusyId(null)
    }
  }

  const kpis = data?.kpis || data || {}
  const totalOpen = kpis.open ?? kpis.total_open ?? kpis.open_count ?? 0
  const overdueCritical =
    kpis.overdue ??
    kpis.overdue_or_critical ??
    kpis.overdue_critical ??
    kpis.overdue_count ??
    0
  const slaBreached = kpis.sla_breached ?? kpis.breached_count ?? 0
  const pendingApprovalsCount =
    kpis.pending_approvals ?? kpis.pending_approval_count ?? 0
  const completed7d =
    kpis.completed_7d ?? kpis.completed_last_7_days ?? kpis.completed_recent ?? 0

  const deptBreakdown =
    data?.by_department || data?.department_breakdown || data?.departments || []
  const pendingList =
    data?.pending_approvals_list ||
    data?.pending_approvals ||
    data?.approvals ||
    []
  const teamWorkload = data?.team_workload || data?.workload || []
  const bottlenecks =
    data?.bottlenecks || data?.bottleneck_stages || data?.stages || []
  const recentActivity = data?.recent_activity || data?.activity || []

  const maxDeptTotal = Math.max(
    1,
    ...deptBreakdown.map((d) => (d.open_count ?? d.open ?? 0) + (d.overdue_count ?? d.overdue ?? 0))
  )

  const maxWorkload = Math.max(
    1,
    ...teamWorkload.map((w) => w.open_count ?? w.count ?? w.total ?? 0)
  )

  const kpiCards = [
    {
      label: 'کل کارهای باز',
      value: totalOpen,
      icon: Layers,
      accent: 'var(--accent)',
      soft: 'var(--accent-soft)',
      onClick: () => onNavigate?.('list'),
    },
    {
      label: 'سررسید گذشته / بحرانی',
      value: overdueCritical,
      icon: AlertTriangle,
      accent: 'var(--warn)',
      soft: 'var(--warn-soft)',
      onClick: () => onNavigate?.('list'),
    },
    {
      label: 'نقض SLA',
      value: slaBreached,
      icon: ShieldAlert,
      accent: 'var(--danger)',
      soft: 'var(--danger-soft)',
      onClick: () => onNavigate?.('list'),
    },
    {
      label: 'در انتظار تایید مدیر',
      value: pendingApprovalsCount,
      icon: ShieldCheck,
      accent: 'var(--info)',
      soft: 'var(--info-soft)',
      onClick: () => onNavigate?.('approvals'),
    },
    {
      label: 'تکمیل‌شده ۷ روز اخیر',
      value: completed7d,
      icon: CheckCircle2,
      accent: 'var(--ok)',
      soft: 'var(--ok-soft)',
      onClick: () => onNavigate?.('list'),
    },
  ]

  return (
    <div className="space-y-6 max-w-[1600px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold" style={{ color: 'var(--text-ink)' }}>
            نمای کلی مدیریت عملیات اکسیر
          </h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-soft)' }}>
            نمای لحظه‌ای کارها، گلوگاه‌ها، نقض SLA و تاییدیه‌های مدیریتی
          </p>
        </div>
        <button
          type="button"
          onClick={loadDashboard}
          disabled={loading}
          className="ops-btn ops-btn-secondary text-xs"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          بروزرسانی
        </button>
      </div>

      {/* 5 KPI Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3.5">
        {kpiCards.map((card) => {
          const Icon = card.icon
          return (
            <button
              key={card.label}
              type="button"
              onClick={card.onClick}
              className="ops-card ops-card-hover p-4 text-right flex flex-col justify-between gap-3 cursor-pointer"
            >
              <div className="flex items-center justify-between w-full">
                <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
                  {card.label}
                </span>
                <span
                  className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
                  style={{ backgroundColor: card.soft, color: card.accent }}
                >
                  <Icon className="w-4 h-4" />
                </span>
              </div>
              <div className="flex items-baseline justify-between">
                <span
                  className="text-2xl font-bold tabular-nums"
                  style={{ color: 'var(--text-ink)' }}
                >
                  {loading && !data ? '—' : formatNumberFa(card.value)}
                </span>
                <ArrowUpLeft className="w-3.5 h-3.5" style={{ color: 'var(--text-soft)' }} />
              </div>
            </button>
          )
        })}
      </div>

      {/* Main Grid: Department Breakdown + Pending Manager Approvals */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Department Breakdown */}
        <div className="ops-card p-5 lg:col-span-7 flex flex-col">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <BarChart3 className="w-4 h-4" style={{ color: 'var(--accent)' }} />
              <h2 className="text-sm font-bold">وضعیت کارهای باز و معوق به تفکیک دپارتمان</h2>
            </div>
            <div className="flex items-center gap-3 text-[11px]" style={{ color: 'var(--text-soft)' }}>
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-2.5 rounded-sm inline-block" style={{ backgroundColor: 'var(--accent)' }} />
                باز
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-2.5 rounded-sm inline-block" style={{ backgroundColor: 'var(--danger)' }} />
                معوق / سررسید گذشته
              </span>
            </div>
          </div>

          {deptBreakdown.length === 0 ? (
            <div className="py-10 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              {loading ? 'در حال بارگذاری آمار دپارتمان‌ها...' : 'داده‌ای برای نمایش وجود ندارد'}
            </div>
          ) : (
            <div className="space-y-3.5">
              {deptBreakdown.map((dept) => {
                const openCount = dept.open_count ?? dept.open ?? 0
                const overdueCount = dept.overdue_count ?? dept.overdue ?? 0
                const deptId = dept.department_id ?? dept.id
                const deptObj = departments.find((d) => d.id === deptId)
                const nameFa = dept.name_fa || deptObj?.name_fa || dept.key || 'دپارتمان'
                const openPct = Math.round((openCount / maxDeptTotal) * 100)
                const overduePct = Math.round((overdueCount / maxDeptTotal) * 100)

                return (
                  <div
                    key={deptId || nameFa}
                    onClick={() => deptId && onNavigate?.('board', deptId)}
                    className="group cursor-pointer rounded-lg p-2 -mx-2 transition-colors hover:bg-[var(--bg-subtle)]"
                  >
                    <div className="flex items-center justify-between text-xs mb-1.5">
                      <div className="flex items-center gap-2 font-medium">
                        <span
                          className="w-2 h-2 rounded-full shrink-0"
                          style={{ backgroundColor: dept.color || deptObj?.color || 'var(--accent)' }}
                        />
                        <span>{nameFa}</span>
                      </div>
                      <div className="flex items-center gap-3 tabular-nums text-[11px]">
                        <span style={{ color: 'var(--text-muted)' }}>
                          باز: <strong style={{ color: 'var(--text-ink)' }}>{formatNumberFa(openCount)}</strong>
                        </span>
                        <span style={{ color: overdueCount > 0 ? 'var(--danger)' : 'var(--text-soft)' }}>
                          معوق: <strong>{formatNumberFa(overdueCount)}</strong>
                        </span>
                      </div>
                    </div>
                    <div
                      className="h-2.5 w-full rounded-full overflow-hidden flex gap-0.5"
                      style={{ backgroundColor: 'var(--bg-subtle)' }}
                    >
                      {openCount > 0 && (
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${Math.max(4, openPct)}%`,
                            backgroundColor: 'var(--accent)',
                          }}
                        />
                      )}
                      {overdueCount > 0 && (
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${Math.max(4, overduePct)}%`,
                            backgroundColor: 'var(--danger)',
                          }}
                        />
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {/* Pending Manager Approvals Quick-Action List */}
        <div className="ops-card p-5 lg:col-span-5 flex flex-col">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4" style={{ color: 'var(--info)' }} />
              <h2 className="text-sm font-bold">تاییدیه‌های در انتظار مدیر</h2>
            </div>
            <button
              type="button"
              onClick={() => onNavigate?.('approvals')}
              className="text-xs font-medium hover:underline cursor-pointer"
              style={{ color: 'var(--accent)' }}
            >
              مشاهده همه
            </button>
          </div>

          {Array.isArray(pendingList) && pendingList.length === 0 ? (
            <div className="py-10 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              {loading ? 'در حال بررسی...' : 'هیچ تاییدیه منتظری وجود ندارد'}
            </div>
          ) : (
            <div className="space-y-2.5 overflow-y-auto max-h-[340px] pr-0.5">
              {(Array.isArray(pendingList) ? pendingList : []).slice(0, 6).map((item) => {
                const pStyle = PRIORITY_BADGE_STYLES[item.priority] || PRIORITY_BADGE_STYLES.medium
                const isBusy = busyId === item.id
                return (
                  <div
                    key={item.id}
                    className="p-3 rounded-lg border flex flex-col gap-2"
                    style={{
                      borderColor: 'var(--border-hairline)',
                      backgroundColor: 'var(--bg-canvas)',
                    }}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onSelectItem?.(item.id)}
                        className="text-right font-medium text-xs hover:underline cursor-pointer line-clamp-1"
                        style={{ color: 'var(--text-ink)' }}
                      >
                        <span className="tabular-nums ml-1.5 font-mono text-[11px]" style={{ color: 'var(--accent)' }}>
                          {item.key}
                        </span>
                        {item.title}
                      </button>
                      <span className="ops-badge shrink-0" style={pStyle}>
                        {PRIORITY_LABELS[item.priority] || item.priority}
                      </span>
                    </div>

                    <div className="flex items-center justify-between gap-2 text-[11px]" style={{ color: 'var(--text-soft)' }}>
                      <span>
                        {item.department_name_fa || ''}
                        {item.reporter_name ? ` • درخواست: ${item.reporter_name}` : ''}
                      </span>
                      {canApprove && (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleQuickApprove(item.id, true)}
                            className="ops-btn py-1 px-2.5 text-[11px]"
                            style={{ backgroundColor: 'var(--ok-soft)', color: 'var(--ok)' }}
                          >
                            <ThumbsUp className="w-3 h-3" />
                            تایید
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleQuickApprove(item.id, false)}
                            className="ops-btn py-1 px-2.5 text-[11px]"
                            style={{ backgroundColor: 'var(--danger-soft)', color: 'var(--danger)' }}
                          >
                            <ThumbsDown className="w-3 h-3" />
                            رد
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </div>

      {/* Bottom Row: Team Workload + Bottleneck Stages + Recent Activity */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Team Workload */}
        <div className="ops-card p-5 lg:col-span-4">
          <div className="flex items-center gap-2 mb-4">
            <Users className="w-4 h-4" style={{ color: 'var(--accent)' }} />
            <h2 className="text-sm font-bold">بار کاری تیم</h2>
          </div>
          {teamWorkload.length === 0 ? (
            <div className="py-8 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              اطلاعاتی ثبت نشده است
            </div>
          ) : (
            <div className="space-y-3">
              {teamWorkload.slice(0, 8).map((member, idx) => {
                const count = member.open_count ?? member.count ?? member.total ?? 0
                const name = member.full_name || member.name || member.username || 'بدون مسئول'
                const pct = Math.round((count / maxWorkload) * 100)
                return (
                  <div key={member.user_id || member.id || idx} className="space-y-1">
                    <div className="flex items-center justify-between text-xs">
                      <div className="flex items-center gap-2">
                        <span
                          className="w-5 h-5 rounded-full text-[10px] font-bold text-white flex items-center justify-center shrink-0"
                          style={{ backgroundColor: member.avatar_color || 'var(--accent)' }}
                        >
                          {name.slice(0, 1)}
                        </span>
                        <span className="truncate max-w-[160px]">{name}</span>
                      </div>
                      <span className="tabular-nums font-semibold text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {formatNumberFa(count)} کار
                      </span>
                    </div>
                    <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-subtle)' }}>
                      <div
                        className="h-full rounded-full"
                        style={{ width: `${Math.max(5, pct)}%`, backgroundColor: 'var(--accent)' }}
                      />
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {/* Bottleneck Stages */}
        <div className="ops-card p-5 lg:col-span-4">
          <div className="flex items-center gap-2 mb-4">
            <Clock className="w-4 h-4" style={{ color: 'var(--warn)' }} />
            <h2 className="text-sm font-bold">مراحل گلوگاهی</h2>
          </div>
          {bottlenecks.length === 0 ? (
            <div className="py-8 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              گلوگاهی شناسایی نشد
            </div>
          ) : (
            <div className="space-y-2.5">
              {bottlenecks.slice(0, 7).map((st, idx) => {
                const count = st.item_count ?? st.count ?? 0
                const wip = st.wip_limit
                const exceeded = wip && count > wip
                return (
                  <div
                    key={st.status_id || st.id || idx}
                    className="flex items-center justify-between p-2.5 rounded-lg border text-xs"
                    style={{ borderColor: 'var(--border-hairline)' }}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="w-2.5 h-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: st.color || 'var(--warn)' }}
                      />
                      <div className="truncate">
                        <div className="font-medium truncate">{st.status_name_fa || st.name_fa || st.name}</div>
                        {st.department_name_fa && (
                          <div className="text-[10px]" style={{ color: 'var(--text-soft)' }}>
                            {st.department_name_fa}
                          </div>
                        )}
                      </div>
                    </div>
                    <span
                      className="ops-badge tabular-nums shrink-0"
                      style={{
                        backgroundColor: exceeded ? 'var(--danger-soft)' : 'var(--bg-subtle)',
                        color: exceeded ? 'var(--danger)' : 'var(--text-ink)',
                      }}
                    >
                      {formatNumberFa(count)}
                      {wip ? ` / ${formatNumberFa(wip)}` : ' تسک'}
                    </span>
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {/* Recent Activity Feed */}
        <div className="ops-card p-5 lg:col-span-4">
          <div className="flex items-center gap-2 mb-4">
            <Activity className="w-4 h-4" style={{ color: 'var(--info)' }} />
            <h2 className="text-sm font-bold">فعالیت‌های اخیر</h2>
          </div>
          {recentActivity.length === 0 ? (
            <div className="py-8 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              فعالیت اخیری ثبت نشده است
            </div>
          ) : (
            <div className="space-y-2.5 max-h-[300px] overflow-y-auto">
              {recentActivity.slice(0, 10).map((act, idx) => (
                <div
                  key={act.id || idx}
                  className="flex items-start justify-between gap-2 pb-2.5 border-b last:border-b-0 text-xs"
                  style={{ borderColor: 'var(--border-hairline)' }}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span className="font-semibold">{act.actor_name || act.user_name || 'سیستم'}</span>
                      <span style={{ color: 'var(--text-muted)' }}>
                        {act.summary || act.action_label || act.action}
                      </span>
                    </div>
                    {act.work_item_id && (
                      <button
                        type="button"
                        onClick={() => onSelectItem?.(act.work_item_id)}
                        className="text-[11px] mt-0.5 hover:underline cursor-pointer truncate block"
                        style={{ color: 'var(--accent)' }}
                      >
                        <span className="font-mono ml-1">{act.item_key || `#${toPersianDigits(act.work_item_id)}`}</span>
                        {act.item_title || ''}
                      </button>
                    )}
                  </div>
                  <span className="text-[10px] shrink-0 tabular-nums" style={{ color: 'var(--text-soft)' }}>
                    {act.created_at ? formatJalali(act.created_at, 'short') : ''}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
