const div = (a, b) => Math.floor(a / b)
const mod = (a, b) => a - div(a, b) * b

export const JALALI_MONTHS = [
  'فروردین',
  'اردیبهشت',
  'خرداد',
  'تیر',
  'مرداد',
  'شهریور',
  'مهر',
  'آبان',
  'آذر',
  'دی',
  'بهمن',
  'اسفند',
]

export function toFaDigits(value) {
  return String(value ?? '').replace(/\d/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[Number(d)])
}

export function toEnDigits(value) {
  return String(value ?? '')
    .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
}

export function gregorianToJalali(year, month, day) {
  const gMonthDays = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  const gy = year - 1600
  const gm = month - 1
  const gd = day - 1
  let gDayNo = 365 * gy + div(gy + 3, 4) - div(gy + 99, 100) + div(gy + 399, 400)
  for (let i = 0; i < gm; i++) gDayNo += gMonthDays[i]
  if (gm > 1 && (gy % 4 === 0 && (gy % 100 !== 0 || gy % 400 === 0))) gDayNo += 1
  gDayNo += gd

  let jDayNo = gDayNo - 79
  const jNp = div(jDayNo, 12053)
  jDayNo = mod(jDayNo, 12053)
  let jy = 979 + 33 * jNp + 4 * div(jDayNo, 1461)
  jDayNo = mod(jDayNo, 1461)
  if (jDayNo >= 366) {
    jy += div(jDayNo - 1, 365)
    jDayNo = mod(jDayNo - 1, 365)
  }
  let jm
  let jd
  if (jDayNo < 186) {
    jm = 1 + div(jDayNo, 31)
    jd = 1 + mod(jDayNo, 31)
  } else {
    jm = 7 + div(jDayNo - 186, 30)
    jd = 1 + mod(jDayNo - 186, 30)
  }
  return [jy, jm, jd]
}

export function jalaliToGregorian(year, month, day) {
  const jy = year + 1595
  let days =
    -355668 +
    365 * jy +
    div(jy, 33) * 8 +
    div(mod(jy, 33) + 3, 4) +
    day +
    (month < 7 ? (month - 1) * 31 : (month - 7) * 30 + 186)

  let gy = 400 * div(days, 146097)
  days = mod(days, 146097)
  if (days > 36524) {
    days -= 1
    gy += 100 * div(days, 36524)
    days = mod(days, 36524)
    if (days >= 365) days += 1
  }
  gy += 4 * div(days, 1461)
  days = mod(days, 1461)
  if (days > 365) {
    gy += div(days - 1, 365)
    days = mod(days - 1, 365)
  }
  let gd = days + 1
  const leap = gy % 4 === 0 && (gy % 100 !== 0 || gy % 400 === 0)
  const mDays = [0, 31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  let gm = 1
  while (gm <= 12 && gd > mDays[gm]) {
    gd -= mDays[gm]
    gm += 1
  }
  return [gy, gm, gd]
}

export function isJalaliLeap(jy) {
  const [gy, gm, gd] = jalaliToGregorian(jy, 12, 30)
  const [ry, rm, rd] = gregorianToJalali(gy, gm, gd)
  return ry === jy && rm === 12 && rd === 30
}

export function jalaliMonthLength(jy, jm) {
  if (jm <= 6) return 31
  if (jm <= 11) return 30
  return isJalaliLeap(jy) ? 30 : 29
}

/** 0 = شنبه ... 6 = جمعه */
export function jalaliWeekday(jy, jm, jd) {
  const [gy, gm, gd] = jalaliToGregorian(jy, jm, jd)
  return (new Date(Date.UTC(gy, gm - 1, gd)).getUTCDay() + 1) % 7
}

export function pad2(n) {
  return String(n).padStart(2, '0')
}

export function isoToJalaliParts(iso) {
  const m = String(iso || '').trim().match(/^(\d{4})-(\d{2})-(\d{2})$/)
  if (!m) return null
  const gy = Number(m[1])
  const gm = Number(m[2])
  const gd = Number(m[3])
  if (!gy || gm < 1 || gm > 12 || gd < 1 || gd > 31) return null
  return gregorianToJalali(gy, gm, gd)
}

export function isoToJalali(iso) {
  const parts = isoToJalaliParts(iso)
  if (!parts) return ''
  return `${parts[0]}/${pad2(parts[1])}/${pad2(parts[2])}`
}

export function jalaliPartsToIso(jy, jm, jd) {
  const [gy, gm, gd] = jalaliToGregorian(jy, jm, jd)
  return `${String(gy).padStart(4, '0')}-${pad2(gm)}-${pad2(gd)}`
}

export function jalaliToIso(jStr) {
  const raw = toEnDigits(jStr).trim()
  if (!raw) return ''
  const m = raw.match(/^(1[34]\d{2})[/.-](\d{1,2})[/.-](\d{1,2})$/)
  if (!m) return ''
  const jy = Number(m[1])
  const jm = Number(m[2])
  const jd = Number(m[3])
  if (jm < 1 || jm > 12) return ''
  if (jd < 1 || jd > jalaliMonthLength(jy, jm)) return ''
  return jalaliPartsToIso(jy, jm, jd)
}

export function todayJalali() {
  const now = new Date()
  return gregorianToJalali(now.getFullYear(), now.getMonth() + 1, now.getDate())
}

export function formatIsoToJalali(isoString, withTime = false) {
  if (!isoString) return '—'
  const s = String(isoString).trim()
  const dateOnly = s.match(/^(\d{4})-(\d{2})-(\d{2})$/)
  if (dateOnly) {
    const [jy, jm, jd] = gregorianToJalali(Number(dateOnly[1]), Number(dateOnly[2]), Number(dateOnly[3]))
    return toFaDigits(`${jy}/${pad2(jm)}/${pad2(jd)}`)
  }
  const dt = new Date(s)
  if (Number.isNaN(dt.getTime())) return toFaDigits(s)
  const [jy, jm, jd] = gregorianToJalali(dt.getFullYear(), dt.getMonth() + 1, dt.getDate())
  const base = `${jy}/${pad2(jm)}/${pad2(jd)}`
  if (!withTime) return toFaDigits(base)
  return toFaDigits(`${base} ${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`)
}

export function todayIso() {
  const now = new Date()
  return `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`
}

export function addDaysIso(days) {
  const dt = new Date()
  dt.setDate(dt.getDate() + days)
  return `${dt.getFullYear()}-${pad2(dt.getMonth() + 1)}-${pad2(dt.getDate())}`
}

export function formatMoney(amountRial, unit = 'toman') {
  const num = Number(amountRial || 0)
  const scaled = unit === 'toman' ? Math.round(num / 10) : Math.round(num)
  const formatted = new Intl.NumberFormat('fa-IR').format(scaled)
  return `${formatted} ${unit === 'toman' ? 'تومان' : 'ریال'}`
}

export function formatNumberFa(num) {
  return new Intl.NumberFormat('fa-IR').format(Number(num || 0))
}

export function formatJalaliMonthLabel(monthKey) {
  const m = String(toEnDigits(monthKey || '')).trim().match(/^(1[34]\d{2})[/.-](\d{1,2})$/)
  if (!m) return monthKey || 'نامشخص'
  const jy = m[1]
  const jm = Number(m[2])
  const monthName = JALALI_MONTHS[jm - 1] || pad2(jm)
  return `${monthName} ${toFaDigits(jy)}`
}

export function formatIsoToJalaliLong(isoString) {
  if (!isoString) return '—'
  const s = String(isoString).trim().slice(0, 10)
  const parts = isoToJalaliParts(s)
  if (!parts) return formatIsoToJalali(isoString)
  const [jy, jm, jd] = parts
  const monthName = JALALI_MONTHS[jm - 1] || pad2(jm)
  return `${toFaDigits(jd)} ${monthName} ${toFaDigits(jy)}`
}
