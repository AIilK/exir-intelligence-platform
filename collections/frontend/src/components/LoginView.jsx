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
    <div className="min-h-screen flex items-center justify-center p-4 bg-[#07131f]">
      <div className="w-full max-w-md rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-7 shadow-2xl">
        <div className="mb-6 text-center">
          <div className="inline-flex items-center gap-2 rounded-full border border-teal-500/30 bg-teal-500/10 px-3 py-1 text-xs text-teal-300 mb-3">
            پلتفرم مستقل وصول مطالبات
          </div>
          <h1 className="text-xl font-bold text-[#e7f3f3]">ورود به سامانه وصول مطالبات</h1>
          <p className="text-xs text-[#8ea5af] mt-1">
            احراز هویت با حساب کاربری اکسیر انجام می‌شود؛ ثبت‌های وصول در پایگاه مستقل ذخیره می‌شوند.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-xs text-[#a9bec6] mb-1.5">نام کاربری</label>
            <input
              type="text"
              autoFocus
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#e7f3f3] focus:outline-none focus:border-teal-400"
              placeholder="نام کاربری خود را وارد کنید"
            />
          </div>

          <div>
            <label className="block text-xs text-[#a9bec6] mb-1.5">رمز عبور</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#e7f3f3] focus:outline-none focus:border-teal-400"
              placeholder="••••••••"
            />
          </div>

          {error && (
            <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-300">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-xl bg-teal-500 hover:bg-teal-400 disabled:opacity-60 text-[#052023] font-bold py-2.5 text-sm transition cursor-pointer"
          >
            {loading ? 'در حال بررسی...' : 'ورود به سامانه'}
          </button>
        </form>
      </div>
    </div>
  )
}
