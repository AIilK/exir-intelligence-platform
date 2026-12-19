import React, { useState } from 'react'
import {
  Power,
  Shield,
  UserPlus,
  Users as UsersIcon,
  X,
} from 'lucide-react'
import { createUser, updateUser } from '../api'
import { formatNumberFa } from '../jalali'

const ROLES = [
  { key: 'admin', label: 'ادمین سیستم', bg: 'var(--danger-soft)', color: 'var(--danger)' },
  { key: 'executive', label: 'مدیرعامل / اجرایی', bg: 'var(--warn-soft)', color: 'var(--warn)' },
  { key: 'dept_manager', label: 'مدیر دپارتمان', bg: 'var(--info-soft)', color: 'var(--info)' },
  { key: 'member', label: 'کارشناس', bg: 'var(--accent-soft)', color: 'var(--accent)' },
  { key: 'viewer', label: 'ناظر (فقط خواندنی)', bg: 'var(--bg-subtle)', color: 'var(--text-muted)' },
]

export default function UsersView({
  departments = [],
  users = [],
  currentUser,
  onRefresh,
  onToast,
}) {
  const [showCreate, setShowCreate] = useState(false)
  const [busyId, setBusyId] = useState(null)
  const [form, setForm] = useState({
    username: '',
    full_name: '',
    email: '',
    password: '',
    role: 'member',
    department_id: departments[0]?.id || '',
  })

  const canManage =
    !currentUser || ['admin', 'dept_manager'].includes(currentUser.role)

  const handleCreate = async (e) => {
    e.preventDefault()
    if (!form.username.trim() || !form.full_name.trim() || !form.password) {
      onToast?.('نام کاربری، نام کامل و رمز عبور الزامی است', 'error')
      return
    }
    try {
      await createUser({
        username: form.username.trim(),
        full_name: form.full_name.trim(),
        email: form.email.trim(),
        password: form.password,
        role: form.role,
        department_id: form.department_id ? Number(form.department_id) : null,
      })
      onToast?.('کاربر جدید ایجاد شد', 'success')
      setShowCreate(false)
      setForm({
        username: '',
        full_name: '',
        email: '',
        password: '',
        role: 'member',
        department_id: departments[0]?.id || '',
      })
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در ایجاد کاربر', 'error')
    }
  }

  const handleUpdate = async (userId, patch) => {
    setBusyId(userId)
    try {
      await updateUser(userId, patch)
      onToast?.('اطلاعات کاربر بروزرسانی شد', 'success')
      onRefresh?.()
    } catch (err) {
      onToast?.(err.message || 'خطا در بروزرسانی کاربر', 'error')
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
            style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
          >
            <UsersIcon className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold">مدیریت کاربران و سطح دسترسی</h1>
            <p className="text-xs" style={{ color: 'var(--text-soft)' }}>
              تعریف کاربران، نقش‌های سازمانی، انتساب دپارتمان و فعال/غیرفعال‌سازی حساب‌ها
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <span className="text-xs tabular-nums" style={{ color: 'var(--text-soft)' }}>
            {formatNumberFa(users.length)} کاربر
          </span>
          {canManage && (
            <button
              type="button"
              onClick={() => setShowCreate(true)}
              className="ops-btn ops-btn-primary text-xs"
            >
              <UserPlus className="w-4 h-4" />
              کاربر جدید
            </button>
          )}
        </div>
      </div>

      {/* Users Table */}
      <div className="ops-card overflow-x-auto">
        <table className="w-full text-xs text-right border-collapse">
          <thead>
            <tr
              className="border-b"
              style={{
                borderColor: 'var(--border-hairline)',
                backgroundColor: 'var(--bg-subtle)',
                color: 'var(--text-muted)',
              }}
            >
              <th className="py-3 px-4 font-semibold">کاربر</th>
              <th className="py-3 px-4 font-semibold">نام کاربری</th>
              <th className="py-3 px-4 font-semibold">نقش</th>
              <th className="py-3 px-4 font-semibold">دپارتمان</th>
              <th className="py-3 px-4 font-semibold">وضعیت</th>
              {canManage && <th className="py-3 px-4 font-semibold text-left">عملیات</th>}
            </tr>
          </thead>
          <tbody>
            {users.map((u) => {
              const roleMeta = ROLES.find((r) => r.key === u.role) || ROLES[3]
              const isActive = Boolean(u.is_active)
              const isBusy = busyId === u.id
              return (
                <tr
                  key={u.id}
                  className="border-b last:border-b-0"
                  style={{
                    borderColor: 'var(--border-hairline)',
                    opacity: isActive ? 1 : 0.6,
                  }}
                >
                  <td className="py-3 px-4">
                    <div className="flex items-center gap-2.5">
                      <span
                        className="w-7 h-7 rounded-full text-white text-xs font-bold flex items-center justify-center shrink-0"
                        style={{ backgroundColor: u.avatar_color || 'var(--accent)' }}
                      >
                        {(u.full_name || u.username || '?').slice(0, 1)}
                      </span>
                      <div>
                        <div className="font-bold">{u.full_name}</div>
                        {u.email && (
                          <div className="text-[11px]" style={{ color: 'var(--text-soft)' }}>
                            {u.email}
                          </div>
                        )}
                      </div>
                    </div>
                  </td>

                  <td className="py-3 px-4 font-mono" dir="ltr" style={{ textAlign: 'right' }}>
                    {u.username}
                  </td>

                  <td className="py-3 px-4">
                    {canManage ? (
                      <select
                        disabled={isBusy}
                        value={u.role}
                        onChange={(e) => handleUpdate(u.id, { role: e.target.value })}
                        className="ops-input py-1 px-2 text-xs w-40"
                      >
                        {ROLES.map((r) => (
                          <option key={r.key} value={r.key}>
                            {r.label}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span
                        className="ops-badge"
                        style={{ backgroundColor: roleMeta.bg, color: roleMeta.color }}
                      >
                        <Shield className="w-3 h-3" />
                        {roleMeta.label}
                      </span>
                    )}
                  </td>

                  <td className="py-3 px-4">
                    {canManage ? (
                      <select
                        disabled={isBusy}
                        value={u.department_id || ''}
                        onChange={(e) =>
                          handleUpdate(u.id, {
                            department_id: e.target.value ? Number(e.target.value) : null,
                          })
                        }
                        className="ops-input py-1 px-2 text-xs w-40"
                      >
                        <option value="">همه دپارتمان‌ها</option>
                        {departments.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.name_fa}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span>
                        {departments.find((d) => d.id === u.department_id)?.name_fa || '—'}
                      </span>
                    )}
                  </td>

                  <td className="py-3 px-4">
                    <span
                      className="ops-badge"
                      style={{
                        backgroundColor: isActive ? 'var(--ok-soft)' : 'var(--danger-soft)',
                        color: isActive ? 'var(--ok)' : 'var(--danger)',
                      }}
                    >
                      {isActive ? 'فعال' : 'غیرفعال'}
                    </span>
                  </td>

                  {canManage && (
                    <td className="py-3 px-4 text-left">
                      <button
                        type="button"
                        disabled={isBusy || u.id === currentUser?.id}
                        onClick={() => handleUpdate(u.id, { is_active: isActive ? 0 : 1 })}
                        className="ops-btn ops-btn-secondary py-1 px-2.5 text-[11px]"
                        title={u.id === currentUser?.id ? 'امکان غیرفعال کردن خودتان وجود ندارد' : ''}
                      >
                        <Power className="w-3.5 h-3.5" />
                        {isActive ? 'غیرفعال' : 'فعال'}
                      </button>
                    </td>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* Create User Modal */}
      {showCreate && (
        <div className="ops-drawer-backdrop flex items-center justify-center p-4">
          <div
            className="ops-card w-full max-w-md p-5 space-y-4"
            style={{ backgroundColor: 'var(--bg-surface)' }}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold">ایجاد کاربر جدید</h2>
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="ops-btn ops-btn-ghost p-1"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleCreate} className="space-y-3 text-xs">
              <div>
                <label className="block mb-1 font-medium">نام و نام خانوادگی *</label>
                <input
                  type="text"
                  required
                  value={form.full_name}
                  onChange={(e) => setForm({ ...form, full_name: e.target.value })}
                  className="ops-input"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mb-1 font-medium">نام کاربری *</label>
                  <input
                    type="text"
                    required
                    value={form.username}
                    onChange={(e) => setForm({ ...form, username: e.target.value })}
                    className="ops-input font-mono"
                    dir="ltr"
                  />
                </div>
                <div>
                  <label className="block mb-1 font-medium">رمز عبور *</label>
                  <input
                    type="password"
                    required
                    value={form.password}
                    onChange={(e) => setForm({ ...form, password: e.target.value })}
                    className="ops-input"
                    dir="ltr"
                  />
                </div>
              </div>

              <div>
                <label className="block mb-1 font-medium">ایمیل</label>
                <input
                  type="email"
                  value={form.email}
                  onChange={(e) => setForm({ ...form, email: e.target.value })}
                  className="ops-input"
                  dir="ltr"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mb-1 font-medium">نقش</label>
                  <select
                    value={form.role}
                    onChange={(e) => setForm({ ...form, role: e.target.value })}
                    className="ops-input"
                  >
                    {ROLES.map((r) => (
                      <option key={r.key} value={r.key}>
                        {r.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block mb-1 font-medium">دپارتمان</label>
                  <select
                    value={form.department_id}
                    onChange={(e) => setForm({ ...form, department_id: e.target.value })}
                    className="ops-input"
                  >
                    <option value="">همه دپارتمان‌ها</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name_fa}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowCreate(false)}
                  className="ops-btn ops-btn-secondary"
                >
                  انصراف
                </button>
                <button type="submit" className="ops-btn ops-btn-primary">
                  ایجاد کاربر
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
