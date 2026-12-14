import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { formatIsoToJalali, formatIsoToJalaliLong, formatMoney, toFaDigits } from '../jalali'
import JalaliDateInput from './JalaliDateInput'

const CHANNEL_LABELS = {
  call: 'تماس تلفنی',
  whatsapp: 'واتساپ',
  in_person: 'حضوری',
  sms: 'پیامک',
  internal: 'پیگیری داخلی',
}

const MODE_TABS = [
  {
    id: 'by_date',
    title: '📅 بر اساس تاریخ (روزانه)',
    subtitle: 'انتخاب روز و مشاهده تمام پیگیری‌ها و تغییرات ثبت‌شده',
  },
  {
    id: 'by_officer',
    title: '👤 بر اساس کارشناس',
    subtitle: 'بررسی میزان کارکرد امروز و کل هر کارشناس وصول',
  },
  {
    id: 'by_customer',
    title: '🏢 بر اساس مشتری',
    subtitle: 'جستجوی مشتری و مشاهده تمام تاریخچه پرونده',
  },
  {
    id: 'summary',
    title: '📊 آمار کلی',
    subtitle: 'نمودار نتایج پیگیری و وضعیت کلی پرونده‌ها',
  },
]

export default function ReportsView({ unit, refreshTrigger, onOpenCase }) {
  const [mode, setMode] = useState('by_date')

  // Mode 1: By Date
  const [selectedDate, setSelectedDate] = useState('')
  const [dateData, setDateData] = useState(null)
  const [dateLoading, setDateLoading] = useState(false)

  // Mode 2: By Officer
  const [officerPeriod, setOfficerPeriod] = useState('all')
  const [selectedOfficer, setSelectedOfficer] = useState('')
  const [officerSubTab, setOfficerSubTab] = useState('actions') // actions | cases
  const [officerData, setOfficerData] = useState(null)
  const [officerLoading, setOfficerLoading] = useState(false)

  // Mode 3: By Customer
  const [customerSearch, setCustomerSearch] = useState('')
  const [selectedCaseId, setSelectedCaseId] = useState(null)
  const [customerData, setCustomerData] = useState(null)
  const [customerLoading, setCustomerLoading] = useState(false)

  // Mode 4: Summary
  const [summaryData, setSummaryData] = useState(null)
  const [summaryLoading, setSummaryLoading] = useState(false)

  const [error, setError] = useState('')

  useEffect(() => {
    if (mode !== 'by_date') return
    let alive = true
    setDateLoading(true)
    setError('')
    api
      .reportByDate(selectedDate)
      .then((res) => {
        if (!alive) return
        setDateData(res)
        if (!selectedDate && res?.selected_date) {
          setSelectedDate(res.selected_date)
        }
      })
      .catch((err) => {
        if (alive) setError(err.message || 'خطا در دریافت گزارش روزانه')
      })
      .finally(() => {
        if (alive) setDateLoading(false)
      })
    return () => {
      alive = false
    }
  }, [mode, selectedDate, refreshTrigger])

  useEffect(() => {
    if (mode !== 'by_officer') return
    let alive = true
    setOfficerLoading(true)
    setError('')
    api
      .reportByOfficer({ username: selectedOfficer, period: officerPeriod })
      .then((res) => {
        if (!alive) return
        setOfficerData(res)
        if (!selectedOfficer && res?.officers?.length > 0) {
          setSelectedOfficer(res.officers[0].username)
        }
      })
      .catch((err) => {
        if (alive) setError(err.message || 'خطا در دریافت گزارش کارشناسان')
      })
      .finally(() => {
        if (alive) setOfficerLoading(false)
      })
    return () => {
      alive = false
    }
  }, [mode, officerPeriod, selectedOfficer, refreshTrigger])

  useEffect(() => {
    if (mode !== 'by_customer') return
    let alive = true
    setCustomerLoading(true)
    setError('')
    api
      .reportByCustomer({ search: customerSearch, case_id: selectedCaseId || '' })
      .then((res) => {
        if (!alive) return
        setCustomerData(res)
        if (!selectedCaseId && res?.customers?.length > 0) {
          setSelectedCaseId(res.customers[0].id)
        }
      })
      .catch((err) => {
        if (alive) setError(err.message || 'خطا در دریافت گزارش مشتری')
      })
      .finally(() => {
        if (alive) setCustomerLoading(false)
      })
    return () => {
      alive = false
    }
  }, [mode, customerSearch, selectedCaseId, refreshTrigger])

  useEffect(() => {
    if (mode !== 'summary') return
    let alive = true
    setSummaryLoading(true)
    setError('')
    api
      .reports()
      .then((res) => {
        if (alive) setSummaryData(res)
      })
      .catch((err) => {
        if (alive) setError(err.message || 'خطا در دریافت آمار کلی')
      })
      .finally(() => {
        if (alive) setSummaryLoading(false)
      })
    return () => {
      alive = false
    }
  }, [mode, refreshTrigger])

  function handleExportReportExcel() {
    const url = api.reportExportUrl({
      mode,
      date: selectedDate,
      username: selectedOfficer,
      period: officerPeriod,
      search: customerSearch,
      case_id: selectedCaseId || '',
      unit,
    })
    window.location.assign(url)
  }

  const maxActions = Math.max(1, ...(summaryData?.by_outcome || []).map((x) => x.action_count || 0))

  return (
    <div className="space-y-6">
      {/* Mode selector cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        {MODE_TABS.map((t) => {
          const active = mode === t.id
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setMode(t.id)}
              className={`text-right rounded-2xl border p-4 transition cursor-pointer ${
                active
                  ? 'border-teal-400 bg-teal-500/15 shadow-md'
                  : 'border-[#1f3a4a] bg-[#0d1d2a] hover:border-[#2e5266]'
              }`}
            >
              <div className={`text-base font-bold ${active ? 'text-teal-200' : 'text-[#eef6f7]'}`}>
                {t.title}
              </div>
              <div className="text-xs text-[#93acb6] mt-1 leading-relaxed">{t.subtitle}</div>
            </button>
          )
        })}
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>
      )}

      {/* MODE 1: BY DATE */}
      {mode === 'by_date' && (
        <div className="space-y-4">
          <div className="ui-card rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm font-bold text-[#eef6f7]">انتخاب تاریخ:</span>
              <div className="w-56">
                <JalaliDateInput
                  value={selectedDate || ''}
                  allowClear={false}
                  onChange={(iso) => setSelectedDate(iso)}
                />
              </div>
              {dateData?.selected_date && (
                <span className="text-xs text-teal-300 font-semibold">
                  نمایش روز: {formatIsoToJalaliLong(dateData.selected_date)}
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={handleExportReportExcel}
              className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 px-4 py-2 text-xs font-bold text-emerald-200 cursor-pointer"
            >
              📥 خروجی اکسل این روز
            </button>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            {/* Dates sidebar */}
            <div className="lg:col-span-4 ui-card rounded-2xl p-4 space-y-2.5 max-h-[650px] overflow-y-auto">
              <div className="text-sm font-bold text-[#eef6f7] pb-2 border-b border-[#1f3a4a]">
                روزهای دارای فعالیت ({toFaDigits((dateData?.dates || []).length)})
              </div>
              {(dateData?.dates || []).length === 0 ? (
                <div className="text-xs text-[#93acb6] py-6 text-center">هنوز فعالیتی ثبت نشده است.</div>
              ) : (
                dateData.dates.map((d) => {
                  const active = (dateData?.selected_date || selectedDate) === d.date
                  return (
                    <button
                      key={d.date}
                      type="button"
                      onClick={() => setSelectedDate(d.date)}
                      className={`w-full text-right rounded-xl border p-3 transition cursor-pointer ${
                        active
                          ? 'border-teal-400 bg-teal-500/15'
                          : 'border-[#1f3a4a] bg-[#081622] hover:border-[#2e5266]'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className={`font-bold text-sm ${active ? 'text-teal-200' : 'text-[#eef6f7]'}`}>
                          {formatIsoToJalaliLong(d.date)}
                        </span>
                        <span className="text-xs text-[#93acb6] num-fa">
                          {toFaDigits(d.unique_cases)} پرونده
                        </span>
                      </div>
                      <div className="text-xs text-[#b8cdd4] mt-1 num-fa">
                        {toFaDigits(d.action_count)} پیگیری · {toFaDigits(d.audit_count)} تغییر
                      </div>
                      {d.officers?.length > 0 && (
                        <div className="text-[11px] text-[#93acb6] mt-1 truncate">
                          کارشناسان: {d.officers.join('، ')}
                        </div>
                      )}
                    </button>
                  )
                })
              )}
            </div>

            {/* Events feed */}
            <div className="lg:col-span-8 ui-card rounded-2xl p-5 space-y-3.5 max-h-[650px] overflow-y-auto">
              <div className="flex items-center justify-between pb-2 border-b border-[#1f3a4a]">
                <h3 className="text-base font-bold text-[#eef6f7]">
                  تاریخچه کامل روز {dateData?.selected_date ? formatIsoToJalaliLong(dateData.selected_date) : ''}
                </h3>
                <span className="text-xs text-[#93acb6] num-fa">
                  {toFaDigits((dateData?.events || []).length)} رویداد ثبت‌شده
                </span>
              </div>

              {dateLoading ? (
                <div className="text-center py-10 text-sm text-[#93acb6]">در حال دریافت رویدادهای روز...</div>
              ) : (dateData?.events || []).length === 0 ? (
                <div className="text-center py-10 text-sm text-[#93acb6]">
                  در این تاریخ هیچ پیگیری یا تغییری ثبت نشده است.
                </div>
              ) : (
                dateData.events.map((ev) => (
                  <div
                    key={ev.id}
                    className="rounded-xl border border-[#1f3a4a] bg-[#081622] p-4 space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`px-2.5 py-0.5 rounded-full border text-xs font-bold ${
                            ev.kind === 'followup'
                              ? 'bg-teal-500/15 text-teal-200 border-teal-500/40'
                              : 'bg-sky-500/15 text-sky-200 border-sky-500/40'
                          }`}
                        >
                          {ev.kind === 'followup' ? 'ثبت پیگیری' : 'تغییر پرونده'}
                        </span>
                        <span className="font-bold text-[#eef6f7] text-sm">{ev.customer_name}</span>
                        {ev.branch_name && (
                          <span className="text-xs text-[#93acb6]">({ev.branch_name})</span>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="text-xs text-[#93acb6] num-fa">
                          {formatIsoToJalali(ev.timestamp, true)}
                        </span>
                        {onOpenCase && (
                          <button
                            type="button"
                            onClick={() => onOpenCase(ev.case_id)}
                            className="rounded-lg border border-teal-500/40 bg-teal-500/10 hover:bg-teal-500/20 px-2.5 py-1 text-xs text-teal-200 cursor-pointer"
                          >
                            باز کردن پرونده
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="text-xs text-[#b8cdd4] flex flex-wrap items-center gap-3">
                      <span>
                        ثبت‌کننده: <strong className="text-[#eef6f7]">{ev.actor_name}</strong>
                      </span>
                      {ev.details?.channel && (
                        <span>کانال: {CHANNEL_LABELS[ev.details.channel] || ev.details.channel}</span>
                      )}
                      <span className="text-teal-300 num-fa">بدهی: {formatMoney(ev.last_debt_rial, unit)}</span>
                    </div>

                    <div className="text-sm text-[#eef6f7]">{ev.summary}</div>
                    {ev.details?.note && (
                      <div className="text-xs text-[#b8cdd4] rounded-lg bg-[#0d1d2a] px-3 py-2 border border-[#1f3a4a]">
                        یادداشت: {ev.details.note}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* MODE 2: BY OFFICER */}
      {mode === 'by_officer' && (
        <div className="space-y-5">
          <div className="ui-card rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-bold text-[#eef6f7] ml-2">بازه بررسی:</span>
              {[
                { id: 'today', label: 'امروز' },
                { id: '7d', label: '۷ روز اخیر' },
                { id: '30d', label: '۳۰ روز اخیر' },
                { id: 'all', label: 'کل تاریخچه' },
              ].map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setOfficerPeriod(p.id)}
                  className={`px-3.5 py-1.5 rounded-xl text-xs font-semibold border transition cursor-pointer ${
                    officerPeriod === p.id
                      ? 'border-teal-400 bg-teal-500/20 text-teal-200'
                      : 'border-[#294453] bg-[#081622] text-[#b8cdd4]'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={handleExportReportExcel}
              className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 px-4 py-2 text-xs font-bold text-emerald-200 cursor-pointer"
            >
              📥 خروجی اکسل کارشناسان
            </button>
          </div>

          {/* Officer cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {(officerData?.officers || []).map((o) => {
              const active = selectedOfficer === o.username
              return (
                <button
                  key={o.username}
                  type="button"
                  onClick={() => setSelectedOfficer(o.username)}
                  className={`text-right rounded-2xl border p-4 transition cursor-pointer ${
                    active
                      ? 'border-teal-400 bg-teal-500/15 shadow-md'
                      : 'border-[#1f3a4a] bg-[#0d1d2a] hover:border-[#2e5266]'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-base text-[#eef6f7]">{o.full_name}</span>
                    <span className="text-xs px-2.5 py-0.5 rounded-full bg-teal-500/15 text-teal-200 border border-teal-500/30 num-fa">
                      امروز: {toFaDigits(o.today_actions)}
                    </span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 mt-3 text-xs">
                    <div className="rounded-lg bg-[#081622] p-2">
                      <div className="text-[#93acb6]">پیگیری‌ها</div>
                      <div className="font-bold text-[#eef6f7] mt-0.5 num-fa">{toFaDigits(o.total_actions)}</div>
                    </div>
                    <div className="rounded-lg bg-[#081622] p-2">
                      <div className="text-[#93acb6]">مشتریان</div>
                      <div className="font-bold text-[#eef6f7] mt-0.5 num-fa">{toFaDigits(o.followed_cases)}</div>
                    </div>
                    <div className="rounded-lg bg-[#081622] p-2">
                      <div className="text-[#93acb6]">تعهدات</div>
                      <div className="font-bold text-amber-300 mt-0.5 num-fa">
                        {toFaDigits(o.fulfilled_promises)}/{toFaDigits(o.total_promises)}
                      </div>
                    </div>
                  </div>
                </button>
              )
            })}
          </div>

          {/* Selected officer details */}
          {officerData?.selected_officer && (
            <div className="ui-card rounded-2xl overflow-hidden">
              <div className="px-5 py-3.5 border-b border-[#1f3a4a] bg-[#0d1d2a] flex flex-wrap items-center justify-between gap-3">
                <div className="font-bold text-base text-teal-200">
                  جزئیات عملکرد: {officerData.selected_officer.full_name}
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => setOfficerSubTab('actions')}
                    className={`px-3 py-1.5 rounded-lg cursor-pointer ${
                      officerSubTab === 'actions' ? 'bg-teal-500 text-[#052023] font-bold' : 'bg-[#081622] text-[#b8cdd4]'
                    }`}
                  >
                    فعالیت‌های ثبت‌شده ({toFaDigits((officerData.actions || []).length)})
                  </button>
                  <button
                    type="button"
                    onClick={() => setOfficerSubTab('cases')}
                    className={`px-3 py-1.5 rounded-lg cursor-pointer ${
                      officerSubTab === 'cases' ? 'bg-teal-500 text-[#052023] font-bold' : 'bg-[#081622] text-[#b8cdd4]'
                    }`}
                  >
                    پرونده‌های پیگیری‌شده ({toFaDigits((officerData.cases || []).length)})
                  </button>
                </div>
              </div>

              {officerLoading ? (
                <div className="text-center py-10 text-sm text-[#93acb6]">در حال بارگذاری جزئیات کارشناس...</div>
              ) : officerSubTab === 'actions' ? (
                <div className="p-4 space-y-2.5 max-h-[500px] overflow-y-auto">
                  {(officerData.actions || []).length === 0 ? (
                    <div className="text-center py-8 text-sm text-[#93acb6]">در این بازه فعالیتی ثبت نشده است.</div>
                  ) : (
                    officerData.actions.map((a) => (
                      <div
                        key={a.id}
                        className="rounded-xl border border-[#1f3a4a] bg-[#081622] p-3.5 flex flex-wrap items-start justify-between gap-3"
                      >
                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-bold text-[#eef6f7] text-sm">{a.customer_name}</span>
                            {a.branch_name && <span className="text-xs text-[#93acb6]">({a.branch_name})</span>}
                            <span className="text-xs text-teal-300 num-fa">{formatMoney(a.last_debt_rial, unit)}</span>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            {(a.outcomes || []).map((o, i) => (
                              <span
                                key={i}
                                className="px-2 py-0.5 rounded-lg bg-teal-500/10 border border-teal-500/25 text-teal-200 text-xs"
                              >
                                {o.custom_title ? `${o.outcome_label}: ${o.custom_title}` : o.outcome_label}
                              </span>
                            ))}
                          </div>
                          {a.note && <div className="text-xs text-[#b8cdd4]">{a.note}</div>}
                        </div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs text-[#93acb6] num-fa">
                            {formatIsoToJalali(a.occurred_at, true)}
                          </span>
                          {onOpenCase && (
                            <button
                              type="button"
                              onClick={() => onOpenCase(a.case_id)}
                              className="rounded-lg border border-teal-500/40 bg-teal-500/10 px-2.5 py-1 text-xs text-teal-200 cursor-pointer"
                            >
                              پرونده
                            </button>
                          )}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-right text-sm">
                    <thead className="bg-[#112534] text-[#b8cdd4] text-xs">
                      <tr>
                        <th className="px-4 py-3">مشتری</th>
                        <th className="px-4 py-3">شعبه</th>
                        <th className="px-4 py-3">بدهی</th>
                        <th className="px-4 py-3">وضعیت</th>
                        <th className="px-4 py-3">تعداد پیگیری</th>
                        <th className="px-4 py-3">عملیات</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1f3a4a]">
                      {(officerData.cases || []).map((c) => (
                        <tr key={c.id} className="hover:bg-[#112534]/60">
                          <td className="px-4 py-3 font-bold text-[#eef6f7]">{c.customer_name}</td>
                          <td className="px-4 py-3 text-xs text-[#b8cdd4]">{c.branch_name || '—'}</td>
                          <td className="px-4 py-3 text-teal-300 num-fa">{formatMoney(c.last_debt_rial, unit)}</td>
                          <td className="px-4 py-3 text-xs">{c.workflow_status_label}</td>
                          <td className="px-4 py-3 num-fa">{toFaDigits(c.action_count)}</td>
                          <td className="px-4 py-3">
                            {onOpenCase && (
                              <button
                                type="button"
                                onClick={() => onOpenCase(c.id)}
                                className="rounded-lg border border-teal-500/40 bg-teal-500/10 px-2.5 py-1 text-xs text-teal-200 cursor-pointer"
                              >
                                مشاهده
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* MODE 3: BY CUSTOMER */}
      {mode === 'by_customer' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-4 ui-card rounded-2xl p-4 space-y-3 max-h-[680px] flex flex-col">
            <input
              type="text"
              value={customerSearch}
              onChange={(e) => setCustomerSearch(e.target.value)}
              placeholder="جستجوی نام، کد یا شعبه مشتری..."
              className="w-full rounded-xl border border-[#294453] bg-[#081622] px-3.5 py-2.5 text-sm text-[#eef6f7]"
            />
            <div className="flex-1 overflow-y-auto space-y-2">
              {(customerData?.customers || []).length === 0 ? (
                <div className="text-center py-8 text-xs text-[#93acb6]">مشتری با سابقه پیگیری یافت نشد.</div>
              ) : (
                customerData.customers.map((c) => {
                  const active = selectedCaseId === c.id
                  return (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => setSelectedCaseId(c.id)}
                      className={`w-full text-right rounded-xl border p-3 transition cursor-pointer ${
                        active
                          ? 'border-teal-400 bg-teal-500/15'
                          : 'border-[#1f3a4a] bg-[#081622] hover:border-[#2e5266]'
                      }`}
                    >
                      <div className="font-bold text-sm text-[#eef6f7]">{c.customer_name}</div>
                      <div className="text-xs text-[#93acb6] mt-0.5 flex items-center justify-between">
                        <span>{c.branch_name || '—'}</span>
                        <span className="num-fa text-teal-300">{formatMoney(c.last_debt_rial, unit)}</span>
                      </div>
                      <div className="text-[11px] text-[#b8cdd4] mt-1 num-fa">
                        {c.workflow_status_label} · {toFaDigits(c.action_count)} پیگیری
                      </div>
                    </button>
                  )
                })
              )}
            </div>
          </div>

          <div className="lg:col-span-8 ui-card rounded-2xl p-5 space-y-4 max-h-[680px] overflow-y-auto">
            {customerLoading ? (
              <div className="text-center py-12 text-sm text-[#93acb6]">در حال دریافت تاریخچه مشتری...</div>
            ) : !customerData?.detail ? (
              <div className="text-center py-12 text-sm text-[#93acb6]">
                یک مشتری را از ستون سمت راست انتخاب کنید تا تمام تاریخچه او نمایش داده شود.
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#1f3a4a]">
                  <div>
                    <h3 className="text-lg font-bold text-[#eef6f7]">
                      {customerData.detail.case.customer_name}
                    </h3>
                    <div className="text-xs text-[#93acb6] mt-1">
                      کد: {toFaDigits(customerData.detail.case.customer_code || '—')} · شعبه:{' '}
                      {customerData.detail.case.branch_name || '—'} · بدهی:{' '}
                      <span className="text-teal-300 font-bold num-fa">
                        {formatMoney(customerData.detail.case.last_debt_rial, unit)}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={handleExportReportExcel}
                      className="rounded-xl border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 px-3.5 py-2 text-xs font-bold text-emerald-200 cursor-pointer"
                    >
                      📥 اکسل تاریخچه
                    </button>
                    {onOpenCase && (
                      <button
                        type="button"
                        onClick={() => onOpenCase(customerData.detail.case.id)}
                        className="rounded-xl bg-teal-500 hover:bg-teal-400 text-[#052023] font-bold px-3.5 py-2 text-xs cursor-pointer"
                      >
                        مشاهده مطالبات ماه به ماه و پرونده
                      </button>
                    )}
                  </div>
                </div>

                <div className="space-y-3">
                  {(customerData.timeline || []).length === 0 ? (
                    <div className="text-center py-8 text-sm text-[#93acb6]">
                      هنوز رویدادی برای این مشتری ثبت نشده است.
                    </div>
                  ) : (
                    customerData.timeline.map((ev) => (
                      <div key={ev.id} className="rounded-xl border border-[#1f3a4a] bg-[#081622] p-4 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <span
                            className={`px-2.5 py-0.5 rounded-full border font-bold ${
                              ev.kind === 'followup'
                                ? 'bg-teal-500/15 text-teal-200 border-teal-500/40'
                                : ev.kind === 'promise'
                                ? 'bg-amber-500/15 text-amber-200 border-amber-500/40'
                                : 'bg-sky-500/15 text-sky-200 border-sky-500/40'
                            }`}
                          >
                            {ev.kind === 'followup' ? 'ثبت پیگیری' : ev.kind === 'promise' ? 'تعهد پرداخت' : 'تغییر پرونده'}
                          </span>
                          <span className="text-[#93acb6] num-fa">
                            {formatIsoToJalali(ev.timestamp, true)} · {ev.actor_name}
                          </span>
                        </div>
                        <div className="text-sm font-semibold text-[#eef6f7]">{ev.summary}</div>
                        {ev.note && (
                          <div className="text-xs text-[#b8cdd4] rounded-lg bg-[#0d1d2a] px-3 py-2 border border-[#1f3a4a]">
                            {ev.note}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* MODE 4: SUMMARY */}
      {mode === 'summary' && (
        <div className="space-y-6">
          {summaryLoading ? (
            <div className="text-center py-12 text-sm text-[#93acb6]">در حال تهیه آمار کلی...</div>
          ) : (
            <>
              <div className="rounded-2xl border border-amber-500/30 bg-amber-500/10 px-5 py-3.5 text-sm text-amber-200">
                {summaryData?.note}
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                <div className="ui-card rounded-2xl p-5 space-y-4">
                  <h3 className="text-base font-bold text-[#eef6f7]">فراوانی نتایج پیگیری</h3>
                  {(summaryData?.by_outcome || []).length === 0 ? (
                    <div className="text-sm text-[#93acb6]">هنوز نتیجه‌ای ثبت نشده است.</div>
                  ) : (
                    <div className="space-y-3.5">
                      {summaryData.by_outcome.map((item) => (
                        <div key={item.outcome_code} className="space-y-1.5">
                          <div className="flex items-center justify-between text-sm">
                            <span className="text-[#eef6f7] font-medium">{item.outcome_label}</span>
                            <span className="text-xs text-[#93acb6] num-fa">
                              {toFaDigits(item.action_count)} ثبت · {toFaDigits(item.case_count)} پرونده (
                              {formatMoney(item.distinct_case_debt_rial, unit)})
                            </span>
                          </div>
                          <div className="h-2.5 rounded-full bg-[#081622] overflow-hidden">
                            <div
                              className="h-full bg-teal-400 rounded-full"
                              style={{ width: `${Math.round(((item.action_count || 0) / maxActions) * 100)}%` }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="ui-card rounded-2xl p-5 space-y-4">
                  <h3 className="text-base font-bold text-[#eef6f7]">توزیع وضعیت پرونده‌های وصول</h3>
                  {(summaryData?.by_status || []).length === 0 ? (
                    <div className="text-sm text-[#93acb6]">پرونده‌ای ثبت نشده است.</div>
                  ) : (
                    <div className="space-y-2.5">
                      {summaryData.by_status.map((s) => (
                        <div
                          key={s.workflow_status}
                          className="rounded-xl border border-[#1f3a4a] bg-[#081622] px-4 py-3 flex items-center justify-between text-sm"
                        >
                          <span className="font-bold text-[#eef6f7]">{s.workflow_status_label}</span>
                          <div className="text-[#b8cdd4] num-fa">
                            {toFaDigits(s.case_count)} پرونده · {formatMoney(s.total_debt_rial, unit)}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
