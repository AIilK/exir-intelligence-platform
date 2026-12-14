import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  JALALI_MONTHS,
  isoToJalali,
  isoToJalaliParts,
  jalaliMonthLength,
  jalaliPartsToIso,
  jalaliToIso,
  jalaliWeekday,
  toFaDigits,
  todayIso,
  todayJalali,
} from '../jalali'

const WEEKDAYS = ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج']

export default function JalaliDateInput({
  value = '',
  onChange,
  placeholder = '۱۴۰۵/۰۹/۱۶',
  allowClear = true,
  required = false,
}) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState(() => (value ? toFaDigits(isoToJalali(value)) : ''))
  const [todayY, todayM, todayD] = useMemo(() => todayJalali(), [])

  const selectedParts = useMemo(() => isoToJalaliParts(value), [value])
  const [viewYear, setViewYear] = useState(() => selectedParts?.[0] || todayY)
  const [viewMonth, setViewMonth] = useState(() => selectedParts?.[1] || todayM)
  const wrapRef = useRef(null)

  useEffect(() => {
    setText(value ? toFaDigits(isoToJalali(value)) : '')
    if (selectedParts) {
      setViewYear(selectedParts[0])
      setViewMonth(selectedParts[1])
    }
  }, [value, selectedParts])

  useEffect(() => {
    if (!open) return undefined
    const onDocDown = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) {
        setOpen(false)
      }
    }
    const onKey = (e) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDocDown)
    window.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDocDown)
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  const commitText = () => {
    const trimmed = text.trim()
    if (!trimmed) {
      if (allowClear) {
        onChange?.('')
      } else {
        setText(value ? toFaDigits(isoToJalali(value)) : '')
      }
      return
    }
    const iso = jalaliToIso(trimmed)
    if (iso) {
      onChange?.(iso)
      setText(toFaDigits(isoToJalali(iso)))
    } else {
      setText(value ? toFaDigits(isoToJalali(value)) : '')
    }
  }

  const pickDay = (jy, jm, jd) => {
    const iso = jalaliPartsToIso(jy, jm, jd)
    onChange?.(iso)
    setOpen(false)
  }

  const stepMonth = (delta) => {
    let m = viewMonth + delta
    let y = viewYear
    if (m < 1) {
      m = 12
      y -= 1
    } else if (m > 12) {
      m = 1
      y += 1
    }
    setViewYear(y)
    setViewMonth(m)
  }

  const cells = useMemo(() => {
    const offset = jalaliWeekday(viewYear, viewMonth, 1)
    const len = jalaliMonthLength(viewYear, viewMonth)
    const out = []
    for (let i = 0; i < offset; i++) out.push(null)
    for (let d = 1; d <= len; d++) out.push(d)
    return out
  }, [viewYear, viewMonth])

  const yearOptions = useMemo(() => {
    const minY = Math.min(todayY - 4, viewYear - 1, 1400)
    const maxY = Math.max(todayY + 3, viewYear + 1)
    const list = []
    for (let y = minY; y <= maxY; y++) list.push(y)
    return list
  }, [todayY, viewYear])

  return (
    <div className="relative" ref={wrapRef}>
      <div className="flex items-center gap-1 rounded-xl border border-[#294453] bg-[#081622] px-2.5 py-1.5 focus-within:border-teal-400">
        <input
          type="text"
          dir="ltr"
          required={required}
          value={text}
          placeholder={placeholder}
          onFocus={() => setOpen(true)}
          onChange={(e) => setText(e.target.value)}
          onBlur={commitText}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              commitText()
              setOpen(false)
            }
          }}
          className="flex-1 min-w-0 bg-transparent px-1 py-0.5 text-sm text-[#eef6f7] text-left focus:outline-none num-fa"
        />
        {allowClear && value && (
          <button
            type="button"
            title="پاک کردن تاریخ"
            onClick={() => {
              onChange?.('')
              setOpen(false)
            }}
            className="px-1.5 py-0.5 text-xs text-[#93acb6] hover:text-red-300 cursor-pointer"
          >
            ✕
          </button>
        )}
        <button
          type="button"
          title="انتخاب از تقویم شمسی"
          onClick={() => setOpen((o) => !o)}
          className="px-1.5 py-0.5 text-sm text-teal-300 hover:text-teal-200 cursor-pointer"
        >
          📅
        </button>
      </div>

      {open && (
        <div
          role="dialog"
          aria-label="تقویم شمسی"
          className="absolute z-50 right-0 mt-1.5 w-72 rounded-2xl border border-[#294453] bg-[#0b1925] p-3.5 shadow-2xl"
        >
          {/* Header */}
          <div className="flex items-center justify-between gap-1.5 mb-3">
            <button
              type="button"
              onClick={() => stepMonth(-1)}
              title="ماه قبل"
              className="rounded-lg border border-[#294453] bg-[#0d1d2a] hover:bg-[#162d3d] px-2.5 py-1 text-sm text-[#eef6f7] cursor-pointer"
            >
              ‹
            </button>
            <select
              value={viewMonth}
              onChange={(e) => setViewMonth(Number(e.target.value))}
              aria-label="ماه"
              className="flex-1 rounded-lg border border-[#294453] bg-[#0d1d2a] px-2 py-1 text-xs text-[#eef6f7]"
            >
              {JALALI_MONTHS.map((mName, idx) => (
                <option key={mName} value={idx + 1}>
                  {mName}
                </option>
              ))}
            </select>
            <select
              value={viewYear}
              onChange={(e) => setViewYear(Number(e.target.value))}
              aria-label="سال"
              className="rounded-lg border border-[#294453] bg-[#0d1d2a] px-2 py-1 text-xs text-[#eef6f7] num-fa"
            >
              {yearOptions.map((y) => (
                <option key={y} value={y}>
                  {toFaDigits(y)}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => stepMonth(1)}
              title="ماه بعد"
              className="rounded-lg border border-[#294453] bg-[#0d1d2a] hover:bg-[#162d3d] px-2.5 py-1 text-sm text-[#eef6f7] cursor-pointer"
            >
              ›
            </button>
          </div>

          {/* Weekdays */}
          <div className="grid grid-cols-7 gap-1 text-center text-[11px] text-[#93acb6] mb-1.5">
            {WEEKDAYS.map((w) => (
              <div key={w} className="py-1 font-semibold">
                {w}
              </div>
            ))}
          </div>

          {/* Days grid */}
          <div className="grid grid-cols-7 gap-1 text-center text-xs">
            {cells.map((d, idx) => {
              if (!d) return <div key={`empty-${idx}`} />
              const isSelected =
                selectedParts &&
                selectedParts[0] === viewYear &&
                selectedParts[1] === viewMonth &&
                selectedParts[2] === d
              const isToday = todayY === viewYear && todayM === viewMonth && todayD === d
              return (
                <button
                  key={d}
                  type="button"
                  onClick={() => pickDay(viewYear, viewMonth, d)}
                  className={`py-1.5 rounded-lg transition cursor-pointer num-fa ${
                    isSelected
                      ? 'bg-teal-400 text-[#052023] font-bold'
                      : isToday
                      ? 'border border-teal-400/70 text-teal-300 font-semibold hover:bg-teal-500/20'
                      : 'text-[#eef6f7] hover:bg-[#162d3d]'
                  }`}
                >
                  {toFaDigits(d)}
                </button>
              )
            })}
          </div>

          {/* Footer */}
          <div className="flex items-center justify-between gap-2 mt-3 pt-2.5 border-t border-[#1f3a4a] text-xs">
            <button
              type="button"
              onClick={() => {
                onChange?.(todayIso())
                setViewYear(todayY)
                setViewMonth(todayM)
                setOpen(false)
              }}
              className="rounded-lg border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-3 py-1 text-teal-200 cursor-pointer"
            >
              امروز
            </button>
            {allowClear && (
              <button
                type="button"
                onClick={() => {
                  onChange?.('')
                  setOpen(false)
                }}
                className="rounded-lg border border-[#294453] px-3 py-1 text-[#93acb6] hover:text-red-300 cursor-pointer"
              >
                پاک کردن
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
