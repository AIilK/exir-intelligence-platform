import React, { useCallback, useEffect, useState } from 'react'
import {
  ArrowDown,
  ArrowLeft,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  GitBranch,
  Plus,
  RefreshCw,
  Save,
  ShieldCheck,
  Trash2,
  UserCheck,
  X,
} from 'lucide-react'
import {
  createRoutingGraph,
  deleteRoutingGraph,
  listRoutingGraphs,
  updateRoutingGraph,
} from '../api'
import { formatNumberFa, toPersianDigits } from '../jalali'

const NODE_ROLE_LABELS = {
  request: 'درخواست‌کننده',
  requester: 'درخواست‌کننده',
  approve_source: 'تایید مدیر مبدا',
  approve_intermediate: 'تایید مدیر میانی',
  approve_target: 'تایید مدیر مقصد',
  approve: 'تایید مدیر',
  execute: 'انجام‌دهنده',
}

function parseNodes(graph) {
  if (!graph) return []
  if (Array.isArray(graph.nodes)) return graph.nodes
  if (typeof graph.nodes_json === 'string') {
    try {
      const parsed = JSON.parse(graph.nodes_json)
      return Array.isArray(parsed) ? parsed : []
    } catch {
      return []
    }
  }
  return []
}

export default function RoutingGraphView({
  departments = [],
  users = [],
  currentUser,
  onToast,
}) {
  const [graphs, setGraphs] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [editName, setEditName] = useState('')
  const [nodes, setNodes] = useState([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [showCreate, setShowCreate] = useState(false)

  const [newForm, setNewForm] = useState({
    name_fa: '',
    source_department_id: '',
    target_department_id: departments[0]?.id || '',
  })

  const canEdit =
    !currentUser || ['admin', 'executive', 'dept_manager'].includes(currentUser.role)

  const loadGraphs = useCallback(async () => {
    setLoading(true)
    try {
      const res = await listRoutingGraphs()
      const list = Array.isArray(res) ? res : res?.graphs || []
      setGraphs(list)
      if (list.length > 0) {
        setSelectedId((prev) => {
          const exists = list.some((g) => g.id === prev)
          return exists ? prev : list[0].id
        })
      } else {
        setSelectedId(null)
      }
    } catch (err) {
      onToast?.(err.message || 'خطا در دریافت گراف‌های مسیر ارجاع', 'error')
    } finally {
      setLoading(false)
    }
  }, [onToast])

  useEffect(() => {
    loadGraphs()
  }, [loadGraphs])

  const selectedGraph = graphs.find((g) => g.id === selectedId) || null

  useEffect(() => {
    if (selectedGraph) {
      setEditName(selectedGraph.name_fa || '')
      setNodes(parseNodes(selectedGraph))
    } else {
      setEditName('')
      setNodes([])
    }
  }, [selectedGraph])

  useEffect(() => {
    if (!newForm.target_department_id && departments.length > 0) {
      setNewForm((prev) => ({ ...prev, target_department_id: departments[0].id }))
    }
  }, [departments, newForm.target_department_id])

  const updateNode = (idx, patch) => {
    setNodes((prev) =>
      prev.map((n, i) => (i === idx ? { ...n, ...patch } : n))
    )
  }

  const moveNode = (idx, dir) => {
    const target = idx + dir
    if (target < 0 || target >= nodes.length) return
    setNodes((prev) => {
      const copy = [...prev]
      const [item] = copy.splice(idx, 1)
      copy.splice(target, 0, item)
      return copy
    })
  }

  const removeNode = (idx) => {
    if (nodes.length <= 2) {
      onToast?.('حداقل ۲ گره در مسیر ارجاع لازم است', 'error')
      return
    }
    setNodes((prev) => prev.filter((_, i) => i !== idx))
  }

  const addApprovalNode = () => {
    const insertAt = Math.max(1, nodes.length - 1)
    const defaultUser =
      users.find((u) => u.role === 'dept_manager') || users[0] || null
    const newNode = {
      step_key: `node_${Date.now().toString(36)}`,
      role_type: 'approve_intermediate',
      label_fa: 'تایید مدیر میانی',
      user_id: defaultUser?.id || null,
      user_name: defaultUser?.full_name || '',
      enabled: true,
      optional: true,
      can_set_priority: false,
      can_set_deadline: false,
      can_assign_executor: false,
    }
    setNodes((prev) => [
      ...prev.slice(0, insertAt),
      newNode,
      ...prev.slice(insertAt),
    ])
  }

  const handleSaveGraph = async () => {
    if (!selectedGraph) return
    setSaving(true)
    try {
      await updateRoutingGraph(selectedGraph.id, {
        name_fa: editName.trim() || selectedGraph.name_fa,
        source_department_id: selectedGraph.source_department_id,
        target_department_id: selectedGraph.target_department_id,
        nodes,
        is_active: selectedGraph.is_active ?? 1,
      })
      onToast?.('گراف مسیر ارجاع ذخیره شد', 'success')
      await loadGraphs()
    } catch (err) {
      onToast?.(err.message || 'خطا در ذخیره گراف مسیر', 'error')
    } finally {
      setSaving(false)
    }
  }

  const handleCreateGraph = async (e) => {
    e.preventDefault()
    if (!newForm.target_department_id) {
      onToast?.('انتخاب دپارتمان مقصد الزامی است', 'error')
      return
    }
    const srcDept = departments.find(
      (d) => Number(d.id) === Number(newForm.source_department_id)
    )
    const tgtDept = departments.find(
      (d) => Number(d.id) === Number(newForm.target_department_id)
    )
    const autoName =
      newForm.name_fa.trim() ||
      (srcDept
        ? `مسیر ${srcDept.name_fa} ← ${tgtDept?.name_fa || ''}`
        : `مسیر پیش‌فرض ${tgtDept?.name_fa || ''}`)

    const srcMgr = users.find((u) => u.id === srcDept?.manager_user_id)
    const tgtMgr = users.find((u) => u.id === tgtDept?.manager_user_id)
    const defaultNodes = [
      {
        step_key: 'requester',
        role_type: 'requester',
        label_fa: srcDept ? `کارشناس ${srcDept.name_fa}` : 'درخواست‌کننده',
        user_id: null,
        user_name: '',
        enabled: true,
        optional: false,
        can_set_priority: false,
        can_set_deadline: false,
        can_assign_executor: false,
      },
    ]
    if (srcDept && srcDept.id !== tgtDept?.id) {
      defaultNodes.push({
        step_key: 'approve_source',
        role_type: 'approve_source',
        label_fa: `تایید مدیر ${srcDept.name_fa}`,
        user_id: srcDept.manager_user_id || null,
        user_name: srcMgr?.full_name || '',
        enabled: true,
        optional: false,
        can_set_priority: true,
        can_set_deadline: false,
        can_assign_executor: false,
      })
    }
    defaultNodes.push({
      step_key: 'approve_target',
      role_type: 'approve_target',
      label_fa: `تایید مدیر ${tgtDept?.name_fa || 'مقصد'}`,
      user_id: tgtDept?.manager_user_id || null,
      user_name: tgtMgr?.full_name || '',
      enabled: true,
      optional: false,
      can_set_priority: !srcDept || srcDept.id === tgtDept?.id,
      can_set_deadline: true,
      can_assign_executor: true,
    })
    defaultNodes.push({
      step_key: 'execute',
      role_type: 'execute',
      label_fa: `انجام‌دهنده ${tgtDept?.name_fa || ''}`,
      user_id: null,
      user_name: '',
      enabled: true,
      optional: false,
      can_set_priority: false,
      can_set_deadline: false,
      can_assign_executor: false,
    })

    try {
      const created = await createRoutingGraph({
        name_fa: autoName,
        source_department_id: newForm.source_department_id
          ? Number(newForm.source_department_id)
          : null,
        target_department_id: Number(newForm.target_department_id),
        nodes: defaultNodes,
      })
      onToast?.('گراف مسیر جدید ایجاد شد', 'success')
      setShowCreate(false)
      setNewForm({
        name_fa: '',
        source_department_id: '',
        target_department_id: departments[0]?.id || '',
      })
      await loadGraphs()
      if (created?.id) setSelectedId(created.id)
    } catch (err) {
      onToast?.(err.message || 'خطا در ایجاد گراف مسیر', 'error')
    }
  }

  const handleDeleteGraph = async (graphId) => {
    try {
      await deleteRoutingGraph(graphId)
      onToast?.('گراف مسیر حذف شد', 'info')
      await loadGraphs()
    } catch (err) {
      onToast?.(err.message || 'خطا در حذف گراف مسیر', 'error')
    }
  }

  return (
    <div className="space-y-5 max-w-[1550px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center"
            style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
          >
            <GitBranch className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold">گراف مسیر ارجاع و تایید</h1>
            <p className="text-xs" style={{ color: 'var(--text-soft)' }}>
              طراحی و تنظیم زنجیره تایید مدیران، اختیارات اولویت/ددلاین و مسیرهای بین‌دپارتمانی
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={loadGraphs}
            disabled={loading}
            className="ops-btn ops-btn-secondary text-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            بروزرسانی
          </button>
          {canEdit && (
            <button
              type="button"
              onClick={() => setShowCreate(true)}
              className="ops-btn ops-btn-primary text-xs"
            >
              <Plus className="w-4 h-4" />
              ایجاد گراف جدید
            </button>
          )}
        </div>
      </div>

      {/* Main Layout: Graph List + Visual Node Editor */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Selector Sidebar */}
        <div className="ops-card p-3.5 lg:col-span-3 space-y-2.5">
          <div className="flex items-center justify-between px-1">
            <span className="text-xs font-bold">مسیرهای تعریف‌شده</span>
            <span className="text-[11px] tabular-nums" style={{ color: 'var(--text-soft)' }}>
              {formatNumberFa(graphs.length)} مسیر
            </span>
          </div>

          {loading && graphs.length === 0 ? (
            <div className="py-8 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              در حال بارگذاری...
            </div>
          ) : graphs.length === 0 ? (
            <div className="py-8 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              هیچ گراف مسیری ثبت نشده است
            </div>
          ) : (
            <div className="space-y-1.5 max-h-[520px] overflow-y-auto">
              {graphs.map((g) => {
                const src = departments.find((d) => d.id === g.source_department_id)
                const tgt = departments.find((d) => d.id === g.target_department_id)
                const active = g.id === selectedId
                return (
                  <button
                    key={g.id}
                    type="button"
                    onClick={() => setSelectedId(g.id)}
                    className="w-full text-right p-2.5 rounded-lg border transition-colors cursor-pointer space-y-1"
                    style={{
                      borderColor: active ? 'var(--accent)' : 'var(--border-hairline)',
                      backgroundColor: active ? 'var(--accent-soft)' : 'var(--bg-surface)',
                    }}
                  >
                    <div className="text-xs font-bold truncate" style={{ color: 'var(--text-ink)' }}>
                      {g.name_fa}
                    </div>
                    <div className="flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--text-soft)' }}>
                      <span>{src ? src.name_fa : 'همه دپارتمان‌ها'}</span>
                      <ArrowLeft className="w-3 h-3 shrink-0" style={{ color: 'var(--accent)' }} />
                      <span className="font-medium" style={{ color: 'var(--text-ink)' }}>
                        {tgt?.name_fa || '—'}
                      </span>
                    </div>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {/* Visual Graph Editor */}
        <div className="ops-card p-5 lg:col-span-9 space-y-5">
          {!selectedGraph ? (
            <div className="py-16 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
              یک گراف مسیر را از لیست انتخاب کنید یا گراف جدید بسازید.
            </div>
          ) : (
            <>
              {/* Graph Toolbar */}
              <div
                className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b"
                style={{ borderColor: 'var(--border-hairline)' }}
              >
                <div className="flex-1 min-w-[220px] space-y-1">
                  <input
                    type="text"
                    disabled={!canEdit}
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    className="ops-input font-bold text-sm"
                  />
                  <div className="flex items-center gap-2 text-[11px]" style={{ color: 'var(--text-soft)' }}>
                    <span>
                      مبدا:{' '}
                      <strong style={{ color: 'var(--text-ink)' }}>
                        {departments.find((d) => d.id === selectedGraph.source_department_id)?.name_fa ||
                          'مسیر پیش‌فرض دپارتمان'}
                      </strong>
                    </span>
                    <ArrowLeft className="w-3 h-3" />
                    <span>
                      مقصد:{' '}
                      <strong style={{ color: 'var(--text-ink)' }}>
                        {departments.find((d) => d.id === selectedGraph.target_department_id)?.name_fa || '—'}
                      </strong>
                    </span>
                  </div>
                </div>

                {canEdit && (
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={addApprovalNode}
                      className="ops-btn ops-btn-secondary text-xs"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      افزودن گره تایید
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteGraph(selectedGraph.id)}
                      className="ops-btn ops-btn-ghost text-xs"
                      style={{ color: 'var(--danger)' }}
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                      حذف مسیر
                    </button>
                    <button
                      type="button"
                      disabled={saving}
                      onClick={handleSaveGraph}
                      className="ops-btn ops-btn-primary text-xs"
                    >
                      <Save className="w-3.5 h-3.5" />
                      {saving ? 'در حال ذخیره...' : 'ذخیره گراف مسیر'}
                    </button>
                  </div>
                )}
              </div>

              {/* Interactive Node Flow */}
              <div className="ops-graph-canvas">
                <div className="flex flex-wrap items-stretch gap-3">
                  {nodes.map((node, idx) => {
                    const isEnabled = node.enabled !== false
                    const roleType = node.role_type || node.role || ''
                    const isEndpoint =
                      roleType === 'request' ||
                      roleType === 'requester' ||
                      roleType === 'execute'
                    const roleLabel = NODE_ROLE_LABELS[roleType] || roleType

                    return (
                      <React.Fragment key={node.step_key || node.id || idx}>
                        <div
                          className={`w-full sm:w-[235px] p-3.5 flex flex-col justify-between gap-3 transition-opacity ${
                            isEnabled ? 'ops-graph-node' : 'ops-graph-node ops-graph-node-disabled'
                          }`}
                        >
                          <div className="space-y-2.5">
                            {/* Node Header */}
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-1.5">
                                <span
                                  className="w-5 h-5 rounded-full text-[11px] font-bold flex items-center justify-center tabular-nums"
                                  style={{
                                    backgroundColor: isEnabled ? 'var(--accent)' : 'var(--border-strong)',
                                    color: isEnabled ? 'var(--accent-ink)' : 'var(--text-muted)',
                                  }}
                                >
                                  {toPersianDigits(idx + 1)}
                                </span>
                                <span className="text-[11px] font-semibold" style={{ color: 'var(--accent)' }}>
                                  {roleLabel}
                                </span>
                              </div>

                              {canEdit && !isEndpoint && (
                                <label className="inline-flex items-center gap-1 text-[11px] cursor-pointer">
                                  <input
                                    type="checkbox"
                                    checked={isEnabled}
                                    onChange={(e) => updateNode(idx, { enabled: e.target.checked })}
                                  />
                                  <span>فعال</span>
                                </label>
                              )}
                            </div>

                            {/* Node Label */}
                            <input
                              type="text"
                              disabled={!canEdit}
                              value={node.label_fa || ''}
                              onChange={(e) => updateNode(idx, { label_fa: e.target.value })}
                              placeholder="عنوان گره"
                              className="ops-input py-1 px-2 text-xs font-bold"
                            />

                            {/* User Selector */}
                            {roleType !== 'request' && roleType !== 'requester' && (
                              <div>
                                <label className="block text-[10px] mb-1" style={{ color: 'var(--text-soft)' }}>
                                  {roleType === 'execute' ? 'انجام‌دهنده پیش‌فرض' : 'مدیر تاییدکننده'}
                                </label>
                                <select
                                  disabled={!canEdit}
                                  value={node.user_id || ''}
                                  onChange={(e) => {
                                    const uid = e.target.value ? Number(e.target.value) : null
                                    const sel = users.find((u) => u.id === uid)
                                    updateNode(idx, {
                                      user_id: uid,
                                      user_name: sel?.full_name || '',
                                    })
                                  }}
                                  className="ops-input py-1 px-2 text-xs"
                                >
                                  <option value="">
                                    {roleType === 'execute' ? 'انتخاب توسط مدیر مقصد' : 'انتخاب نشده'}
                                  </option>
                                  {users.map((u) => (
                                    <option key={u.id} value={u.id}>
                                      {u.full_name}
                                    </option>
                                  ))}
                                </select>
                              </div>
                            )}

                            {/* Capabilities */}
                            {!isEndpoint && (
                              <div className="space-y-1 pt-1 text-[11px]">
                                <label className="flex items-center gap-1.5 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    disabled={!canEdit}
                                    checked={Boolean(node.can_set_priority)}
                                    onChange={(e) =>
                                      updateNode(idx, { can_set_priority: e.target.checked })
                                    }
                                  />
                                  <span>تعیین اولویت</span>
                                </label>
                                <label className="flex items-center gap-1.5 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    disabled={!canEdit}
                                    checked={Boolean(node.can_set_deadline)}
                                    onChange={(e) =>
                                      updateNode(idx, { can_set_deadline: e.target.checked })
                                    }
                                  />
                                  <span>تعیین ددلاین</span>
                                </label>
                                <label className="flex items-center gap-1.5 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    disabled={!canEdit}
                                    checked={Boolean(node.can_assign_executor)}
                                    onChange={(e) =>
                                      updateNode(idx, { can_assign_executor: e.target.checked })
                                    }
                                  />
                                  <span>انتخاب انجام‌دهنده</span>
                                </label>
                                <label className="flex items-center gap-1.5 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    disabled={!canEdit}
                                    checked={Boolean(node.optional)}
                                    onChange={(e) =>
                                      updateNode(idx, { optional: e.target.checked })
                                    }
                                  />
                                  <span>گره اختیاری</span>
                                </label>
                              </div>
                            )}
                          </div>

                          {/* Node Footer Actions */}
                          {canEdit && (
                            <div
                              className="pt-2 border-t flex items-center justify-between"
                              style={{ borderColor: 'var(--border-hairline)' }}
                            >
                              <div className="flex items-center gap-1">
                                <button
                                  type="button"
                                  disabled={idx === 0}
                                  onClick={() => moveNode(idx, -1)}
                                  className="ops-btn ops-btn-ghost p-1"
                                  title="انتقال به قبل"
                                >
                                  <ChevronRight className="w-3.5 h-3.5" />
                                </button>
                                <button
                                  type="button"
                                  disabled={idx === nodes.length - 1}
                                  onClick={() => moveNode(idx, 1)}
                                  className="ops-btn ops-btn-ghost p-1"
                                  title="انتقال به بعد"
                                >
                                  <ChevronLeft className="w-3.5 h-3.5" />
                                </button>
                              </div>

                              {!isEndpoint && (
                                <button
                                  type="button"
                                  onClick={() => removeNode(idx)}
                                  className="ops-btn ops-btn-ghost p-1"
                                  title="حذف گره"
                                >
                                  <Trash2 className="w-3.5 h-3.5" style={{ color: 'var(--danger)' }} />
                                </button>
                              )}
                            </div>
                          )}
                        </div>

                        {idx < nodes.length - 1 && (
                          <>
                            <div className="hidden sm:flex items-center justify-center px-0.5">
                              <ArrowLeft className="w-5 h-5" style={{ color: 'var(--accent)' }} />
                            </div>
                            <div className="flex sm:hidden items-center justify-center w-full py-0.5">
                              <ArrowDown className="w-4 h-4" style={{ color: 'var(--accent)' }} />
                            </div>
                          </>
                        )}
                      </React.Fragment>
                    )
                  })}
                </div>
              </div>

              {/* Active Route Summary */}
              <div
                className="rounded-lg p-3 border flex flex-wrap items-center gap-2 text-xs"
                style={{
                  borderColor: 'var(--border-hairline)',
                  backgroundColor: 'var(--bg-canvas)',
                }}
              >
                <ShieldCheck className="w-4 h-4 shrink-0" style={{ color: 'var(--ok)' }} />
                <span className="font-semibold">مسیر فعال فعلی:</span>
                {nodes
                  .filter((n) => n.enabled !== false)
                  .map((n, i, arr) => {
                    const u = users.find((usr) => usr.id === n.user_id)
                    return (
                      <React.Fragment key={n.id || i}>
                        <span
                          className="ops-badge"
                          style={{ backgroundColor: 'var(--bg-surface)', color: 'var(--text-ink)' }}
                        >
                          <UserCheck className="w-3 h-3" style={{ color: 'var(--accent)' }} />
                          {u ? u.full_name : n.label_fa}
                        </span>
                        {i < arr.length - 1 && (
                          <ArrowLeft className="w-3.5 h-3.5" style={{ color: 'var(--text-soft)' }} />
                        )}
                      </React.Fragment>
                    )
                  })}
              </div>
            </>
          )}
        </div>
      </div>

      {/* Create Graph Modal */}
      {showCreate && (
        <div className="ops-drawer-backdrop flex items-center justify-center p-4" onClick={() => setShowCreate(false)}>
          <div
            className="ops-card w-full max-w-md p-5 space-y-4"
            style={{ backgroundColor: 'var(--bg-surface)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold">ایجاد گراف مسیر ارجاع جدید</h2>
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="ops-btn ops-btn-ghost p-1"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleCreateGraph} className="space-y-3 text-xs">
              <div>
                <label className="block mb-1 font-medium">نام مسیر (اختیاری)</label>
                <input
                  type="text"
                  value={newForm.name_fa}
                  onChange={(e) => setNewForm({ ...newForm, name_fa: e.target.value })}
                  placeholder="مثلاً: درخواست از فروش هیبرید به تیم AI"
                  className="ops-input"
                />
              </div>

              <div>
                <label className="block mb-1 font-medium">دپارتمان مبدا (درخواست‌کننده)</label>
                <select
                  value={newForm.source_department_id}
                  onChange={(e) =>
                    setNewForm({ ...newForm, source_department_id: e.target.value })
                  }
                  className="ops-input"
                >
                  <option value="">مسیر پیش‌فرض (همه مبداها)</option>
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name_fa}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block mb-1 font-medium">دپارتمان مقصد (انجام‌دهنده) *</label>
                <select
                  required
                  value={newForm.target_department_id}
                  onChange={(e) =>
                    setNewForm({ ...newForm, target_department_id: e.target.value })
                  }
                  className="ops-input"
                >
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name_fa}
                    </option>
                  ))}
                </select>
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
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  ایجاد مسیر
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
