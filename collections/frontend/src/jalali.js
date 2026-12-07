const div = (a, b) => Math.floor(a / b)
const mod = (a, b) => a - div(a, b) * b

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

export function pad2(n) {
  return String(n).padStart(2, '0')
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
