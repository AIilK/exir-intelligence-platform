import React, { useState, useRef, useEffect } from 'react'
import {
  Search,
  Plus,
  Sparkles,
  Bell,
  Sun,
  Moon,
  LogOut,
  CheckCheck,
  X,
} from 'lucide-react'
import { toPersianDigits, formatJalali } from '../jalali'

const ROLE_LABELS = {
  admin: 'مدیر سیستم',
  executive: 'مدیر ارشد',
  dept_manager: 'مدیر دپارتمان',
  member: 'کارشناس',
  viewer: 'مشاهده‌گر',
}

export default function TopBar({
  currentUser,
  searchQuery,
  onSearchChange,
  activeDept,
  onClearDept,
  onOpenQuickCreate,
  onOpenAi,
  notifications = [],
  onMarkNotificationRead,
  onMarkAllNotificationsRead,
  onSelectItem,
  theme,
  onToggleTheme,
  onLogout,
}) {
  const [notifOpen, setNotifOpen] = useState(false)
  const notifRef = useRef(null)

  const unreadCount = notifications.filter((n) => !n.is_read).length

  useEffect(() => {
    function handleOutside(e) {
      if (notifRef.current && !notifRef.current.contains(e.target)) {
        setNotifOpen(false)
      }
    }
    if (notifOpen) document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [notifOpen])

  return (
    <header className="h-14 sticky top-0 z-30 bg-[var(--bg-surface)]/95 backdrop-blur border-b border-[var(--border-hairline)] px-4 flex items-center justify-between gap-3">
      {/* Search & Active Dept */}
      <div className="flex items-center gap-2.5 flex-1 max-w-xl">
        <div className="relative flex-1">
          <Search className="w-4 h-4 text-[var(--text-soft)] absolute right-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="جستجو بر اساس کلید (FIN-101)، عنوان، مسئول یا پرونده اکسیر..."
            className="ops-input !pr-9 !py-1.5 text-xs"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-soft)] hover:text-[var(--text-ink)]"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        {activeDept && (
          <span className="ops-badge bg-[var(--accent-soft)] text-[var(--accent)] gap-1.5 py-1 px-2.5">
            <span
              className="w-2 h-2 rounded-full"
              style={{ backgroundColor: activeDept.color || '#0D6E6E' }}
            />
            <span>{activeDept.name_fa}</span>
            <button
              type="button"
              onClick={onClearDept}
              className="hover:text-[var(--danger)]"
              title="حذف فیلتر دپارتمان"
            >
              <X className="w-3 h-3" />
            </button>
          </span>
        )}
      </div>

      {/* Actions */}
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => onOpenQuickCreate({})}
          className="ops-btn ops-btn-primary !py-1.5 !px-3 text-xs"
        >
          <Plus className="w-4 h-4" />
          <span>کار جدید</span>
        </button>

        <button
          type="button"
          onClick={onOpenAi}
          className="ops-btn ops-btn-secondary !py-1.5 !px-3 text-xs"
          title="دستیار هوشمند عملیات"
        >
          <Sparkles className="w-4 h-4 text-[var(--accent)]" />
          <span className="hidden sm:inline">دستیار هوشمند</span>
        </button>

        {/* Notifications */}
        <div ref={notifRef} className="relative">
          <button
            type="button"
            onClick={() => setNotifOpen((v) => !v)}
            className="ops-btn ops-btn-ghost !p-2 relative"
            title="اعلان‌ها"
          >
            <Bell className="w-4 h-4" />
            {unreadCount > 0 && (
              <span className="absolute -top-0.5 -left-0.5 min-w-[17px] h-[17px] px-1 rounded-full bg-[var(--danger)] text-white text-[10px] font-bold flex items-center justify-center tabular-nums">
                {toPersianDigits(unreadCount > 9 ? '9+' : unreadCount)}
              </span>
            )}
          </button>

          {notifOpen && (
            <div className="absolute left-0 mt-2 w-80 max-h-96 overflow-hidden flex flex-col rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-md)] z-50">
              <div className="px-3.5 py-2.5 border-b border-[var(--border-hairline)] flex items-center justify-between">
                <span className="text-xs font-bold text-[var(--text-ink)]">
                  اعلان‌ها ({toPersianDigits(unreadCount)} خوانده‌نشده)
                </span>
                {unreadCount > 0 && (
                  <button
                    type="button"
                    onClick={onMarkAllNotificationsRead}
                    className="text-[11px] text-[var(--accent)] hover:underline flex items-center gap-1"
                  >
                    <CheckCheck className="w-3.5 h-3.5" />
                    خوانده شدن همه
                  </button>
                )}
              </div>
              <div className="overflow-y-auto divide-y divide-[var(--border-hairline)]">
                {notifications.length === 0 ? (
                  <div className="p-6 text-center text-xs text-[var(--text-soft)]">
                    اعلانی ثبت نشده است.
                  </div>
                ) : (
                  notifications.slice(0, 20).map((n) => (
                    <button
                      key={n.id}
                      type="button"
                      onClick={() => {
                        if (!n.is_read) onMarkNotificationRead(n.id)
                        if (n.work_item_id) onSelectItem(n.work_item_id)
                        setNotifOpen(false)
                      }}
                      className={`w-full text-right px-3.5 py-2.5 transition-colors hover:bg-[var(--bg-subtle)] ${
                        !n.is_read ? 'bg-[var(--accent-soft)]/40' : ''
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="text-xs font-semibold text-[var(--text-ink)]">
                          {n.title}
                        </span>
                        {!n.is_read && (
                          <span className="w-2 h-2 rounded-full bg-[var(--accent)] shrink-0 mt-1" />
                        )}
                      </div>
                      {n.body && (
                        <p className="text-[11px] text-[var(--text-muted)] mt-0.5 line-clamp-2">
                          {n.body}
                        </p>
                      )}
                      {n.created_at && (
                        <span className="text-[10px] text-[var(--text-soft)] mt-1 block tabular-nums">
                          {formatJalali(n.created_at)}
                        </span>
                      )}
                    </button>
                  ))
                )}
              </div>
            </div>
          )}
        </div>

        {/* Theme Toggle */}
        <button
          type="button"
          onClick={onToggleTheme}
          className="ops-btn ops-btn-ghost !p-2"
          title={theme === 'dark' ? 'حالت روشن' : 'حالت تاریک'}
        >
          {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </button>

        {/* User Profile & Logout */}
        <div className="flex items-center gap-2 pr-2 border-r border-[var(--border-hairline)]">
          <div
            className="w-7 h-7 rounded-full text-white text-xs font-bold flex items-center justify-center shrink-0"
            style={{ backgroundColor: currentUser?.avatar_color || '#0D6E6E' }}
            title={currentUser?.full_name}
          >
            {(currentUser?.full_name || currentUser?.username || 'ک').slice(0, 1)}
          </div>
          <div className="hidden md:block leading-tight">
            <div className="text-xs font-semibold text-[var(--text-ink)]">
              {currentUser?.full_name || currentUser?.username}
            </div>
            <div className="text-[10px] text-[var(--text-soft)]">
              {ROLE_LABELS[currentUser?.role] || currentUser?.role}
            </div>
          </div>
          <button
            type="button"
            onClick={onLogout}
            className="ops-btn ops-btn-ghost !p-1.5 text-[var(--text-soft)] hover:text-[var(--danger)]"
            title="خروج از حساب"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </div>
      </div>
    </header>
  )
}
