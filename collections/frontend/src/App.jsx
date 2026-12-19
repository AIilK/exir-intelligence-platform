import React, { useEffect, useState } from 'react'
import { api } from './api'
import CaseDrawer from './components/CaseDrawer'
import LoginView from './components/LoginView'
import OutcomesManagerView from './components/OutcomesManagerView'
import ReceivablesView from './components/ReceivablesView'
import ReportsView from './components/ReportsView'
import UsersManagerView from './components/UsersManagerView'
import WorklistView from './components/WorklistView'
import AdminAuditView from './components/AdminAuditView'
import { TodayAlarmBanner, TodayAlarmModal } from './components/TodayRemindersAlarm'
import { toFaDigits } from './jalali'

const ROLE_BADGE = {
  admin: { label: 'مدیر سیستم', cls: 'bg-teal-500/15 text-teal-300 border-teal-500/40' },
  finance_manager: { label: 'مدیر مالی', cls: 'bg-purple-500/15 text-purple-300 border-purple-500/40' },
  officer: { label: 'کارشناس وصول', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40' },
}

export default function App() {
  const [authState, setAuthState] = useState('checking') // checking | authed | guest
  const [profile, setProfile] = useState(null)
  const [view, setView] = useState('receivables')
  const [unit, setUnit] = useState('toman') // toman | rial
  const [outcomesCatalog, setOutcomesCatalog] = useState([])
  const [assignees, setAssignees] = useState([])

  const [drawerCaseId, setDrawerCaseId] = useState(null)
  const [drawerSyncInfo, setDrawerSyncInfo] = useState(null)
  const [drawerCustomerSnapshot, setDrawerCustomerSnapshot] = useState(null)
  const [drawerInitialTab, setDrawerInitialTab] = useState('log')
  const [refreshTrigger, setRefreshTrigger] = useState(0)

  const [myReminders, setMyReminders] = useState({ today: [], overdue: [], counts: { today: 0, overdue: 0 } })
  const [alarmDismissedKey, setAlarmDismissedKey] = useState('')
  const [alarmModalOpen, setAlarmModalOpen] = useState(false)
  const [busyReminderTaskId, setBusyReminderTaskId] = useState(null)
  const [worklistJump, setWorklistJump] = useState({ tab: 'overdue', onlyMine: false, seq: 0 })

  async function loadMyReminders() {
    try {
      const res = await api.worklist('today', true)
      const buckets = res?.buckets || {}
      const today = Array.isArray(buckets.today) ? buckets.today : []
      const overdue = Array.isArray(buckets.overdue) ? buckets.overdue : []
      setMyReminders({
        today,
        overdue,
        counts: { today: today.length, overdue: overdue.length },
      })
    } catch {
      // ignore background poll errors
    }
  }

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

  async function loadMeta() {
    try {
      const [outRes, assRes] = await Promise.all([
        api.outcomes(false),
        api.assignees().catch(() => ({ items: [] })),
      ])
      setOutcomesCatalog(outRes.items || [])
      setAssignees(assRes.items || [])
    } catch {
      // ignore until authed
    }
  }

  useEffect(() => {
    loadMe()
  }, [])

  useEffect(() => {
    if (authState === 'authed') loadMeta()
  }, [authState])

  useEffect(() => {
    if (authState !== 'authed') return
    loadMyReminders()
    const timer = setInterval(loadMyReminders, 5 * 60 * 1000)
    return () => clearInterval(timer)
  }, [authState, refreshTrigger])

  async function handleLogout() {
    await api.logout()
    setProfile(null)
    setMyReminders({ today: [], overdue: [], counts: { today: 0, overdue: 0 } })
    setAlarmDismissedKey('')
    setAlarmModalOpen(false)
    setAuthState('guest')
  }

  async function handleCompleteReminderTask(taskId) {
    setBusyReminderTaskId(taskId)
    try {
      await api.patchTask(taskId, { status: 'done' })
      setRefreshTrigger((n) => n + 1)
    } catch {
      // ignore
    } finally {
      setBusyReminderTaskId(null)
    }
  }

  function handleGoToMyWorklist() {
    const targetTab = (myReminders.today || []).length > 0 ? 'today' : 'overdue'
    setWorklistJump({ tab: targetTab, onlyMine: true, seq: Date.now() })
    setAlarmModalOpen(false)
    setView('worklist')
  }

  if (authState === 'checking') {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#07131f] text-base text-[#b8cdd4]">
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
  const role = user.role || (user.is_admin ? 'admin' : 'officer')
  const roleBadge = ROLE_BADGE[role] || ROLE_BADGE.officer
  const todayTasks = myReminders.today || []
  const overdueTasks = myReminders.overdue || []
  const reminderTotal = todayTasks.length + overdueTasks.length
  const reminderSignature = [...todayTasks, ...overdueTasks]
    .map((t) => t.id)
    .sort((a, b) => a - b)
    .join(',')
  const showAlarmBanner = reminderTotal > 0 && alarmDismissedKey !== reminderSignature

  const navItems = [
    { id: 'receivables', label: 'مطالبات و پرونده‌ها' },
    { id: 'worklist', label: 'کارتابل و تعهدات' },
    { id: 'reports', label: 'گزارش‌های وصول' },
    ...(role === 'admin' || role === 'finance_manager'
      ? [{ id: 'outcomes', label: 'مدیریت وضعیت‌ها و سایر' }]
      : []),
    ...(role === 'admin'
      ? [
          { id: 'users', label: 'مدیریت کاربران و نقش‌ها' },
          { id: 'admin_audit', label: 'ردیابی ویرایش و حذف' },
        ]
      : []),
  ]

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-[#07131f] text-[#eef6f7]">
      {/* Sidebar */}
      <aside className="w-full lg:w-72 border-b lg:border-b-0 lg:border-l border-[#1f3a4a] bg-[#081622] p-5 flex flex-col justify-between gap-5">
        <div className="space-y-6">
          <div className="px-2 pt-1">
            <div className="text-base font-extrabold text-teal-400">سامانه مستقل وصول مطالبات</div>
            <div className="text-xs text-[#93acb6] mt-1">پورت ۵۱۹۰ · پایگاه داده اختصاصی</div>
          </div>

          <nav className="flex lg:flex-col gap-2 overflow-x-auto">
            {navItems.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setView(item.id)}
                className={`whitespace-nowrap text-right rounded-xl px-4 py-3 text-sm transition cursor-pointer flex items-center justify-between gap-2 ${
                  view === item.id
                    ? 'bg-teal-500/15 text-teal-200 border border-teal-500/40 font-bold shadow-sm'
                    : 'text-[#b8cdd4] hover:bg-[#0d1d2a] border border-transparent'
                }`}
              >
                <span>{item.label}</span>
                {item.id === 'worklist' && reminderTotal > 0 && (
                  <span className="px-2 py-0.5 rounded-full bg-amber-500/20 border border-amber-400/50 text-amber-200 text-[11px] font-bold num-fa">
                    {toFaDigits(reminderTotal)}
                  </span>
                )}
              </button>
            ))}
          </nav>
        </div>

        <div className="hidden lg:block rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-4 text-xs text-[#93acb6] space-y-1.5 leading-relaxed">
          <div className="font-bold text-[#eef6f7] text-sm">اصل تفکیک مالی</div>
          <p>
            ثبت تماس، حواله، چک یا مرجوعی در این سامانه هیچ تغییری در ارقام داشبورد اصلی مالی ایجاد نمی‌کند.
          </p>
        </div>
      </aside>

      {/* Main */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="border-b border-[#1f3a4a] bg-[#081622]/95 px-6 py-4 flex flex-wrap items-center justify-between gap-4">
          <div className="text-lg font-bold text-[#eef6f7]">
            {navItems.find((n) => n.id === view)?.label}
          </div>

          <div className="flex flex-wrap items-center gap-3 text-sm">
            <div className="inline-flex rounded-xl border border-[#294453] bg-[#0d1d2a] p-1">
              <button
                type="button"
                onClick={() => setUnit('toman')}
                className={`px-3 py-1 rounded-lg text-xs cursor-pointer transition ${
                  unit === 'toman' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#b8cdd4]'
                }`}
              >
                تومان
              </button>
              <button
                type="button"
                onClick={() => setUnit('rial')}
                className={`px-3 py-1 rounded-lg text-xs cursor-pointer transition ${
                  unit === 'rial' ? 'bg-teal-500 text-[#052023] font-bold' : 'text-[#b8cdd4]'
                }`}
              >
                ریال
              </button>
            </div>

            <button
              type="button"
              onClick={() => setAlarmModalOpen(true)}
              className={`inline-flex items-center gap-2 rounded-xl border px-3 py-1.5 text-xs font-bold cursor-pointer transition ${
                reminderTotal > 0
                  ? 'border-amber-400/50 bg-amber-500/15 hover:bg-amber-500/25 text-amber-200'
                  : 'border-[#1f3a4a] bg-[#0d1d2a] hover:bg-[#162d3d] text-[#b8cdd4]'
              }`}
              title="مشاهده کارهای امروز و معوق شما"
            >
              <span className={reminderTotal > 0 ? 'animate-pulse' : ''}>🔔</span>
              <span>یادآوری‌ها</span>
              {reminderTotal > 0 && (
                <span className="px-1.5 py-0.5 rounded-full bg-red-500 text-white text-[11px] font-extrabold leading-none num-fa">
                  {toFaDigits(reminderTotal)}
                </span>
              )}
            </button>

            <div className="flex items-center gap-2 rounded-xl border border-[#1f3a4a] bg-[#0d1d2a] px-3 py-1.5">
              <span className="font-bold text-[#eef6f7] text-sm">{user.full_name || user.username}</span>
              <span className={`px-2 py-0.5 rounded-full border text-xs ${roleBadge.cls}`}>
                {user.role_label || roleBadge.label}
              </span>
            </div>

            <button
              type="button"
              onClick={handleLogout}
              className="rounded-xl border border-[#294453] hover:bg-[#162d3d] px-3.5 py-2 text-xs text-[#b8cdd4] cursor-pointer"
            >
              خروج
            </button>
          </div>
        </header>

        <main className="flex-1 p-5 lg:p-7 overflow-y-auto">
          {showAlarmBanner && (
            <TodayAlarmBanner
              userName={user.full_name || user.username}
              todayTasks={todayTasks}
              overdueTasks={overdueTasks}
              busyTaskId={busyReminderTaskId}
              onOpenCase={(id) => {
                setDrawerCaseId(id)
                setDrawerSyncInfo(null)
                setDrawerCustomerSnapshot(null)
                setDrawerInitialTab('log')
              }}
              onCompleteTask={handleCompleteReminderTask}
              onGoToWorklist={handleGoToMyWorklist}
              onDismiss={() => setAlarmDismissedKey(reminderSignature)}
            />
          )}

          {view === 'receivables' && (
            <ReceivablesView
              unit={unit}
              outcomesCatalog={outcomesCatalog}
              refreshTrigger={refreshTrigger}
              onOpenCase={(id, sync, snapshot, initialTab = 'log') => {
                setDrawerCaseId(id)
                setDrawerSyncInfo(sync || null)
                setDrawerCustomerSnapshot(snapshot || null)
                setDrawerInitialTab(initialTab || 'log')
              }}
            />
          )}
          {view === 'worklist' && (
            <WorklistView
              unit={unit}
              refreshTrigger={refreshTrigger}
              initialJump={worklistJump}
              onTaskChanged={() => setRefreshTrigger((n) => n + 1)}
              onOpenCase={(id) => {
                setDrawerCaseId(id)
                setDrawerSyncInfo(null)
                setDrawerCustomerSnapshot(null)
                setDrawerInitialTab('log')
              }}
            />
          )}
          {view === 'reports' && (
            <ReportsView
              unit={unit}
              refreshTrigger={refreshTrigger}
              onOpenCase={(id) => {
                setDrawerCaseId(id)
                setDrawerSyncInfo(null)
                setDrawerCustomerSnapshot(null)
                setDrawerInitialTab('log')
              }}
            />
          )}
          {view === 'outcomes' && (role === 'admin' || role === 'finance_manager') && (
            <OutcomesManagerView onChanged={loadMeta} />
          )}
          {view === 'users' && role === 'admin' && (
            <UsersManagerView currentUser={user} onChanged={loadMeta} />
          )}
          {view === 'admin_audit' && role === 'admin' && (
            <AdminAuditView
              unit={unit}
              refreshTrigger={refreshTrigger}
              onRestored={() => setRefreshTrigger((n) => n + 1)}
              onOpenCase={(id) => {
                setDrawerCaseId(id)
                setDrawerSyncInfo(null)
                setDrawerCustomerSnapshot(null)
                setDrawerInitialTab('log')
              }}
            />
          )}
        </main>
      </div>

      {alarmModalOpen && (
        <TodayAlarmModal
          userName={user.full_name || user.username}
          todayTasks={todayTasks}
          overdueTasks={overdueTasks}
          busyTaskId={busyReminderTaskId}
          onOpenCase={(id) => {
            setDrawerCaseId(id)
            setDrawerSyncInfo(null)
            setDrawerCustomerSnapshot(null)
            setDrawerInitialTab('log')
          }}
          onCompleteTask={handleCompleteReminderTask}
          onGoToWorklist={handleGoToMyWorklist}
          onClose={() => setAlarmModalOpen(false)}
        />
      )}

      {drawerCaseId && (
        <CaseDrawer
          caseId={drawerCaseId}
          initialTab={drawerInitialTab}
          syncInfo={drawerSyncInfo}
          customerSnapshot={drawerCustomerSnapshot}
          unit={unit}
          outcomesCatalog={outcomesCatalog}
          currentUser={user}
          assignees={assignees}
          onClose={() => setDrawerCaseId(null)}
          onUpdated={() => setRefreshTrigger((n) => n + 1)}
        />
      )}
    </div>
  )
}
