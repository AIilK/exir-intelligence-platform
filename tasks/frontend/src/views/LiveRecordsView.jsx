import React, { useCallback, useEffect, useState } from 'react'
import {
  AlertCircle,
  Database,
  PlusCircle,
  RefreshCw,
  Search,
  Sparkles,
} from 'lucide-react'
import { listExirRecords, quickCreateFromRecord } from '../api'
import { formatNumberFa, toPersianDigits } from '../jalali'

const CATEGORIES = [
  { key: '', label: 'همه ماژول‌ها' },
  { key: 'returned_cheque', label: 'چک‌های برگشتی/در جریان' },
  { key: 'bank_mismatch', label: 'مغایرت بانک' },
  { key: 'hybrid_invoice_mismatch', label: 'مغایرت فاکتور هیبرید' },
  { key: 'overdue_customer', label: 'مشتریان معوق وصول' },
  { key: 'b2b_order', label: 'سفارشات B2B راهکاران' },
  { key: 'mrp_shortage', label: 'کسری مواد اولیه MRP' },
  { key: 'staff_contract', label: 'قراردادهای همکاران' },
]

const SEVERITY_BADGES = {
  critical: { label: 'بحرانی', bg: 'var(--danger-soft)', color: 'var(--danger)' },
  high: { label: 'بالا', bg: 'var(--warn-soft)', color: 'var(--warn)' },
  medium: { label: 'متوسط', bg: 'var(--info-soft)', color: 'var(--info)' },
  low: { label: 'پایین', bg: 'var(--bg-subtle)', color: 'var(--text-muted)' },
}

export default function LiveRecordsView({
  departments = [],
  onOpenQuickCreate,
  onSelectItem,
  onRefresh,
  onToast,
}) {
  const [category, setCategory] = useState('')
  const [query, setQuery] = useState('')
  const [records, setRecords] = useState([])
  const [loading, setLoading] = useState(true)
  const [creatingId, setCreatingId] = useState(null)

  const loadRecords = useCallback(async () => {
    setLoading(true)
    try {
      const res = await listExirRecords(category, query.trim())
      setRecords(Array.isArray(res) ? res : res?.records || res?.items || [])
    } catch (err) {
      onToast?.(err.message || 'خطا در دریافت رکوردهای زنده اکسیر', 'error')
    } finally {
      setLoading(false)
    }
  }, [category, query, onToast])

  useEffect(() => {
    const t = setTimeout(loadRecords, 200)
    return () => clearTimeout(t)
  }, [loadRecords])

  const handleInstantCreate = async (rec) => {
    const recKey = `${rec.entity_type}:${rec.entity_id}`
    setCreatingId(recKey)
    try {
      const created = await quickCreateFromRecord(rec.entity_type, rec.entity_id, {})
      onToast?.(`تسک ${created.key || ''} از رکورد اکسیر ایجاد شد`, 'success')
      onRefresh?.()
      if (created?.id) {
        onSelectItem?.(created.id)
      }
    } catch (err) {
      onToast?.(err.message || 'خطا در ایجاد تسک از رکورد', 'error')
    } finally {
      setCreatingId(null)
    }
  }

  const handleOpenModalCreate = (rec) => {
    const dept = departments.find((d) => d.key === rec.department_key)
    onOpenQuickCreate?.({
      department_id: dept?.id || '',
      item_type: rec.severity === 'critical' ? 'bug' : 'task',
      priority: rec.severity || 'high',
      title: rec.title,
      description: `${rec.subtitle || ''}\nشناسه مرجع اکسیر: ${rec.entity_id}`,
      due_date_jalali: rec.jalali_date || '',
      entity_type: rec.entity_type,
      entity_id: rec.entity_id,
      entity_title: rec.title,
      entity_meta_json: JSON.stringify(rec.meta || {}),
      entity_url: rec.entity_url || '',
    })
  }

  return (
    <div className="space-y-5 max-w-[1500px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center"
            style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
          >
            <Database className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold">کاوشگر رکوردهای زنده اکسیر</h1>
            <p className="text-xs" style={{ color: 'var(--text-soft)' }}>
              چک‌های برگشتی، مغایرت‌های بانکی و هیبرید، مشتریان معوق، سفارشات B2B، کسری MRP و قراردادها
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={loadRecords}
          disabled={loading}
          className="ops-btn ops-btn-secondary text-xs"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          همگام‌سازی مجدد
        </button>
      </div>

      {/* Search & Category Filter */}
      <div className="ops-card p-3.5 space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[240px]">
            <Search
              className="w-4 h-4 absolute right-3 top-1/2 -translate-y-1/2"
              style={{ color: 'var(--text-soft)' }}
            />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="جستجو بر اساس عنوان، شماره چک، مشتری، کد کالا یا شناسه..."
              className="ops-input pr-9 text-xs"
            />
          </div>
          <span className="text-xs tabular-nums" style={{ color: 'var(--text-soft)' }}>
            {formatNumberFa(records.length)} رکورد
          </span>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {CATEGORIES.map((cat) => {
            const active = category === cat.key
            return (
              <button
                key={cat.key || 'all'}
                type="button"
                onClick={() => setCategory(cat.key)}
                className={`ops-btn py-1.5 px-3 text-xs ${
                  active ? 'ops-btn-primary' : 'ops-btn-secondary'
                }`}
              >
                {cat.label}
              </button>
            )
          })}
        </div>
      </div>

      {/* Records Grid */}
      {loading && records.length === 0 ? (
        <div className="ops-card p-10 text-center text-xs" style={{ color: 'var(--text-soft)' }}>
          در حال دریافت رکوردهای زنده از سرویس‌های اکسیر...
        </div>
      ) : records.length === 0 ? (
        <div className="ops-card p-10 text-center space-y-3">
          <AlertCircle className="w-7 h-7 mx-auto" style={{ color: 'var(--text-soft)' }} />
          <div className="text-sm font-medium">رکوردی با این فیلتر یافت نشد</div>
          {(query || category) && (
            <button
              type="button"
              onClick={() => {
                setCategory('')
                setQuery('')
              }}
              className="ops-btn ops-btn-secondary text-xs mx-auto"
            >
              پاک‌کردن فیلتر
            </button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {records.map((rec) => {
            const recKey = `${rec.entity_type}:${rec.entity_id}`
            const sev = SEVERITY_BADGES[rec.severity] || SEVERITY_BADGES.medium
            const dept = departments.find((d) => d.key === rec.department_key)
            const isBusy = creatingId === recKey

            return (
              <div key={recKey} className="ops-card ops-card-hover p-4 flex flex-col justify-between gap-3">
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className="ops-badge"
                      style={{ backgroundColor: 'var(--bg-subtle)', color: 'var(--text-muted)' }}
                    >
                      {rec.category_label_fa || rec.category}
                    </span>
                    <span className="ops-badge" style={{ backgroundColor: sev.bg, color: sev.color }}>
                      {sev.label}
                    </span>
                  </div>

                  <h3 className="text-sm font-bold leading-snug">{rec.title}</h3>
                  {rec.subtitle && (
                    <p className="text-xs leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                      {rec.subtitle}
                    </p>
                  )}

                  <div className="flex flex-wrap items-center gap-2 pt-1 text-[11px]" style={{ color: 'var(--text-soft)' }}>
                    <span className="font-mono px-1.5 py-0.5 rounded" style={{ backgroundColor: 'var(--bg-subtle)' }}>
                      {rec.entity_id}
                    </span>
                    {dept && <span>دپارتمان: {dept.name_fa}</span>}
                    {rec.jalali_date && (
                      <span className="tabular-nums">تاریخ: {toPersianDigits(rec.jalali_date)}</span>
                    )}
                    {rec.amount_irr ? (
                      <span className="tabular-nums font-medium" style={{ color: 'var(--text-ink)' }}>
                        {formatNumberFa(rec.amount_irr)} ریال
                      </span>
                    ) : null}
                  </div>
                </div>

                <div
                  className="pt-3 border-t flex items-center justify-between gap-2"
                  style={{ borderColor: 'var(--border-hairline)' }}
                >
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => handleInstantCreate(rec)}
                    className="ops-btn ops-btn-primary text-xs flex-1"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    {isBusy ? 'در حال ایجاد...' : 'ایجاد تسک'}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleOpenModalCreate(rec)}
                    className="ops-btn ops-btn-secondary text-xs"
                    title="ایجاد تسک با ویرایش جزئیات"
                  >
                    <PlusCircle className="w-3.5 h-3.5" />
                    با جزئیات
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
