import React, { useState, useEffect, useCallback } from 'react'
import { AlertCircle, CheckCircle2, Info, X } from 'lucide-react'
import {
  getMe,
  logout,
  listDepartments,
  listUsers,
  listItems,
  getWorkflow,
  listApprovals,
  listRecurring,
  listNotifications,
  markNotificationRead,
  markAllNotificationsRead,
} from './api'

import LoginView from './components/LoginView'
import Sidebar from './components/Sidebar'
import TopBar from './components/TopBar'
import QuickCreateModal from './components/QuickCreateModal'
import ItemDetailDrawer from './components/ItemDetailDrawer'
import AiAssistantDrawer from './components/AiAssistantDrawer'
import TeamChatWidget from './components/TeamChatWidget'

import DashboardView from './views/DashboardView'
import BoardView from './views/BoardView'
import ListView from './views/ListView'
import CalendarView from './views/CalendarView'
import TimelineView from './views/TimelineView'
import ApprovalsView from './views/ApprovalsView'
import LiveRecordsView from './views/LiveRecordsView'
import RecurringView from './views/RecurringView'
import RoutingGraphView from './views/RoutingGraphView'
import WorkflowSettingsView from './views/WorkflowSettingsView'
import UsersView from './views/UsersView'

export default function App() {
  const [authChecked, setAuthChecked] = useState(false)
  const [currentUser, setCurrentUser] = useState(null)

  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem('exir_tasks_theme') || 'light'
    } catch {
      return 'light'
    }
  })

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [activeView, setActiveView] = useState('dashboard')
  const [activeDeptId, setActiveDeptId] = useState(null)
  const [searchQuery, setSearchQuery] = useState('')

  const [departments, setDepartments] = useState([])
  const [users, setUsers] = useState([])
  const [workflowsByDept, setWorkflowsByDept] = useState({})
  const [items, setItems] = useState([])
  const [recurringTemplates, setRecurringTemplates] = useState([])
  const [notifications, setNotifications] = useState([])
  const [pendingApprovalsCount, setPendingApprovalsCount] = useState(0)

  const [selectedItemId, setSelectedItemId] = useState(null)
  const [aiOpen, setAiOpen] = useState(false)
  const [quickCreateState, setQuickCreateState] = useState({
    open: false,
    defaults: {},
  })
  const [toasts, setToasts] = useState([])

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    try {
      localStorage.setItem('exir_tasks_theme', theme)
    } catch {
      // ignore storage errors
    }
  }, [theme])

  const onToast = useCallback((message, type = 'info') => {
    const id = Date.now() + Math.random()
    setToasts((prev) => [...prev, { id, message, type }])
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id))
    }, 4200)
  }, [])

  useEffect(() => {
    getMe()
      .then((res) => {
        setCurrentUser(res?.user || res || null)
      })
      .catch(() => {
        setCurrentUser(null)
      })
      .finally(() => {
        setAuthChecked(true)
      })
  }, [])

  const loadBootstrap = useCallback(async () => {
    if (!currentUser) return
    try {
      const [deptsRes, usersRes] = await Promise.all([
        listDepartments(),
        listUsers().catch(() => []),
      ])
      const depts = Array.isArray(deptsRes) ? deptsRes : deptsRes?.departments || []
      const userList = Array.isArray(usersRes) ? usersRes : usersRes?.users || []
      setDepartments(depts)
      setUsers(userList)

      const wfEntries = await Promise.all(
        depts.map(async (d) => {
          try {
            const wf = await getWorkflow(d.id)
            return [d.id, wf]
          } catch {
            return [d.id, null]
          }
        }),
      )
      setWorkflowsByDept(Object.fromEntries(wfEntries))
    } catch (err) {
      onToast(err.message || 'خطا در بارگذاری اطلاعات پایه', 'error')
    }
  }, [currentUser, onToast])

  const refreshData = useCallback(async () => {
    if (!currentUser) return
    try {
      const filters = {}
      if (activeDeptId) filters.department_id = activeDeptId
      if (searchQuery.trim()) filters.search = searchQuery.trim()

      const [itemsRes, approvalsRes, recurringRes, notifRes] = await Promise.all([
        listItems(filters),
        listApprovals('pending').catch(() => []),
        listRecurring().catch(() => []),
        listNotifications().catch(() => []),
      ])

      const itemList = Array.isArray(itemsRes) ? itemsRes : itemsRes?.items || []
      const approvalList = Array.isArray(approvalsRes)
        ? approvalsRes
        : approvalsRes?.items || []
      const recList = Array.isArray(recurringRes)
        ? recurringRes
        : recurringRes?.templates || []
      const notifList = Array.isArray(notifRes)
        ? notifRes
        : notifRes?.notifications || []

      setItems(itemList)
      setPendingApprovalsCount(approvalList.length)
      setRecurringTemplates(recList)
      setNotifications(notifList)
    } catch (err) {
      onToast(err.message || 'خطا در بروزرسانی داده‌ها', 'error')
    }
  }, [currentUser, activeDeptId, searchQuery, onToast])

  useEffect(() => {
    if (currentUser) {
      loadBootstrap()
    }
  }, [currentUser, loadBootstrap])

  useEffect(() => {
    if (currentUser) {
      refreshData()
    }
  }, [currentUser, refreshData])

  const handleOpenQuickCreate = useCallback((defaults = {}) => {
    setQuickCreateState({
      open: true,
      defaults: {
        department_id: activeDeptId || undefined,
        ...defaults,
      },
    })
  }, [activeDeptId])

  const handleNavigate = useCallback((viewKey, deptId = undefined) => {
    setActiveView(viewKey)
    if (deptId !== undefined) {
      setActiveDeptId(deptId)
    }
  }, [])

  async function handleLogout() {
    try {
      await logout()
    } catch {
      // ignore
    }
    setCurrentUser(null)
    setSelectedItemId(null)
    setAiOpen(false)
  }

  async function handleMarkNotifRead(id) {
    try {
      await markNotificationRead(id)
      setNotifications((prev) =>
        prev.map((n) => (n.id === id ? { ...n, is_read: true } : n)),
      )
    } catch {
      // ignore
    }
  }

  async function handleMarkAllNotifRead() {
    try {
      await markAllNotificationsRead()
      setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })))
    } catch {
      // ignore
    }
  }

  if (!authChecked) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[var(--bg-canvas)] text-sm text-[var(--text-muted)]">
        در حال بارگذاری سامانه اکسیر تسک...
      </div>
    )
  }

  if (!currentUser) {
    return (
      <LoginView
        onLoginSuccess={(u) => {
          setCurrentUser(u)
          onToast(`خوش آمدید، ${u.full_name || u.username}`, 'success')
        }}
      />
    )
  }

  const activeDept = departments.find((d) => Number(d.id) === Number(activeDeptId)) || null

  return (
    <div className="min-h-screen flex bg-[var(--bg-canvas)] text-[var(--text-ink)]" dir="rtl">
      <Sidebar
        activeView={activeView}
        onSelectView={setActiveView}
        departments={departments}
        activeDeptId={activeDeptId}
        onSelectDept={setActiveDeptId}
        pendingApprovalsCount={pendingApprovalsCount}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((v) => !v)}
        currentUser={currentUser}
      />

      <div className="flex-1 min-w-0 flex flex-col">
        <TopBar
          currentUser={currentUser}
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          activeDept={activeDept}
          onClearDept={() => setActiveDeptId(null)}
          onOpenQuickCreate={handleOpenQuickCreate}
          onOpenAi={() => setAiOpen(true)}
          notifications={notifications}
          onMarkNotificationRead={handleMarkNotifRead}
          onMarkAllNotificationsRead={handleMarkAllNotifRead}
          onSelectItem={setSelectedItemId}
          theme={theme}
          onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
          onLogout={handleLogout}
        />

        <main className="flex-1 p-4 md:p-5 overflow-x-hidden">
          {activeView === 'dashboard' && (
            <DashboardView
              departments={departments}
              users={users}
              activeDeptId={activeDeptId}
              currentUser={currentUser}
              onSelectItem={setSelectedItemId}
              onNavigate={handleNavigate}
              onRefresh={refreshData}
              onToast={onToast}
            />
          )}

          {activeView === 'board' && (
            <BoardView
              items={items}
              departments={departments}
              users={users}
              activeDeptId={activeDeptId}
              workflowsByDept={workflowsByDept}
              onSelectItem={setSelectedItemId}
              onOpenQuickCreate={handleOpenQuickCreate}
              onRefresh={refreshData}
              onToast={onToast}
              currentUser={currentUser}
            />
          )}

          {activeView === 'list' && (
            <ListView
              items={items}
              departments={departments}
              users={users}
              activeDeptId={activeDeptId}
              workflowsByDept={workflowsByDept}
              onSelectItem={setSelectedItemId}
              onOpenQuickCreate={handleOpenQuickCreate}
              onRefresh={refreshData}
              onToast={onToast}
              currentUser={currentUser}
            />
          )}

          {activeView === 'calendar' && (
            <CalendarView
              items={items}
              departments={departments}
              users={users}
              recurringTemplates={recurringTemplates}
              onSelectItem={setSelectedItemId}
              onOpenQuickCreate={handleOpenQuickCreate}
              onToast={onToast}
            />
          )}

          {activeView === 'timeline' && (
            <TimelineView
              items={items}
              departments={departments}
              users={users}
              onSelectItem={setSelectedItemId}
              onOpenQuickCreate={handleOpenQuickCreate}
            />
          )}

          {activeView === 'approvals' && (
            <ApprovalsView
              departments={departments}
              users={users}
              currentUser={currentUser}
              onSelectItem={setSelectedItemId}
              onRefresh={refreshData}
              onToast={onToast}
            />
          )}

          {activeView === 'records' && (
            <LiveRecordsView
              departments={departments}
              users={users}
              onOpenQuickCreate={handleOpenQuickCreate}
              onSelectItem={setSelectedItemId}
              onRefresh={refreshData}
              onToast={onToast}
            />
          )}

          {activeView === 'recurring' && (
            <RecurringView
              departments={departments}
              users={users}
              currentUser={currentUser}
              onSelectItem={setSelectedItemId}
              onRefresh={refreshData}
              onToast={onToast}
            />
          )}

          {activeView === 'routing' && (
            <RoutingGraphView
              departments={departments}
              users={users}
              currentUser={currentUser}
              onToast={onToast}
            />
          )}

          {activeView === 'workflows' && (
            <WorkflowSettingsView
              departments={departments}
              activeDeptId={activeDeptId}
              currentUser={currentUser}
              onRefresh={() => {
                loadBootstrap()
                refreshData()
              }}
              onToast={onToast}
            />
          )}

          {activeView === 'users' && (
            <UsersView
              departments={departments}
              users={users}
              currentUser={currentUser}
              onRefresh={loadBootstrap}
              onToast={onToast}
            />
          )}
        </main>
      </div>

      {/* Quick Create Modal */}
      <QuickCreateModal
        open={quickCreateState.open}
        defaults={quickCreateState.defaults}
        departments={departments}
        users={users}
        currentUser={currentUser}
        onClose={() => setQuickCreateState({ open: false, defaults: {} })}
        onCreated={() => refreshData()}
        onToast={onToast}
      />

      {/* Item Detail Drawer */}
      {selectedItemId && (
        <ItemDetailDrawer
          itemId={selectedItemId}
          departments={departments}
          users={users}
          workflowsByDept={workflowsByDept}
          currentUser={currentUser}
          onClose={() => setSelectedItemId(null)}
          onUpdated={refreshData}
          onSelectItem={setSelectedItemId}
          onToast={onToast}
        />
      )}

      {/* AI Assistant Drawer */}
      <AiAssistantDrawer
        open={aiOpen}
        currentUser={currentUser}
        departments={departments}
        onClose={() => setAiOpen(false)}
        onSelectItem={(id) => {
          setSelectedItemId(id)
        }}
        onRefresh={refreshData}
        onToast={onToast}
      />

      {/* Team Internal Chat Widget */}
      <TeamChatWidget
        currentUser={currentUser}
        departments={departments}
        onToast={onToast}
      />

      {/* Toast Stack */}
      <div className="fixed bottom-4 right-4 z-[70] flex flex-col gap-2 max-w-sm pointer-events-none">
        {toasts.map((t) => {
          const isErr = t.type === 'error'
          const isOk = t.type === 'success'
          return (
            <div
              key={t.id}
              className={`pointer-events-auto flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl border shadow-[var(--shadow-md)] text-xs font-medium ${
                isErr
                  ? 'bg-[var(--danger-soft)] border-[var(--danger)]/30 text-[var(--danger)]'
                  : isOk
                    ? 'bg-[var(--ok-soft)] border-[var(--ok)]/30 text-[var(--ok)]'
                    : 'bg-[var(--bg-surface)] border-[var(--border-hairline)] text-[var(--text-ink)]'
              }`}
            >
              {isErr ? (
                <AlertCircle className="w-4 h-4 shrink-0" />
              ) : isOk ? (
                <CheckCircle2 className="w-4 h-4 shrink-0" />
              ) : (
                <Info className="w-4 h-4 shrink-0 text-[var(--accent)]" />
              )}
              <span className="flex-1">{t.message}</span>
              <button
                type="button"
                onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}
                className="opacity-70 hover:opacity-100"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          )
        })}
      </div>
    </div>
  )
}
