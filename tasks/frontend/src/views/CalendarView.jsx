import React, { useMemo, useState } from 'react'
import { Calendar as CalendarIcon, ChevronLeft, ChevronRight, Plus, Repeat } from 'lucide-react'
import {
  JALALI_MONTHS,
  JALALI_WEEKDAYS,
  formatJalaliParts,
  isoToJalali,
  jalaliMonthDays,
  jalaliWeekday,
  parseJalali,
  todayJalali,
  toPersianDigits,
} from '../jalali.js'

const PRIORITY_COLORS = {
  critical: { dot: 'var(--danger)', bg: 'var(--danger-soft)', text: 'var(--danger)' },
  high: { dot: 'var(--warn)', bg: 'var(--warn-soft)', text: 'var(--warn)' },
  medium: { dot: 'var(--info)', bg: 'var(--info-soft)', text: 'var(--info)' },
  low: { dot: 'var(--text-soft)', bg: 'var(--bg-subtle)', text: 'var(--text-muted)' },
}

export default function CalendarView({
  items = [],
  departments = [],
  recurringTemplates = [],
  onSelectItem,
  onOpenQuickCreate,
  onToast,
}) {
  const today = useMemo(() => todayJalali(), [])
  const [viewYear, setViewYear] = useState(today.jy)
  const [viewMonth, setViewMonth] = useState(today.jm)
  const [filterDept, setFilterDept] = useState('')

  function prevMonth() {
    if (viewMonth === 1) {
      setViewYear((y) => y - 1)
      setViewMonth(12)
    } else {
      setViewMonth((m) => m - 1)
    }
  }

  function nextMonth() {
    if (viewMonth === 12) {
      setViewYear((y) => y + 1)
      setViewMonth(1)
    } else {
      setViewMonth((m) => m + 1)
    }
  }

  function goToday() {
    setViewYear(today.jy)
    setViewMonth(today.jm)
  }

  const calendarCells = useMemo(() => {
    const daysInMonth = jalaliMonthDays(viewYear, viewMonth)
    const startWeekday = jalaliWeekday(viewYear, viewMonth, 1) // 0=شنبه .. 6=جمعه
    const cells = []

    for (let i = 0; i < startWeekday; i += 1) {
      cells.push({ empty: true, key: `empty-start-${i}` })
    }

    for (let day = 1; day <= daysInMonth; day += 1) {
      const dateStr = formatJalaliParts(viewYear, viewMonth, day)
      cells.push({
        empty: false,
        day,
        dateStr,
        isToday: viewYear === today.jy && viewMonth === today.jm && day === today.jd,
        isFriday: (startWeekday + day - 1) % 7 === 6,
      })
    }

    while (cells.length % 7 !== 0) {
      cells.push({ empty: true, key: `empty-end-${cells.length}` })
    }
    return cells
  }, [viewYear, viewMonth, today])

  const itemsByDate = useMemo(() => {
    const map = {}
    items.forEach((item) => {
      if (filterDept && Number(item.department_id) !== Number(filterDept)) return
      const raw = item.due_date_jalali || (item.due_date_iso ? isoToJalali(item.due_date_iso) : '')
      const parsed = parseJalali(raw)
      if (!parsed) return
      const norm = formatJalaliParts(parsed.jy, parsed.jm, parsed.jd)
      if (!map[norm]) map[norm] = []
      map[norm].push(item)
    })
    return map
  }, [items, filterDept])

  const recurringByDay = useMemo(() => {
    const map = {}
    recurringTemplates.forEach((tpl) => {
      if (!tpl.is_active) return
      if (filterDept && Number(tpl.department_id) !== Number(filterDept)) return
      if (tpl.cadence === 'monthly_jalali' && tpl.day_of_month) {
        const dStr = formatJalaliParts(
          viewYear,
          viewMonth,
          Math.min(Number(tpl.day_of_month), jalaliMonthDays(viewYear, viewMonth)),
        )
        if (!map[dStr]) map[dStr] = []
        map[dStr].push(tpl)
      } else if (tpl.next_run_jalali) {
        const p = parseJalali(tpl.next_run_jalali)
        if (p && p.jy === viewYear && p.jm === viewMonth) {
          const dStr = formatJalaliParts(p.jy, p.jm, p.jd)
          if (!map[dStr]) map[dStr] = []
          map[dStr].push(tpl)
        }
      }
    })
    return map
  }, [recurringTemplates, viewYear, viewMonth, filterDept])

  return (
    <div className="flex flex-col h-full gap-3">
      {/* Header / Navigation */}
      <div className="ops-card p-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={prevMonth}
            className="ops-btn ops-btn-secondary p-2"
            aria-label="ماه قبل"
            title="ماه قبل"
          >
            <ChevronRight size={16} />
          </button>

          <div className="flex items-center gap-2 min-w-[160px] justify-center">
            <CalendarIcon size={16} style={{ color: 'var(--accent)' }} />
            <h2 className="text-sm font-bold tabular-nums" style={{ color: 'var(--text-ink)' }}>
              {JALALI_MONTHS[viewMonth - 1]} {toPersianDigits(viewYear)}
            </h2>
          </div>

          <button
            type="button"
            onClick={nextMonth}
            className="ops-btn ops-btn-secondary p-2"
            aria-label="ماه بعد"
            title="ماه بعد"
          >
            <ChevronLeft size={16} />
          </button>

          <button type="button" onClick={goToday} className="ops-btn ops-btn-ghost text-xs">
            امروز
          </button>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={filterDept}
            onChange={(e) => setFilterDept(e.target.value)}
            className="ops-input !w-auto min-w-[150px]"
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
                due_date_jalali: today.str,
                department_id: filterDept ? Number(filterDept) : departments[0]?.id,
              })
            }
            className="ops-btn ops-btn-primary text-xs"
          >
            <Plus size={14} />
            تسک جدید
          </button>
        </div>
      </div>

      {/* Calendar Grid */}
      <div className="ops-card flex-1 flex flex-col overflow-hidden min-h-[520px]">
        {/* Weekday Headers */}
        <div
          className="grid grid-cols-7 border-b"
          style={{
            backgroundColor: 'var(--bg-subtle)',
            borderColor: 'var(--border-hairline)',
          }}
        >
          {JALALI_WEEKDAYS.map((wd, idx) => (
            <div
              key={wd}
              className="py-2 px-2 text-center text-xs font-bold"
              style={{ color: idx === 6 ? 'var(--danger)' : 'var(--text-muted)' }}
            >
              {wd}
            </div>
          ))}
        </div>

        {/* Day Cells */}
        <div className="grid grid-cols-7 flex-1 auto-rows-fr">
          {calendarCells.map((cell) => {
            if (cell.empty) {
              return (
                <div
                  key={cell.key}
                  className="border-b border-l p-1.5"
                  style={{
                    borderColor: 'var(--border-hairline)',
                    backgroundColor: 'var(--bg-canvas)',
                  }}
                />
              )
            }

            const dayItems = itemsByDate[cell.dateStr] || []
            const dayRecurring = recurringByDay[cell.dateStr] || []

            return (
              <div
                key={cell.dateStr}
                onClick={() =>
                  onOpenQuickCreate?.({
                    due_date_jalali: cell.dateStr,
                    department_id: filterDept ? Number(filterDept) : departments[0]?.id,
                  })
                }
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    onOpenQuickCreate?.({
                      due_date_jalali: cell.dateStr,
                      department_id: filterDept ? Number(filterDept) : departments[0]?.id,
                    })
                  }
                }}
                className="group border-b border-l p-1.5 flex flex-col gap-1 min-h-[96px] cursor-pointer transition-colors hover:bg-[var(--bg-subtle)] text-right overflow-hidden"
                style={{
                  borderColor: 'var(--border-hairline)',
                  backgroundColor: cell.isToday ? 'var(--accent-soft)' : 'var(--bg-surface)',
                }}
              >
                <div className="flex items-center justify-between">
                  <span
                    className="w-6 h-6 rounded-full inline-flex items-center justify-center text-xs font-bold tabular-nums"
                    style={{
                      backgroundColor: cell.isToday ? 'var(--accent)' : 'transparent',
                      color: cell.isToday
                        ? 'var(--accent-ink)'
                        : cell.isFriday
                          ? 'var(--danger)'
                          : 'var(--text-ink)',
                    }}
                  >
                    {toPersianDigits(cell.day)}
                  </span>

                  <span
                    className="opacity-0 group-hover:opacity-100 transition-opacity text-[10px] inline-flex items-center gap-0.5"
                    style={{ color: 'var(--accent)' }}
                  >
                    <Plus size={11} />
                  </span>
                </div>

                <div className="space-y-1 overflow-hidden">
                  {dayItems.slice(0, 3).map((item) => {
                    const p = PRIORITY_COLORS[item.priority] || PRIORITY_COLORS.medium
                    const isBreached = item.sla_status === 'breached'
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          onSelectItem?.(item.id)
                        }}
                        className="w-full text-right px-1.5 py-0.5 rounded text-[11px] font-medium flex items-center gap-1 truncate hover:opacity-85 transition-opacity"
                        style={{
                          backgroundColor: isBreached ? 'var(--danger-soft)' : p.bg,
                          color: isBreached ? 'var(--danger)' : p.text,
                          borderRight: `2.5px solid ${isBreached ? 'var(--danger)' : p.dot}`,
                        }}
                        title={`${item.key}: ${item.title}`}
                      >
                        <span className="tabular-nums font-bold shrink-0">{item.key}</span>
                        <span className="truncate">{item.title}</span>
                      </button>
                    )
                  })}

                  {dayItems.length > 3 && (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        onSelectItem?.(dayItems[3].id)
                      }}
                      className="w-full text-right px-1.5 py-0.5 rounded text-[10px] font-semibold tabular-nums"
                      style={{
                        backgroundColor: 'var(--bg-subtle)',
                        color: 'var(--accent)',
                      }}
                      title={dayItems
                        .slice(3)
                        .map((i) => `${i.key}: ${i.title}`)
                        .join('\n')}
                    >
                      +{toPersianDigits(dayItems.length - 3)} مورد دیگر
                    </button>
                  )}

                  {dayItems.length < 3 &&
                    dayRecurring.slice(0, 3 - dayItems.length).map((tpl) => (
                      <button
                        key={`rec-${tpl.id}`}
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          onToast?.(`الگوی تکرارشونده: ${tpl.title}`, 'info')
                        }}
                        className="w-full text-right px-1.5 py-0.5 rounded text-[11px] font-medium flex items-center gap-1 truncate"
                        style={{
                          backgroundColor: 'var(--bg-subtle)',
                          color: 'var(--text-muted)',
                          border: '1px dashed var(--border-strong)',
                        }}
                        title={`الگوی تکرارشونده: ${tpl.title}`}
                      >
                        <Repeat size={10} className="shrink-0" style={{ color: 'var(--accent)' }} />
                        <span className="truncate">{tpl.title}</span>
                      </button>
                    ))}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
