// تقویم شمسی: تبدیل تاریخ «1405/07/18» به شماره روز (JDN) و برعکس، برای تقویم فیلتر تاریخ.
// الگوریتم همان jalaali-js است (بدون وابستگی خارجی).

const div = (a: number, b: number) => ~~(a / b);
const mod = (a: number, b: number) => a - ~~(a / b) * b;
const BREAKS = [-61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181, 1210, 1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178];

export const MONTH_NAMES = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"] as const;
export const WEEK_DAYS = ["ش", "ی", "د", "س", "چ", "پ", "ج"] as const;

export type JalaliDate = { jy: number; jm: number; jd: number };

const PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹";
export const faDigits = (v: string | number) => String(v).replace(/[0-9]/g, (d) => PERSIAN_DIGITS[Number(d)]);

export function todayJalali(): JalaliDate {
  const parts = new Intl.DateTimeFormat("en-US-u-ca-persian", {
    year: "numeric",
    month: "numeric",
    day: "numeric",
    timeZone: "Asia/Tehran",
  }).formatToParts(new Date());
  const pick = (t: string) => Number(parts.find((p) => p.type === t)?.value || 0);
  return { jy: pick("year"), jm: pick("month"), jd: pick("day") };
}

function jalCal(jy: number) {
  const gy = jy + 621;
  let leapJ = -14;
  let jp = BREAKS[0];
  let jump = 0;
  for (let i = 1; i < BREAKS.length; i += 1) {
    const jm = BREAKS[i];
    jump = jm - jp;
    if (jy < jm) break;
    leapJ += div(jump, 33) * 8 + div(mod(jump, 33), 4);
    jp = jm;
  }
  let n = jy - jp;
  leapJ += div(n, 33) * 8 + div(mod(n, 33) + 3, 4);
  if (mod(jump, 33) === 4 && jump - n === 4) leapJ += 1;
  const leapG = div(gy, 4) - div((div(gy, 100) + 1) * 3, 4) - 150;
  const march = 20 + leapJ - leapG;
  if (jump - n < 6) n = n - jump + div(jump + 4, 33) * 33;
  let leap = mod(mod(n + 1, 33) - 1, 4);
  if (leap === -1) leap = 4;
  return { leap, gy, march };
}

function g2d(gy: number, gm: number, gd: number) {
  const d = div((gy + div(gm - 8, 6) + 100100) * 1461, 4) + div(153 * mod(gm + 9, 12) + 2, 5) + gd - 34840408;
  return d - div(div(gy + 100100 + div(gm - 8, 6), 100) * 3, 4) + 752;
}

function d2g(jdn: number) {
  let j = 4 * jdn + 139361631;
  j += div(div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908;
  const i = div(mod(j, 1461), 4) * 5 + 308;
  const gm = mod(div(i, 153), 12) + 1;
  return { gy: div(j, 1461) - 100100 + div(8 - gm, 6), gm, gd: div(mod(i, 153), 5) + 1 };
}

export function toJdn(jy: number, jm: number, jd: number) {
  const r = jalCal(jy);
  return g2d(r.gy, 3, r.march) + (jm - 1) * 31 - div(jm, 7) * (jm - 7) + jd - 1;
}

export function fromJdn(jdn: number): JalaliDate {
  const { gy } = d2g(jdn);
  let jy = gy - 621;
  const r = jalCal(jy);
  let k = jdn - g2d(gy, 3, r.march);
  if (k >= 0) {
    if (k <= 185) return { jy, jm: 1 + div(k, 31), jd: mod(k, 31) + 1 };
    k -= 186;
  } else {
    jy -= 1;
    k += 179;
    if (r.leap === 1) k += 1;
  }
  return { jy, jm: 7 + div(k, 30), jd: mod(k, 30) + 1 };
}

export const monthLength = (jy: number, jm: number) => (jm <= 6 ? 31 : jm <= 11 ? 30 : jalCal(jy).leap === 0 ? 30 : 29);
// ستون روز در هفته شمسی: شنبه = ۰ … جمعه = ۶
export const weekIndex = (jdn: number) => mod(jdn + 2, 7);

const pad = (n: number) => String(n).padStart(2, "0");
export const fmtDate = ({ jy, jm, jd }: JalaliDate) => `${jy}/${pad(jm)}/${pad(jd)}`;
export function parseDate(s?: string | null): JalaliDate | null {
  const m = /^(\d{4})\/(\d{2})\/(\d{2})$/.exec(s || "");
  return m ? { jy: +m[1], jm: +m[2], jd: +m[3] } : null;
}

/** جابه‌جایی چند روز روی تاریخ «1405/07/18» */
export function addDays(s: string, n: number) {
  const d = parseDate(s);
  if (!d) return s;
  return fmtDate(fromJdn(toJdn(d.jy, d.jm, d.jd) + n));
}

export const monthEnd = (jy: number, jm: number) => fmtDate({ jy, jm, jd: monthLength(jy, jm) });
