"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import SortTable from "../sort-table";
import { shortTomanText } from "../money-unit";
import { API, fa, request } from "./shared";

type DatePreset = "all_1405" | "last_90" | "last_30" | "custom";
type StatusFilter = "all" | "no_karamad" | "no_invoice" | "complete" | "pending_both";

const faDigits = (v: string | number | null | undefined) =>
  String(v ?? "").replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);

function todayIso(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function presetToRange(preset: DatePreset): { from: string; to: string } {
  const to = todayIso();
  if (preset === "all_1405") return { from: "2026-03-21", to: "" };
  const d = new Date();
  d.setDate(d.getDate() - (preset === "last_30" ? 30 : 90));
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  const iso = `${y}-${m}-${day}`;
  return { from: iso < "2026-03-21" ? "2026-03-21" : iso, to };
}

export function HybridExitTracking() {
  const [preset, setPreset] = useState<DatePreset>("all_1405");
  const [customFrom, setCustomFrom] = useState("2026-03-21");
  const [customTo, setCustomTo] = useState(() => todayIso());
  const [region, setRegion] = useState("");
  const [storeFilter, setStoreFilter] = useState("");
  const [orderStateFilter, setOrderStateFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [searchText, setSearchText] = useState("");

  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [selectedOrder, setSelectedOrder] = useState<any>(null);
  const [skuData, setSkuData] = useState<any>(null);
  const [skuLoading, setSkuLoading] = useState(false);
  const [skuError, setSkuError] = useState("");
  const [skuSearch, setSkuSearch] = useState("");

  const { fromDate, toDate } = useMemo(() => {
    if (preset === "custom") {
      return { fromDate: customFrom || "2026-03-21", toDate: customTo || "" };
    }
    const r = presetToRange(preset);
    return { fromDate: r.from, toDate: r.to };
  }, [preset, customFrom, customTo]);

  const load = useCallback(
    (refresh: boolean) => {
      setLoading(true);
      setError("");
      const qs = new URLSearchParams({ from_date: fromDate });
      if (toDate) qs.set("to_date", toDate);
      if (region) qs.set("region", region);
      if (refresh) qs.set("refresh", "true");
      request(`/distribution/hybrid-exit-vouchers?${qs.toString()}`)
        .then((d) => setData(d))
        .catch((e) => setError(e instanceof Error ? e.message : "دریافت اطلاعات حواله فروش ناموفق بود"))
        .finally(() => setLoading(false));
    },
    [fromDate, toDate, region],
  );

  useEffect(() => {
    load(false);
  }, [load]);

  const openSkus = useCallback((row: any) => {
    setSelectedOrder(row);
    setSkuData(null);
    setSkuError("");
    setSkuSearch("");
    setSkuLoading(true);
    request(`/distribution/hybrid-exit-vouchers/${row.order_id}/skus`)
      .then((d) => setSkuData(d))
      .catch((e) => setSkuError(e instanceof Error ? e.message : "دریافت ریز کالاها ناموفق بود"))
      .finally(() => setSkuLoading(false));
  }, []);

  const clearFilters = () => {
    setPreset("all_1405");
    setRegion("");
    setStoreFilter("");
    setOrderStateFilter("");
    setStatusFilter("all");
    setSearchText("");
  };

  const summary = data?.summary || {};
  const regions: string[] = data?.regions || [];
  const stores: string[] = data?.stores || [];
  const orderStates: { value: number; label: string }[] = data?.order_states || [];
  const byRegion: any[] = data?.by_region || [];
  const allRows: any[] = data?.rows || [];

  const filteredRows = useMemo(() => {
    const q = searchText.trim().toLocaleLowerCase("fa-IR");
    return allRows.filter((r) => {
      if (storeFilter && r.store_name !== storeFilter) return false;
      if (orderStateFilter && String(r.order_state) !== orderStateFilter) return false;
      if (statusFilter === "no_karamad" && r.has_karamad) return false;
      if (statusFilter === "no_invoice" && r.has_invoice) return false;
      if (statusFilter === "complete" && r.status !== "complete") return false;
      if (statusFilter === "pending_both" && r.status !== "pending_both") return false;
      if (q) {
        const hay = `${r.order_no} ${r.invoice_no_display} ${r.voucher_no_display} ${r.customer_name} ${r.region} ${r.karamad_code ?? ""}`.toLocaleLowerCase("fa-IR");
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [allRows, storeFilter, orderStateFilter, statusFilter, searchText]);

  const filteredSkus = useMemo(() => {
    const list: any[] = skuData?.skus || [];
    const q = skuSearch.trim().toLocaleLowerCase("fa-IR");
    if (!q) return list;
    return list.filter((s) => `${s.part_code} ${s.part_name}`.toLocaleLowerCase("fa-IR").includes(q));
  }, [skuData, skuSearch]);

  const excelHref = useMemo(() => {
    const qs = new URLSearchParams({ from_date: fromDate });
    if (toDate) qs.set("to_date", toDate);
    if (region) qs.set("region", region);
    return `${API()}/distribution/hybrid-exit-vouchers.xlsx?${qs.toString()}`;
  }, [fromDate, toDate, region]);

  const daysText = (d: number | null | undefined) =>
    d == null ? "—" : d === 0 ? "همان‌روز" : `${fa(d)} روز`;

  const daysCell = (d: number | null | undefined) =>
    d == null ? "—" : <b>{d === 0 ? "همان‌روز" : `${fa(d)} روز`}</b>;

  const hasActiveFilters =
    preset !== "all_1405" || Boolean(region || storeFilter || orderStateFilter || statusFilter !== "all" || searchText.trim());

  return (
    <div className="dist-page">
      <section className="cf-section dist-header">
        <div>
          <h2>حواله فروش هیبریدها (راهکاران ← کارآمد)</h2>
          <p>
            به ازای هر حواله فروش هیبریدها در راهکاران: تاریخ حواله فروش، تاریخ فاکتور فروش مرتبط در راهکاران و تاریخ ثبت خرید همان حواله در کارآمد. برای مشاهده ریز کالاها (SKU) روی هر ردیف کلیک کنید.
          </p>
        </div>
        <div className="distribution-controls">
          <button type="button" className="dist-toggle" disabled={loading} onClick={() => load(true)}>
            {loading ? "در حال به‌روزرسانی..." : "↻ به‌روزرسانی"}
          </button>
          <a className="dist-excel" href={excelHref}>
            ⬇ دانلود Excel
          </a>
        </div>
      </section>

      <section className="cf-section">
        <div className="cf-title">
          <div>
            <h3>فیلتر حواله‌های فروش</h3>
            <p>
              نمایش {fa(filteredRows.length)} از {fa(allRows.length)} حواله فروش
            </p>
          </div>
          {hasActiveFilters && (
            <button type="button" className="cheque-back" onClick={clearFilters}>
              × پاک کردن فیلترها
            </button>
          )}
        </div>
        <div className="distribution-controls" style={{ flexWrap: "wrap", gap: "10px" }}>
          <label>
            بازه زمانی:
            <select value={preset} onChange={(e) => setPreset(e.target.value as DatePreset)}>
              <option value="all_1405">کل سال ۱۴۰۵ (از ۱۴۰۵/۰۱/۰۱)</option>
              <option value="last_90">۹۰ روز اخیر</option>
              <option value="last_30">۳۰ روز اخیر</option>
              <option value="custom">بازه دلخواه</option>
            </select>
          </label>
          {preset === "custom" && (
            <>
              <label>
                از:
                <input type="date" value={customFrom} onChange={(e) => setCustomFrom(e.target.value)} />
              </label>
              <label>
                تا:
                <input type="date" value={customTo} onChange={(e) => setCustomTo(e.target.value)} />
              </label>
            </>
          )}
          <label>
            هیبرید / منطقه:
            <select value={region} onChange={(e) => setRegion(e.target.value)}>
              <option value="">همه هیبریدها</option>
              {regions.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </label>
          <label>
            انبار:
            <select value={storeFilter} onChange={(e) => setStoreFilter(e.target.value)}>
              <option value="">همه انبارها</option>
              {stores.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label>
            وضعیت حواله:
            <select value={orderStateFilter} onChange={(e) => setOrderStateFilter(e.target.value)}>
              <option value="">همه وضعیت‌ها</option>
              {orderStates.map((st) => (
                <option key={st.value} value={String(st.value)}>
                  {st.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            وضعیت ردیابی:
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}>
              <option value="all">همه ({fa(allRows.length)})</option>
              <option value="no_karamad">ثبت‌نشده در کارآمد ({fa(summary.without_karamad_count || 0)})</option>
              <option value="no_invoice">بدون فاکتور فروش ({fa(summary.without_invoice_count || 0)})</option>
              <option value="complete">تکمیل‌شده</option>
              <option value="pending_both">بدون فاکتور و کارآمد</option>
            </select>
          </label>
          <label>
            جستجو:
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="شماره حواله، فاکتور، مشتری..."
            />
          </label>
        </div>
      </section>

      {error ? (
        <div className="profile-warning">{error}</div>
      ) : !data ? (
        <div className="profile-loading">در حال دریافت حواله‌های فروش از راهکاران و تطبیق با کارآمد...</div>
      ) : (
        <>
          <section className="cf-section">
            <div className="cf-kpis">
              <article>
                <small>کل حواله‌های فروش هیبرید</small>
                <b>{fa(summary.total_orders || 0)}</b>
                <span>از {faDigits(data.from_date_jalali || "")}</span>
              </article>
              <article>
                <small>دارای فاکتور فروش راهکاران</small>
                <b>{fa(summary.with_invoice_count || 0)}</b>
                <span>{fa(summary.without_invoice_count || 0)} حواله بدون فاکتور فروش</span>
              </article>
              <article className={summary.without_karamad_count ? "cf-accent-red" : undefined}>
                <small>ثبت‌خرید در کارآمد</small>
                <b>
                  {fa(summary.with_karamad_count || 0)} ({fa(summary.karamad_percent || 0)}٪)
                </b>
                <span>{fa(summary.without_karamad_count || 0)} حواله ثبت‌نشده در کارآمد</span>
              </article>
              <article>
                <small>میانگین فاصله زمانی</small>
                <b>{summary.avg_days_order_to_karamad != null ? `${fa(summary.avg_days_order_to_karamad)} روز` : "—"}</b>
                <span>
                  حواله ← کارآمد • حواله ← فاکتور:{" "}
                  {summary.avg_days_order_to_invoice != null ? `${fa(summary.avg_days_order_to_invoice)} روز` : "—"}
                </span>
              </article>
            </div>
          </section>

          {!region && (
            <section className="cf-section">
              <div className="cf-title">
                <div>
                  <h3>خلاصه به تفکیک هیبرید / منطقه</h3>
                  <p>روی هر ردیف کلیک کنید تا جدول ریز حواله‌های فروش برای همان منطقه فیلتر شود.</p>
                </div>
              </div>
              <SortTable
                rows={byRegion}
                rowKey={(r) => r.region}
                onRowClick={(r) => setRegion(r.region)}
                initialSort="missing"
                placeholder="جستجوی منطقه..."
                columns={[
                  { key: "region", label: "هیبرید / منطقه", value: (r) => r.region, render: (r) => <b>{r.region}</b> },
                  { key: "cnt", label: "کل حواله فروش", value: (r) => r.order_count, render: (r) => fa(r.order_count) },
                  { key: "inv", label: "دارای فاکتور فروش", value: (r) => r.with_invoice_count, render: (r) => fa(r.with_invoice_count) },
                  { key: "kd", label: "ثبت‌شده در کارآمد", value: (r) => r.with_karamad_count, render: (r) => `${fa(r.with_karamad_count)} (${fa(r.karamad_percent)}٪)` },
                  {
                    key: "missing",
                    label: "ثبت‌نشده در کارآمد",
                    value: (r) => r.without_karamad_count,
                    className: (r) => (r.without_karamad_count > 0 ? "cf-debt" : undefined),
                    render: (r) => fa(r.without_karamad_count),
                  },
                  {
                    key: "oi",
                    label: "میانگین حواله←فاکتور",
                    value: (r) => r.avg_days_order_to_invoice ?? -999,
                    render: (r) => (r.avg_days_order_to_invoice != null ? `${fa(r.avg_days_order_to_invoice)} روز` : "—"),
                  },
                  {
                    key: "ok",
                    label: "میانگین حواله←کارآمد",
                    value: (r) => r.avg_days_order_to_karamad ?? -999,
                    render: (r) => (r.avg_days_order_to_karamad != null ? `${fa(r.avg_days_order_to_karamad)} روز` : "—"),
                  },
                ]}
              />
            </section>
          )}

          <section className="cf-section">
            <div className="cf-title">
              <div>
                <h3>ریز حواله‌های فروش {region ? `— ${region}` : ""}</h3>
                <p>روی هر حواله کلیک کنید تا تمام کالاها (SKU) و مقدار سفارش/خروج آن نمایش داده شود.</p>
              </div>
              {region && (
                <button type="button" className="cheque-back" onClick={() => setRegion("")}>
                  → نمایش همه هیبریدها
                </button>
              )}
            </div>
            <SortTable
              rows={filteredRows}
              rowKey={(r) => r.order_id}
              onRowClick={openSkus}
              initialSort="odate"
              placeholder="جستجو در جدول..."
              empty="حواله فروشی با این فیلترها یافت نشد."
              columns={[
                {
                  key: "ono",
                  label: "حواله فروش",
                  value: (r) => r.order_no,
                  render: (r) => (
                    <>
                      <b>{faDigits(r.order_no || "—")}</b>
                      <small>
                        {r.order_state_label}
                        {r.store_name ? ` • ${r.store_name}` : ""}
                      </small>
                    </>
                  ),
                },
                {
                  key: "cust",
                  label: "هیبرید / مشتری",
                  value: (r) => `${r.region} ${r.customer_name}`,
                  className: () => "cf-wrap",
                  render: (r) => (
                    <>
                      <b>{r.region}</b>
                      <small>{r.customer_name}</small>
                    </>
                  ),
                },
                {
                  key: "sku",
                  label: "SKU / مقدار",
                  value: (r) => r.ordered_qty,
                  render: (r) => (
                    <>
                      <b>{fa(r.sku_count)} کالا</b>
                      <small>{fa(r.ordered_qty)} عدد</small>
                    </>
                  ),
                },
                {
                  key: "odate",
                  label: "تاریخ حواله فروش",
                  value: (r) => r.order_date_iso,
                  render: (r) => (
                    <>
                      <b>{faDigits(r.order_date_jalali || "—")}</b>
                      {r.voucher_no_display && <small>خروج: {faDigits(r.voucher_no_display)}</small>}
                    </>
                  ),
                },
                {
                  key: "invdate",
                  label: "تاریخ فاکتور فروش (راهکاران)",
                  value: (r) => r.invoice_date_iso || "",
                  className: (r) => (!r.has_invoice ? "cf-debt" : undefined),
                  render: (r) =>
                    r.has_invoice ? (
                      <>
                        <b>{faDigits(r.invoice_date_jalali)}</b>
                        <small>
                          شماره {faDigits(r.invoice_no_display)}
                          {r.invoice_net_rial ? ` • ${shortTomanText(r.invoice_net_rial)}` : ""}
                        </small>
                      </>
                    ) : (
                      <span>ثبت نشده</span>
                    ),
                },
                {
                  key: "kddate",
                  label: "تاریخ ثبت خرید (کارآمد)",
                  value: (r) => r.karamad_date_iso || "",
                  className: (r) => (!r.has_karamad ? "cf-debt" : undefined),
                  render: (r) =>
                    r.has_karamad ? (
                      <>
                        <b>{faDigits(r.karamad_date_jalali)}</b>
                        <small>
                          سند {fa(r.karamad_code)} • {r.match_label}
                        </small>
                      </>
                    ) : (
                      <span>ثبت نشده</span>
                    ),
                },
                {
                  key: "d_o_inv",
                  label: "فاصله حواله تا فاکتور",
                  value: (r) => r.days_order_to_invoice ?? -99999,
                  render: (r) => <b>{daysText(r.days_order_to_invoice)}</b>,
                },
                {
                  key: "d_o_kd",
                  label: "فاصله حواله تا کارآمد",
                  value: (r) => r.days_order_to_karamad ?? -99999,
                  render: (r) => <b>{daysText(r.days_order_to_karamad)}</b>,
                },
                {
                  key: "d_inv_kd",
                  label: "فاصله فاکتور تا کارآمد",
                  value: (r) => r.days_invoice_to_karamad ?? -99999,
                  render: (r) => <b>{daysText(r.days_invoice_to_karamad)}</b>,
                },
                {
                  key: "d_oi",
                  label: "اختلاف حواله ← فاکتور (روز)",
                  value: (r) => r.days_order_to_invoice ?? null,
                  className: (r) => (r.days_order_to_invoice != null && r.days_order_to_invoice > 7 ? "cf-debt" : undefined),
                  render: (r) => daysCell(r.days_order_to_invoice),
                },
                {
                  key: "d_ik",
                  label: "اختلاف فاکتور ← کارآمد (روز)",
                  value: (r) => r.days_invoice_to_karamad ?? null,
                  className: (r) => (r.days_invoice_to_karamad != null && r.days_invoice_to_karamad > 7 ? "cf-debt" : undefined),
                  render: (r) => daysCell(r.days_invoice_to_karamad),
                },
                {
                  key: "d_ok",
                  label: "اختلاف حواله ← کارآمد (روز)",
                  value: (r) => r.days_order_to_karamad ?? null,
                  className: (r) => (r.days_order_to_karamad != null && r.days_order_to_karamad > 7 ? "cf-debt" : undefined),
                  render: (r) => daysCell(r.days_order_to_karamad),
                },
                {
                  key: "status",
                  label: "وضعیت",
                  value: (r) => r.status_label,
                  className: (r) => (r.status !== "complete" ? "cf-debt" : undefined),
                  render: (r) => <b>{r.status_label}</b>,
                },
              ]}
            />
          </section>
        </>
      )}

      {selectedOrder && (
        <div className="insight-backdrop" onClick={() => setSelectedOrder(null)}>
          <article className="insight-modal blue" onClick={(e) => e.stopPropagation()} style={{ maxWidth: "820px", width: "94vw" }}>
            <button aria-label="بستن" onClick={() => setSelectedOrder(null)}>
              ×
            </button>
            <header>
              <small>ریز کالاهای حواله فروش (SKU)</small>
              <h2>
                حواله فروش {faDigits(selectedOrder.order_no)} — {selectedOrder.region}
              </h2>
              <p>
                {selectedOrder.customer_name}
                {selectedOrder.store_name ? ` • ${selectedOrder.store_name}` : ""} • وضعیت: {selectedOrder.order_state_label}
              </p>
            </header>
            <section>
              <div>
                <small>تاریخ حواله فروش</small>
                <b>{faDigits(selectedOrder.order_date_jalali || "—")}</b>
              </div>
              <div>
                <small>تاریخ فاکتور فروش</small>
                <b>{selectedOrder.has_invoice ? faDigits(selectedOrder.invoice_date_jalali) : "ثبت نشده"}</b>
              </div>
              <div>
                <small>تاریخ ثبت خرید کارآمد</small>
                <b>{selectedOrder.has_karamad ? faDigits(selectedOrder.karamad_date_jalali) : "ثبت نشده"}</b>
              </div>
              <div>
                <small>حواله ← فاکتور</small>
                <b>{daysText(selectedOrder.days_order_to_invoice)}</b>
              </div>
              <div>
                <small>فاکتور ← کارآمد</small>
                <b>{daysText(selectedOrder.days_invoice_to_karamad)}</b>
              </div>
              <div>
                <small>حواله ← کارآمد</small>
                <b>{daysText(selectedOrder.days_order_to_karamad)}</b>
              </div>
              <div>
                <small>تعداد SKU / جمع تعداد</small>
                <b>
                  {fa(skuData?.sku_count ?? selectedOrder.sku_count)} کالا • {fa(skuData?.total_ordered_qty ?? selectedOrder.ordered_qty)} عدد
                </b>
              </div>
            </section>

            {skuLoading ? (
              <div className="profile-loading">در حال دریافت ریز SKU از راهکاران...</div>
            ) : skuError ? (
              <div className="profile-warning">{skuError}</div>
            ) : (
              <div className="insight-records">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px", marginBottom: "8px" }}>
                  <h3 style={{ margin: 0 }}>فهرست کالاها ({fa(filteredSkus.length)} قلم)</h3>
                  <input
                    type="text"
                    value={skuSearch}
                    onChange={(e) => setSkuSearch(e.target.value)}
                    placeholder="جستجوی کد یا نام کالا..."
                    style={{ padding: "6px 10px", borderRadius: "8px", border: "1px solid var(--line, #cbd5e1)" }}
                  />
                </div>
                <div style={{ maxHeight: "360px", overflowY: "auto" }}>
                  <table>
                    <thead>
                      <tr>
                        <th>ردیف</th>
                        <th>کد کالا (SKU)</th>
                        <th>نام کالا</th>
                        <th>مقدار حواله</th>
                        <th>خارج‌شده</th>
                        <th>مانده</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredSkus.map((s: any) => (
                        <tr key={s.detail_id}>
                          <td>{fa(s.row_no)}</td>
                          <td>
                            <b>{faDigits(s.part_code)}</b>
                          </td>
                          <td>{s.part_name}</td>
                          <td>{fa(s.ordered_qty)}</td>
                          <td>{fa(s.issued_qty)}</td>
                          <td className={s.remaining_qty > 0 ? "cf-debt" : undefined}>{fa(s.remaining_qty)}</td>
                        </tr>
                      ))}
                      {filteredSkus.length > 0 && (
                        <tr>
                          <td colSpan={3}>
                            <b>جمع کل</b>
                          </td>
                          <td>
                            <b>{fa(filteredSkus.reduce((a: number, s: any) => a + Number(s.ordered_qty || 0), 0))}</b>
                          </td>
                          <td>
                            <b>{fa(filteredSkus.reduce((a: number, s: any) => a + Number(s.issued_qty || 0), 0))}</b>
                          </td>
                          <td>
                            <b>{fa(filteredSkus.reduce((a: number, s: any) => a + Number(s.remaining_qty || 0), 0))}</b>
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </article>
        </div>
      )}
    </div>
  );
}
