"use client";
// پنجره عمومی «ردیف‌های پشت عدد» هر کارت نمای مدیر: جدول مرتب‌شونده (SortTable) با ظاهر جدول ریز چک‌ها
// (ردیف رنگی به وضعیت، چیپ «روز از سررسید گذشته»، نشان وضعیت با زیرنویس)، فیلتر تفکیک کارت، جمع و کنترل اختلاف با عدد کارت.
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { createPortal } from "react-dom";
import SortTable, { type SortCol } from "../sort-table";
import { shortTomanText } from "../money-unit";
import "./card-detail-modal.css";

const nf = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
const fa = (v: number | null | undefined) => nf.format(v || 0);
/** مبلغ کامل به تومان (ورودی ریال) */
export const fullToman = (rial: number | null | undefined) => nf.format(Math.round(Number(rial || 0) / 10));
export const faDigits = (v: unknown) => String(v ?? "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);

/** فیلتر تفکیک کارت (همان تکه‌های نوار رنگی کارت) */
export type DetailFilter<T> = { key: string; label: string; match: (row: T) => boolean };

export type CardDetail<T = any> = {
  key: string;
  title: string;
  subtitle?: string;
  /** عدد کارت به ریال؛ null یعنی عدد کارت پولی نیست (مثلاً تعداد) */
  totalRial: number | null;
  rows: T[] | null;
  loading?: boolean;
  error?: string;
  columns: SortCol<T>[];
  rowKey: (row: T, i: number) => string | number;
  /** مبلغ هر ردیف به ریال (برای جمع و کنترل با عدد کارت) */
  amount?: (row: T) => number;
  rowTone?: (row: T) => "critical" | "danger" | "safe" | "muted" | undefined;
  filters?: DetailFilter<T>[];
  initialFilter?: string;
  initialSort?: string;
  initialDesc?: boolean;
  note?: ReactNode;
  /** شمارش ردیف به جای مبلغ (کارت‌های غیرپولی) */
  countLabel?: string;
  placeholder?: string;
};

export default function CardDetailModal({ detail, onClose, onTree, onPage }: {
  detail: CardDetail | null; onClose: () => void; onTree?: () => void; onPage?: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const key = detail?.key;
  // فیلتر هر کارت جدا نگه داشته می‌شود؛ با باز شدن کارت دیگر از فیلتر پیش‌فرض همان کارت شروع می‌شود
  const [picked, setPicked] = useState<{ key?: string; filter: string }>({ filter: "all" });
  const filter = picked.key === key ? picked.filter : detail?.initialFilter || "all";
  const setFilter = (f: string) => setPicked({ key, filter: f });

  const close = useEffectEvent(() => onClose());
  useEffect(() => {
    if (!key) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    window.addEventListener("keydown", onKey, true);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const focus = window.setTimeout(() => dialogRef.current?.focus(), 30);
    return () => { window.removeEventListener("keydown", onKey, true); document.body.style.overflow = prev; window.clearTimeout(focus); };
  }, [key]);

  const all = useMemo(() => detail?.rows || [], [detail?.rows]);
  const active = detail?.filters?.find((f) => f.key === filter);
  const rows = useMemo(() => (active ? all.filter(active.match) : all), [all, active]);
  const amount = detail?.amount;
  const sumAll = amount ? all.reduce((s, r) => s + Number(amount(r) || 0), 0) : 0;
  const sumShown = amount ? rows.reduce((s, r) => s + Number(amount(r) || 0), 0) : 0;
  // اختلاف بیش از ۱۰۰۰ ریال (گردکردن) با عدد کارت صریح نشان داده می‌شود
  const gap = detail?.rows && amount && detail.totalRial != null ? detail.totalRial - sumAll : 0;
  const hasGap = Math.abs(gap) > 1000;

  if (typeof document === "undefined" || !detail) return null;
  return createPortal(<div className="cdm-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
    <div className="cdm-dialog" role="dialog" aria-modal="true" aria-label={detail.title} tabIndex={-1} ref={dialogRef}>
      <header className="cdm-head">
        <div>
          <small>جدول ریز کارت</small>
          <h3>{detail.title}</h3>
          {detail.subtitle && <p>{detail.subtitle}</p>}
        </div>
        <div className="cdm-actions">
          {onTree && <button type="button" className="cdm-ghost" onClick={onTree}>نمای درختی</button>}
          {onPage && <button type="button" className="cdm-ghost" onClick={onPage}>رفتن به صفحه ←</button>}
          <button type="button" className="cdm-close" onClick={onClose} aria-label="بستن">✕</button>
        </div>
      </header>

      <div className="cdm-kpis">
        {detail.totalRial != null && <div className="main"><small>عدد کارت</small><b>{shortTomanText(detail.totalRial)}</b><span>تومان</span></div>}
        {amount && detail.rows && <div><small>جمع ردیف‌ها{active ? ` · ${active.label}` : ""}</small><b>{shortTomanText(sumShown)}</b><span>{fullToman(sumShown)} تومان</span></div>}
        {detail.rows && <div><small>{detail.countLabel || "تعداد ردیف"}</small><b>{fa(rows.length)}</b>{active && <span>از {fa(all.length)}</span>}</div>}
        {hasGap && <div className="gap"><small>اختلاف با عدد کارت</small><b>{shortTomanText(gap)}</b><span>{gap > 0 ? "بخشی از عدد کارت در منبع ریز ردیفی ندارد" : "جمع ردیف‌ها از عدد کارت بیشتر است"}</span></div>}
      </div>
      {detail.note && <p className="cdm-note">{detail.note}</p>}

      {detail.filters && detail.filters.length > 0 && detail.rows && <div className="cdm-chips" role="tablist" aria-label="تفکیک کارت">
        <button type="button" role="tab" aria-selected={filter === "all"} className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>همه <i>{fa(all.length)}</i></button>
        {detail.filters.map((f) => {
          const n = all.filter(f.match);
          return <button key={f.key} type="button" role="tab" aria-selected={filter === f.key} className={filter === f.key ? "on" : ""} onClick={() => setFilter(f.key)} disabled={!n.length}>
            {f.label} <i>{fa(n.length)}</i>{amount && <em>{shortTomanText(n.reduce((s, r) => s + Number(amount(r) || 0), 0))}</em>}
          </button>;
        })}
      </div>}

      <div className="cdm-body">
        {detail.error ? <div className="cdm-msg err">{detail.error}</div>
          : !detail.rows ? <div className="cdm-msg"><span className="cdm-spin" />در حال دریافت ردیف‌ها…</div>
          : <div className="cdm-table">
            <SortTable key={`${detail.key}:${filter}`} rows={rows} columns={detail.columns} rowKey={detail.rowKey}
              rowClassName={detail.rowTone} initialSort={detail.initialSort} initialDesc={detail.initialDesc ?? true}
              placeholder={detail.placeholder} empty="ردیفی برای این کارت نیست."
              totalRow={amount ? (visible) => <tr className="cdm-total"><td colSpan={detail.columns.length}>
                جمع {fa(visible.length)} ردیف: <b>{fullToman(visible.reduce((s, r) => s + Number(amount(r) || 0), 0))}</b> تومان
              </td></tr> : undefined} />
          </div>}
      </div>
    </div>
  </div>, document.body);
}

// ---------------------------------------------------------------- ستون‌ها و سلول‌های مشترک (همان ظاهر جدول ریز چک‌ها)

/** چیپ «زمان باقی‌مانده»: منفی = روز از سررسید گذشته (قرمز)، تا ۷ روز = نزدیک (کهربایی)، بقیه سبز */
export function DueChip({ days }: { days: number | null | undefined }) {
  if (days == null) return <span className="cdm-due unknown">نامشخص</span>;
  if (days < 0) return <span className="cdm-due late">{fa(-days)} روز از سررسید گذشته</span>;
  if (days === 0) return <span className="cdm-due soon">سررسید امروز</span>;
  return <span className={`cdm-due ${days <= 7 ? "soon" : "normal"}`}>{fa(days)} روز مانده</span>;
}

/** نشان وضعیت با زیرنویس (مثل «نزد صندوق — صندوق هیبرید کرمان») */
export function StatusBadge({ label, sub, tone }: { label: ReactNode; sub?: ReactNode; tone?: "rahkaran" | "karamad" | "warn" | "bad" }) {
  return <span className={`cdm-status ${tone || "karamad"}`}>{label || "—"}{sub ? <small>{sub}</small> : null}</span>;
}

/** سلول نام با زیرنویس */
export function NameCell({ name, sub }: { name: ReactNode; sub?: ReactNode }) {
  return <span className="cdm-name"><b>{name || "—"}</b>{sub ? <small>{sub}</small> : null}</span>;
}

export const toneByDays = (days: number | null | undefined) =>
  days == null ? undefined : days < 0 ? "critical" as const : days <= 7 ? "danger" as const : "safe" as const;

export function moneyCol<T>(key: string, label: string, rial: (r: T) => number | null | undefined): SortCol<T> {
  return { key, label, value: (r) => Number(rial(r) || 0), render: (r) => <span className="cdm-num">{fullToman(rial(r))} تومان</span> };
}
