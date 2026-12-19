import React, { useState, useRef, useEffect } from 'react'
import { Calendar, ChevronLeft, ChevronRight, X } from 'lucide-react'
import {
  JALALI_MONTHS,
  JALALI_WEEKDAYS_SHORT,
  formatJalaliParts,
  jalaliMonthDays,
  jalaliWeekday,
  parseJalali,
  todayJalali,
  toPersianDigits,
} from '../jalali'

export default function JalaliDatePicker({
  value = '',
  onChange,
  placeholder = 'انتخاب تاریخ شمسی',
  className = '',
  disabled = false,
}) {
  const today = todayJalali()
  const parsed = parseJalali(value)
  const [open, setOpen] = useState(false)
  const [viewYear, setViewYear] = useState(parsed?.jy || today.jy)
  const [viewMonth, setViewMonth] = useState(parsed?.jm || today.jm)
  const wrapRef = useRef(null)

  useEffect(() => {
    if (parsed) {
      setViewYear(parsed.jy)
      setViewMonth(parsed.jm)
    }
  }, [value])

  useEffect(() => {
    function handleOutside(e) {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) {
        setOpen(false)
      }
    }
    if (open) document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [open])

  const daysInMonth = jalaliMonthDays(viewYear, viewMonth)
  const firstWeekday = jalaliWeekday(viewYear, viewMonth, 1) // 0=Sat..6=Fri
  const cells = []
  for (let i = 0; i < firstWeekday; i += 1) cells.push(null)
  for (let d = 1; d <= daysInMonth; d += 1) cells.push(d)

  function prevMonth() {
    if (viewMonth === 1) {
      setViewMonth(12)
      setViewYear((y) => y - 1)
    } else {
      setViewMonth((m) => m - 1)
    }
  }

  function nextMonth() {
    if (viewMonth === 12) {
      setViewMonth(1)
      setViewYear((y) => y + 1)
    } else {
      setViewMonth((m) => m + 1)
    }
  }

  function selectDay(day) {
    const str = formatJalaliParts(viewYear, viewMonth, day)
    onChange?.(str)
    setOpen(false)
  }

  return (
    <div ref={wrapRef} className={`relative ${className}`}>
      <div className="relative flex items-center">
        <input
          type="text"
          disabled={disabled}
          value={value ? toPersianDigits(value) : ''}
          onFocus={() => !disabled && setOpen(true)}
          onChange={(e) => onChange?.(e.target.value)}
          placeholder={placeholder}
          className="ops-input tabular-nums pl-8 pr-3 text-right"
          dir="ltr"
        />
        <button
          type="button"
          disabled={disabled}
          onClick={() => !disabled && setOpen((v) => !v)}
          className="absolute left-2 text-[var(--text-soft)] hover:text-[var(--text-ink)]"
          title="تقویم شمسی"
        >
          <Calendar className="w-4 h-4" />
        </button>
        {value && !disabled && (
          <button
            type="button"
            onClick={() => onChange?.('')}
            className="absolute left-7 text-[var(--text-soft)] hover:text-[var(--danger)]"
            title="پاک کردن"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      {open && (
        <div
          className="absolute z-50 mt-1.5 w-68 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3 shadow-[var(--shadow-md)] right-0"
          dir="rtl"
        >
          <div className="flex items-center justify-between mb-2">
            <button
              type="button"
              onClick={prevMonth}
              className="ops-btn ops-btn-ghost !p-1"
              title="ماه قبل"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
            <div className="text-xs font-bold text-[var(--text-ink)] tabular-nums">
              {JALALI_MONTHS[viewMonth - 1]} {toPersianDigits(viewYear)}
            </div>
            <button
              type="button"
              onClick={nextMonth}
              className="ops-btn ops-btn-ghost !p-1"
              title="ماه بعد"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
          </div>

          <div className="grid grid-cols-7 gap-1 text-center mb-1">
            {JALALI_WEEKDAYS_SHORT.map((wd) => (
              <div key={wd} className="text-[11px] font-semibold text-[var(--text-soft)] py-1">
                {wd}
              </div>
            ))}
          </div>

          <div className="grid grid-cols-7 gap-1 text-center">
            {cells.map((day, idx) => {
              if (!day) return <div key={`empty-${idx}`} />
              const isSelected =
                parsed &&
                parsed.jy === viewYear &&
                parsed.jm === viewMonth &&
                parsed.jd === day
              const isToday =
                today.jy === viewYear &&
                today.jm === viewMonth &&
                today.jd === day
              return (
                <button
                  key={day}
                  type="button"
                  onClick={() => selectDay(day)}
                  className={`h-8 w-8 mx-auto rounded-lg text-xs tabular-nums transition-colors ${
                    isSelected
                      ? 'bg-[var(--accent)] text-[var(--accent-ink)] font-bold'
                      : isToday
                        ? 'border border-[var(--accent)] text-[var(--accent)] font-bold hover:bg-[var(--accent-soft)]'
                        : 'text-[var(--text-ink)] hover:bg-[var(--bg-subtle)]'
                  }`}
                >
                  {toPersianDigits(day)}
                </button>
              )
            })}
          </div>

          <div className="mt-2 pt-2 border-t border-[var(--border-hairline)] flex items-center justify-between">
            <button
              type="button"
              onClick={() => {
                setViewYear(today.jy)
                setViewMonth(today.jm)
                onChange?.(today.str)
                setOpen(false)
              }}
              className="text-xs font-semibold text-[var(--accent)] hover:underline"
            >
              امروز ({toPersianDigits(today.str)})
            </button>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="text-xs text-[var(--text-muted)] hover:text-[var(--text-ink)]"
            >
              بستن
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
