import React, { useState } from 'react'
import { CheckCircle2, Lock, User, AlertCircle, Layers } from 'lucide-react'
import { login } from '../api'

export default function LoginView({ onLoginSuccess }) {
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('admin123')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    if (!username.trim() || !password) {
      setError('نام کاربری و رمز عبور الزامی است.')
      return
    }
    setLoading(true)
    try {
      const data = await login(username.trim(), password)
      onLoginSuccess(data.user || data)
    } catch (err) {
      setError(err.message || 'ورود ناموفق بود')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div
      className="min-h-screen flex items-center justify-center p-4 bg-[var(--bg-canvas)]"
      dir="rtl"
    >
      <div className="w-full max-w-md ops-card p-7 shadow-[var(--shadow-md)]">
        <div className="flex items-center gap-3 mb-6">
          <div className="w-11 h-11 rounded-xl bg-[var(--accent)] text-[var(--accent-ink)] flex items-center justify-center shadow-sm">
            <Layers className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-lg font-bold text-[var(--text-ink)]">
              اکسیر تسک (EXIR Tasks)
            </h1>
            <p className="text-xs text-[var(--text-muted)]">
              مرکز عملیات، گردش‌کار و مدیریت کارهای سازمانی
            </p>
          </div>
        </div>

        {error && (
          <div className="mb-4 flex items-center gap-2 rounded-lg border border-[var(--danger)]/30 bg-[var(--danger-soft)] px-3 py-2.5 text-xs font-medium text-[var(--danger)]">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1.5">
              نام کاربری
            </label>
            <div className="relative">
              <User className="w-4 h-4 text-[var(--text-soft)] absolute right-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                className="ops-input !pr-9 text-left"
                dir="ltr"
                placeholder="username"
                autoFocus
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-semibold text-[var(--text-muted)] mb-1.5">
              رمز عبور
            </label>
            <div className="relative">
              <Lock className="w-4 h-4 text-[var(--text-soft)] absolute right-3 top-1/2 -translate-y-1/2" />
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="ops-input !pr-9 text-left"
                dir="ltr"
                placeholder="••••••••"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="ops-btn ops-btn-primary w-full py-2.5 text-sm font-semibold"
          >
            {loading ? 'در حال ورود...' : 'ورود به سامانه عملیات'}
          </button>
        </form>

        <div className="mt-5 pt-4 border-t border-[var(--border-hairline)] flex items-center justify-between text-[11px] text-[var(--text-soft)]">
          <span className="flex items-center gap-1.5">
            <CheckCircle2 className="w-3.5 h-3.5 text-[var(--accent)]" />
            متصل به احراز هویت EXIR SSO
          </span>
          <span className="tabular-nums" dir="ltr">
            admin / admin123
          </span>
        </div>
      </div>
    </div>
  )
}
