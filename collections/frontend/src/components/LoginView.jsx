import React, { useState } from 'react'
import { api } from '../api'

export default function LoginView({ onSuccess }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(e) {
    e.preventDefault()
    if (!username.trim() || !password) {
      setError('نام کاربری و رمز عبور را وارد کنید.')
      return
    }
    setLoading(true)
    setError('')
    try {
      const profile = await api.login(username.trim(), password)
      onSuccess(profile)
    } catch (err) {
      setError(err.message || 'ورود ناموفق بود.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-5 bg-[#07131f]">
      <div className="ui-card w-full max-w-md rounded-2xl p-8 space-y-6">
        <div className="text-center">
          <div className="inline-flex items-center gap-2 rounded-full border border-teal-500/30 bg-teal-500/10 px-3.5 py-1 text-xs font-medium text-teal-300 mb-3">
            پلتفرم مستقل وصول مطالبات
          </div>
          <h1 className="text-2xl font-bold text-[#eef6f7]">ورود به سامانه وصول مطالبات</h1>
          <p className="text-sm text-[#93acb6] mt-2 leading-relaxed">
            اگر در داشبورد اصلی اکانت ندارید، با نام کاربری و رمز عبوری که مدیر سیستم برای شما در سامانه وصول تعریف کرده
            وارد شوید؛ کاربران دارای اکانت داشبورد اصلی نیز با همان مشخصات خود وارد می‌شوند.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-sm text-[#b8cdd4] mb-1.5">نام کاربری</label>
            <input
              type="text"
              autoFocus
              dir="ltr"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-4 py-3 text-base text-[#eef6f7] text-left focus:outline-none focus:border-teal-400"
              placeholder="username"
            />
          </div>

          <div>
            <label className="block text-sm text-[#b8cdd4] mb-1.5">رمز عبور</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-4 py-3 text-base text-[#eef6f7] focus:outline-none focus:border-teal-400"
              placeholder="••••••••"
            />
          </div>

          {error && (
            <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-xl bg-teal-500 hover:bg-teal-400 disabled:opacity-60 text-[#052023] font-bold py-3 text-base transition cursor-pointer"
          >
            {loading ? 'در حال بررسی...' : 'ورود به سامانه'}
          </button>
        </form>

        <div className="rounded-xl border border-[#1f3a4a] bg-[#081622] px-4 py-3 text-xs text-[#93acb6] text-center">
          نام کاربری و رمز عبور خود را از مدیر سیستم وصول مطالبات دریافت کنید.
        </div>
      </div>
    </div>
  )
}
