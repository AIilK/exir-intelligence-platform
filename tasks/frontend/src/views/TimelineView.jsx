import React, { useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, GanttChart, Plus } from 'lucide-react'
import {
  JALALI_WEEKDAYS_SHORT,
  addDaysJalali,
  diffDaysJalali,
  formatJalali,
  isoToJalali,
  jalaliWeekday,
  parseJalali,
  todayJalali,
  toPersianDigits,
} from '../jalali.js'

const PRIORITY_COLORS = {
  critical: 'var(--danger)',
  high: 'var(--warn)',
  medium: 'var(--accent)',
  low: 'var(--info)',
}

function resolveJalaliDate(jalaliVal, isoVal) {
  if (jalaliVal && parseJalali(jalaliVal)) return jalaliVal
  if (isoVal) {
    const conv = isoToJalali(isoVal)
    if (conv) return conv
  }
  return ''
}

export default function TimelineView({
  items = [],
  departments = [],
  users = [],
  onSelectItem,
  onOpenQuickCreate,
}) {
  const today = useMemo(() => todayJalali(), [])
  const [windowDays, setWindowDays] = useState(21) // 21 or 30
  const [windowStart, setWindowStart] = useState(() => addDaysJalali(today.str, -5))
  const [filterDept, setFilterDept] = useState('')

  const usersById = useMemo(() => {
    const map = {}
    users.forEach((u) => {
      map[u.id] = u
    })
    return map
  }, [users])

  const days = useMemo(() => {
    const arr = []
    for (let i = 0; i < windowDays; i += 1) {
      const dateStr = addDaysJalali(windowStart, i)
      const p = parseJalali(dateStr)
      const wd = p ? jalaliWeekday(p.jy, p.jm, p.jd) : 0
      arr.push({
        index: i,
        dateStr,
        dayNum: p ? p.jd : '',
        weekdayShort: JALALI_WEEKDAYS_SHORT[wd],
        isFriday: wd === 6,
        isToday: dateStr === today.str,
      })
    }
    return arr
  }, [windowStart, windowDays, today])

  const todayIndex = useMemo(() => {
    const diff = diffDaysJalali(windowStart, today.str)
    if (diff < 0 || diff >= windowDays) return -1
    return diff
  }, [windowStart, windowDays, today])

  const groupedRows = useMemo(() => {
    const filtered = items.filter((item) => {
      if (filterDept && Number(item.department_id) !== Number(filterDept)) return false
      return true
    })

    const byId = new Map(filtered.map((i) => [i.id, i]))
    const childrenMap = new Map()
    const roots = []

    filtered.forEach((item) => {
      if (item.parent_id && byId.has(item.parent_id)) {
        if (!childrenMap.has(item.parent_id)) childrenMap.set(item.parent_id, [])
        childrenMap.get(item.parent_id).push(item)
      } else {
        roots.push(item)
      }
    })

    const rows = []
    function pushNode(item, depth) {
      const startStr = resolveJalaliDate(item.start_date_jalali, item.start_date_iso)
      const dueStr = resolveJalaliDate(item.due_date_jalali, item.due_date_iso)
      const createdStr = resolveJalaliDate('', item.created_at)

      let effectiveStart = startStr
      let effectiveEnd = dueStr
      const isMilestone = Boolean(!startStr && dueStr)
      if (isMilestone) {
        effectiveStart = addDaysJalali(dueStr, -1)
        effectiveEnd = dueStr
      } else if (startStr && !dueStr) {
        effectiveEnd = addDaysJalali(startStr, 3)
      } else if (!startStr && !dueStr) {
        effectiveStart = createdStr || today.str
        effectiveEnd = addDaysJalali(effectiveStart, 2)
      }

      rows.push({
        item,
        depth,
        effectiveStart,
        effectiveEnd,
        isMilestone,
      })

      const children = childrenMap.get(item.id) || []
      children.forEach((c) => pushNode(c, depth + 1))
    }

    roots.forEach((r) => pushNode(r, 0))
    return rows
  }, [items, filterDept, today])

  return (
    <div className="flex flex-col h-full gap-3">
      {/* Toolbar */}
      <div className="ops-card p-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setWindowStart((s) => addDaysJalali(s, -7))}
            className="ops-btn ops-btn-secondary p-2"
            title="هفته قبل"
            aria-label="هفته قبل"
          >
            <ChevronRight size={16} />
          </button>

          <button
            type="button"
            onClick={() => setWindowStart(addDaysJalali(today.str, -5))}
            className="ops-btn ops-btn-ghost text-xs"
          >
            امروز
          </button>

          <button
            type="button"
            onClick={() => setWindowStart((s) => addDaysJalali(s, 7))}
            className="ops-btn ops-btn-secondary p-2"
            title="هفته بعد"
            aria-label="هفته بعد"
          >
            <ChevronLeft size={16} />
          </button>

          <div className="flex items-center gap-1.5 mr-2">
            <GanttChart size={16} style={{ color: 'var(--accent)' }} />
            <span className="text-xs font-bold tabular-nums" style={{ color: 'var(--text-ink)' }}>
              {formatJalali(windowStart, 'monthDay')} تا{' '}
              {formatJalali(addDaysJalali(windowStart, windowDays - 1), 'monthDay')}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <div
            className="inline-flex rounded-lg p-0.5"
            style={{ backgroundColor: 'var(--bg-subtle)', border: '1px solid var(--border-hairline)' }}
          >
            {[21, 30].map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => setWindowDays(w)}
                className="px-2.5 py-1 rounded-md text-xs font-medium transition-colors"
                style={{
                  backgroundColor: windowDays === w ? 'var(--bg-surface)' : 'transparent',
                  color: windowDays === w ? 'var(--text-ink)' : 'var(--text-muted)',
                  boxShadow: windowDays === w ? 'var(--shadow-xs)' : 'none',
                }}
              >
                {toPersianDigits(w)} روزه
              </button>
            ))}
          </div>

          <select
            value={filterDept}
            onChange={(e) => setFilterDept(e.target.value)}
            className="ops-input !w-auto min-w-[140px]"
            aria-label="فیلتر دپارتمان"
          >
            <option value="">همه دپارتمان‌ها</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name_fa}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() =>
              onOpenQuickCreate?.({
                department_id: filterDept ? Number(filterDept) : departments[0]?.id,
              })
            }
            className="ops-btn ops-btn-primary text-xs"
          >
            <Plus size={14} />
            کار جدید
          </button>
        </div>
      </div>

      {/* Gantt Grid */}
      <div className="ops-card flex-1 overflow-auto relative">
        {groupedRows.length === 0 ? (
          <div className="p-12 text-center space-y-2">
            <p className="text-sm font-medium" style={{ color: 'var(--text-ink)' }}>
              موردی برای نمایش در خط زمانی وجود ندارد
            </p>
            <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
              تسک‌های دارای تاریخ شروع یا سررسید در این بازه نمایش داده می‌شوند.
            </p>
          </div>
        ) : (
          <div className="min-w-[920px]">
            {/* Header Row */}
            <div
              className="grid sticky top-0 z-20 border-b"
              style={{
                gridTemplateColumns: `280px repeat(${windowDays}, minmax(26px, 1fr))`,
                backgroundColor: 'var(--bg-subtle)',
                borderColor: 'var(--border-hairline)',
              }}
            >
              <div
                className="px-3 py-2 text-xs font-bold border-l flex items-center"
                style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-muted)' }}
              >
                کد / عنوان کار
              </div>
              {days.map((d) => (
                <div
                  key={d.dateStr}
                  className="py-1.5 text-center border-l flex flex-col items-center justify-center"
                  style={{
                    borderColor: 'var(--border-hairline)',
                    backgroundColor: d.isToday ? 'var(--accent-soft)' : 'transparent',
                    color: d.isToday
                      ? 'var(--accent)'
                      : d.isFriday
                        ? 'var(--danger)'
                        : 'var(--text-muted)',
                  }}
                >
                  <span className="text-[10px]">{d.weekdayShort}</span>
                  <span className="text-[11px] font-bold tabular-nums">
                    {toPersianDigits(d.dayNum)}
                  </span>
                </div>
              ))}
            </div>

            {/* Data Rows */}
            <div className="relative">
              {groupedRows.map(({ item, depth, effectiveStart, effectiveEnd, isMilestone }) => {
                const startOffset = diffDaysJalali(windowStart, effectiveStart)
                const endOffset = diffDaysJalali(windowStart, effectiveEnd)
                const clampedStart = Math.max(0, startOffset)
                const clampedEnd = Math.min(windowDays - 1, Math.max(startOffset, endOffset))
                const isVisible = clampedEnd >= 0 && clampedStart < windowDays && endOffset >= 0 && startOffset < windowDays

                const barColor =
                  item.sla_status === 'breached'
                    ? 'var(--danger)'
                    : PRIORITY_COLORS[item.priority] || 'var(--accent)'
                const assignee = item.assignee_id ? usersById[item.assignee_id] : null

                return (
                  <div
                    key={item.id}
                    onClick={() => onSelectItem?.(item.id)}
                    className="grid border-b cursor-pointer hover:bg-[var(--bg-subtle)] transition-colors"
                    style={{
                      gridTemplateColumns: `280px repeat(${windowDays}, minmax(26px, 1fr))`,
                      borderColor: 'var(--border-hairline)',
                    }}
                  >
                    {/* Left Label Cell */}
                    <div
                      className="px-3 py-2 border-l flex items-center gap-2 min-w-0"
                      style={{
                        borderColor: 'var(--border-hairline)',
                        paddingRight: `${12 + depth * 16}px`,
                      }}
                    >
                      <span
                        className="text-[11px] font-bold tabular-nums shrink-0"
                        style={{ color: 'var(--text-soft)' }}
                      >
                        {item.key}
                      </span>
                      <span
                        className="text-xs font-medium truncate"
                        style={{ color: 'var(--text-ink)' }}
                        title={item.title}
                      >
                        {item.title}
                      </span>
                    </div>

                    {/* Timeline Cells + Bar */}
                    <div
                      className="relative grid items-center"
                      style={{
                        gridColumn: `2 / span ${windowDays}`,
                        gridTemplateColumns: `repeat(${windowDays}, minmax(26px, 1fr))`,
                      }}
                    >
                      {days.map((d) => (
                        <div
                          key={d.dateStr}
                          className="h-9 border-l"
                          style={{
                            borderColor: 'var(--border-hairline)',
                            backgroundColor: d.isToday
                              ? 'var(--accent-soft)'
                              : d.isFriday
                                ? 'rgba(190, 18, 60, 0.03)'
                                : 'transparent',
                          }}
                        />
                      ))}

                      {todayIndex >= 0 && (
                        <div
                          className="absolute top-0 bottom-0 w-[2px] pointer-events-none z-10"
                          style={{
                            right: `${((todayIndex + 0.5) / windowDays) * 100}%`,
                            backgroundColor: 'var(--accent)',
                            opacity: 0.6,
                          }}
                        />
                      )}

                      {isVisible && (
                        <div
                          className="absolute h-5 rounded-md px-2 flex items-center justify-between gap-1 text-[10px] font-semibold text-white shadow-xs z-10 overflow-hidden"
                          style={{
                            right: `${(clampedStart / windowDays) * 100}%`,
                            width: `${Math.max(
                              ((clampedEnd - clampedStart + 1) / windowDays) * 100,
                              3.2,
                            )}%`,
                            backgroundColor: barColor,
                            borderLeft: isMilestone ? '3px solid rgba(255,255,255,0.85)' : undefined,
                          }}
                          title={
                            isMilestone
                              ? `${item.title} — سررسید: ${formatJalali(effectiveEnd, 'short')}`
                              : `${item.title} (${formatJalali(effectiveStart, 'short')} تا ${formatJalali(effectiveEnd, 'short')})`
                          }
                        >
                          <span className="truncate">{item.title}</span>
                          {assignee && (
                            <span className="opacity-85 shrink-0 hidden sm:inline">
                              {assignee.full_name?.split(' ')[0]}
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
