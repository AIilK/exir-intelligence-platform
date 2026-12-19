import React from 'react'
import {
  LayoutDashboard,
  Kanban,
  ListChecks,
  CalendarDays,
  GanttChart,
  ShieldCheck,
  Database,
  Repeat,
  GitBranch,
  Share2,
  Users,
  Layers,
  ChevronRight,
  ChevronLeft,
} from 'lucide-react'
import { toPersianDigits } from '../jalali'

const NAV_MAIN = [
  { key: 'dashboard', label: 'نمای کلی مدیریت', icon: LayoutDashboard },
  { key: 'board', label: 'تابلوی پیگیری کارها', icon: Kanban },
  { key: 'list', label: 'لیست کارها', icon: ListChecks },
  { key: 'calendar', label: 'تقویم شمسی', icon: CalendarDays },
  { key: 'timeline', label: 'تایم‌لاین', icon: GanttChart },
]

const NAV_OPS = [
  { key: 'approvals', label: 'صف تاییدیه‌ها', icon: ShieldCheck, badgeKey: 'approvals' },
  { key: 'records', label: 'رکوردهای زنده اکسیر', icon: Database },
  { key: 'recurring', label: 'کارهای تکرارشونده', icon: Repeat },
]

const NAV_ADMIN = [
  { key: 'routing', label: 'گراف مسیر ارجاع', icon: Share2 },
  { key: 'workflows', label: 'گردش‌کار و SLA', icon: GitBranch },
  { key: 'users', label: 'کاربران و دسترسی', icon: Users },
]

export default function Sidebar({
  activeView,
  onSelectView,
  departments = [],
  activeDeptId,
  onSelectDept,
  pendingApprovalsCount = 0,
  collapsed = false,
  onToggleCollapse,
  currentUser,
}) {
  const isAdminOrManager = ['admin', 'executive', 'dept_manager'].includes(
    currentUser?.role,
  )

  function renderNavItem(item) {
    const Icon = item.icon
    const isActive = activeView === item.key
    return (
      <button
        key={item.key}
        type="button"
        onClick={() => onSelectView(item.key)}
        title={collapsed ? item.label : undefined}
        className={`w-full flex items-center justify-between gap-2.5 px-3 py-2 rounded-lg text-[13px] font-medium transition-colors ${
          isActive
            ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-semibold'
            : 'text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-ink)]'
        }`}
      >
        <span className="flex items-center gap-2.5 min-w-0">
          <Icon className="w-4 h-4 shrink-0" />
          {!collapsed && <span className="truncate">{item.label}</span>}
        </span>
        {!collapsed && item.badgeKey === 'approvals' && pendingApprovalsCount > 0 && (
          <span className="ops-badge bg-[var(--warn-soft)] text-[var(--warn)] tabular-nums">
            {toPersianDigits(pendingApprovalsCount)}
          </span>
        )}
      </button>
    )
  }

  return (
    <aside
      className={`h-screen sticky top-0 shrink-0 border-l border-[var(--border-hairline)] bg-[var(--bg-surface)] flex flex-col transition-all duration-200 ${
        collapsed ? 'w-16' : 'w-64'
      }`}
    >
      {/* Brand */}
      <div className="h-14 px-3.5 border-b border-[var(--border-hairline)] flex items-center justify-between">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-[var(--accent)] text-[var(--accent-ink)] flex items-center justify-center shrink-0">
            <Layers className="w-4 h-4" />
          </div>
          {!collapsed && (
            <div className="min-w-0">
              <div className="text-sm font-bold text-[var(--text-ink)] truncate">
                اکسیر تسک
              </div>
              <div className="text-[10px] text-[var(--text-soft)] truncate">
                استودیو عملیات منصف‌زاده
              </div>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onToggleCollapse}
          className="ops-btn ops-btn-ghost !p-1.5"
          title={collapsed ? 'باز کردن منو' : 'جمع کردن منو'}
        >
          {collapsed ? <ChevronLeft className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
        </button>
      </div>

      {/* Navigation */}
      <div className="flex-1 overflow-y-auto px-2.5 py-3 space-y-5">
        <div className="space-y-1">
          {!collapsed && (
            <div className="px-2.5 pb-1 text-[10px] font-bold uppercase tracking-wider text-[var(--text-soft)]">
              فضای کار
            </div>
          )}
          {NAV_MAIN.map(renderNavItem)}
        </div>

        <div className="space-y-1">
          {!collapsed && (
            <div className="px-2.5 pb-1 text-[10px] font-bold uppercase tracking-wider text-[var(--text-soft)]">
              عملیات یکپارچه
            </div>
          )}
          {NAV_OPS.map(renderNavItem)}
        </div>

        {isAdminOrManager && (
          <div className="space-y-1">
            {!collapsed && (
              <div className="px-2.5 pb-1 text-[10px] font-bold uppercase tracking-wider text-[var(--text-soft)]">
                پیکربندی
              </div>
            )}
            {NAV_ADMIN.map(renderNavItem)}
          </div>
        )}

        {/* Department Filter */}
        {!collapsed && departments.length > 0 && (
          <div className="pt-2 border-t border-[var(--border-hairline)]">
            <div className="px-2.5 pb-1.5 flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase tracking-wider text-[var(--text-soft)]">
                دپارتمان‌ها
              </span>
              {activeDeptId && (
                <button
                  type="button"
                  onClick={() => onSelectDept(null)}
                  className="text-[10px] text-[var(--accent)] hover:underline"
                >
                  همه
                </button>
              )}
            </div>
            <div className="space-y-0.5">
              <button
                type="button"
                onClick={() => onSelectDept(null)}
                className={`w-full flex items-center gap-2 px-2.5 py-1.5 rounded-lg text-xs transition-colors ${
                  !activeDeptId
                    ? 'bg-[var(--bg-subtle)] text-[var(--text-ink)] font-semibold'
                    : 'text-[var(--text-muted)] hover:bg-[var(--bg-subtle)]'
                }`}
              >
                <span className="w-2 h-2 rounded-full bg-[var(--accent)]" />
                <span className="truncate">همه دپارتمان‌ها</span>
              </button>
              {departments.map((dept) => {
                const selected = Number(activeDeptId) === Number(dept.id)
                return (
                  <button
                    key={dept.id}
                    type="button"
                    onClick={() => onSelectDept(dept.id)}
                    className={`w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-xs transition-colors ${
                      selected
                        ? 'bg-[var(--bg-subtle)] text-[var(--text-ink)] font-semibold'
                        : 'text-[var(--text-muted)] hover:bg-[var(--bg-subtle)]'
                    }`}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <span
                        className="w-2 h-2 rounded-full shrink-0"
                        style={{ backgroundColor: dept.color || '#0D6E6E' }}
                      />
                      <span className="truncate">{dept.name_fa}</span>
                    </span>
                    <span className="text-[10px] text-[var(--text-soft)] tabular-nums" dir="ltr">
                      {dept.key}
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        )}
      </div>
    </aside>
  )
}
