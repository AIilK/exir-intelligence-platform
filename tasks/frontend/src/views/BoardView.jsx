import React, { useMemo, useState } from 'react'
import {
  AlertTriangle,
  CheckSquare,
  Clock,
  Database,
  Filter,
  Layers,
  Plus,
  Search,
  User,
  X,
} from 'lucide-react'
import { transitionItem } from '../api.js'
import { formatJalali, toPersianDigits } from '../jalali.js'

const TYPE_META = {
  epic: { label: 'اپیک', bg: 'var(--info-soft)', color: 'var(--info)' },
  task: { label: 'تسک', bg: 'var(--accent-soft)', color: 'var(--accent)' },
  bug: { label: 'مغایرت', bg: 'var(--danger-soft)', color: 'var(--danger)' },
  request: { label: 'درخواست', bg: 'var(--warn-soft)', color: 'var(--warn)' },
  approval: { label: 'تاییدیه', bg: 'var(--info-soft)', color: 'var(--info)' },
  subtask: { label: 'زیرتسک', bg: 'var(--bg-subtle)', color: 'var(--text-muted)' },
}

const PRIORITY_META = {
  critical: { label: 'بحرانی', color: 'var(--danger)', bg: 'var(--danger-soft)' },
  high: { label: 'بالا', color: 'var(--warn)', bg: 'var(--warn-soft)' },
  medium: { label: 'متوسط', color: 'var(--info)', bg: 'var(--info-soft)' },
  low: { label: 'پایین', color: 'var(--text-soft)', bg: 'var(--bg-subtle)' },
}

function getInitials(name) {
  if (!name) return '؟'
  const parts = String(name).trim().split(/\s+/)
  if (parts.length === 1) return parts[0].slice(0, 2)
  return `${parts[0][0] || ''}${parts[1][0] || ''}`
}

function getSlaInfo(item) {
  if (!item) return null
  if (item.sla_status === 'breached') {
    return { label: 'نقض SLA', color: 'var(--danger)', bg: 'var(--danger-soft)' }
  }
  if (item.sla_status === 'warning') {
    return { label: 'هشدار SLA', color: 'var(--warn)', bg: 'var(--warn-soft)' }
  }
  if (item.sla_due_at) {
    const diffMs = new Date(item.sla_due_at).getTime() - Date.now()
    if (!Number.isNaN(diffMs)) {
      const hrs = Math.round(diffMs / 3600000)
      if (hrs <= 0) {
        return { label: 'نقض SLA', color: 'var(--danger)', bg: 'var(--danger-soft)' }
      }
      if (hrs <= 48) {
        return {
          label: `${toPersianDigits(hrs)} ساعت مانده`,
          color: hrs <= 8 ? 'var(--warn)' : 'var(--ok)',
          bg: hrs <= 8 ? 'var(--warn-soft)' : 'var(--ok-soft)',
        }
      }
    }
  }
  return null
}

export default function BoardView({
  items = [],
  departments = [],
  users = [],
  activeDeptId,
  workflowsByDept = {},
  onSelectItem,
  onOpenQuickCreate,
  onRefresh,
  onToast,
}) {
  const [boardDeptId, setBoardDeptId] = useState('')
  const [search, setSearch] = useState('')
  const [filterEpic, setFilterEpic] = useState('')
  const [filterPriority, setFilterPriority] = useState('')
  const [filterAssignee, setFilterAssignee] = useState('')
  const [groupBy, setGroupBy] = useState('none') // none | epic | priority | assignee
  const [draggedItemId, setDraggedItemId] = useState(null)
  const [dragOverStatusId, setDragOverStatusId] = useState(null)
  const [transitioningId, setTransitioningId] = useState(null)
  const [commentPrompt, setCommentPrompt] = useState(null) // { itemId, toStatusId, statusName }
  const [commentText, setCommentText] = useState('')

  const effectiveDeptId = useMemo(() => {
    if (activeDeptId) return Number(activeDeptId)
    if (boardDeptId) return Number(boardDeptId)
    const firstWithWf = departments.find((d) => workflowsByDept[d.id]?.statuses?.length)
    return firstWithWf?.id || departments[0]?.id || null
  }, [activeDeptId, boardDeptId, departments, workflowsByDept])

  const workflow = effectiveDeptId ? workflowsByDept[effectiveDeptId] : null
  const statuses = useMemo(() => {
    const list = workflow?.statuses || []
    return [...list].sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
  }, [workflow])
  const transitions = workflow?.transitions || []

  const usersById = useMemo(() => {
    const map = {}
    users.forEach((u) => {
      map[u.id] = u
    })
    return map
  }, [users])

  const epics = useMemo(() => {
    return items.filter(
      (i) =>
        i.item_type === 'epic' &&
        (!effectiveDeptId || Number(i.department_id) === Number(effectiveDeptId)),
    )
  }, [items, effectiveDeptId])

  const epicsById = useMemo(() => {
    const map = {}
    epics.forEach((e) => {
      map[e.id] = e
    })
    return map
  }, [epics])

  const filteredItems = useMemo(() => {
    const q = search.trim().toLowerCase()
    return items.filter((item) => {
      if (effectiveDeptId && Number(item.department_id) !== Number(effectiveDeptId)) {
        return false
      }
      if (q) {
        const hay = `${item.key || ''} ${item.title || ''} ${item.entity_title || ''}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      if (filterEpic && String(item.parent_id || '') !== String(filterEpic)) return false
      if (filterPriority && item.priority !== filterPriority) return false
      if (filterAssignee) {
        if (filterAssignee === 'unassigned') {
          if (item.assignee_id) return false
        } else if (String(item.assignee_id || '') !== String(filterAssignee)) {
          return false
        }
      }
      return true
    })
  }, [items, effectiveDeptId, search, filterEpic, filterPriority, filterAssignee])

  const groups = useMemo(() => {
    if (groupBy === 'none') {
      return [{ key: 'all', label: null, items: filteredItems }]
    }
    if (groupBy === 'priority') {
      return ['critical', 'high', 'medium', 'low'].map((p) => ({
        key: p,
        label: PRIORITY_META[p].label,
        color: PRIORITY_META[p].color,
        items: filteredItems.filter((i) => i.priority === p),
      }))
    }
    if (groupBy === 'epic') {
      const result = epics.map((e) => ({
        key: String(e.id),
        label: `${e.key} — ${e.title}`,
        items: filteredItems.filter((i) => Number(i.parent_id) === Number(e.id)),
      }))
      const noEpic = filteredItems.filter((i) => !i.parent_id || !epicsById[i.parent_id])
      if (noEpic.length > 0 || result.length === 0) {
        result.push({ key: 'no-epic', label: 'بدون اپیک', items: noEpic })
      }
      return result
    }
    if (groupBy === 'assignee') {
      const seen = new Map()
      filteredItems.forEach((i) => {
        const uid = i.assignee_id ? String(i.assignee_id) : 'unassigned'
        if (!seen.has(uid)) seen.set(uid, [])
        seen.get(uid).push(i)
      })
      const result = []
      seen.forEach((list, uid) => {
        const u = uid === 'unassigned' ? null : usersById[uid]
        result.push({
          key: uid,
          label: u ? u.full_name : 'تخصیص‌نیافته',
          items: list,
        })
      })
      return result.length ? result : [{ key: 'empty', label: 'موردی یافت نشد', items: [] }]
    }
    return [{ key: 'all', label: null, items: filteredItems }]
  }, [groupBy, filteredItems, epics, epicsById, usersById])

  async function executeTransition(item, toStatusId, comment = '') {
    setTransitioningId(item.id)
    try {
      await transitionItem(item.id, toStatusId, comment)
      onToast?.('وضعیت کار با موفقیت تغییر کرد', 'success')
      await onRefresh?.()
    } catch (err) {
      const msg = err?.message || 'تغییر وضعیت انجام نشد'
      if (
        !comment &&
        (msg.includes('توضیح') || msg.includes('comment') || msg.includes('یادداشت'))
      ) {
        const targetStatus = statuses.find((s) => s.id === toStatusId)
        setCommentPrompt({
          itemId: item.id,
          toStatusId,
          statusName: targetStatus?.name_fa || '',
        })
        setCommentText('')
      } else {
        onToast?.(msg, 'error')
      }
    } finally {
      setTransitioningId(null)
    }
  }

  function handleDropOnColumn(e, targetStatus) {
    e.preventDefault()
    setDragOverStatusId(null)
    const rawId = e.dataTransfer.getData('text/plain') || draggedItemId
    setDraggedItemId(null)
    const itemId = Number(rawId)
    if (!itemId) return
    const item = items.find((i) => Number(i.id) === itemId)
    if (!item || Number(item.status_id) === Number(targetStatus.id)) return

    const matchingTransition = transitions.find(
      (t) =>
        Number(t.from_status_id) === Number(item.status_id) &&
        Number(t.to_status_id) === Number(targetStatus.id),
    )

    if (matchingTransition?.requires_comment) {
      setCommentPrompt({
        itemId: item.id,
        toStatusId: targetStatus.id,
        statusName: targetStatus.name_fa,
      })
      setCommentText('')
      return
    }

    executeTransition(item, targetStatus.id)
  }

  async function submitCommentTransition(e) {
    e.preventDefault()
    if (!commentPrompt) return
    if (!commentText.trim()) {
      onToast?.('برای این انتقال وارد کردن توضیح الزامی است', 'error')
      return
    }
    const item = items.find((i) => Number(i.id) === Number(commentPrompt.itemId))
    if (!item) {
      setCommentPrompt(null)
      return
    }
    const { toStatusId } = commentPrompt
    const text = commentText.trim()
    setCommentPrompt(null)
    setCommentText('')
    await executeTransition(item, toStatusId, text)
  }

  const hasFilters = Boolean(search || filterEpic || filterPriority || filterAssignee)

  return (
    <div className="flex flex-col h-full gap-3">
      {/* Toolbar */}
      <div className="ops-card p-3 flex flex-wrap items-center gap-2.5">
        {!activeDeptId && departments.length > 0 && (
          <select
            value={effectiveDeptId || ''}
            onChange={(e) => setBoardDeptId(e.target.value)}
            className="ops-input !w-auto min-w-[140px] font-semibold"
            aria-label="گردش‌کار دپارتمان"
            style={{ borderColor: 'var(--accent)', color: 'var(--accent)' }}
          >
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                بورد: {d.name_fa}
              </option>
            ))}
          </select>
        )}

        <div className="relative flex-1 min-w-[180px] max-w-xs">
          <Search
            size={15}
            className="absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none"
            style={{ color: 'var(--text-soft)' }}
          />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="جستجو بر اساس کد یا عنوان..."
            className="ops-input pr-9"
          />
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <span className="inline-flex items-center gap-1 text-xs" style={{ color: 'var(--text-muted)' }}>
            <Filter size={13} />
            فیلتر:
          </span>

          <select
            value={filterEpic}
            onChange={(e) => setFilterEpic(e.target.value)}
            className="ops-input !w-auto min-w-[140px]"
            aria-label="فیلتر بر اساس پروژه / سرفصل"
          >
            <option value="">همه پروژه‌ها / سرفصل‌ها</option>
            {epics.map((ep) => (
              <option key={ep.id} value={ep.id}>
                {ep.key} — {ep.title}
              </option>
            ))}
          </select>

          <select
            value={filterPriority}
            onChange={(e) => setFilterPriority(e.target.value)}
            className="ops-input !w-auto min-w-[120px]"
            aria-label="فیلتر بر اساس اولویت"
          >
            <option value="">همه اولویت‌ها</option>
            {Object.entries(PRIORITY_META).map(([k, v]) => (
              <option key={k} value={k}>
                {v.label}
              </option>
            ))}
          </select>

          <select
            value={filterAssignee}
            onChange={(e) => setFilterAssignee(e.target.value)}
            className="ops-input !w-auto min-w-[135px]"
            aria-label="فیلتر بر اساس مسئول"
          >
            <option value="">همه اعضا</option>
            <option value="unassigned">تخصیص‌نیافته</option>
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name}
              </option>
            ))}
          </select>

          {hasFilters && (
            <button
              type="button"
              onClick={() => {
                setSearch('')
                setFilterEpic('')
                setFilterPriority('')
                setFilterAssignee('')
              }}
              className="ops-btn ops-btn-ghost text-xs px-2.5 py-1.5"
            >
              <X size={13} />
              پاک‌کردن
            </button>
          )}
        </div>

        <div className="mr-auto flex items-center gap-2">
          <span className="inline-flex items-center gap-1 text-xs" style={{ color: 'var(--text-muted)' }}>
            <Layers size={13} />
            گروه‌بندی:
          </span>
          <select
            value={groupBy}
            onChange={(e) => setGroupBy(e.target.value)}
            className="ops-input !w-auto min-w-[140px]"
            aria-label="گروه‌بندی برد"
          >
            <option value="none">بدون گروه‌بندی</option>
            <option value="epic">بر اساس پروژه / سرفصل</option>
            <option value="priority">بر اساس اولویت</option>
            <option value="assignee">بر اساس مسئول</option>
          </select>
        </div>
      </div>

      {/* Board Area */}
      {statuses.length === 0 ? (
        <div className="ops-card p-10 text-center flex flex-col items-center justify-center gap-2">
          <p className="text-sm font-medium" style={{ color: 'var(--text-ink)' }}>
            گردش‌کاری برای این دپارتمان یافت نشد
          </p>
          <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
            از بخش تنظیمات گردش‌کار، مراحل این دپارتمان را تعریف کنید.
          </p>
        </div>
      ) : (
        <div className="flex-1 overflow-auto pb-2 space-y-5">
          {groups.map((grp) => (
            <div key={grp.key} className="space-y-2">
              {grp.label && (
                <div className="flex items-center gap-2 px-1">
                  {grp.color && (
                    <span
                      className="w-2.5 h-2.5 rounded-full shrink-0"
                      style={{ backgroundColor: grp.color }}
                    />
                  )}
                  <h3 className="text-xs font-bold" style={{ color: 'var(--text-ink)' }}>
                    {grp.label}
                  </h3>
                  <span
                    className="ops-badge tabular-nums"
                    style={{ backgroundColor: 'var(--bg-subtle)', color: 'var(--text-muted)' }}
                  >
                    {toPersianDigits(grp.items.length)}
                  </span>
                </div>
              )}

              <div className="flex gap-3 items-start w-full">
                {statuses.map((status) => {
                  const colItems = grp.items
                    .filter((i) => Number(i.status_id) === Number(status.id))
                    .sort((a, b) => (a.position ?? 0) - (b.position ?? 0))

                  const totalColCount = filteredItems.filter(
                    (i) => Number(i.status_id) === Number(status.id),
                  ).length
                  const wipExceeded =
                    status.wip_limit !== null &&
                    status.wip_limit !== undefined &&
                    totalColCount > Number(status.wip_limit)
                  const isDragOver = Number(dragOverStatusId) === Number(status.id)

                  return (
                    <div
                      key={status.id}
                      onDragOver={(e) => {
                        e.preventDefault()
                        if (dragOverStatusId !== status.id) setDragOverStatusId(status.id)
                      }}
                      onDragLeave={() => {
                        if (dragOverStatusId === status.id) setDragOverStatusId(null)
                      }}
                      onDrop={(e) => handleDropOnColumn(e, status)}
                      className="min-w-[250px] flex-1 max-w-[360px] rounded-xl flex flex-col max-h-[calc(100vh-230px)] transition-colors"
                      style={{
                        backgroundColor: isDragOver ? 'var(--accent-soft)' : 'var(--bg-subtle)',
                        border: isDragOver
                          ? '1.5px dashed var(--accent)'
                          : '1px solid var(--border-hairline)',
                      }}
                    >
                      {/* Column Header */}
                      <div
                        className="px-3 py-2.5 flex items-center justify-between gap-2 border-b"
                        style={{ borderColor: 'var(--border-hairline)' }}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className="w-2.5 h-2.5 rounded-full shrink-0"
                            style={{ backgroundColor: status.color || '#64748B' }}
                          />
                          <span
                            className="text-xs font-bold truncate"
                            style={{ color: 'var(--text-ink)' }}
                          >
                            {status.name_fa}
                          </span>
                        </div>

                        <div className="flex items-center gap-1.5 shrink-0">
                          <span
                            className="ops-badge tabular-nums"
                            title={wipExceeded ? 'سقف مجاز WIP رد شده است' : 'تعداد / سقف مجاز'}
                            style={{
                              backgroundColor: wipExceeded
                                ? 'var(--danger-soft)'
                                : 'var(--bg-surface)',
                              color: wipExceeded ? 'var(--danger)' : 'var(--text-muted)',
                              border: `1px solid ${
                                wipExceeded ? 'var(--danger)' : 'var(--border-hairline)'
                              }`,
                            }}
                          >
                            {wipExceeded && <AlertTriangle size={11} />}
                            {status.wip_limit
                              ? `${toPersianDigits(totalColCount)}/${toPersianDigits(status.wip_limit)}`
                              : toPersianDigits(colItems.length)}
                          </span>
                        </div>
                      </div>

                      {/* Cards */}
                      <div className="p-2 space-y-2 overflow-y-auto flex-1">
                        {colItems.length === 0 ? (
                          <div
                            className="rounded-lg border border-dashed py-6 px-3 text-center text-xs"
                            style={{
                              borderColor: 'var(--border-strong)',
                              color: 'var(--text-soft)',
                            }}
                          >
                            موردی در این مرحله نیست
                          </div>
                        ) : (
                          colItems.map((item) => {
                            const typeInfo = TYPE_META[item.item_type] || TYPE_META.task
                            const prioInfo = PRIORITY_META[item.priority] || PRIORITY_META.medium
                            const sla = getSlaInfo(item)
                            const assignee = item.assignee_id ? usersById[item.assignee_id] : null
                            const checkTotal =
                              item.checklist_total ?? item.checklists?.length ?? 0
                            const checkDone =
                              item.checklist_done ??
                              item.checklists?.filter((c) => c.is_done).length ??
                              0
                            const isMoving = Number(transitioningId) === Number(item.id)

                            return (
                              <div
                                key={item.id}
                                draggable
                                onDragStart={(e) => {
                                  setDraggedItemId(item.id)
                                  e.dataTransfer.setData('text/plain', String(item.id))
                                  e.dataTransfer.effectAllowed = 'move'
                                }}
                                onDragEnd={() => {
                                  setDraggedItemId(null)
                                  setDragOverStatusId(null)
                                }}
                                onClick={() => onSelectItem?.(item.id)}
                                role="button"
                                tabIndex={0}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter' || e.key === ' ') {
                                    e.preventDefault()
                                    onSelectItem?.(item.id)
                                  }
                                }}
                                className="ops-card ops-card-hover p-3 cursor-pointer relative overflow-hidden text-right focus:outline-none focus-visible:ring-2"
                                style={{
                                  opacity: isMoving ? 0.55 : 1,
                                  borderRight: `3px solid ${prioInfo.color}`,
                                }}
                              >
                                {/* Top Row: Key + Type + Approval */}
                                <div className="flex items-center justify-between gap-2 mb-1.5">
                                  <div className="flex items-center gap-1.5 min-w-0">
                                    <span
                                      className="text-[11px] font-semibold tabular-nums"
                                      style={{ color: 'var(--text-soft)' }}
                                    >
                                      {item.key}
                                    </span>
                                    <span
                                      className="ops-badge"
                                      style={{
                                        backgroundColor: typeInfo.bg,
                                        color: typeInfo.color,
                                      }}
                                    >
                                      {typeInfo.label}
                                    </span>
                                  </div>

                                  {status.category === 'approval' &&
                                  (item.current_approver_id || item.current_approver_name) ? (
                                    <span
                                      className="ops-badge truncate max-w-[145px]"
                                      style={{
                                        backgroundColor: 'var(--warn-soft)',
                                        color: 'var(--warn)',
                                      }}
                                      title={`در دست: ${
                                        item.current_approver_name ||
                                        usersById[item.current_approver_id]?.full_name ||
                                        'مدیر'
                                      }`}
                                    >
                                      در دست:{' '}
                                      {item.current_approver_name ||
                                        usersById[item.current_approver_id]?.full_name ||
                                        'مدیر'}
                                    </span>
                                  ) : (
                                    item.approval_status === 'pending' && (
                                      <span
                                        className="ops-badge"
                                        style={{
                                          backgroundColor: 'var(--warn-soft)',
                                          color: 'var(--warn)',
                                        }}
                                      >
                                        در انتظار تایید
                                      </span>
                                    )
                                  )}
                                </div>

                                {/* Title */}
                                <h4
                                  className="text-[13px] font-semibold leading-snug line-clamp-2 mb-2"
                                  style={{ color: 'var(--text-ink)' }}
                                >
                                  {item.title}
                                </h4>

                                {/* Linked EXIR Live Record */}
                                {(item.entity_title || item.entity_type) && (
                                  <div
                                    className="mb-2 px-2 py-1 rounded-md text-[11px] flex items-center gap-1.5 truncate"
                                    style={{
                                      backgroundColor: 'var(--bg-subtle)',
                                      color: 'var(--text-muted)',
                                      border: '1px solid var(--border-hairline)',
                                    }}
                                  >
                                    <Database size={11} style={{ color: 'var(--accent)' }} className="shrink-0" />
                                    <span className="truncate">
                                      {item.entity_title || `${item.entity_type} #${item.entity_id}`}
                                    </span>
                                  </div>
                                )}

                                {/* Footer Metadata */}
                                <div className="flex items-center justify-between gap-2 pt-1.5 border-t" style={{ borderColor: 'var(--border-hairline)' }}>
                                  <div className="flex items-center gap-1.5 flex-wrap">
                                    {sla && (
                                      <span
                                        className="ops-badge tabular-nums"
                                        style={{ backgroundColor: sla.bg, color: sla.color }}
                                      >
                                        <Clock size={10} />
                                        {sla.label}
                                      </span>
                                    )}

                                    {checkTotal > 0 && (
                                      <span
                                        className="inline-flex items-center gap-1 text-[11px] tabular-nums"
                                        style={{ color: 'var(--text-muted)' }}
                                      >
                                        <CheckSquare size={12} />
                                        {toPersianDigits(checkDone)}/{toPersianDigits(checkTotal)}
                                      </span>
                                    )}

                                    {(item.due_date_jalali || item.due_date_iso) && (
                                      <span
                                        className="text-[11px] tabular-nums"
                                        style={{ color: 'var(--text-muted)' }}
                                      >
                                        {formatJalali(
                                          item.due_date_jalali || item.due_date_iso,
                                          'monthDay',
                                        )}
                                      </span>
                                    )}
                                  </div>

                                  {assignee ? (
                                    <span
                                      title={assignee.full_name}
                                      className="w-6 h-6 rounded-full flex items-center justify-center text-[10px] font-bold text-white shrink-0"
                                      style={{
                                        backgroundColor: assignee.avatar_color || 'var(--accent)',
                                      }}
                                    >
                                      {getInitials(assignee.full_name)}
                                    </span>
                                  ) : (
                                    <span
                                      title="تخصیص‌نیافته"
                                      className="w-6 h-6 rounded-full flex items-center justify-center shrink-0"
                                      style={{
                                        backgroundColor: 'var(--bg-subtle)',
                                        color: 'var(--text-soft)',
                                      }}
                                    >
                                      <User size={12} />
                                    </span>
                                  )}
                                </div>
                              </div>
                            )
                          })
                        )}
                      </div>

                      {/* Quick Add */}
                      <div className="p-2 pt-0">
                        <button
                          type="button"
                          onClick={() =>
                            onOpenQuickCreate?.({
                              department_id: effectiveDeptId,
                              status_id: status.id,
                            })
                          }
                          className="ops-btn ops-btn-ghost w-full justify-start text-xs py-1.5"
                        >
                          <Plus size={14} />
                          افزودن تسک
                        </button>
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Required Comment Modal for Transition */}
      {commentPrompt && (
        <div
          className="ops-drawer-backdrop flex items-center justify-center p-4"
          onClick={() => setCommentPrompt(null)}
        >
          <form
            onSubmit={submitCommentTransition}
            onClick={(e) => e.stopPropagation()}
            className="ops-card w-full max-w-md p-4 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold" style={{ color: 'var(--text-ink)' }}>
                توضیح انتقال به «{commentPrompt.statusName}»
              </h3>
              <button
                type="button"
                onClick={() => setCommentPrompt(null)}
                className="ops-btn ops-btn-ghost p-1"
              >
                <X size={16} />
              </button>
            </div>
            <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
              طبق قوانین گردش‌کار، برای انتقال به این مرحله ثبت توضیح الزامی است.
            </p>
            <textarea
              rows={3}
              value={commentText}
              onChange={(e) => setCommentText(e.target.value)}
              placeholder="دلیل یا شرح انتقال را بنویسید..."
              className="ops-input"
              autoFocus
            />
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setCommentPrompt(null)}
                className="ops-btn ops-btn-secondary"
              >
                انصراف
              </button>
              <button type="submit" className="ops-btn ops-btn-primary">
                ثبت و انتقال
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
