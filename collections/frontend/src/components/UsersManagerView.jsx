import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { toFaDigits } from '../jalali'

const ROLE_META = {
  admin: { label: 'مدیر سیستم', cls: 'bg-teal-500/15 text-teal-300 border-teal-500/40' },
  finance_manager: { label: 'مدیر مالی', cls: 'bg-purple-500/15 text-purple-300 border-purple-500/40' },
  officer: { label: 'کارشناس وصول', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40' },
}

export default function UsersManagerView({ currentUser, onChanged }) {
  const [users, setUsers] = useState([])
  const [exirUsers, setExirUsers] = useState([])
  const [exirError, setExirError] = useState('')
  const [exirSearch, setExirSearch] = useState('')
  const [roleDraftByUsername, setRoleDraftByUsername] = useState({})
  const [importingUsername, setImportingUsername] = useState('')

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')

  // Create local user form
  const [fullName, setFullName] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState('officer')
  const [creating, setCreating] = useState(false)

  // Inline edit state
  const [editingId, setEditingId] = useState(null)
  const [editFullName, setEditFullName] = useState('')
  const [editRole, setEditRole] = useState('officer')
  const [editPassword, setEditPassword] = useState('')
  const [savingEdit, setSavingEdit] = useState(false)

  async function load() {
    setLoading(true)
    setError('')
    try {
      const [localRes, exirRes] = await Promise.all([
        api.listUsers(),
        api.listExirUsers().catch((err) => ({ items: [], error: err.message })),
      ])
      setUsers(localRes.items || [])
      setExirUsers(exirRes.items || [])
      setExirError(exirRes.error || '')
    } catch (err) {
      setError(err.message || 'خطا در دریافت فهرست کاربران')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  async function handleImportExir(eu) {
    const chosenRole = roleDraftByUsername[eu.username] || 'officer'
    setImportingUsername(eu.username)
    setError('')
    setMsg('')
    try {
      await api.importExirUser({
        username: eu.username,
        full_name: eu.full_name,
        role: chosenRole,
      })
      setMsg(
        `کاربر «${eu.full_name}» با نقش «${(ROLE_META[chosenRole] || ROLE_META.officer).label}» اضافه شد و با همان رمز داشبورد اصلی می‌تواند وارد شود.`,
      )
      await load()
      onChanged?.()
    } catch (err) {
      setError(err.message || 'خطا در افزودن کاربر اکسیر')
    } finally {
      setImportingUsername('')
    }
  }

  async function handleCreate(e) {
    e.preventDefault()
    setCreating(true)
    setError('')
    setMsg('')
    try {
      await api.createUser({
        full_name: fullName.trim(),
        username: username.trim(),
        password,
        role,
      })
      setFullName('')
      setUsername('')
      setPassword('')
      setRole('officer')
      setMsg('کاربر جدید اختصاصی وصول ایجاد شد و می‌تواند با نام خود وارد سامانه شود.')
      await load()
      onChanged?.()
    } catch (err) {
      setError(err.message || 'خطا در ایجاد کاربر')
    } finally {
      setCreating(false)
    }
  }

  function startEdit(u) {
    setEditingId(u.id)
    setEditFullName(u.full_name)
    setEditRole(u.role)
    setEditPassword('')
    setError('')
    setMsg('')
  }

  async function saveEdit(userId) {
    setSavingEdit(true)
    setError('')
    setMsg('')
    try {
      const payload = {
        full_name: editFullName.trim(),
        role: editRole,
      }
      if (editPassword.trim()) payload.password = editPassword.trim()
      await api.updateUser(userId, payload)
      setEditingId(null)
      setMsg('مشخصات و نقش کاربر به‌روزرسانی شد.')
      await load()
      onChanged?.()
    } catch (err) {
      setError(err.message || 'خطا در ویرایش کاربر')
    } finally {
      setSavingEdit(false)
    }
  }

  async function toggleActive(u) {
    setError('')
    setMsg('')
    try {
      await api.updateUser(u.id, { is_active: !u.is_active })
      await load()
      onChanged?.()
    } catch (err) {
      setError(err.message || 'خطا در تغییر وضعیت کاربر')
    }
  }

  const adminCount = users.filter((u) => u.role === 'admin' && u.is_active).length
  const managerCount = users.filter((u) => u.role === 'finance_manager' && u.is_active).length
  const officerCount = users.filter((u) => u.role === 'officer' && u.is_active).length

  const pendingExir = exirUsers.filter((eu) => {
    if (eu.in_collections) return false
    if (!exirSearch.trim()) return true
    const q = exirSearch.trim().toLowerCase()
    return eu.username.toLowerCase().includes(q) || String(eu.full_name || '').toLowerCase().includes(q)
  })

  return (
    <div className="space-y-6">
      {/* Role Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="ui-card rounded-2xl p-4">
          <div className="text-sm text-[#93acb6]">مدیر سیستم</div>
          <div className="text-2xl font-bold text-teal-300 mt-1 num-fa">{toFaDigits(adminCount)} نفر</div>
          <div className="text-xs text-[#93acb6] mt-1">دسترسی کامل به کاربران، نقش‌ها، گزارش‌ها و تنظیمات</div>
        </div>
        <div className="ui-card rounded-2xl p-4">
          <div className="text-sm text-[#93acb6]">مدیر مالی</div>
          <div className="text-2xl font-bold text-purple-300 mt-1 num-fa">{toFaDigits(managerCount)} نفر</div>
          <div className="text-xs text-[#93acb6] mt-1">تأیید و بستن پرونده‌های منتظر بررسی مالی + مدیریت وضعیت‌ها</div>
        </div>
        <div className="ui-card rounded-2xl p-4">
          <div className="text-sm text-[#93acb6]">کارشناسان وصول مطالبات</div>
          <div className="text-2xl font-bold text-sky-300 mt-1 num-fa">{toFaDigits(officerCount)} نفر</div>
          <div className="text-xs text-[#93acb6] mt-1">پیگیری مشتریان و ثبت نتیجه تماس‌ها با نام شخصی خودشان</div>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}
      {msg && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
          {msg}
        </div>
      )}

      {/* Import from Exir Main Dashboard */}
      <div className="ui-card rounded-2xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-bold text-[#eef6f7]">افزودن از کاربران داشبورد اصلی اکسیر</h3>
            <p className="text-xs text-[#93acb6] mt-1">
              این افراد با همان نام کاربری و رمز عبور داشبورد اصلی وارد سامانه وصول می‌شوند و نقش انتخاب‌شده
              برایشان اعمال می‌گردد.
            </p>
          </div>
          <input
            type="text"
            value={exirSearch}
            onChange={(e) => setExirSearch(e.target.value)}
            placeholder="جستجوی کاربر داشبورد اصلی..."
            className="w-60 rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2 text-sm text-[#eef6f7]"
          />
        </div>

        {exirError ? (
          <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
            دریافت لیست کاربران داشبورد اصلی در این لحظه در دسترس نیست: {exirError}
          </div>
        ) : pendingExir.length === 0 ? (
          <div className="rounded-xl border border-[#1f3a4a] bg-[#081622] px-4 py-3 text-sm text-[#93acb6]">
            {exirUsers.length === 0
              ? 'کاربری از داشبورد اصلی دریافت نشد.'
              : 'همه کاربران داشبورد اصلی در سامانه وصول تعریف شده‌اند (نقش هر فرد را می‌توانید از جدول زیر تغییر دهید).'}
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {pendingExir.map((eu) => {
              const draftRole = roleDraftByUsername[eu.username] || 'officer'
              const busy = importingUsername === eu.username
              return (
                <div
                  key={eu.username}
                  className="rounded-xl border border-[#1f3a4a] bg-[#081622] p-3.5 flex flex-wrap items-center justify-between gap-3"
                >
                  <div>
                    <div className="font-bold text-sm text-[#eef6f7]">
                      {eu.full_name}
                      {!eu.exir_is_active && (
                        <span className="mr-2 text-xs text-red-300">(غیرفعال در اکسیر)</span>
                      )}
                    </div>
                    <div className="text-xs text-[#93acb6]">نام کاربری: {eu.username}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <select
                      value={draftRole}
                      onChange={(e) =>
                        setRoleDraftByUsername((prev) => ({ ...prev, [eu.username]: e.target.value }))
                      }
                      className="rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-1.5 text-xs text-[#eef6f7]"
                    >
                      <option value="officer">کارشناس وصول</option>
                      <option value="finance_manager">مدیر مالی</option>
                      <option value="admin">مدیر سیستم</option>
                    </select>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleImportExir(eu)}
                      className="rounded-xl bg-teal-500/20 hover:bg-teal-500/30 border border-teal-500/40 px-3.5 py-1.5 text-xs font-semibold text-teal-200 cursor-pointer"
                    >
                      {busy ? 'در حال افزودن...' : 'افزودن به سامانه وصول'}
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Users Table */}
        <div className="lg:col-span-2 ui-card rounded-2xl overflow-hidden">
          <div className="px-5 py-4 border-b border-[#1f3a4a] flex items-center justify-between">
            <h3 className="text-base font-bold text-[#eef6f7]">فهرست کاربران و نقش‌های سامانه وصول</h3>
            <span className="text-xs text-[#93acb6] num-fa">کل: {toFaDigits(users.length)} کاربر</span>
          </div>

          {loading ? (
            <div className="p-10 text-center text-sm text-[#93acb6]">در حال دریافت فهرست کاربران...</div>
          ) : (
            <div className="divide-y divide-[#1f3a4a]">
              {users.map((u) => {
                const rm = ROLE_META[u.role] || ROLE_META.officer
                const isEditing = editingId === u.id
                const isSelf = currentUser?.username === u.username
                return (
                  <div key={u.id} className="p-4 space-y-3 hover:bg-[#112534]/50 transition">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-base font-bold text-[#eef6f7]">{u.full_name}</span>
                          <span className={`px-2.5 py-0.5 rounded-full border text-xs font-medium ${rm.cls}`}>
                            {rm.label}
                          </span>
                          <span className="px-2 py-0.5 rounded bg-[#081622] border border-[#294453] text-xs text-[#93acb6]">
                            {u.auth_source === 'exir' ? 'حساب اکسیر' : 'حساب اختصاصی وصول'}
                          </span>
                          {!u.is_active && (
                            <span className="px-2 py-0.5 rounded bg-red-500/15 text-red-300 text-xs">غیرفعال</span>
                          )}
                          {isSelf && (
                            <span className="px-2 py-0.5 rounded bg-teal-500/10 text-teal-300 text-xs">شما</span>
                          )}
                        </div>
                        <div className="text-xs text-[#93acb6]">نام کاربری: {u.username}</div>
                      </div>

                      <div className="flex items-center gap-2 text-xs">
                        <button
                          type="button"
                          onClick={() => (isEditing ? setEditingId(null) : startEdit(u))}
                          className="rounded-xl border border-[#294453] bg-[#081622] hover:bg-[#162d3d] px-3.5 py-2 text-[#eef6f7] cursor-pointer"
                        >
                          {isEditing ? 'انصراف' : 'ویرایش نقش / مشخصات'}
                        </button>
                        {!isSelf && (
                          <button
                            type="button"
                            onClick={() => toggleActive(u)}
                            className="rounded-xl border border-[#294453] bg-[#081622] hover:bg-[#162d3d] px-3.5 py-2 text-[#b8cdd4] cursor-pointer"
                          >
                            {u.is_active ? 'غیرفعال‌سازی' : 'فعال‌سازی'}
                          </button>
                        )}
                      </div>
                    </div>

                    {isEditing && (
                      <div className="rounded-xl border border-teal-500/30 bg-[#081622] p-4 grid grid-cols-1 sm:grid-cols-3 gap-3 text-sm">
                        <div>
                          <label className="block text-xs text-[#b8cdd4] mb-1">نام نمایشی</label>
                          <input
                            type="text"
                            value={editFullName}
                            onChange={(e) => setEditFullName(e.target.value)}
                            className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#eef6f7]"
                          />
                        </div>
                        <div>
                          <label className="block text-xs text-[#b8cdd4] mb-1">نقش کاربر</label>
                          <select
                            value={editRole}
                            onChange={(e) => setEditRole(e.target.value)}
                            className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#eef6f7]"
                          >
                            <option value="officer">کارشناس وصول</option>
                            <option value="finance_manager">مدیر مالی</option>
                            <option value="admin">مدیر سیستم</option>
                          </select>
                        </div>
                        <div>
                          <label className="block text-xs text-[#b8cdd4] mb-1">رمز جدید (فقط حساب اختصاصی)</label>
                          <input
                            type="password"
                            value={editPassword}
                            onChange={(e) => setEditPassword(e.target.value)}
                            placeholder="در صورت عدم تغییر خالی بگذارید"
                            className="w-full rounded-xl border border-[#294453] bg-[#0d1d2a] px-3 py-2 text-sm text-[#eef6f7]"
                          />
                        </div>
                        <div className="sm:col-span-3 flex justify-end">
                          <button
                            type="button"
                            disabled={savingEdit}
                            onClick={() => saveEdit(u.id)}
                            className="rounded-xl bg-teal-500 hover:bg-teal-400 text-[#052023] font-bold px-5 py-2 text-sm cursor-pointer"
                          >
                            {savingEdit ? 'در حال ذخیره...' : 'ذخیره تغییرات'}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {/* Create Local User Form */}
        <div className="ui-card rounded-2xl p-5 space-y-4 h-fit">
          <h3 className="text-base font-bold text-[#eef6f7]">تعریف کاربر جدید اختصاصی وصول</h3>
          <p className="text-xs text-[#93acb6] leading-relaxed">
            اگر فردی در داشبورد اصلی اکانت ندارد، می‌توانید همین‌جا برای او حساب اختصاصی بسازید تا با نام خودش وارد
            سامانه وصول شود.
          </p>

          <form onSubmit={handleCreate} className="space-y-3.5 text-sm">
            <div>
              <label className="block text-xs text-[#b8cdd4] mb-1.5">نام و نام خانوادگی (نام نمایشی در سامانه) *</label>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="مثلاً: سارا محمدی"
                className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
              />
            </div>

            <div>
              <label className="block text-xs text-[#b8cdd4] mb-1.5">نام کاربری (انگلیسی، برای ورود) *</label>
              <input
                type="text"
                required
                dir="ltr"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="sara.m"
                className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7] text-left"
              />
            </div>

            <div>
              <label className="block text-xs text-[#b8cdd4] mb-1.5">رمز عبور (حداقل ۶ کاراکتر) *</label>
              <input
                type="password"
                required
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
              />
            </div>

            <div>
              <label className="block text-xs text-[#b8cdd4] mb-1.5">نقش در سامانه وصول *</label>
              <select
                value={role}
                onChange={(e) => setRole(e.target.value)}
                className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
              >
                <option value="officer">کارشناس وصول مطالبات</option>
                <option value="finance_manager">مدیر مالی</option>
                <option value="admin">مدیر سیستم</option>
              </select>
            </div>

            <button
              type="submit"
              disabled={creating}
              className="w-full rounded-xl bg-teal-500 hover:bg-teal-400 disabled:opacity-60 text-[#052023] font-bold py-3 text-sm cursor-pointer"
            >
              {creating ? 'در حال ایجاد...' : 'ایجاد حساب کاربری'}
            </button>
          </form>
        </div>
      </div>
    </div>
  )
}
