import React, { useEffect, useState } from 'react'
import { api } from '../api'

const FIELD_TEMPLATES = [
  { key: 'invoice_no', label: 'شماره فاکتور', type: 'text', required: false },
  { key: 'amount_rial', label: 'مبلغ (ریال)', type: 'money', required: false },
  { key: 'reference_no', label: 'شماره مرجع / پیگیری', type: 'text', required: false },
  { key: 'cheque_no', label: 'شماره چک', type: 'text', required: false },
  { key: 'event_date', label: 'تاریخ رویداد', type: 'date', required: false },
  { key: 'followup_date', label: 'موعد پیگیری بعدی', type: 'date', required: false },
  { key: 'responsible_person', label: 'شخص مسئول', type: 'text', required: false },
]

export default function OutcomesManagerView({ onChanged }) {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [label, setLabel] = useState('')
  const [category, setCategory] = useState('custom')
  const [defaultStatus, setDefaultStatus] = useState('in_progress')
  const [selectedFields, setSelectedFields] = useState(['reference_no', 'followup_date'])
  const [saving, setSaving] = useState(false)

  async function load() {
    setLoading(true)
    try {
      const res = await api.outcomes(true)
      setItems(res.items || [])
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  function toggleField(key) {
    setSelectedFields((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]))
  }

  async function handleCreate(e) {
    e.preventDefault()
    if (!label.trim()) return
    setSaving(true)
    setError('')
    try {
      const fields = FIELD_TEMPLATES.filter((f) => selectedFields.includes(f.key))
      await api.createOutcome({
        label: label.trim(),
        category,
        default_workflow_status: defaultStatus,
        fields,
      })
      setLabel('')
      await load()
      onChanged?.()
    } catch (err) {
      setError(err.message || 'خطا در ایجاد وضعیت جدید')
    } finally {
      setSaving(false)
    }
  }

  async function toggleActive(item) {
    try {
      await api.patchOutcome(item.code, { is_active: !item.is_active })
      await load()
      onChanged?.()
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
      <div className="lg:col-span-2 rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] overflow-hidden">
        <div className="px-5 py-3.5 border-b border-[#1f3a4a]">
          <h3 className="text-sm font-bold text-[#e7f3f3]">فهرست رسمی وضعیت‌ها (۸ حالت پایه + سایر + موارد جدید)</h3>
        </div>
        {loading ? (
          <div className="p-8 text-center text-xs text-[#8ea5af]">در حال بارگذاری...</div>
        ) : (
          <div className="divide-y divide-[#1f3a4a]">
            {items.map((item) => (
              <div key={item.code} className="p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-[#e7f3f3]">{item.label}</span>
                    {item.is_system ? (
                      <span className="px-2 py-0.5 rounded bg-teal-500/15 text-teal-300 border border-teal-500/30 text-[10px]">
                        سیستمی
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30 text-[10px]">
                        افزوده‌شده
                      </span>
                    )}
                    {!item.is_active && (
                      <span className="px-2 py-0.5 rounded bg-red-500/15 text-red-300 text-[10px]">غیرفعال</span>
                    )}
                  </div>
                  <div className="text-[11px] text-[#8ea5af] mt-1">
                    کد ثابت: {item.code} · فیلدها: {(item.fields || []).map((f) => f.label).join('، ') || 'ندارد'}
                  </div>
                </div>
                {!item.is_system && (
                  <button
                    type="button"
                    onClick={() => toggleActive(item)}
                    className="rounded-lg border border-[#294453] px-3 py-1 text-[#a9bec6] hover:bg-[#162d3d] cursor-pointer"
                  >
                    {item.is_active ? 'غیرفعال کردن' : 'فعال کردن'}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-5 space-y-4 h-fit">
        <h3 className="text-sm font-bold text-[#e7f3f3]">افزودن وضعیت جدید به فهرست رسمی</h3>
        <p className="text-xs text-[#8ea5af]">
          حالت‌های پرتکرار ثبت‌شده در بخش «سایر» را می‌توانید به فهرست رسمی اضافه کنید تا همه کارشناسان از آن استفاده
          کنند. سوابق قبلی تغییر نخواهند کرد.
        </p>
        {error && (
          <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">{error}</div>
        )}
        <form onSubmit={handleCreate} className="space-y-3 text-xs">
          <div>
            <label className="block text-[#a9bec6] mb-1">عنوان وضعیت جدید *</label>
            <input
              type="text"
              required
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="مثلاً: اختلاف قیمت یا تخفیف فاکتور"
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
            />
          </div>

          <div>
            <label className="block text-[#a9bec6] mb-1">دسته‌بندی</label>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
            >
              <option value="custom">سایر / اختصاصی</option>
              <option value="payment">پرداخت / حواله</option>
              <option value="return">مرجوعی</option>
              <option value="cheque">چک</option>
              <option value="followup">پیگیری</option>
            </select>
          </div>

          <div>
            <label className="block text-[#a9bec6] mb-1">وضعیت پیش‌فرض پرونده</label>
            <select
              value={defaultStatus}
              onChange={(e) => setDefaultStatus(e.target.value)}
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3 py-2 text-[#e7f3f3]"
            >
              <option value="in_progress">در حال پیگیری</option>
              <option value="pending_finance_review">منتظر بررسی مالی</option>
              <option value="open">باز</option>
            </select>
          </div>

          <div>
            <label className="block text-[#a9bec6] mb-1.5">فیلدهای قابل ثبت برای این وضعیت:</label>
            <div className="space-y-1.5">
              {FIELD_TEMPLATES.map((f) => (
                <label key={f.key} className="flex items-center gap-2 text-[#a9bec6] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selectedFields.includes(f.key)}
                    onChange={() => toggleField(f.key)}
                    className="accent-teal-400"
                  />
                  <span>{f.label}</span>
                </label>
              ))}
            </div>
          </div>

          <button
            type="submit"
            disabled={saving}
            className="w-full rounded-xl bg-teal-500 hover:bg-teal-400 text-[#052023] font-bold py-2.5 cursor-pointer"
          >
            {saving ? 'در حال ثبت...' : 'افزودن به فهرست رسمی'}
          </button>
        </form>
      </div>
    </div>
  )
}
