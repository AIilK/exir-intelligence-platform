import React, { useEffect, useState } from 'react'
import { api } from './api'
import CaseDrawer from './components/CaseDrawer'
import LoginView from './components/LoginView'
import OutcomesManagerView from './components/OutcomesManagerView'
import ReceivablesView from './components/ReceivablesView'
import ReportsView from './components/ReportsView'
import WorklistView from './components/WorklistView'

const NAV_ITEMS = [
  { id: 'receivables', label: 'مطالبات و پرونده‌ها' },
  { id: 'worklist', label: 'کارتابل و تعهدات' },
  { id: 'reports', label: 'گزارش‌های وصول' },
  { id: 'outcomes', label: 'مدیریت وضعیت‌ها و سایر' },
]

export default function App() {
  const [authState, setAuthState] = useState('checking') // checking | authed | guest
  const [profile, setProfile] = useState(null)
  const [view, setView] = useState('receivables')
  const [unit, setUnit] = useState('toman') // toman | rial
  const [outcomesCatalog, setOutcomesCatalog] = useState([])

  const [drawerCaseId, setDrawerCaseId] = useState(null)
  const [drawerSyncInfo, setDrawerSyncInfo] = useState(null)
  const [refreshTrigger, setRefreshTrigger] = useState(0)

  async function loadMe() {
    setAuthState('checking')
    try {
      const me = await api.me()
      setProfile(me)
      setAuthState('authed')
    } catch {
      setProfile(null)
      setAuthState('guest')
    }
  }

  async function loadOutcomes() {
    try {
      const res = await api.outcomes(false)
      setOutcomesCatalog(res.items || [])
    } catch {
      // ignore until authed
    }
  }

  useEffect(() => {
    loadMe()
  }, [])

  useEffect(() => {
    if (authState === 'authed') loadOutcomes()
  }, [authState])

  async function handleLogout() {
    await api.logout()
    setProfile(null)
    setAuthState('guest')
  }

  if (authState === 'checking') {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#07131f] text-sm text-[#a9bec6]">
        در حال بررسی نشست کاربری...
      </div>
    )
  }

  if (authState === 'guest') {
    return (
      <LoginView
        onSuccess={(p) => {
          setProfile(p)
          setAuthState('authed')
        }}
      />
    )
  }

  const user = profile?.user || {}

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-[#07131f] text-[#e7f3f3]">
      {/* Sidebar */}
      <aside className="w-full lg:w-64 border-b lg:border-b-0 lg:border-l border-[#1f3a4a] bg-[#081622] p-4 flex flex-col justify-between gap-4">
        <div className="space-y-5">
          <div className="px-2 pt-1">
            <div className="text-xs font-bold text-teal-400">سامانه مستقل وصول مطالبات</div>
            <div className="text-[11px] text-[#8ea5af] mt-0.5">پورت ۵۱۹۰ · پایگاه داده اختصاصی</div>
          </div>

          <nav className="flex lg:flex-col gap-1.5 overflow-x-auto">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setView(item.id)}
                className={`whitespace-nowrap text-right rounded-xl px-3.5 py-2.5 text-xs transition cursor-pointer ${
                  view === item.id
                    ? 'bg-teal-500/15 text-teal-200 border border-teal-500/40 font-bold'
                    : 'text-[#a9bec6] hover:bg-[#0d1d2a] border border-transparent'
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>
        </div>

        <div className="hidden lg:block rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] p-3 text-[11px] text-[#8ea5af] space-y-1">
          <div className="font-bold text-[#e7f3f3]">اصل تفکیک مالی</div>
          <p>ثبت تماس، حواله، چک یا مرجوعی در این سامانه هیچ تغییری در ارقام داشبورد اصلی مالی ایجاد نمی‌کند.</p>
        </div>
      </aside>

      {/* Main */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="border-b border-[#1f3a4a] bg-[#081622]/90 px-6 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="text-sm font-bold text-[#e7f3f3]">
            {NAV_ITEMS.find((n) => n.id === view)?.label}
          </div>

          <div className="flex items-center gap-3 text-xs">
            <div className="inline-flex rounded-lg border border-[#294453] bg-[#0d1d2a] p-0.5">
              <button
                type="button"
                onClick={() => setUnit('toman')}
                className={`px-2.5 py-1 rounded-md cursor-pointer ${
                  unit === 'toman' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#a9bec6]'
                }`}
              >
                تومان
              </button>
              <button
                type="button"
                onClick={() => setUnit('rial')}
                className={`px-2.5 py-1 rounded-md cursor-pointer ${
                  unit === 'rial' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#a9bec6]'
                }`}
              >
                ریال
              </button>
            </div>

            <span className="text-[#a9bec6]">{user.full_name || user.username}</span>

            <button
              type="button"
              onClick={handleLogout}
              className="rounded-lg border border-[#294453] hover:bg-[#162d3d] px-3 py-1.5 text-[#a9bec6] cursor-pointer"
            >
              خروج
            </button>
          </div>
        </header>

        <main className="flex-1 p-5 lg:p-6 overflow-y-auto">
          {view === 'receivables' && (
            <ReceivablesView
              unit={unit}
              outcomesCatalog={outcomesCatalog}
              refreshTrigger={refreshTrigger}
              onOpenCase={(id, sync) => {
                setDrawerCaseId(id)
                setDrawerSyncInfo(sync || null)
              }}
            />
          )}
          {view === 'worklist' && (
            <WorklistView
              unit={unit}
              refreshTrigger={refreshTrigger}
              onOpenCase={(id) => {
                setDrawerCaseId(id)
                setDrawerSyncInfo(null)
              }}
            />
          )}
          {view === 'reports' && <ReportsView unit={unit} refreshTrigger={refreshTrigger} />}
          {view === 'outcomes' && <OutcomesManagerView onChanged={loadOutcomes} />}
        </main>
      </div>

      {drawerCaseId && (
        <CaseDrawer
          caseId={drawerCaseId}
          syncInfo={drawerSyncInfo}
          unit={unit}
          outcomesCatalog={outcomesCatalog}
          onClose={() => setDrawerCaseId(null)}
          onUpdated={() => setRefreshTrigger((n) => n + 1)}
        />
      )}
    </div>
  )
}
