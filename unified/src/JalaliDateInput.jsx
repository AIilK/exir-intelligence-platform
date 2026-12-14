import { useEffect, useMemo, useRef, useState } from 'react'
import { JMONTHS, faDigits } from './data.js'
import {
  isoToJalali,
  isoToJalaliParts,
  jalaliMonthLength,
  jalaliPartsToIso,
  jalaliToIso,
  jalaliWeekday,
  todayJalali,
} from './jalali.js'

const WEEKDAYS = ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج']

export default function JalaliDateInput({
  value = '',
  onChange,
  label = '',
  placeholder = '۱۴۰۵/۰۱/۰۱',
  allowClear = false,
  title = '',
}) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState(() => (value ? faDigits(isoToJalali(value)) : ''))
  const [todayY, todayM, todayD] = useMemo(() => todayJalali(), [])

  const selectedParts = useMemo(() => isoToJalaliParts(value), [value])
  const [viewYear, setViewYear] = useState(() => selectedParts?.[0] || todayY)
  const [viewMonth, setViewMonth] = useState(() => selectedParts?.[1] || todayM)
  const wrapRef = useRef(null)

  useEffect(() => {
    setText(value ? faDigits(isoToJalali(value)) : '')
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
        setText(value ? faDigits(isoToJalali(value)) : '')
      }
      return
    }
    const iso = jalaliToIso(trimmed)
    if (iso) {
      onChange?.(iso)
      setText(faDigits(isoToJalali(iso)))
    } else {
      setText(value ? faDigits(isoToJalali(value)) : '')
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
    const maxY = Math.max(todayY + 2, viewYear + 1)
    const list = []
    for (let y = minY; y <= maxY; y++) list.push(y)
    return list
  }, [todayY, viewYear])

  return (
    <div className="u-jdate" ref={wrapRef} title={title}>
      {label && <span className="u-jdate-lbl">{label}</span>}
      <input
        type="text"
        dir="ltr"
        className="u-jdate-inp"
        placeholder={placeholder}
        value={text}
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
      />
      {allowClear && value && (
        <button
          type="button"
          className="u-jdate-btn"
          title="پاک کردن تاریخ"
          onClick={() => {
            onChange?.('')
            setOpen(false)
          }}
        >
          ×
        </button>
      )}
      <button
        type="button"
        className="u-jdate-btn"
        title="انتخاب از تقویم شمسی"
        onClick={() => setOpen((o) => !o)}
      >
        📅
      </button>

      {open && (
        <div className="u-jdate-pop" role="dialog" aria-label="تقویم شمسی">
          <div className="u-jdate-head">
            <button type="button" onClick={() => stepMonth(-1)} title="ماه قبل">
              ‹
            </button>
            <select
              value={viewMonth}
              onChange={(e) => setViewMonth(Number(e.target.value))}
              aria-label="ماه"
            >
              {JMONTHS.map((mName, idx) => (
                <option key={mName} value={idx + 1}>
                  {mName}
                </option>
              ))}
            </select>
            <select
              value={viewYear}
              onChange={(e) => setViewYear(Number(e.target.value))}
              aria-label="سال"
            >
              {yearOptions.map((y) => (
                <option key={y} value={y}>
                  {faDigits(y)}
                </option>
              ))}
            </select>
            <button type="button" onClick={() => stepMonth(1)} title="ماه بعد">
              ›
            </button>
          </div>

          <div className="u-jdate-weekdays">
            {WEEKDAYS.map((w) => (
              <span key={w}>{w}</span>
            ))}
          </div>

          <div className="u-jdate-grid">
            {cells.map((d, i) => {
              if (!d) return <span key={`e-${i}`} />
              const isSel =
                selectedParts &&
                selectedParts[0] === viewYear &&
                selectedParts[1] === viewMonth &&
                selectedParts[2] === d
              const isToday = todayY === viewYear && todayM === viewMonth && todayD === d
              return (
                <button
                  key={d}
                  type="button"
                  className={`u-jdate-day${isSel ? ' sel' : ''}${isToday ? ' today' : ''}`}
                  onClick={() => pickDay(viewYear, viewMonth, d)}
                >
                  {faDigits(d)}
                </button>
              )
            })}
          </div>

          <div className="u-jdate-foot">
            <button
              type="button"
              onClick={() => {
                setViewYear(todayY)
                setViewMonth(todayM)
                pickDay(todayY, todayM, todayD)
              }}
            >
              امروز ({faDigits(`${todayY}/${String(todayM).padStart(2, '0')}/${String(todayD).padStart(2, '0')}`)})
            </button>
            {allowClear && (
              <button
                type="button"
                onClick={() => {
                  onChange?.('')
                  setOpen(false)
                }}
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
