"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import SortTable from "../sort-table";
import { shortTomanText } from "../money-unit";
import "./supplier-prepayments.css";

const API = () => `/api/v1/finance`;
const nf = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
const nf2 = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 2 });
const fa = (v: number | null | undefined = 0) => nf.format(v || 0);
const toman = (rial: number | null | undefined = 0) => nf.format(Math.round((rial || 0) / 10));
const faDigits = (v: string | null | undefined) =>
  String(v || "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);
const REFRESH_MS = 5 * 60 * 1000;
const currentYear = () =>
  Number(
    new Intl.DateTimeFormat("en-US-u-ca-persian", { year: "numeric" })
      .formatToParts(new Date())
      .find((p) => p.type === "year")?.value || 1405,
  );

async function getJson(path: string) {
  const r = await fetch(`${API()}${path}`);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(j.detail || `خطای ${r.status}`);
  return j;
}

function useLive(path: string) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [at, setAt] = useState<Date | null>(null);

  const load = useCallback(
    (refresh: boolean) => {
      setLoading(true);
      const sep = path.includes("?") ? "&" : "?";
      getJson(`${path}${refresh ? `${sep}refresh=true` : ""}`)
        .then((j) => {
          setData(j);
          setError("");
          setAt(new Date());
        })
        .catch((e) => setError(e instanceof Error ? e.message : "خطا"))
        .finally(() => setLoading(false));
    },
    [path],
  );

  useEffect(() => {
    setData(null);
    load(false);
    const id = window.setInterval(() => load(true), REFRESH_MS);
    return () => window.clearInterval(id);
  }, [load]);

  return { data, error, loading, at, reload: () => load(true) };
}

function LiveBar({
  at,
  loading,
  reload,
  scope,
  year,
}: {
  at: Date | null;
  loading: boolean;
  reload: () => void;
  scope: "domestic" | "foreign";
  year: number;
}) {
  return (
    <div className="sp-live">
      <span className={`sp-dot${loading ? " busy" : ""}`} />
      <small>
        {loading
          ? "در حال خواندن از راهکاران…"
          : at
            ? `زنده از راهکاران · آخرین به‌روزرسانی ${at.toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit" })} · هر ۵ دقیقه`
            : "…"}
      </small>
      <button type="button" onClick={reload} disabled={loading}>
        ↻ به‌روزرسانی
      </button>
      <a href={`${API()}/supplier-prepayments/${scope}.xlsx?from_year=${year}`}>⬇ Excel این تب</a>
      <a href={`${API()}/supplier-prepayments/all.xlsx?from_year=${year}`}>⬇ Excel کامل</a>
    </div>
  );
}

function Kpi({
  label,
  value,
  hint,
  tone = "",
  active,
  onClick,
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: string;
  active?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      className={`sp-kpi ${tone}${active ? " active" : ""}`}
      onClick={onClick}
      disabled={!onClick}
    >
      <small>{label}</small>
      <b>{value}</b>
      {hint && <span>{hint}</span>}
    </button>
  );
}

function statusTone(status: string) {
  if (status === "no_receipt" || status === "open_unsettled") return "follow";
  if (status === "unposted_or_no_invoice" || status === "partial_receipt" || status === "partial_settled") return "watch";
  if (status === "settled") return "muted";
  return "good";
}

export default function SupplierPrepaymentsPage() {
  const [tab, setTab] = useState<"domestic" | "foreign">("domestic");
  const thisYear = currentYear();
  const [year, setYear] = useState<number>(thisYear);
  const years = useMemo(() => Array.from({ length: thisYear - 1399 }, (_, i) => thisYear - i), [thisYear]);

  return (
    <div className="sp-page">
      <div className="sp-tabs">
        <div className="sp-tab-group" role="tablist">
          <button
            role="tab"
            aria-selected={tab === "domestic"}
            className={tab === "domestic" ? "active" : ""}
            onClick={() => setTab("domestic")}
          >
            تامین‌کنندگان داخلی (۵۱۱۰۰۲)
            <small>پیش‌پرداخت، پیش‌فاکتور، ورود کالا، فاکتور خرید و چک‌ها</small>
          </button>
          <button
            role="tab"
            aria-selected={tab === "foreign"}
            className={tab === "foreign" ? "active" : ""}
            onClick={() => setTab("foreign")}
          >
            سفارشات خارجی (۱۲۱۰۰۶)
            <small>پیش‌پرداخت ارزی/ریالی سفارشات خارجی به تفکیک پرونده و کالا</small>
          </button>
        </div>
        <label className="sp-year">
          از ابتدای سال
          <select value={year} onChange={(e) => setYear(Number(e.target.value))}>
            {years.map((y) => (
              <option key={y} value={y}>
                {faDigits(String(y))}
              </option>
            ))}
          </select>
        </label>
      </div>

      {tab === "domestic" ? <DomesticTab year={year} /> : <ForeignTab year={year} />}
    </div>
  );
}

// ------------------------------------------------------------ تامین‌کنندگان داخلی (۵۱۱۰۰۲)
type DomFilter = "prepaid" | "no_receipt" | "partial_receipt" | "unposted_or_no_invoice" | "all";

function DomesticTab({ year }: { year: number }) {
  const [filter, setFilter] = useState<DomFilter>("prepaid");
  const onlyPrepaid = filter !== "all";
  const { data, error, loading, at, reload } = useLive(
    `/supplier-prepayments/domestic?from_year=${year}&only_prepaid=${onlyPrepaid}`,
  );
  const [selectedDl, setSelectedDl] = useState<string | null>(null);

  const allRows: any[] = data?.suppliers || [];
  const t = data?.totals || {};

  const rows = useMemo(() => {
    if (filter === "all" || filter === "prepaid") return allRows;
    return allRows.filter((r) => r.status === filter);
  }, [allRows, filter]);

  return (
    <>
      <LiveBar at={at} loading={loading} reload={reload} scope="domestic" year={year} />
      {error && <div className="profile-warning">{error}</div>}
      {!data && !error && <div className="sp-loading">در حال خواندن پیش‌پرداخت‌های داخلی از راهکاران…</div>}
      {data && (
        <>
          <div className="sp-kpis">
            <Kpi
              label="تامین‌کنندگان با پیش‌پرداخت باز"
              value={fa(t.prepaid_count)}
              hint={`از ابتدای ${faDigits(String(year))}`}
              tone="good"
              active={filter === "prepaid"}
              onClick={() => setFilter("prepaid")}
            />
            <Kpi
              label="جمع مانده پیش‌پرداخت"
              value={shortTomanText(t.total_balance_rial)}
              hint={`${toman(t.total_balance_rial)} تومان`}
              tone="good"
            />
            <Kpi
              label="چک‌های پرداختی در جریان"
              value={shortTomanText(t.open_cheque_rial)}
              hint={`${fa(t.open_cheque_count)} فقره چک باز`}
              tone="watch"
            />
            <Kpi
              label="ورود خورده · بدون فاکتور/سند"
              value={fa(t.unposted_or_no_invoice_count)}
              hint="رسید ثبت‌شده بدون فاکتور یا سند حسابداری"
              tone="watch"
              active={filter === "unposted_or_no_invoice"}
              onClick={() => setFilter(filter === "unposted_or_no_invoice" ? "prepaid" : "unposted_or_no_invoice")}
            />
            <Kpi
              label="بدون ورود کالا"
              value={fa(t.no_receipt_count)}
              hint="پرداخت انجام شده ولی رسیدی ثبت نشده"
              tone="follow"
              active={filter === "no_receipt"}
              onClick={() => setFilter(filter === "no_receipt" ? "prepaid" : "no_receipt")}
            />
          </div>

          <div className="sp-filters">
            {(
              [
                ["prepaid", "همه پیش‌پرداخت‌دارها"],
                ["no_receipt", "بدون ورود کالا"],
                ["partial_receipt", "ورود ناقص"],
                ["unposted_or_no_invoice", "ورود بدون فاکتور/سند"],
                ["all", "همه تامین‌کنندگان ۵۱۱۰۰۲"],
              ] as [DomFilter, string][]
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                className={filter === k ? "active" : ""}
                onClick={() => setFilter(k)}
              >
                {lbl}
              </button>
            ))}
          </div>

          <SortTable
            rows={rows}
            rowKey={(r: any) => r.dl_code}
            initialSort="balance"
            onRowClick={(r: any) => setSelectedDl(r.dl_code)}
            placeholder="نام تامین‌کننده، کد تفصیلی، شماره پیش‌فاکتور…"
            columns={[
              {
                key: "code",
                label: "کد تفصیلی",
                value: (r: any) => r.dl_code,
                render: (r: any) => <b className="sp-num">{faDigits(r.dl_code)}</b>,
              },
              {
                key: "name",
                label: "نام تامین‌کننده",
                value: (r: any) => r.supplier_name,
                className: () => "cf-wrap",
              },
              {
                key: "balance",
                label: "مانده پیش‌پرداخت (تومان)",
                value: (r: any) => r.balance_rial,
                render: (r: any) => (
                  <span className="sp-num">
                    <b>{toman(r.balance_rial)}</b>
                    <small className="sp-sub">{shortTomanText(r.balance_rial)}</small>
                  </span>
                ),
              },
              {
                key: "payments",
                label: "پرداخت نقدی/بانکی (تومان)",
                value: (r: any) => r.payment_rial,
                render: (r: any) => (
                  <span className="sp-num">
                    {toman(r.payment_rial)}
                    <small className="sp-sub">{fa(r.payment_count)} فقره</small>
                  </span>
                ),
              },
              {
                key: "cheques",
                label: "چک در جریان (تومان)",
                value: (r: any) => r.open_cheque_rial,
                render: (r: any) => (
                  <span className="sp-num">
                    {toman(r.open_cheque_rial)}
                    <small className="sp-sub">
                      {fa(r.open_cheque_count)} باز / {fa(r.cheque_count)} کل
                    </small>
                  </span>
                ),
              },
              {
                key: "proformas",
                label: "پیش‌فاکتورهای شناسایی‌شده",
                value: (r: any) => (r.proforma_refs || []).join(" "),
                render: (r: any) =>
                  r.proforma_refs?.length ? (
                    <div className="sp-refs">
                      {r.proforma_refs.slice(0, 4).map((p: string) => (
                        <span key={p} className="sp-ref-tag">
                          {faDigits(p)}
                        </span>
                      ))}
                      {r.proforma_refs.length > 4 && (
                        <span className="sp-ref-tag">+{fa(r.proforma_refs.length - 4)}</span>
                      )}
                    </div>
                  ) : (
                    "—"
                  ),
              },
              {
                key: "orders",
                label: "سفارش / استعلام",
                value: (r: any) => r.order_count,
                render: (r: any) => (
                  <span className="sp-num">
                    {fa(r.order_count)} سفارش
                    <small className="sp-sub">{fa(r.quotation_count)} استعلام</small>
                  </span>
                ),
              },
              {
                key: "receipts",
                label: "ورود انبار",
                value: (r: any) => r.permanent_receipt_count + r.temp_receipt_count,
                render: (r: any) => (
                  <span className="sp-num">
                    {fa(r.permanent_receipt_count)} دائم · {fa(r.temp_receipt_count)} موقت
                    {r.unposted_receipt_count > 0 && (
                      <small className="sp-sub">{fa(r.unposted_receipt_count)} سندنخورده</small>
                    )}
                  </span>
                ),
              },
              {
                key: "invoices",
                label: "فاکتور خرید",
                value: (r: any) => r.invoice_count,
                render: (r: any) => (
                  <span className="sp-num">
                    {fa(r.invoice_count)} فاکتور
                    {r.invoice_rial > 0 && <small className="sp-sub">{shortTomanText(r.invoice_rial)}</small>}
                  </span>
                ),
              },
              {
                key: "status",
                label: "وضعیت",
                value: (r: any) => r.status_label,
                render: (r: any) => <span className={`sp-badge ${statusTone(r.status)}`}>{r.status_label}</span>,
              },
              {
                key: "act",
                label: "جزئیات",
                value: (r: any) => r.dl_code,
                render: (r: any) => (
                  <button
                    type="button"
                    className="sp-btn-sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      setSelectedDl(r.dl_code);
                    }}
                  >
                    جزئیات
                  </button>
                ),
              },
            ]}
          />
          <p className="sp-note">{data.rule}</p>
        </>
      )}

      {selectedDl && <DomesticModal dlCode={selectedDl} year={year} onClose={() => setSelectedDl(null)} />}
    </>
  );
}

function attUrl(id: number) {
  return `${API()}/supplier-prepayments/attachments/${id}`;
}

function formatBytes(bytes: number) {
  if (!bytes) return "—";
  if (bytes < 1024) return `${fa(bytes)} B`;
  if (bytes < 1024 * 1024) return `${fa(Math.round(bytes / 1024))} KB`;
  return `${nf2.format(bytes / (1024 * 1024))} MB`;
}

function FilesAndNotesView({ attachments, notes }: { attachments: any[]; notes: any[] }) {
  return (
    <>
      <h4 className="sp-section-title">فایل‌های پیوست ({fa(attachments.length)})</h4>
      <div className="sp-tbl-wrap">
        <table className="sp-tbl">
          <thead>
            <tr>
              <th>سند مرجع</th>
              <th>عنوان</th>
              <th>نام فایل</th>
              <th>حجم</th>
              <th>تاریخ ثبت</th>
              <th>مشاهده / دانلود</th>
            </tr>
          </thead>
          <tbody>
            {attachments.length === 0 ? (
              <tr>
                <td colSpan={6}>فایل پیوستی در راهکاران ثبت نشده است</td>
              </tr>
            ) : (
              attachments.map((a: any) => (
                <tr key={a.attachment_id}>
                  <td>
                    <span className="sp-badge muted">{a.entity_label}</span>{" "}
                    <small className="sp-sub">{faDigits(a.doc_label)}</small>
                  </td>
                  <td>{a.title || "—"}</td>
                  <td>{a.file_name}</td>
                  <td className="sp-num">{formatBytes(a.size_bytes)}</td>
                  <td className="sp-num">{faDigits(a.date_jalali)}</td>
                  <td>
                    <a
                      className="sp-att-link"
                      href={attUrl(a.attachment_id)}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      📎 مشاهده / دانلود
                    </a>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <h4 className="sp-section-title">یادداشت‌های راهکاران ({fa(notes.length)})</h4>
      <div className="sp-tbl-wrap">
        <table className="sp-tbl">
          <thead>
            <tr>
              <th>سند مرجع</th>
              <th>تاریخ</th>
              <th>عنوان یادداشت</th>
              <th>متن یادداشت</th>
            </tr>
          </thead>
          <tbody>
            {notes.length === 0 ? (
              <tr>
                <td colSpan={4}>یادداشتی ثبت نشده است</td>
              </tr>
            ) : (
              notes.map((n: any) => (
                <tr key={n.note_id}>
                  <td>
                    <span className="sp-badge muted">{n.entity_label}</span>{" "}
                    <small className="sp-sub">{faDigits(n.doc_label)}</small>
                  </td>
                  <td className="sp-num">{faDigits(n.date_jalali)}</td>
                  <td>{n.title || "—"}</td>
                  <td>{n.description}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}

function DomesticModal({ dlCode, year, onClose }: { dlCode: string; year: number; onClose: () => void }) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  const [subtab, setSubtab] = useState<"workflow" | "proformas" | "items" | "payments" | "cheques" | "files">("workflow");
  const [selectedDoc, setSelectedDoc] = useState<{
    type: string;
    id: number;
    label: string;
    number: string;
    highlightPartCode?: string;
  } | null>(null);

  useEffect(() => {
    let alive = true;
    setData(null);
    setError("");
    getJson(`/supplier-prepayments/domestic/${encodeURIComponent(dlCode)}?from_year=${year}`)
      .then((j) => {
        if (!alive) return;
        setData(j);
        setSubtab((j?.workflow?.length || j?.unlinked_prepayments?.length) ? "workflow" : "proformas");
      })
      .catch((e) => alive && setError(e instanceof Error ? e.message : "خطا"));
    return () => {
      alive = false;
    };
  }, [dlCode, year]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (selectedDoc) setSelectedDoc(null);
        else onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, selectedDoc]);

  if (typeof document === "undefined") return null;

  return createPortal(
    <div className="sp-modal-backdrop" onClick={onClose}>
      <div className="sp-modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <div className="sp-modal-head">
          <div>
            <small>تفصیلی {faDigits(dlCode)} · معین ۵۱۱۰۰۲</small>
            <h3>{data?.supplier?.supplier_name || "در حال بارگذاری…"}</h3>
            {data?.supplier && (
              <div className="sp-modal-summary">
                <span>
                  بدهکار: <b>{toman(data.supplier.debit_rial)} ت</b>
                </span>
                <span>
                  بستانکار: <b>{toman(data.supplier.credit_rial)} ت</b>
                </span>
                <span>
                  مانده پیش‌پرداخت: <b>{toman(data.supplier.balance_rial)} ت</b>
                </span>
              </div>
            )}
          </div>
          <button type="button" className="sp-close" onClick={onClose} aria-label="بستن">
            ✕
          </button>
        </div>

        <div className="sp-subtabs">
          <button type="button" className={subtab === "workflow" ? "active" : ""} onClick={() => setSubtab("workflow")}>
            روال تدارکات ({fa(data?.workflow?.length || 0)})
          </button>
          <button type="button" className={subtab === "proformas" ? "active" : ""} onClick={() => setSubtab("proformas")}>
            پیش‌فاکتورها و تطبیق پرداخت ({fa(data?.proformas?.length || 0)})
          </button>
          <button type="button" className={subtab === "items" ? "active" : ""} onClick={() => setSubtab("items")}>
            اقلام کالا / ورود / فاکتور / فی ({fa(data?.items?.length || 0)})
          </button>
          <button type="button" className={subtab === "payments" ? "active" : ""} onClick={() => setSubtab("payments")}>
            پرداخت‌ها ({fa(data?.payments?.length || 0)})
          </button>
          <button type="button" className={subtab === "cheques" ? "active" : ""} onClick={() => setSubtab("cheques")}>
            چک‌های پرداختی ({fa(data?.cheques?.length || 0)})
          </button>
          <button type="button" className={subtab === "files" ? "active" : ""} onClick={() => setSubtab("files")}>
            یادداشت‌ها و فایل‌های پیوست ({fa((data?.attachments?.length || 0) + (data?.notes?.length || 0))})
          </button>
        </div>

        <div className="sp-modal-body">
          {error && <div className="profile-warning">{error}</div>}
          {!data && !error && <div className="sp-loading">در حال خواندن پرونده تامین‌کننده از راهکاران…</div>}

          {data && subtab === "workflow" && (
            <div className="sp-flow-list">
              {(!data.workflow || data.workflow.length === 0) && (!data.unlinked_prepayments || data.unlinked_prepayments.length === 0) ? (
                <div className="sp-loading">سفارش خرید یا پیش‌پرداختی برای این تامین‌کننده در بازه انتخاب‌شده ثبت نشده است</div>
              ) : (
                <>
                  {(data.workflow || []).map((w: any) => {
                    const st = w.stages || {};
                    const steps = [
                      { type: "purchase_request", label: "درخواست خرید", val: st.purchase_request },
                      { type: "inquiry", label: "استعلام قیمت", val: st.inquiry },
                      { type: "quotation", label: "پیش‌فاکتور", val: st.quotation },
                      { type: "order", label: "سفارش خرید", val: st.order },
                      { type: "receipt", label: "رسید انبار", val: st.receipt },
                      { type: "invoice", label: "فاکتور خرید", val: st.invoice },
                    ];
                    return (
                      <div key={w.order_item_id} className="sp-flow-card">
                        <div className="sp-flow-head">
                          <div>
                            <b>{w.part_name}</b>{" "}
                            <small className="sp-sub">کد: {faDigits(w.part_code)} · سفارش {nf2.format(w.ordered_qty)} {w.unit} · ورود {nf2.format(w.received_qty)} {w.unit}</small>
                          </div>
                          <span className={`sp-badge ${w.invoice_status === "فاکتور ثبت شده" ? "good" : w.invoice_status === "ورود نخورده" ? "follow" : "watch"}`}>
                            {w.invoice_status}
                          </span>
                        </div>
                        <div className="sp-flow">
                          {steps.map((step, idx) => (
                            <div key={step.label} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                              {idx > 0 && <span className="sp-step-arrow">←</span>}
                              {step.val?.id ? (
                                <button
                                  type="button"
                                  className="sp-step done clickable"
                                  title={`مشاهده جزئیات ${step.label} #${step.val.number}`}
                                  onClick={() =>
                                    setSelectedDoc({
                                      type: step.type,
                                      id: step.val.id,
                                      label: step.label,
                                      number: step.val.number,
                                      highlightPartCode: w.part_code,
                                    })
                                  }
                                >
                                  <small>{step.label} ↗</small>
                                  <b>#{faDigits(step.val.number)}</b>
                                  {step.val.date_jalali && <small>{faDigits(step.val.date_jalali)}</small>}
                                </button>
                              ) : (
                                <div className={`sp-step ${step.val ? "done" : "miss"}`}>
                                  <small>{step.label}</small>
                                  <b>{step.val ? `#${faDigits(step.val.number)}` : "ثبت نشده"}</b>
                                  {step.val?.date_jalali && <small>{faDigits(step.val.date_jalali)}</small>}
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                        {(w.matched_payments?.length > 0 || w.attachments?.length > 0) && (
                          <div className="sp-att-list">
                            {w.matched_payments?.map((mp: any, i: number) => (
                              <span key={`${mp.kind}-${mp.number}-${i}`} className="sp-ref-tag">
                                {mp.kind} {faDigits(mp.number)} ({faDigits(mp.date_jalali)} · {toman(mp.amount_rial)} ت)
                              </span>
                            ))}
                            {w.attachments?.map((a: any) => (
                              <a
                                key={a.attachment_id}
                                className="sp-att-link"
                                href={attUrl(a.attachment_id)}
                                target="_blank"
                                rel="noopener noreferrer"
                              >
                                📎 {a.file_name}
                              </a>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}

                  {data.unlinked_prepayments?.length > 0 && (
                    <div className="sp-flow-card">
                      <div className="sp-flow-head">
                        <div>
                          <b>پیش‌پرداخت‌ها و چک‌های مستقل / بدون لینک به سفارش ({fa(data.unlinked_prepayments.length)} مورد)</b>
                          <small className="sp-sub">این پرداخت‌ها یا چک‌ها برای تأمین‌کننده ثبت شده‌اند اما به هیچ سفارش یا پیش‌فاکتور سیستمی در روال بالا لینک نشده‌اند.</small>
                        </div>
                      </div>
                      <div className="sp-tbl-wrap">
                        <table className="sp-tbl">
                          <thead>
                            <tr>
                              <th>نوع</th>
                              <th>شماره / سریال</th>
                              <th>تاریخ / سررسید</th>
                              <th>مبلغ (تومان)</th>
                              <th>پیش‌فاکتور (از شرح)</th>
                              <th>شرح و پیوست‌ها</th>
                            </tr>
                          </thead>
                          <tbody>
                            {data.unlinked_prepayments.map((up: any, idx: number) => (
                              <tr key={`${up.kind}-${up.id}-${idx}`}>
                                <td>
                                  <span className={`sp-badge ${up.kind === "چک" ? (up.is_open ? "watch" : "good") : "muted"}`}>
                                    {up.kind === "چک" ? `چک (${up.status_label})` : up.status_label}
                                  </span>
                                </td>
                                <td className="sp-num"><b>{faDigits(up.number)}</b></td>
                                <td className="sp-num">{faDigits(up.date_jalali)}</td>
                                <td className="sp-num"><b>{toman(up.amount_rial)} ت</b></td>
                                <td>
                                  {up.proforma_refs?.length ? (
                                    <div className="sp-refs">
                                      {up.proforma_refs.map((r: string) => (
                                        <span key={r} className="sp-ref-tag">{faDigits(r)}</span>
                                      ))}
                                    </div>
                                  ) : "—"}
                                </td>
                                <td>
                                  <div>{up.description || "—"}</div>
                                  {up.attachments?.length > 0 && (
                                    <div className="sp-att-list" style={{ marginTop: 4 }}>
                                      {up.attachments.map((a: any) => (
                                        <a key={a.attachment_id} className="sp-att-link" href={attUrl(a.attachment_id)} target="_blank" rel="noopener noreferrer">
                                          📎 {a.file_name}
                                        </a>
                                      ))}
                                    </div>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {data && subtab === "proformas" && (
            <div className="sp-tbl-wrap">
              <table className="sp-tbl">
                <thead>
                  <tr>
                    <th>شماره پیش‌فاکتور</th>
                    <th>پرداخت نقدی/بانکی</th>
                    <th>چک‌ها (کل / باز)</th>
                    <th>مبلغ چک (تومان)</th>
                    <th>تطبیق سیستمی (استعلام / سفارش / فاکتور)</th>
                    <th>نمونه شرح</th>
                  </tr>
                </thead>
                <tbody>
                  {data.proformas.length === 0 ? (
                    <tr>
                      <td colSpan={6}>موردی یافت نشد</td>
                    </tr>
                  ) : (
                    data.proformas.map((p: any) => (
                      <tr key={p.proforma_no}>
                        <td>
                          <b>{faDigits(p.proforma_no)}</b>
                        </td>
                        <td className="sp-num">
                          {toman(p.payment_rial)} ت <small className="sp-sub">{fa(p.payment_count)} فقره</small>
                        </td>
                        <td className="sp-num">
                          {fa(p.cheque_count)} / <b>{fa(p.open_cheque_count)} باز</b>
                        </td>
                        <td className="sp-num">{toman(p.cheque_rial)} ت</td>
                        <td>
                          {p.matched_quotation && <div className="sp-sub">استعلام: {faDigits(p.matched_quotation.number)}</div>}
                          {p.matched_order && <div className="sp-sub">سفارش: {faDigits(p.matched_order.number)}</div>}
                          {p.matched_invoice && <div className="sp-sub">فاکتور: {faDigits(p.matched_invoice.number)}</div>}
                          {!p.matched_quotation && !p.matched_order && !p.matched_invoice && "—"}
                        </td>
                        <td>{(p.sample_descriptions || []).join(" | ")}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}

          {data && subtab === "items" && (
            <div className="sp-tbl-wrap">
              <table className="sp-tbl">
                <thead>
                  <tr>
                    <th>سند</th>
                    <th>تاریخ</th>
                    <th>کالا</th>
                    <th>مقدار سفارش</th>
                    <th>ورود خورده</th>
                    <th>مانده</th>
                    <th>فاکتور شده</th>
                    <th>فی سفارش (ریال)</th>
                    <th>فی رسید/فاکتور (ریال)</th>
                    <th>وضعیت</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.length === 0 ? (
                    <tr>
                      <td colSpan={10}>ردیف کالا یا رسیدی ثبت نشده است</td>
                    </tr>
                  ) : (
                    data.items.map((it: any, idx: number) => (
                      <tr key={`${it.doc_number}-${it.part_code}-${idx}`}>
                        <td>
                          {it.doc_type} <b className="sp-num">{faDigits(it.doc_number)}</b>
                        </td>
                        <td className="sp-num">{faDigits(it.date_jalali)}</td>
                        <td>
                          {it.part_name}
                          <small className="sp-sub">{faDigits(it.part_code)}</small>
                        </td>
                        <td className="sp-num">
                          {it.ordered_qty ? `${nf2.format(it.ordered_qty)} ${it.unit}` : "—"}
                        </td>
                        <td className="sp-num">
                          {nf2.format(it.received_qty)} {it.unit}
                        </td>
                        <td className="sp-num">{it.remaining_qty > 0 ? nf2.format(it.remaining_qty) : "۰"}</td>
                        <td className="sp-num">{it.invoiced_qty > 0 ? nf2.format(it.invoiced_qty) : "۰"}</td>
                        <td className="sp-num">{it.order_fee > 0 ? fa(it.order_fee) : "—"}</td>
                        <td className="sp-num">
                          {it.invoice_fee > 0
                            ? `${fa(it.invoice_fee)} (فاکتور)`
                            : it.receipt_fee > 0
                              ? `${fa(it.receipt_fee)} (رسید)`
                              : "—"}
                        </td>
                        <td>
                          <span
                            className={`sp-badge ${
                              it.invoice_status === "فاکتور ثبت شده"
                                ? "good"
                                : it.invoice_status === "ورود نخورده"
                                  ? "follow"
                                  : "watch"
                            }`}
                          >
                            {it.invoice_status}
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}

          {data && subtab === "payments" && (
            <div className="sp-tbl-wrap">
              <table className="sp-tbl">
                <thead>
                  <tr>
                    <th>شماره</th>
                    <th>تاریخ</th>
                    <th>مبلغ (تومان)</th>
                    <th>دستور پرداخت</th>
                    <th>پیش‌فاکتور</th>
                    <th>فایل پیوست</th>
                    <th>شرح</th>
                  </tr>
                </thead>
                <tbody>
                  {data.payments.length === 0 ? (
                    <tr>
                      <td colSpan={7}>پرداختی یافت نشد</td>
                    </tr>
                  ) : (
                    data.payments.map((p: any) => (
                      <tr key={p.payment_id}>
                        <td className="sp-num">{faDigits(p.number)}</td>
                        <td className="sp-num">{faDigits(p.date_jalali)}</td>
                        <td className="sp-num">
                          <b>{toman(p.amount_rial)}</b>
                        </td>
                        <td className="sp-num">
                          {p.payment_order_number ? `${faDigits(p.payment_order_number)} (${faDigits(p.payment_order_date_jalali)})` : "—"}
                        </td>
                        <td>
                          {p.proforma_refs?.length ? (
                            <div className="sp-refs">
                              {p.proforma_refs.map((r: string) => (
                                <span key={r} className="sp-ref-tag">
                                  {faDigits(r)}
                                </span>
                              ))}
                            </div>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>
                          {p.attachments?.length ? (
                            <div className="sp-att-list">
                              {p.attachments.map((a: any) => (
                                <a
                                  key={a.attachment_id}
                                  className="sp-att-link"
                                  href={attUrl(a.attachment_id)}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                >
                                  📎 {a.file_name}
                                </a>
                              ))}
                            </div>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>{p.description}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}

          {data && subtab === "cheques" && (
            <div className="sp-tbl-wrap">
              <table className="sp-tbl">
                <thead>
                  <tr>
                    <th>سریال چک</th>
                    <th>سررسید</th>
                    <th>بانک</th>
                    <th>مبلغ (تومان)</th>
                    <th>وضعیت</th>
                    <th>پیش‌فاکتور</th>
                    <th>شرح</th>
                  </tr>
                </thead>
                <tbody>
                  {data.cheques.length === 0 ? (
                    <tr>
                      <td colSpan={7}>چکی یافت نشد</td>
                    </tr>
                  ) : (
                    data.cheques.map((ch: any) => (
                      <tr key={ch.cheque_id}>
                        <td className="sp-num">{faDigits(ch.serial_number)}</td>
                        <td className="sp-num">{faDigits(ch.due_date_jalali)}</td>
                        <td>{ch.bank_name || "—"}</td>
                        <td className="sp-num">
                          <b>{toman(ch.amount_rial)}</b>
                        </td>
                        <td>
                          <span className={`sp-badge ${ch.is_open ? "watch" : "good"}`}>{ch.status_label}</span>
                        </td>
                        <td>
                          {ch.proforma_refs?.length ? (
                            <div className="sp-refs">
                              {ch.proforma_refs.map((r: string) => (
                                <span key={r} className="sp-ref-tag">
                                  {faDigits(r)}
                                </span>
                              ))}
                            </div>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>{ch.description}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}

          {data && subtab === "files" && (
            <FilesAndNotesView attachments={data.attachments || []} notes={data.notes || []} />
          )}
        </div>
      </div>
      {selectedDoc && <ProcurementDocModal doc={selectedDoc} onClose={() => setSelectedDoc(null)} />}
    </div>, document.body);
}

function ProcurementDocModal({
  doc,
  onClose,
}: {
  doc: { type: string; id: number; label: string; number: string; highlightPartCode?: string };
  onClose: () => void;
}) {
  const [detail, setDetail] = useState<any>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    setDetail(null);
    setError("");
    getJson(`/supplier-prepayments/document/${encodeURIComponent(doc.type)}/${doc.id}`)
      .then((j) => alive && setDetail(j))
      .catch((e) => alive && setError(e instanceof Error ? e.message : "خطا در دریافت جزئیات سند"));
    return () => {
      alive = false;
    };
  }, [doc.type, doc.id]);

  if (typeof document === "undefined") return null;
  const h = detail?.header;

  return createPortal(
    <div className="sp-modal-backdrop sp-doc-backdrop" onClick={onClose}>
      <div
        className="sp-modal"
        style={{ width: "min(960px, 94vw)", maxHeight: "86vh", gridTemplateRows: "auto 1fr" }}
        role="dialog"
        aria-modal="true"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="sp-modal-head">
          <div>
            <small>
              جزئیات سند تدارکات راهکاران · {detail?.doc_type_label || doc.label}
            </small>
            <h3>
              {detail?.doc_type_label || doc.label} #{faDigits(h?.number || doc.number)}
            </h3>
            {h && (
              <div className="sp-modal-summary">
                {h.date_jalali && <span>تاریخ: <b>{faDigits(h.date_jalali)}</b></span>}
                {h.secondary_date_jalali && (
                  <span>{h.secondary_date_label}: <b>{faDigits(h.secondary_date_jalali)}</b></span>
                )}
                {h.state_label && <span className="sp-badge good">{h.state_label}</span>}
                {h.supplier_name && <span>تأمین‌کننده: <b>{h.supplier_name}</b></span>}
                {h.store_name && <span>انبار: <b>{h.store_name}</b></span>}
                {h.creator && <span>ثبت‌کننده: <b>{h.creator}</b></span>}
              </div>
            )}
          </div>
          <button type="button" className="sp-close" onClick={onClose} aria-label="بستن">
            ✕
          </button>
        </div>

        <div className="sp-modal-body">
          {error && <div className="profile-warning">{error}</div>}
          {!detail && !error && <div className="sp-loading">در حال خواندن جزئیات سند از راهکاران…</div>}

          {detail && h && (
            <>
              {(h.description || h.net_price_rial > 0 || h.price_rial > 0 || h.advance_rial > 0) && (
                <div className="sp-doc-meta">
                  {h.price_rial > 0 && (
                    <div><small>مبلغ کل</small><b>{toman(h.price_rial)} تومان</b></div>
                  )}
                  {h.advance_rial > 0 && (
                    <div><small>پیش‌پرداخت</small><b>{toman(h.advance_rial)} تومان</b></div>
                  )}
                  {h.additions_rial > 0 && (
                    <div><small>اضافات / مالیات</small><b>{toman(h.additions_rial)} تومان</b></div>
                  )}
                  {h.deductions_rial > 0 && (
                    <div><small>کسورات</small><b>{toman(h.deductions_rial)} تومان</b></div>
                  )}
                  {h.net_price_rial > 0 && (
                    <div><small>مبلغ خالص ({h.currency || "ریال"})</small><b>{toman(h.net_price_rial)} تومان</b></div>
                  )}
                  {h.description && (
                    <div style={{ gridColumn: "1 / -1" }}><small>توضیحات سند</small><span>{h.description}</span></div>
                  )}
                </div>
              )}

              <h4 className="sp-section-title">اقلام سند ({fa(detail.items?.length || 0)} ردیف)</h4>
              <div className="sp-tbl-wrap">
                <table className="sp-tbl">
                  <thead>
                    <tr>
                      <th>ردیف</th>
                      <th>کد و نام کالا</th>
                      <th>مقدار</th>
                      <th>فی واحد (ریال)</th>
                      <th>مبلغ خالص (تومان)</th>
                      <th>تاریخ نیاز / تحویل</th>
                      <th>شرح ردیف</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(!detail.items || detail.items.length === 0) ? (
                      <tr><td colSpan={7}>ردیفی در این سند ثبت نشده است</td></tr>
                    ) : (
                      detail.items.map((it: any, idx: number) => {
                        const isMatch = doc.highlightPartCode && it.part_code === doc.highlightPartCode;
                        return (
                          <tr key={`${it.row_number}-${it.part_code}-${idx}`} className={isMatch ? "sp-row-hl" : undefined}>
                            <td className="sp-num">{fa(it.row_number || idx + 1)}</td>
                            <td>
                              <b>{it.part_name || "—"}</b>
                              <small className="sp-sub">{faDigits(it.part_code)}</small>
                            </td>
                            <td className="sp-num"><b>{nf2.format(it.quantity)}</b> {it.unit}</td>
                            <td className="sp-num">{it.fee_rial > 10 ? fa(Math.round(it.fee_rial)) : "—"}</td>
                            <td className="sp-num">{it.net_price_rial > 10 && it.net_price_rial !== it.quantity ? `${toman(it.net_price_rial)} ت` : "—"}</td>
                            <td className="sp-num">{it.date_jalali ? faDigits(it.date_jalali) : "—"}</td>
                            <td>{it.description || "—"}</td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>

              {(detail.attachments?.length > 0 || detail.notes?.length > 0) && (
                <FilesAndNotesView attachments={detail.attachments || []} notes={detail.notes || []} />
              )}
            </>
          )}
        </div>
      </div>
    </div>, document.body);
}

// ------------------------------------------------------------ سفارشات خارجی (۱۲۱۰۰۶)
type ForFilter = "open" | "open_unsettled" | "partial_settled" | "all";

function ForeignTab({ year }: { year: number }) {
  const [filter, setFilter] = useState<ForFilter>("open");
  const onlyOpen = filter !== "all";
  const { data, error, loading, at, reload } = useLive(
    `/supplier-prepayments/foreign?from_year=${year}&only_open=${onlyOpen}`,
  );
  const [selectedOrder, setSelectedOrder] = useState<{ dl4: string; dl5: string } | null>(null);

  const allRows: any[] = data?.orders || [];
  const t = data?.totals || {};

  const rows = useMemo(() => {
    if (filter === "all" || filter === "open") return allRows;
    return allRows.filter((r) => r.status === filter);
  }, [allRows, filter]);

  return (
    <>
      <LiveBar at={at} loading={loading} reload={reload} scope="foreign" year={year} />
      {error && <div className="profile-warning">{error}</div>}
      {!data && !error && <div className="sp-loading">در حال خواندن سفارشات خارجی از راهکاران…</div>}
      {data && (
        <>
          <div className="sp-kpis">
            <Kpi
              label="پرونده‌های باز خارجی"
              value={fa(t.open_count)}
              hint={`از ابتدای ${faDigits(String(year))}`}
              tone="good"
              active={filter === "open"}
              onClick={() => setFilter("open")}
            />
            <Kpi
              label="جمع مانده پیش‌پرداخت خارجی"
              value={shortTomanText(t.total_balance_rial)}
              hint={`${toman(t.total_balance_rial)} تومان`}
              tone="good"
            />
            <Kpi
              label="کل پرداخت‌شده (بدهکار)"
              value={shortTomanText(t.total_debit_rial)}
              hint={`${toman(t.total_debit_rial)} تومان`}
            />
            <Kpi
              label="کل تسویه‌شده (بستانکار)"
              value={shortTomanText(t.total_credit_rial)}
              hint={`${toman(t.total_credit_rial)} تومان`}
              tone="watch"
            />
            <Kpi
              label="باز · بدون تسویه"
              value={fa(t.unsettled_count)}
              hint="هنوز بستانکاری (ترخیص/بهای تمام‌شده) ثبت نشده"
              tone="follow"
              active={filter === "open_unsettled"}
              onClick={() => setFilter(filter === "open_unsettled" ? "open" : "open_unsettled")}
            />
          </div>

          <div className="sp-filters">
            {(
              [
                ["open", "باز (مانده‌دار)"],
                ["open_unsettled", "بدون تسویه"],
                ["partial_settled", "تسویه ناقص"],
                ["all", "همه (شامل تسویه‌شده)"],
              ] as [ForFilter, string][]
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                className={filter === k ? "active" : ""}
                onClick={() => setFilter(k)}
              >
                {lbl}
              </button>
            ))}
          </div>

          <SortTable
            rows={rows}
            rowKey={(r: any, i: number) => `${r.dl4_code}-${r.dl5_code || i}`}
            initialSort="balance"
            onRowClick={(r: any) => setSelectedOrder({ dl4: r.dl4_code, dl5: r.dl5_code })}
            placeholder="تامین‌کننده، PI، ماده اولیه، شماره ثبت سفارش، شرکت…"
            columns={[
              {
                key: "dl4",
                label: "تفصیلی ۴",
                value: (r: any) => r.dl4_code,
                render: (r: any) => <b className="sp-num">{faDigits(r.dl4_code)}</b>,
              },
              {
                key: "title",
                label: "شرح پرونده / PI",
                value: (r: any) => r.dl4_title,
                className: () => "cf-wrap",
                render: (r: any) => (
                  <div>
                    <div>{r.dl4_title}</div>
                    {(r.pi_number || r.company) && (
                      <small className="sp-sub">
                        {r.pi_number ? `PI: ${r.pi_number}` : ""}
                        {r.pi_number && r.company ? " · " : ""}
                        {r.company ? `شرکت: ${r.company}` : ""}
                      </small>
                    )}
                  </div>
                ),
              },
              {
                key: "dl5",
                label: "ماده اولیه (تفصیلی ۵)",
                value: (r: any) => r.dl5_title,
                className: () => "cf-wrap",
                render: (r: any) => r.dl5_title || "—",
              },
              {
                key: "reg",
                label: "ثبت سفارش / ارز",
                value: (r: any) => `${r.registration_no} ${r.foreign_amount} ${r.currency}`,
                render: (r: any) => (
                  <span className="sp-num">
                    {r.registration_no ? faDigits(r.registration_no) : "—"}
                    {(r.foreign_amount || r.currency) && (
                      <small className="sp-sub">
                        {faDigits(r.foreign_amount)} {r.currency}
                      </small>
                    )}
                  </span>
                ),
              },
              {
                key: "debit",
                label: "پرداخت‌شده (تومان)",
                value: (r: any) => r.debit_rial,
                render: (r: any) => <span className="sp-num">{toman(r.debit_rial)}</span>,
              },
              {
                key: "credit",
                label: "تسویه‌شده (تومان)",
                value: (r: any) => r.credit_rial,
                render: (r: any) => <span className="sp-num">{toman(r.credit_rial)}</span>,
              },
              {
                key: "balance",
                label: "مانده پیش‌پرداخت (تومان)",
                value: (r: any) => r.balance_rial,
                render: (r: any) => (
                  <span className="sp-num">
                    <b>{toman(r.balance_rial)}</b>
                    <small className="sp-sub">{shortTomanText(r.balance_rial)}</small>
                  </span>
                ),
              },
              {
                key: "days",
                label: "سن (روز)",
                value: (r: any) => r.days_open ?? -1,
                render: (r: any) => (
                  <span className="sp-num">
                    {r.days_open != null ? fa(r.days_open) : "—"}
                    <small className="sp-sub">{faDigits(r.first_date_jalali)}</small>
                  </span>
                ),
              },
              {
                key: "status",
                label: "وضعیت",
                value: (r: any) => r.status_label,
                render: (r: any) => <span className={`sp-badge ${statusTone(r.status)}`}>{r.status_label}</span>,
              },
              {
                key: "act",
                label: "اسناد",
                value: (r: any) => r.dl4_code,
                render: (r: any) => (
                  <button
                    type="button"
                    className="sp-btn-sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      setSelectedOrder({ dl4: r.dl4_code, dl5: r.dl5_code });
                    }}
                  >
                    اسناد
                  </button>
                ),
              },
            ]}
          />
          <p className="sp-note">{data.rule}</p>
        </>
      )}

      {selectedOrder && (
        <ForeignModal
          dl4={selectedOrder.dl4}
          dl5={selectedOrder.dl5}
          year={year}
          onClose={() => setSelectedOrder(null)}
        />
      )}
    </>
  );
}

function ForeignModal({
  dl4,
  dl5,
  year,
  onClose,
}: {
  dl4: string;
  dl5: string;
  year: number;
  onClose: () => void;
}) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  const [subtab, setSubtab] = useState<"vouchers" | "files">("vouchers");

  useEffect(() => {
    let alive = true;
    setData(null);
    setError("");
    const q = dl5 ? `&dl5_code=${encodeURIComponent(dl5)}` : "";
    getJson(`/supplier-prepayments/foreign/${encodeURIComponent(dl4)}?from_year=${year}${q}`)
      .then((j) => alive && setData(j))
      .catch((e) => alive && setError(e instanceof Error ? e.message : "خطا"));
    return () => {
      alive = false;
    };
  }, [dl4, dl5, year]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  if (typeof document === "undefined") return null;

  return createPortal(
    <div className="sp-modal-backdrop" onClick={onClose}>
      <div className="sp-modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <div className="sp-modal-head">
          <div>
            <small>تفصیلی ۴: {faDigits(dl4)} · معین ۱۲۱۰۰۶</small>
            <h3>{data?.order?.dl4_title || "در حال بارگذاری…"}</h3>
          </div>
          <button type="button" className="sp-close" onClick={onClose} aria-label="بستن">
            ✕
          </button>
        </div>

        <div className="sp-subtabs">
          <button type="button" className={subtab === "vouchers" ? "active" : ""} onClick={() => setSubtab("vouchers")}>
            اسناد حسابداری ({fa(data?.vouchers?.length || 0)}) و پرداخت‌ها ({fa(data?.payments?.length || 0)})
          </button>
          <button type="button" className={subtab === "files" ? "active" : ""} onClick={() => setSubtab("files")}>
            یادداشت‌ها و فایل‌های پیوست ({fa((data?.attachments?.length || 0) + (data?.notes?.length || 0))})
          </button>
        </div>

        <div className="sp-modal-body">
          {error && <div className="profile-warning">{error}</div>}
          {!data && !error && <div className="sp-loading">در حال خواندن اسناد از راهکاران…</div>}
          {data && subtab === "vouchers" && (
            <>
              <div className="sp-tbl-wrap">
                <table className="sp-tbl">
                  <thead>
                    <tr>
                      <th>شماره سند</th>
                      <th>تاریخ</th>
                      <th>بدهکار (تومان)</th>
                      <th>بستانکار (تومان)</th>
                      <th>ماده اولیه</th>
                      <th>شرح آرتیکل</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.vouchers.map((v: any, i: number) => (
                      <tr key={`${v.voucher_number}-${i}`}>
                        <td className="sp-num">{faDigits(v.voucher_number)}</td>
                        <td className="sp-num">{faDigits(v.date_jalali)}</td>
                        <td className="sp-num">{v.debit_rial ? toman(v.debit_rial) : "—"}</td>
                        <td className="sp-num">{v.credit_rial ? toman(v.credit_rial) : "—"}</td>
                        <td>{v.dl5_title || "—"}</td>
                        <td>{v.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {data.payments?.length > 0 && (
                <div className="sp-tbl-wrap">
                  <table className="sp-tbl">
                    <thead>
                      <tr>
                        <th>شماره پرداخت</th>
                        <th>تاریخ</th>
                        <th>مبلغ (تومان)</th>
                        <th>فایل پیوست</th>
                        <th>شرح</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.payments.map((p: any) => (
                        <tr key={p.payment_id}>
                          <td className="sp-num">{faDigits(p.number)}</td>
                          <td className="sp-num">{faDigits(p.date_jalali)}</td>
                          <td className="sp-num">{toman(p.amount_rial)}</td>
                          <td>
                            {p.attachments?.length ? (
                              <div className="sp-att-list">
                                {p.attachments.map((a: any) => (
                                  <a
                                    key={a.attachment_id}
                                    className="sp-att-link"
                                    href={attUrl(a.attachment_id)}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                  >
                                    📎 {a.file_name}
                                  </a>
                                ))}
                              </div>
                            ) : (
                              "—"
                            )}
                          </td>
                          <td>{p.description}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
          {data && subtab === "files" && (
            <FilesAndNotesView attachments={data.attachments || []} notes={data.notes || []} />
          )}
        </div>
      </div>
    </div>, document.body);
}
