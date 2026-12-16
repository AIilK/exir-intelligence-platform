import { useEffect, useState } from 'react'

const BASE = '/api/v1/p02'
export const route = '/operations/hybrid'
export const labels = {
  order: 'چرخه عمر سفارش', approval: 'کارتابل تأیید درخواست‌ها', supply: 'پیگیری تأمین و حواله',
  field: 'ویزیت میدانی و نقشه', watch: 'کسری و انقضا', ordered: 'با سفارش', no_order: 'بدون سفارش', unvisited: 'ویزیت‌نشده',
  linked_invoices_observed: 'فاکتور مرتبط مشاهده شد', no_link_observed: 'فاکتور مرتبط در دامنه بررسی دیده نشد',
  recorded: 'شواهد ثبت شده', unknown: 'نامشخص', fresh: 'مشاهدهٔ تازه', stale: 'دادهٔ قدیمی',
  partial: 'پوشش ناقص', complete: 'پوشش کاملِ خوانش', open: 'باز', snoozed: 'به تعویق افتاده',
  syncing: 'همگام‌سازی در جریان است', reopen: 'بازگشایی پیگیری',
  awaiting_evidence: 'در انتظار شاهد', closed_local: 'خاتمهٔ پیگیری محلی', resolved_erp: 'نتیجهٔ ثبت‌شده در ارزیابی',
  invoice: 'فاکتور', confirmation: 'ثبت تأیید', permit: 'مجوز', outbound_voucher: 'حواله خروج ثبت‌شده',
  hybrid: 'هیبرید', finance: 'مالی', coordinator: 'هماهنگ‌کننده', reviewer: 'بازبین',
  promotion: 'بررسی طرح فروش', exception: 'درخواست بررسی', normal: 'عادی', high: 'با اولویت',
  approved: 'تأیید', rejected: 'رد', cancelled: 'لغو', handoff: 'ارجاع',
  reminder: 'یادآوری پیگیری', pending: 'در انتظار', waiting: 'در انتظار خوانش', failed: 'منبع در دسترس نیست',
  matched: 'مقدار منطبق', overfill: 'بیش از مقدار مؤثر', unbilled: 'ثبت نشده', reopened: 'بازگشایی',
  active: 'پیگیری‌های باز', mine: 'پیگیری‌های من', due: 'سررسید در ۲۴ ساعت آینده', overdue: 'موعد گذشته',
  today: 'کارهای امروز',
  investigate: 'نیازمند بررسی شواهد',
  confirmed: 'تأییدشده (آماده فاکتور)',
  over_200m: 'بالای ۲۰۰ میلیون تومان',
  over_100m: 'بالای ۱۰۰ میلیون تومان',
  under_100m: 'زیر ۱۰۰ میلیون تومان',
  partial_order: 'سفارش ناقص',
  partial: 'سفارش ناقص',
  awaiting_invoice: 'تأییدشده · آماده فاکتور',
  pending_approval: 'در انتظار تأیید',
  uninvoiced: 'فاکتورنشده',
  invoiced: 'تکمیل‌شده (فاکتورشده)',
  cross_month: 'انتقال به ماه بعد',
  long_open: 'باز طولانی (+۷۲ س)',
  incomplete_all: 'همه سفارش‌های ناقص و باز',
  shortage: 'کسری',
  unbilled: 'فاکتورنشده',
  invoice_only: 'فقط در فاکتور',
  pending_permit: 'در انتظار مجوز',
  permitted_not_issued: 'مجوز صادرشده · بدون حواله',
  partial_issued: 'خروج ناقص',
  fully_issued: 'خروج کامل',
  unassigned: 'بدون مسئول',
  with_draft: 'دارای پیش‌نویس نامه',
  draft_regenerated: 'بازسازی پیش‌نویس',
  excess_approval: 'درخواست تأیید مازاد / مالی',
  shortage_supply: 'پیگیری کسری / مجوز کارخانه',
  cross_month_promotion: 'تمدید پروموشن ماه بعد',
  standard: 'قالب عمومی هماهنگی',
}
export const label = (value) => labels[value] || value || 'نامشخص'
export const number = (value) => {
  if (value == null || value === '') return 'نامشخص'
  const num = Number(value)
  return Number.isFinite(num)
    ? new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 8 }).format(num)
    : 'نامشخص'
}
export const toman = (rialValue) => {
  if (rialValue == null || rialValue === '') return 'نامشخص'
  const num = Number(rialValue)
  if (!Number.isFinite(num)) return 'نامشخص'
  const t = Math.round(num / 10)
  const formatted = new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 0 }).format(Math.abs(t))
  return (t < 0 ? '−' : '') + formatted + ' تومان'
}
export const rial = (rialValue) => {
  if (rialValue == null || rialValue === '') return 'نامشخص'
  const num = Number(rialValue)
  if (!Number.isFinite(num)) return 'نامشخص'
  const formatted = new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 0 }).format(Math.abs(Math.round(num)))
  return (num < 0 ? '−' : '') + formatted + ' ریال'
}
export function jalali(value, withTime = false) {
  if (!value) return 'نامشخص'
  const naive = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?$/.test(value)
  const dt = new Date(value.length === 10 ? value + 'T12:00:00+03:30' : naive ? value + '+03:30' : value)
  if (Number.isNaN(dt.getTime())) return 'نامشخص'
  const parts = withTime ? { dateStyle: 'medium', timeStyle: 'short' } : { dateStyle: 'medium' }
  return new Intl.DateTimeFormat('fa-IR-u-ca-persian', { ...parts, timeZone: 'Asia/Tehran' }).format(dt)
}
export const tehranInput = (value) => value ? value + '+03:30' : null
export function scopeLabel(value, mode) {
  const [source, id] = value.split(':')
  if (mode === 'fixture') return (source === 'k' ? 'شعبه نمونه ' : 'دامنه تأمین نمونه ') + number(id)
  return (source === 'k' ? 'شعبه کارآمد ' : 'دامنه راهکاران ') + number(id)
}

export function query(url, params) {
  const values = new URLSearchParams(Object.entries(params).filter(([, value]) => value != null && value !== ''))
  return values.size ? url + '?' + values.toString() : url
}

const _cache = new Map()
const CACHE_TTL = 300000
let _cacheRevision = 0

export function clearP02Cache() {
  _cache.clear()
}

if (typeof window !== 'undefined') {
  window.addEventListener('exir:session-ended', clearP02Cache)
}

export async function api(path, { method = 'GET', body, signal } = {}) {
  const res = await fetch(BASE + path, {
    method, signal, credentials: 'same-origin', cache: 'no-store',
    headers: body == null ? { Accept: 'application/json' } : { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: body == null ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const error = new Error(
      { 401: 'نشست ورود معتبر نیست.', 403: 'این عملیات در دامنه مجاز شما نیست.',
        404: 'مرجع یا قابلیت در دسترس نیست.', 409: 'وضعیت تغییر کرده است. صفحه را دوباره بارگذاری کنید.',
        422: 'ورودی یا بازه را بررسی کنید.', 429: 'لطفاً کمی صبر کنید و سپس دوباره تلاش کنید.',
        503: 'دادهٔ جدید در دسترس نیست. آخرین مشاهدهٔ مجاز حفظ شده است.' }[res.status] || 'خطا در دریافت پاسخ',
    )
    error.status = res.status
    throw error
  }
  const json = await res.json()
  if (method !== 'GET') clearP02Cache()
  return json
}

export function useP02Data(path, revision = 0) {
  if (revision !== _cacheRevision) {
    _cache.clear()
    _cacheRevision = revision
  }
  const hit = path ? _cache.get(path) : null
  const isFresh = Boolean(hit && Date.now() - hit.at < CACHE_TTL)
  const [state, set] = useState(() => (
    path && hit
      ? { path, revision, data: hit.data, error: null, loading: false }
      : { path: null, revision, data: null, error: null, loading: false }
  ))
  useEffect(() => {
    if (!path) return undefined
    if (revision !== _cacheRevision) {
      _cache.clear()
      _cacheRevision = revision
    }
    const existing = _cache.get(path)
    if (existing && Date.now() - existing.at < CACHE_TTL) {
      set({ path, revision, data: existing.data, error: null, loading: false })
      return undefined
    }
    const controller = new AbortController()
    set((previous) => {
      const cached = _cache.get(path)
      const data = cached ? cached.data : (previous.path === path ? previous.data : null)
      return { path, revision, data, error: null, loading: !cached }
    })
    api(path, { signal: controller.signal }).then((data) => {
      _cache.set(path, { data, at: Date.now() })
      if (!controller.signal.aborted) set({ path, revision, data, error: null, loading: false })
    }, (error) => {
      if (!controller.signal.aborted) {
        const cached = _cache.get(path)
        set({ path, revision, data: cached ? cached.data : null, error, loading: false })
      }
    })
    return () => controller.abort()
  }, [path, revision])
  if (!path) return { data: null, error: null, loading: false }
  if (isFresh) return { data: hit.data, error: null, loading: false }
  if (state.path === path && state.revision === revision) return state
  if (hit) return { data: hit.data, error: null, loading: false }
  return { data: null, error: null, loading: true }
}

