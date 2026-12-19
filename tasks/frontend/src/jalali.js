// Pure-JS accurate Jalali (Persian) <-> Gregorian calendar utilities
// Aligned with tasks/backend/jalali_util.py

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

// Week starts Saturday (شنبه = 0) .. Friday (جمعه = 6)
export const JALALI_WEEKDAYS = [
  'شنبه',
  'یکشنبه',
  'دوشنبه',
  'سه‌شنبه',
  'چهارشنبه',
  'پنجشنبه',
  'جمعه',
]

export const JALALI_WEEKDAYS_SHORT = ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج']

const PERSIAN_DIGITS = ['۰', '۱', '۲', '۳', '۴', '۵', '۶', '۷', '۸', '۹']

export function toPersianDigits(input) {
  if (input === null || input === undefined) return ''
  return String(input).replace(/\d/g, (d) => PERSIAN_DIGITS[Number(d)])
}

export function toEnglishDigits(input) {
  if (input === null || input === undefined) return ''
  return String(input)
    .replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 1776))
    .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 1632))
}

export function formatNumberFa(num) {
  if (num === null || num === undefined || Number.isNaN(Number(num))) return '۰'
  return toPersianDigits(Number(num).toLocaleString('en-US'))
}

function div(a, b) {
  return Math.trunc(a / b)
}

function mod(a, b) {
  return a - div(a, b) * b
}

const BREAKS = [
  -61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181,
  1210, 1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178,
]

function jalCal(jy) {
  const bl = BREAKS.length
  const gy = jy + 621
  let leapJ = -14
  let jp = BREAKS[0]
  let jm = 0
  let jump = 0

  if (jy < jp || jy >= BREAKS[bl - 1]) {
    throw new Error(`Invalid Jalali year: ${jy}`)
  }

  for (let i = 1; i < bl; i += 1) {
    jm = BREAKS[i]
    jump = jm - jp
    if (jy < jm) break
    leapJ = leapJ + div(jump, 33) * 8 + div(mod(jump, 33), 4)
    jp = jm
  }

  let n = jy - jp
  leapJ = leapJ + div(n, 33) * 8 + div(mod(n, 33) + 3, 4)
  if (mod(jump, 33) === 4 && jump - n === 4) {
    leapJ += 1
  }

  const leapG = div(gy, 4) - div((div(gy, 100) + 1) * 3, 4) - 150
  const march = 20 + leapJ - leapG

  if (jump - n < 6) {
    n = n - jump + div(jump + 4, 33) * 33
  }
  let leap = mod(mod(n + 1, 33) - 1, 4)
  if (leap === -1) leap = 4

  return { leap, gy, march }
}

function g2d(gy, gm, gd) {
  let d =
    div((gy + div(gm - 8, 6) + 100100) * 1461, 4) +
    div(153 * mod(gm + 9, 12) + 2, 5) +
    gd -
    34840408
  d = d - div(div(gy + 100100 + div(gm - 8, 6), 100) * 3, 4) + 752
  return d
}

function d2g(jdn) {
  let j = 4 * jdn + 139361631
  j = j + div(div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908
  const i = div(mod(j, 1461), 4) * 5 + 308
  const gd = div(mod(i, 153), 5) + 1
  const gm = mod(div(i, 153), 12) + 1
  const gy = div(j, 1461) - 100100 + div(8 - gm, 6)
  return { gy, gm, gd }
}

function j2d(jy, jm, jd) {
  const r = jalCal(jy)
  return g2d(r.gy, 3, r.march) + (jm - 1) * 31 - div(jm, 7) * (jm - 7) + jd - 1
}

function d2j(jdn) {
  const gy = d2g(jdn).gy
  let jy = gy - 621
  const r = jalCal(jy)
  const jdn1f = g2d(gy, 3, r.march)
  let k = jdn - jdn1f
  if (k >= 0) {
    if (k <= 185) {
      const jm = 1 + div(k, 31)
      const jd = mod(k, 31) + 1
      return { jy, jm, jd }
    }
    k -= 186
  } else {
    jy -= 1
    k += 179
    if (r.leap === 1) k += 1
  }
  const jm = 7 + div(k, 30)
  const jd = mod(k, 30) + 1
  return { jy, jm, jd }
}

export function isJalaliLeap(jy) {
  return jalCal(jy).leap === 0
}

export function jalaliMonthDays(jy, jm) {
  if (jm <= 6) return 31
  if (jm <= 11) return 30
  return isJalaliLeap(jy) ? 30 : 29
}

export function gregorianToJalali(gy, gm, gd) {
  return d2j(g2d(gy, gm, gd))
}

export function jalaliToGregorian(jy, jm, jd) {
  return d2g(j2d(jy, jm, jd))
}

function pad2(n) {
  return String(n).padStart(2, '0')
}

export function parseJalali(str) {
  if (!str) return null
  const clean = toEnglishDigits(str).trim().replace(/-/g, '/')
  const match = clean.match(/^(\d{4})\/(\d{1,2})\/(\d{1,2})$/)
  if (!match) return null
  const jy = Number(match[1])
  const jm = Number(match[2])
  const jd = Number(match[3])
  if (jm < 1 || jm > 12 || jd < 1 || jd > 31) return null
  return { jy, jm, jd }
}

export function formatJalaliParts(jy, jm, jd) {
  return `${jy}/${pad2(jm)}/${pad2(jd)}`
}

export function isoToJalali(isoStr) {
  if (!isoStr) return ''
  const clean = String(isoStr).slice(0, 10)
  const parts = clean.split('-').map(Number)
  if (parts.length !== 3 || parts.some(Number.isNaN)) return ''
  const { jy, jm, jd } = gregorianToJalali(parts[0], parts[1], parts[2])
  return formatJalaliParts(jy, jm, jd)
}

export function jalaliToIso(jalaliStr) {
  const parsed = parseJalali(jalaliStr)
  if (!parsed) return ''
  const { gy, gm, gd } = jalaliToGregorian(parsed.jy, parsed.jm, parsed.jd)
  return `${gy}-${pad2(gm)}-${pad2(gd)}`
}

export function todayJalali() {
  const now = new Date()
  const { jy, jm, jd } = gregorianToJalali(
    now.getFullYear(),
    now.getMonth() + 1,
    now.getDate(),
  )
  return { jy, jm, jd, str: formatJalaliParts(jy, jm, jd) }
}

// 0 = Saturday (شنبه) ... 6 = Friday (جمعه)
export function jalaliWeekday(jy, jm, jd) {
  const { gy, gm, gd } = jalaliToGregorian(jy, jm, jd)
  const jsDay = new Date(gy, gm - 1, gd).getDay() // 0=Sun..6=Sat
  return (jsDay + 1) % 7
}

export function addDaysJalali(jalaliStr, days) {
  const parsed = parseJalali(jalaliStr)
  if (!parsed) return ''
  const jdn = j2d(parsed.jy, parsed.jm, parsed.jd) + Number(days || 0)
  const { jy, jm, jd } = d2j(jdn)
  return formatJalaliParts(jy, jm, jd)
}

export function diffDaysJalali(fromStr, toStr) {
  const a = parseJalali(fromStr)
  const b = parseJalali(toStr)
  if (!a || !b) return 0
  return j2d(b.jy, b.jm, b.jd) - j2d(a.jy, a.jm, a.jd)
}

export function formatJalali(val, style = 'short') {
  if (!val) return '—'
  let parsed = parseJalali(val)
  if (!parsed && /^\d{4}-\d{2}-\d{2}/.test(String(val))) {
    parsed = parseJalali(isoToJalali(String(val)))
  }
  if (!parsed) return toPersianDigits(val)
  const { jy, jm, jd } = parsed
  if (style === 'long') {
    const wd = JALALI_WEEKDAYS[jalaliWeekday(jy, jm, jd)]
    return `${wd} ${toPersianDigits(jd)} ${JALALI_MONTHS[jm - 1]} ${toPersianDigits(jy)}`
  }
  if (style === 'monthDay') {
    return `${toPersianDigits(jd)} ${JALALI_MONTHS[jm - 1]}`
  }
  if (style === 'monthYear') {
    return `${JALALI_MONTHS[jm - 1]} ${toPersianDigits(jy)}`
  }
  return toPersianDigits(formatJalaliParts(jy, jm, jd))
}
