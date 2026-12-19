import React, { useMemo, useState } from 'react'
import {
  ArrowUpDown,
  ChevronDown,
  ChevronLeft,
  Clock,
  Database,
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
  critical: { label: 'بحرانی', weight: 4, color: 'var(--danger)', bg: 'var(--danger-soft)' },
  high: { label: 'بالا', weight: 3, color: 'var(--warn)', bg: 'var(--warn-soft)' },
  medium: { label: 'متوسط', weight: 2, color: 'var(--info)', bg: 'var(--info-soft)' },
  low: { label: 'پایین', weight: 1, color: 'var(--text-soft)', bg: 'var(--bg-subtle)' },
}

function getSlaBadge(item) {
  if (item.sla_status === 'breached') {
    return { label: 'نقض SLA', color: 'var(--danger)', bg: 'var(--danger-soft)' }
  }
  if (item.sla_status === 'warning') {
    return { label: 'هشدار SLA', color: 'var(--warn)', bg: 'var(--warn-soft)' }
  }
  if (item.sla_status === 'paused') {
    return { label: 'متوقف', color: 'var(--text-soft)', bg: 'var(--bg-subtle)' }
  }
  return { label: 'در مهلت', color: 'var(--ok)', bg: 'var(--ok-soft)' }
}

export default function ListView({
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
  const [search, setSearch] = useState('')
  const [filterType, setFilterType] = useState('')
  const [filterPriority, setFilterPriority] = useState('')
  const [filterSla, setFilterSla] = useState('')
  const [filterAssignee, setFilterAssignee] = useState('')
  const [sortBy, setSortBy] = useState('created_at')
  const [sortDir, setSortDir] = useState('desc')
  const [collapsedIds, setCollapsedIds] = useState({})
  const [commentPrompt, setCommentPrompt] = useState(null)
  const [commentText, setCommentText] = useState('')

  const usersById = useMemo(() => {
    const map = {}
    users.forEach((u) => {
      map[u.id] = u
    })
    return map
  }, [users])

  const deptsById = useMemo(() => {
    const map = {}
    departments.forEach((d) => {
      map[d.id] = d
    })
    return map
  }, [departments])

  const filteredItems = useMemo(() => {
    const q = search.trim().toLowerCase()
    return items.filter((item) => {
      if (activeDeptId && Number(item.department_id) !== Number(activeDeptId)) return false
      if (q) {
        const hay = `${item.key || ''} ${item.title || ''} ${item.entity_title || ''}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      if (filterType && item.item_type !== filterType) return false
      if (filterPriority && item.priority !== filterPriority) return false
      if (filterSla && item.sla_status !== filterSla) return false
      if (filterAssignee) {
        if (filterAssignee === 'unassigned') {
          if (item.assignee_id) return false
        } else if (String(item.assignee_id || '') !== String(filterAssignee)) {
          return false
        }
      }
      return true
    })
  }, [items, activeDeptId, search, filterType, filterPriority, filterSla, filterAssignee])

  const sortedAndTreeRows = useMemo(() => {
    const compare = (a, b) => {
      let res = 0
      if (sortBy === 'priority') {
        res = (PRIORITY_META[a.priority]?.weight || 0) - (PRIORITY_META[b.priority]?.weight || 0)
      } else if (sortBy === 'due_date') {
        const da = a.due_date_iso || a.due_date_jalali || '9999'
        const db = b.due_date_iso || b.due_date_jalali || '9999'
        res = da.localeCompare(db)
      } else if (sortBy === 'key') {
        res = (a.key || '').localeCompare(b.key || '')
      } else if (sortBy === 'title') {
        res = (a.title || '').localeCompare(b.title || '', 'fa')
      } else {
        res = String(a.created_at || '').localeCompare(String(b.created_at || ''))
      }
      return sortDir === 'asc' ? res : -res
    }

    const byId = new Map(filteredItems.map((i) => [i.id, i]))
    const childrenMap = new Map()
    const roots = []

    filteredItems.forEach((item) => {
      if (item.parent_id && byId.has(item.parent_id)) {
        if (!childrenMap.has(item.parent_id)) childrenMap.set(item.parent_id, [])
        childrenMap.get(item.parent_id).push(item)
      } else {
        roots.push(item)
      }
    })

    roots.sort(compare)
    childrenMap.forEach((list) => list.sort(compare))

    const rows = []
    function walk(node, depth) {
      const children = childrenMap.get(node.id) || []
      rows.push({ item: node, depth, hasChildren: children.length > 0, childCount: children.length })
      if (children.length > 0 && !collapsedIds[node.id]) {
        children.forEach((ch) => walk(ch, depth + 1))
      }
    }
    roots.forEach((r) => walk(r, 0))
    return rows
  }, [filteredItems, sortBy, sortDir, collapsedIds])

  function toggleSort(col) {
    if (sortBy === col) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortBy(col)
      setSortDir('asc')
    }
  }

  function toggleCollapse(id, e) {
    e.stopPropagation()
    setCollapsedIds((prev) => ({ ...prev, [id]: !prev[id] }))
  }

  async function handleInlineStatusChange(item, toStatusId, comment = '') {
    const targetId = Number(toStatusId)
    if (!targetId || targetId === Number(item.status_id)) return
    const wf = workflowsByDept[item.department_id]
    const transitions = wf?.transitions || []
    const statuses = wf?.statuses || []
    const rule = transitions.find(
      (t) => Number(t.from_status_id) === Number(item.status_id) && Number(t.to_status_id) === targetId,
    )

    if (!comment && rule?.requires_comment) {
      const st = statuses.find((s) => Number(s.id) === targetId)
      setCommentPrompt({ item, toStatusId: targetId, statusName: st?.name_fa || '' })
      setCommentText('')
      return
    }

    try {
      await transitionItem(item.id, targetId, comment)
      onToast?.('وضعیت به‌روزرسانی شد', 'success')
      await onRefresh?.()
    } catch (err) {
      const msg = err?.message || 'تغییر وضعیت مجاز نیست'
      if (!comment && (msg.includes('توضیح') || msg.includes('comment'))) {
        const st = statuses.find((s) => Number(s.id) === targetId)
        setCommentPrompt({ item, toStatusId: targetId, statusName: st?.name_fa || '' })
        setCommentText('')
      } else {
        onToast?.(msg, 'error')
      }
    }
  }

  async function submitCommentTransition(e) {
    e.preventDefault()
    if (!commentPrompt) return
    if (!commentText.trim()) {
      onToast?.('وارد کردن توضیح الزامی است', 'error')
      return
    }
    const { item, toStatusId } = commentPrompt
    const txt = commentText.trim()
    setCommentPrompt(null)
    setCommentText('')
    await handleInlineStatusChange(item, toStatusId, txt)
  }

  const hasFilters = Boolean(search || filterType || filterPriority || filterSla || filterAssignee)

  return (
    <div className="flex flex-col h-full gap-3">
      {/* Toolbar */}
      <div className="ops-card p-3 flex flex-wrap items-center gap-2.5">
        <div className="relative flex-1 min-w-[200px] max-w-xs">
          <Search
            size={15}
            className="absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none"
            style={{ color: 'var(--text-soft)' }}
          />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="جستجو در جدول..."
            className="ops-input pr-9"
          />
        </div>

        <select
          value={filterType}
          onChange={(e) => setFilterType(e.target.value)}
          className="ops-input !w-auto min-w-[110px]"
          aria-label="فیلتر نوع"
        >
          <option value="">همه انواع</option>
          {Object.entries(TYPE_META).map(([k, v]) => (
            <option key={k} value={k}>
              {v.label}
            </option>
          ))}
        </select>

        <select
          value={filterPriority}
          onChange={(e) => setFilterPriority(e.target.value)}
          className="ops-input !w-auto min-w-[115px]"
          aria-label="فیلتر اولویت"
        >
          <option value="">همه اولویت‌ها</option>
          {Object.entries(PRIORITY_META).map(([k, v]) => (
            <option key={k} value={k}>
              {v.label}
            </option>
          ))}
        </select>

        <select
          value={filterSla}
          onChange={(e) => setFilterSla(e.target.value)}
          className="ops-input !w-auto min-w-[115px]"
          aria-label="فیلتر SLA"
        >
          <option value="">همه SLA</option>
          <option value="breached">نقض SLA</option>
          <option value="warning">هشدار SLA</option>
          <option value="ok">در مهلت</option>
        </select>

        <select
          value={filterAssignee}
          onChange={(e) => setFilterAssignee(e.target.value)}
          className="ops-input !w-auto min-w-[130px]"
          aria-label="فیلتر مسئول"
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
              setFilterType('')
              setFilterPriority('')
              setFilterSla('')
              setFilterAssignee('')
            }}
            className="ops-btn ops-btn-ghost text-xs px-2.5"
          >
            <X size={13} />
            حذف فیلتر
          </button>
        )}

        <div className="mr-auto flex items-center gap-2">
          <span className="text-xs tabular-nums" style={{ color: 'var(--text-muted)' }}>
            {toPersianDigits(sortedAndTreeRows.length)} مورد
          </span>
          <button
            type="button"
            onClick={() => onOpenQuickCreate?.({ department_id: activeDeptId || departments[0]?.id })}
            className="ops-btn ops-btn-primary text-xs"
          >
            <Plus size={14} />
            کار جدید
          </button>
        </div>
      </div>

      {/* Table */}
      <div className="ops-card flex-1 overflow-auto">
        {sortedAndTreeRows.length === 0 ? (
          <div className="p-12 text-center space-y-3">
            <p className="text-sm font-medium" style={{ color: 'var(--text-ink)' }}>
              موردی مطابق فیلترها پیدا نشد
            </p>
            <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
              {hasFilters
                ? 'فیلترهای فعلی نتیجه‌ای نداشت. فیلترها را پاک کنید تا همه موارد نمایش داده شوند.'
                : 'هنوز کاری در این بخش ثبت نشده است. اولین تسک را ایجاد کنید.'}
            </p>
            <div className="flex items-center justify-center gap-2 pt-1">
              {hasFilters ? (
                <button
                  type="button"
                  onClick={() => {
                    setSearch('')
                    setFilterType('')
                    setFilterPriority('')
                    setFilterSla('')
                    setFilterAssignee('')
                  }}
                  className="ops-btn ops-btn-secondary text-xs"
                >
                  <X size={13} />
                  حذف فیلترها
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() =>
                    onOpenQuickCreate?.({ department_id: activeDeptId || departments[0]?.id })
                  }
                  className="ops-btn ops-btn-primary text-xs"
                >
                  <Plus size={14} />
                  کار جدید
                </button>
              )}
            </div>
          </div>
        ) : (
          <table className="w-full border-collapse text-right text-[13px]">
            <thead>
              <tr
                className="sticky top-0 z-10 border-b text-xs font-semibold"
                style={{
                  backgroundColor: 'var(--bg-subtle)',
                  borderColor: 'var(--border-hairline)',
                  color: 'var(--text-muted)',
                }}
              >
                <th className="py-2.5 px-3 whitespace-nowrap">
                  <button
                    type="button"
                    onClick={() => toggleSort('key')}
                    className="inline-flex items-center gap-1 hover:opacity-80"
                  >
                    کد
                    <ArrowUpDown size={12} />
                  </button>
                </th>
                <th className="py-2.5 px-3 min-w-[260px]">
                  <button
                    type="button"
                    onClick={() => toggleSort('title')}
                    className="inline-flex items-center gap-1 hover:opacity-80"
                  >
                    عنوان و پروژه / سرفصل مرتبط
                    <ArrowUpDown size={12} />
                  </button>
                </th>
                {!activeDeptId && <th className="py-2.5 px-3 whitespace-nowrap">دپارتمان</th>}
                <th className="py-2.5 px-3 whitespace-nowrap">وضعیت</th>
                <th className="py-2.5 px-3 whitespace-nowrap">
                  <button
                    type="button"
                    onClick={() => toggleSort('priority')}
                    className="inline-flex items-center gap-1 hover:opacity-80"
                  >
                    اولویت
                    <ArrowUpDown size={12} />
                  </button>
                </th>
                <th className="py-2.5 px-3 whitespace-nowrap">SLA</th>
                <th className="py-2.5 px-3 whitespace-nowrap">رکورد اکسیر</th>
                <th className="py-2.5 px-3 whitespace-nowrap">
                  <button
                    type="button"
                    onClick={() => toggleSort('due_date')}
                    className="inline-flex items-center gap-1 hover:opacity-80"
                  >
                    سررسید
                    <ArrowUpDown size={12} />
                  </button>
                </th>
                <th className="py-2.5 px-3 whitespace-nowrap">مسئول</th>
              </tr>
            </thead>
            <tbody>
              {sortedAndTreeRows.map(({ item, depth, hasChildren }) => {
                const typeInfo = TYPE_META[item.item_type] || TYPE_META.task
                const prioInfo = PRIORITY_META[item.priority] || PRIORITY_META.medium
                const sla = getSlaBadge(item)
                const assignee = item.assignee_id ? usersById[item.assignee_id] : null
                const dept = deptsById[item.department_id]
                const wfStatuses = [...(workflowsByDept[item.department_id]?.statuses || [])].sort(
                  (a, b) => (a.position ?? 0) - (b.position ?? 0),
                )
                const isCollapsed = Boolean(collapsedIds[item.id])

                return (
                  <tr
                    key={item.id}
                    onClick={() => onSelectItem?.(item.id)}
                    className="border-b cursor-pointer transition-colors hover:bg-[var(--bg-subtle)]"
                    style={{ borderColor: 'var(--border-hairline)' }}
                  >
                    <td className="py-2.5 px-3 whitespace-nowrap">
                      <span
                        className="text-xs font-semibold tabular-nums"
                        style={{ color: 'var(--text-soft)' }}
                      >
                        {item.key}
                      </span>
                    </td>

                    <td className="py-2.5 px-3">
                      <div
                        className="flex items-center gap-1.5"
                        style={{ paddingRight: `${depth * 22}px` }}
                      >
                        {hasChildren ? (
                          <button
                            type="button"
                            onClick={(e) => toggleCollapse(item.id, e)}
                            className="p-0.5 rounded hover:bg-[var(--border-hairline)]"
                            aria-label={isCollapsed ? 'باز کردن زیرمجموعه' : 'بستن زیرمجموعه'}
                          >
                            {isCollapsed ? <ChevronLeft size={14} /> : <ChevronDown size={14} />}
                          </button>
                        ) : (
                          <span className="w-[18px] shrink-0" />
                        )}

                        <span
                          className="ops-badge shrink-0"
                          style={{ backgroundColor: typeInfo.bg, color: typeInfo.color }}
                        >
                          {typeInfo.label}
                        </span>

                        <span
                          className="font-medium truncate max-w-[320px]"
                          style={{ color: 'var(--text-ink)' }}
                        >
                          {item.title}
                        </span>
                      </div>
                    </td>

                    {!activeDeptId && (
                      <td className="py-2.5 px-3 whitespace-nowrap text-xs" style={{ color: 'var(--text-muted)' }}>
                        {dept?.name_fa || '—'}
                      </td>
                    )}

                    <td
                      className="py-2.5 px-3 whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {wfStatuses.length > 0 ? (
                        <select
                          value={item.status_id}
                          onChange={(e) => handleInlineStatusChange(item, e.target.value)}
                          className="ops-input !py-1 !px-2 !text-xs !w-auto min-w-[120px]"
                          aria-label={`وضعیت ${item.key}`}
                        >
                          {wfStatuses.map((st) => (
                            <option key={st.id} value={st.id}>
                              {st.name_fa}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className="text-xs">{item.status_name_fa || '—'}</span>
                      )}
                    </td>

                    <td className="py-2.5 px-3 whitespace-nowrap">
                      <span
                        className="ops-badge"
                        style={{ backgroundColor: prioInfo.bg, color: prioInfo.color }}
                      >
                        {prioInfo.label}
                      </span>
                    </td>

                    <td className="py-2.5 px-3 whitespace-nowrap">
                      <span
                        className="ops-badge"
                        style={{ backgroundColor: sla.bg, color: sla.color }}
                      >
                        <Clock size={10} />
                        {sla.label}
                      </span>
                    </td>

                    <td className="py-2.5 px-3 whitespace-nowrap">
                      {item.entity_title || item.entity_type ? (
                        <span
                          className="ops-badge max-w-[160px] truncate"
                          style={{
                            backgroundColor: 'var(--bg-subtle)',
                            color: 'var(--text-muted)',
                            border: '1px solid var(--border-hairline)',
                          }}
                          title={item.entity_title || item.entity_type}
                        >
                          <Database size={10} style={{ color: 'var(--accent)' }} />
                          <span className="truncate">
                            {item.entity_title || `${item.entity_type} #${item.entity_id}`}
                          </span>
                        </span>
                      ) : (
                        <span className="text-xs" style={{ color: 'var(--text-soft)' }}>
                          —
                        </span>
                      )}
                    </td>

                    <td className="py-2.5 px-3 whitespace-nowrap tabular-nums text-xs" style={{ color: 'var(--text-muted)' }}>
                      {item.due_date_jalali || item.due_date_iso
                        ? formatJalali(item.due_date_jalali || item.due_date_iso, 'short')
                        : '—'}
                    </td>

                    <td className="py-2.5 px-3 whitespace-nowrap">
                      {assignee ? (
                        <div className="flex items-center gap-1.5">
                          <span
                            className="w-5 h-5 rounded-full flex items-center justify-center text-[10px] font-bold text-white shrink-0"
                            style={{ backgroundColor: assignee.avatar_color || 'var(--accent)' }}
                          >
                            {assignee.full_name?.slice(0, 1) || '؟'}
                          </span>
                          <span className="text-xs" style={{ color: 'var(--text-ink)' }}>
                            {assignee.full_name}
                          </span>
                        </div>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-xs" style={{ color: 'var(--text-soft)' }}>
                          <User size={12} />
                          تخصیص‌نیافته
                        </span>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </div>

      {/* Required Comment Modal */}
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
            <textarea
              rows={3}
              value={commentText}
              onChange={(e) => setCommentText(e.target.value)}
              placeholder="توضیح الزامی را وارد کنید..."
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
                ثبت و تغییر وضعیت
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
