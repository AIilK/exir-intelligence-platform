"use client";
// جدول ریز هر کارت نمای مدیر: ستون‌ها، فیلتر تفکیک و منبع ردیف‌ها.
// ردیف‌ها یا از همان پاسخ‌هایی می‌آیند که کارت از آن ساخته شده (چک‌ها، پرداختنی‌ها، شعب، P&L)، یا — جایی که پاسخ کارت فقط
// بزرگ‌ترین‌ها را دارد — از endpoint ریز (manager-combined/detail و received-cheques/open-list) که با همان قاعده کارت ساخته می‌شود.
import { useEffect, useState } from "react";
import type { SortCol } from "../sort-table";
import { RegCell, chequeNo } from "../cheque-reg";
import { type CardDetail, DueChip, NameCell, StatusBadge, faDigits, fullToman, moneyCol, toneByDays } from "./card-detail-modal";

const nf = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
const fa = (v: number | null | undefined) => nf.format(v || 0);
const num = (v: unknown) => Number(v || 0);
const sysTone = (s: unknown) => (s === "rahkaran" ? "rahkaran" as const : "karamad" as const);
const SYS: Record<string, string> = { rahkaran: "راهکاران", karamad: "کارآمد" };

/** دریافت یک‌باره ریز (با کش در حافظه برای باز کردن دوباره)؛ url = null یعنی لازم نیست */
export function useRemote(url: string | null): { data: any; error: string } {
  const [store, setStore] = useState<Record<string, { data: any; error: string }>>({});
  const have = url ? Boolean(store[url]?.data) : true;
  useEffect(() => {
    if (!url || have) return;
    let alive = true;
    fetch(url).then(async (r) => { const j = await r.json().catch(() => ({})); if (!r.ok) throw Error(j.detail || `خطای ${r.status}`); return j; })
      .then((j) => alive && setStore((s) => ({ ...s, [url]: { data: j, error: "" } })))
      .catch((e) => alive && setStore((s) => ({ ...s, [url]: { data: null, error: e instanceof Error ? e.message : "خطا" } })));
    return () => { alive = false; };
  }, [url, have]);
  return (url && store[url]) || { data: null, error: "" };
}

// ---------------------------------------------------------------- ستون‌های چک (همان جدول ریز چک‌های تعیین تکلیف نشده)
type RecRow = any;
const receivedCols = (days: (x: RecRow) => number | null, extra: SortCol<RecRow>[] = []): SortCol<RecRow>[] => [
  { key: "name", label: "طرف حساب", value: (x) => x.customer_name, render: (x) => <NameCell name={x.customer_name} sub={[x.system_label, x.customer_code ? `کد ${faDigits(x.customer_code)}` : ""].filter(Boolean).join(" · ")} /> },
  { key: "reg", label: "ثبت در سیستم", value: (x) => x.registered_at || "", render: (x) => <RegCell x={x} /> },
  { key: "due", label: "سررسید", value: (x) => x.due_date || x.due_date_jalali, render: (x) => faDigits(x.due_date_jalali) || "—" },
  { key: "serial", label: "شماره چک", value: (x) => x.serial_number, render: (x) => <span className="cdm-name"><b>{chequeNo(x.serial_number)}</b>{x.sayad_number && <small>صیادی {chequeNo(x.sayad_number)}</small>}</span> },
  moneyCol("amount", "مبلغ", (x) => x.amount_rial),
  { key: "days", label: "زمان باقی‌مانده", value: (x) => days(x) ?? 0, render: (x) => <DueChip days={days(x)} /> },
  { key: "branch", label: "شعبه / ویزیتور", value: (x) => [x.branch_name, x.visitor_name].filter(Boolean).join(" / "), render: (x) => [x.branch_name, x.visitor_name].filter(Boolean).join(" / ") || "—" },
  ...extra,
  { key: "status", label: "وضعیت", value: (x) => x.status_label || x.holding_label, render: (x) => <StatusBadge tone={sysTone(x.system)}
    label={x.status_label || x.holding_label} sub={[x.system_label || SYS[x.system], x.branch_name].filter(Boolean).join(" - ")} /> },
];
const BY_SYSTEM = [
  { key: "rahkaran", label: "راهکاران", match: (x: RecRow) => x.system === "rahkaran" },
  { key: "karamad", label: "کارآمد", match: (x: RecRow) => x.system === "karamad" },
];

const issuedCols: SortCol<any>[] = [
  { key: "name", label: "طرف حساب (ذی‌نفع)", value: (x) => x.payee_name, render: (x) => <NameCell name={x.payee_name} sub={[SYS[x.system], x.payee_code ? `کد ${faDigits(x.payee_code)}` : ""].filter(Boolean).join(" · ")} /> },
  { key: "reg", label: "ثبت در سیستم", value: (x) => x.registered_at || "", render: (x) => <RegCell x={x} /> },
  { key: "due", label: "سررسید", value: (x) => x.due_date, render: (x) => faDigits(x.due_date_jalali) || "—" },
  { key: "serial", label: "شماره چک", value: (x) => x.serial_number, render: (x) => <b>{chequeNo(x.serial_number)}</b> },
  moneyCol("amount", "مبلغ", (x) => x.amount_rial),
  { key: "days", label: "زمان باقی‌مانده", value: (x) => num(x.days_to_due), render: (x) => <DueChip days={x.days_to_due} /> },
  { key: "bank", label: "بانک / حساب", value: (x) => `${x.bank_name || ""} ${x.account_number || ""}`, render: (x) => <NameCell name={x.bank_name} sub={x.account_number ? faDigits(x.account_number) : x.bank_branch_name} /> },
  { key: "status", label: "وضعیت", value: (x) => (x.days_to_due < 0 ? "سررسیدگذشته" : "باز"), render: (x) => <StatusBadge tone={x.days_to_due < 0 ? "bad" : sysTone(x.system)}
    label={x.days_to_due < 0 ? "سررسیدگذشته، پاس‌نشده" : "باز / پاس‌نشده"} sub={[SYS[x.system], x.description].filter(Boolean).join(" - ")} /> },
];

// ---------------------------------------------------------------- ورودی: همان داده‌هایی که کارت‌ها از آن ساخته شده‌اند
export type CardSources = {
  year: number; month: number; monthLabel: string;
  totals: Record<string, number | null>;  // عدد هر کارت به ریال
  stUnd: any; stRet: any; iss: any; iss365: any; pay: any; network: any; mCur: any; comb: any; rec: any;
  pnl: { key: string; label: string; rep: any }[]; slowItems: any[];
};

const withRest = <T,>(rows: T[], total: number | null | undefined, sum: (r: T) => number, rest: (v: number) => T): T[] => {
  const left = num(total) - rows.reduce((s, r) => s + sum(r), 0);
  return Math.abs(left) > 1000 ? [...rows, rest(left)] : rows;
};

export function useCardDetail(key: string | null, src: CardSources): CardDetail | null {
  const ym = `year=${src.year}&month=${src.month}`;
  const rk = useRemote(key === "raw" || key === "coll" || key === "open" ? `/api/v1/finance/manager-combined/detail/${key}?${ym}` : null);
  const fut = useRemote(key === "fut" ? "/api/v1/liquidity/received-cheques/open-list?horizon_days=365" : null);
  if (!key) return null;
  const T = src.totals[key] ?? null;
  const base = { key, totalRial: T };

  switch (key) {
    case "und":
    case "ret": {
      const st = key === "und" ? src.stUnd : src.stRet;
      return { ...base, title: key === "und" ? "چک‌های تعیین تکلیف نشده" : "چک‌های برگشتی", subtitle: st.data?.rule ? faDigits(st.data.rule) : undefined,
        rows: st.data?.cheques ?? null, error: st.error, amount: (x) => num(x.amount_rial), rowTone: () => "critical",
        columns: receivedCols((x) => (x.days_overdue == null ? null : -x.days_overdue)), rowKey: (x, i) => `${x.system}-${x.serial_number}-${i}`,
        filters: BY_SYSTEM, initialSort: "amount", placeholder: "مشتری، کد، شماره چک، شعبه یا وضعیت…" };
    }
    case "fut":
      return { ...base, title: "چک‌های آینده (۱۲ ماه)", subtitle: "چک‌های دریافتی باز که سررسیدشان نرسیده؛ بدون تسویه هیبریدها با شرکت.",
        rows: fut.data?.cheques ?? null, error: fut.error, amount: (x) => num(x.amount_rial), rowTone: (x) => toneByDays(x.days_to_due),
        columns: receivedCols((x) => x.days_to_due, [{ key: "rel", label: "احتمال وصول", value: (x) => num(x.reliance_percent), render: (x) => `${nf1.format(num(x.reliance_percent))}٪` }]),
        rowKey: (x) => x.cheque_id, initialSort: "days", initialDesc: false,
        filters: [
          { key: "b2b", label: "نمایندگان", match: (x) => x.channel === "b2b" && !x.is_raw_material },
          { key: "raw", label: "مواد اولیه", match: (x) => Boolean(x.is_raw_material) },
          { key: "hybrid", label: "شعب", match: (x) => x.channel === "hybrid" },
        ] };
    case "iss":
    case "tpay": {
      const rows = src.iss.data ? (src.iss.data.cheques || []).filter((c: any) => (key === "iss" ? c.days_to_due >= 0 : c.days_to_due === 0)) : null;
      return { ...base, title: key === "iss" ? "چک پرداختی ۳۰ روز آینده" : "امروز باید پرداخت کنی",
        subtitle: key === "iss" ? "چک‌های باز صادرشده با سررسید ۳۰ روز آینده (بدون سررسیدگذشته‌ها)." : "چک‌های صادرشده با سررسید امروز.",
        rows, error: src.iss.error, amount: (x) => num(x.amount_rial), rowTone: (x) => toneByDays(x.days_to_due), columns: issuedCols,
        rowKey: (x) => x.cheque_id, initialSort: "days", initialDesc: false, filters: BY_SYSTEM };
    }
    case "pay":
    case "paync": {
      const creditors = src.pay.data ? (["trade", "nontrade"] as const).flatMap((m) => (src.pay.data[m]?.counterparties || [])
        .filter((c: any) => num(c.credit_balance_rial) > 0)
        .map((c: any) => ({ id: `${m}:${c.dl_code}`, kind: "balance", module: m, name: c.title, code: c.dl_code, amount_rial: num(c.credit_balance_rial),
          credit_rial: num(c.credit_rial), debit_rial: num(c.debit_rial), last_invoice: c.last_invoice_date_jalali, last_payment: c.last_payment_date_jalali }))) : null;
      const MOD: Record<string, string> = { trade: "تأمین‌کننده تجاری", nontrade: "سایر طلبکاران" };
      if (key === "paync") return { ...base, title: "بدهی باز بدون چک", subtitle: "مانده بستانکار هر طرف حساب پرداختنی در راهکاران؛ پیش‌پرداخت‌ها (مانده بدهکار) داخلش نیست.",
        rows: creditors, error: src.pay.error, amount: (x) => x.amount_rial, rowKey: (x) => x.id, initialSort: "amount",
        filters: [{ key: "trade", label: "تأمین‌کنندگان تجاری", match: (x) => x.module === "trade" }, { key: "nontrade", label: "سایر طلبکاران", match: (x) => x.module === "nontrade" }],
        columns: [
          { key: "name", label: "طرف حساب", value: (x) => x.name, render: (x) => <NameCell name={x.name} sub={`کد ${faDigits(x.code)}`} /> },
          { key: "mod", label: "نوع", value: (x) => MOD[x.module], render: (x) => <StatusBadge tone={x.module === "trade" ? "rahkaran" : "warn"} label={MOD[x.module]} /> },
          moneyCol("amount", "مانده بستانکار", (x) => x.amount_rial),
          moneyCol("cr", "جمع خرید (بستانکار)", (x) => x.credit_rial),
          moneyCol("dr", "جمع پرداخت و چک (بدهکار)", (x) => x.debit_rial),
          { key: "inv", label: "آخرین خرید", value: (x) => x.last_invoice || "", render: (x) => faDigits(x.last_invoice) || "—" },
          { key: "paid", label: "آخرین پرداخت", value: (x) => x.last_payment || "", render: (x) => faDigits(x.last_payment) || "—" },
        ] };
      const cheques = src.iss365.data ? (src.iss365.data.cheques || []).map((c: any) => ({ ...c, id: c.cheque_id, kind: "cheque", name: c.payee_name, code: c.payee_code })) : null;
      const rows = creditors && (cheques || src.iss365.off) ? [...(cheques || []), ...creditors] : null;
      return { ...base, title: "بدهی به تأمین‌کنندگان", subtitle: "چک‌های پرداختی باز (آینده و سررسیدگذشته) به‌اضافه مانده بستانکار حساب‌ها (خرید بدون چک).",
        rows, error: src.pay.error || src.iss365.error, amount: (x) => num(x.amount_rial), rowKey: (x) => x.id, initialSort: "amount",
        rowTone: (x) => (x.kind === "cheque" ? toneByDays(x.days_to_due) : undefined),
        filters: [{ key: "cheque", label: "چک‌های داده‌شده", match: (x) => x.kind === "cheque" }, { key: "balance", label: "خرید بدون چک", match: (x) => x.kind === "balance" }],
        columns: [
          { key: "name", label: "طرف حساب", value: (x) => x.name, render: (x) => <NameCell name={x.name} sub={x.code ? `کد ${faDigits(x.code)}` : undefined} /> },
          { key: "kind", label: "نوع بدهی", value: (x) => x.kind, render: (x) => x.kind === "cheque" ? <StatusBadge tone={sysTone(x.system)} label="چک داده‌شده" sub={SYS[x.system]} />
            : <StatusBadge tone="warn" label="خرید بدون چک" sub={MOD[x.module]} /> },
          { key: "reg", label: "ثبت در سیستم", value: (x) => x.registered_at || "", render: (x) => (x.kind === "cheque" ? <RegCell x={x} /> : "—") },
          { key: "date", label: "سررسید / آخرین خرید", value: (x) => (x.kind === "cheque" ? x.due_date_jalali : x.last_invoice) || "", render: (x) => faDigits(x.kind === "cheque" ? x.due_date_jalali : x.last_invoice) || "—" },
          { key: "serial", label: "شماره چک", value: (x) => x.serial_number || "", render: (x) => (x.kind === "cheque" ? <b>{chequeNo(x.serial_number)}</b> : "—") },
          moneyCol("amount", "مبلغ", (x) => x.amount_rial),
          { key: "days", label: "زمان باقی‌مانده", value: (x) => (x.kind === "cheque" ? num(x.days_to_due) : 9999), render: (x) => (x.kind === "cheque" ? <DueChip days={x.days_to_due} /> : "—") },
          { key: "bank", label: "بانک / حساب", value: (x) => x.bank_name || "", render: (x) => (x.kind === "cheque" ? <NameCell name={x.bank_name} sub={x.account_number ? faDigits(x.account_number) : undefined} /> : "—") },
        ] };
    }
    case "open": {
      const kmBranches = src.network.data ? (src.network.data.branches || []).filter((b: any) => num(b.debt?.open_account_receivable_rial) > 0).map((b: any) => ({
        id: `k:${b.branch_name}`, part: "branch", name: b.branch_name, code: "", amount_rial: num(b.debt.open_account_receivable_rial),
        sub: `${fa(b.debt.debtor_customer_count)} مشتری بدهکار · چک برگشتی داخل همین مانده`, open_cheques_rial: num(b.open_cheque_amount_rial), overdue_rial: null, last: null })) : (src.network.off ? [] : null);
      const rkRows = rk.data ? (rk.data.rows || []).flatMap((d: any) => [
        ...(d.balance_rial ? [{ id: `b:${d.code}`, part: "balance", name: d.name, code: d.code, amount_rial: num(d.balance_rial), open_cheques_rial: num(d.open_cheques_rial), overdue_rial: num(d.overdue_rial), last: d.last_invoice }] : []),
        ...(d.returned_rial ? [{ id: `r:${d.code}`, part: "returned", name: d.name, code: d.code, amount_rial: num(d.returned_rial), open_cheques_rial: null, overdue_rial: null, last: d.last_invoice }] : []),
      ]) : null;
      const PART: Record<string, [string, "rahkaran" | "bad" | "karamad"]> = { balance: ["بدهی نماینده / مشتری", "rahkaran"], returned: ["چک برگشتی تسویه‌نشده", "bad"], branch: ["مانده دفتر کل شعبه", "karamad"] };
      return { ...base, title: "مطالبات باز", subtitle: "مانده بدهی و حساب چک برگشتی مشتریان راهکاران (پرونده مشتری) + مانده دفتر کل مشتریان هر شعبه کارآمد.",
        rows: rkRows && kmBranches ? [...rkRows, ...kmBranches] : null, error: rk.error || src.network.error, amount: (x) => x.amount_rial, rowKey: (x) => x.id,
        rowTone: (x) => (x.part === "returned" ? "critical" : undefined), initialSort: "amount",
        filters: [{ key: "balance", label: "بدهی نمایندگان", match: (x) => x.part === "balance" }, { key: "returned", label: "برگشتی نمایندگان", match: (x) => x.part === "returned" },
          { key: "branch", label: "مشتریان شعب", match: (x) => x.part === "branch" }],
        columns: [
          { key: "name", label: "طرف حساب", value: (x) => x.name, render: (x) => <NameCell name={x.name} sub={x.code ? `کد ${faDigits(x.code)}` : x.sub} /> },
          { key: "part", label: "نوع طلب", value: (x) => x.part, render: (x) => <StatusBadge tone={PART[x.part][1]} label={PART[x.part][0]} sub={x.part === "branch" ? "کارآمد" : "راهکاران"} /> },
          moneyCol("amount", "مبلغ", (x) => x.amount_rial),
          { key: "oc", label: "چک باز در دست", value: (x) => num(x.open_cheques_rial), render: (x) => (x.open_cheques_rial ? `${fullToman(x.open_cheques_rial)} تومان` : "—") },
          { key: "od", label: "سررسیدگذشته باز", value: (x) => num(x.overdue_rial), render: (x) => (x.overdue_rial ? <span className="cdm-due late">{fullToman(x.overdue_rial)} تومان</span> : "—") },
          { key: "last", label: "آخرین فاکتور", value: (x) => x.last || "", render: (x) => faDigits(x.last) || "—" },
        ] };
    }
    case "raw":
    case "coll": {
      const kmRows = key === "coll" && src.mCur.data ? (src.mCur.data.branches || []).filter((b: any) => num(b.collected_rial)).map((b: any) => ({
        id: `k:${b.branch_name}`, segment: "karamad", segment_label: "شعب کارآمد", name: b.branch_name, code: "", date: "", date_jalali: "",
        account: `وصول فاکتورهای ${src.monthLabel} (توزیع)`, method_label: "—", count: null, amount_rial: num(b.collected_rial) })) : [];
      const rows = rk.data ? [...kmRows, ...(rk.data.rows || []).map((r: any, i: number) => ({ ...r, id: `${i}:${r.date}:${r.code}:${r.method}` }))] : null;
      const SEG_TONE: Record<string, "karamad" | "rahkaran" | "warn"> = { karamad: "karamad", rep: "rahkaran", export: "warn", other: "rahkaran" };
      return { ...base, title: key === "raw" ? `وصولی مواد اولیه ${src.monthLabel}` : `وصول ${src.monthLabel} — محصولات`,
        subtitle: key === "raw" ? "هر دریافت نقد و حواله راهکاران روی معین ۱۲۴۰۴۶ و خریداران مواد روی حساب‌های دریافتنی." : "شعب کارآمد: وصول فاکتورهای ماه هر شعبه. راهکاران: هر دریافت نقد و حواله مشتری (بدون چک و مواد اولیه).",
        rows, error: rk.error || (key === "coll" ? src.mCur.error : ""), amount: (x) => num(x.amount_rial), rowKey: (x) => x.id, initialSort: "date",
        filters: key === "raw"
          ? [{ key: "cash", label: "نقد", match: (x) => x.method === "cash" }, { key: "bank", label: "حواله", match: (x) => x.method === "bank" }]
          : [{ key: "karamad", label: "شعب کارآمد", match: (x) => x.segment === "karamad" }, { key: "rep", label: "نمایندگان B2B", match: (x) => x.segment === "rep" },
            { key: "export", label: "صادرات", match: (x) => x.segment === "export" }, { key: "other", label: "سایر", match: (x) => x.segment === "other" }],
        columns: [
          { key: "date", label: "تاریخ", value: (x) => x.date || "", render: (x) => faDigits(x.date_jalali) || "کل ماه" },
          { key: "name", label: key === "raw" ? "خریدار" : "طرف حساب / شعبه", value: (x) => x.name, render: (x) => <NameCell name={x.name} sub={x.code ? `کد ${faDigits(x.code)}` : undefined} /> },
          ...(key === "coll" ? [{ key: "seg", label: "بخش", value: (x: any) => x.segment_label, render: (x: any) => <StatusBadge tone={SEG_TONE[x.segment]} label={x.segment_label} sub={x.segment === "karamad" ? "کارآمد" : "راهکاران"} /> }] : []),
          { key: "acc", label: "حساب معین", value: (x) => x.account, render: (x) => faDigits(x.account) },
          { key: "method", label: "روش", value: (x) => x.method_label },
          { key: "count", label: "تعداد سند", value: (x) => num(x.count), render: (x) => (x.count == null ? "—" : fa(x.count)) },
          moneyCol("amount", "مبلغ", (x) => x.amount_rial),
        ] };
    }
    case "tin": {
      const t = src.comb.data?.today_inflows;
      const rows = t ? (t.systems || []).flatMap((s: any) => (s.groups || []).flatMap((g: any) => (g.items || []).map((x: any, i: number) => ({
        ...x, id: `${s.key}:${g.key}:${i}`, system: s.key, group_label: g.label, cash: num(x.by_method?.cash), bank: num(x.by_method?.bank) })))) : null;
      return { ...base, title: `وصول و واریز امروز ${faDigits(t?.date_jalali || "")}`, subtitle: "نقد و حواله‌ای که امروز وارد صندوق و بانک شده؛ چک دریافتی جداست.",
        rows, error: src.comb.error, amount: (x) => num(x.amount_rial), rowKey: (x) => x.id, initialSort: "amount", filters: BY_SYSTEM,
        columns: [
          { key: "name", label: "طرف حساب", value: (x) => x.name, render: (x) => <NameCell name={x.name} sub={x.code ? `کد ${faDigits(x.code)}` : undefined} /> },
          { key: "group", label: "دسته", value: (x) => x.group_label, render: (x) => <StatusBadge tone={sysTone(x.system)} label={x.group_label} sub={SYS[x.system]} /> },
          { key: "branch", label: "شعبه", value: (x) => x.branch || "", render: (x) => x.branch || "—" },
          moneyCol("cash", "نقد", (x) => x.cash),
          moneyCol("bank", "حواله", (x) => x.bank),
          { key: "count", label: "تعداد", value: (x) => num(x.count), render: (x) => fa(x.count) },
          moneyCol("amount", "جمع", (x) => x.amount_rial),
        ] };
    }
    case "sales":
    case "gross":
    case "openreq": {
      const c = src.comb.data, cs = src.mCur.data?.company_sales;
      const sales = c?.sales?.cur, exp = c?.export?.cur, km = c?.karamad?.cur;
      const CH: Record<string, string> = { karamad: "کارآمد", b2b: "نمایندگان B2B", export: "صادرات" };
      type R = { id: string; channel: string; name: string; sub?: string; amount_rial: number; net_rial?: number | null; docs?: number };
      let rows: R[] | null = null;
      if (key === "sales" && c && cs) {
        const kmR: R[] = (cs.by_branch || []).map((b: any) => ({ id: `k:${b.branch_name}`, channel: "karamad", name: b.branch_name, amount_rial: num(b.net_rial) }));
        const b2b = withRest<R>((sales?.provinces || []).map((p: any) => ({ id: `p:${p.key}`, channel: "b2b", name: p.key, sub: "استان", amount_rial: num(p.net_rial) })),
          sales?.net_rial, (r) => r.amount_rial, (v) => ({ id: "p:rest", channel: "b2b", name: "سایر استان‌ها", sub: "بیرون از ۱۲ استان اول", amount_rial: v }));
        const ex = withRest<R>((exp?.customers || []).map((p: any) => ({ id: `e:${p.key}`, channel: "export", name: p.key, sub: `${nf.format(Math.round(num(p.net_usd)))} دلار`, amount_rial: num(p.net_rial) })),
          exp?.net_rial, (r) => r.amount_rial, (v) => ({ id: "e:rest", channel: "export", name: "سایر مشتریان صادراتی", amount_rial: v }));
        rows = [...kmR, ...b2b, ...ex];
      } else if (key === "gross" && km) {
        rows = [...(km.branches || []).map((b: any) => ({ id: `k:${b.key}`, channel: "karamad", name: b.key, amount_rial: num(b.gross_rial), net_rial: num(b.net_rial) })),
          ...(sales ? [{ id: "b2b", channel: "b2b", name: "نمایندگان B2B (راهکاران)", sub: "ریز شعبه‌ای ندارد", amount_rial: num(sales.gross_rial), net_rial: sales.net_rial }] : []),
          ...(exp ? [{ id: "exp", channel: "export", name: "صادرات (راهکاران)", sub: "قیمت پیش از تخفیف", amount_rial: num(exp.gross_rial ?? exp.net_rial), net_rial: exp.net_rial }] : [])];
      } else if (key === "openreq" && km) {
        rows = (km.branches || []).filter((b: any) => num(b.open_req_rial)).map((b: any) => ({ id: `k:${b.key}`, channel: "karamad", name: b.key,
          sub: `از درخواست ${fullToman(b.req_rial)} تومان`, amount_rial: num(b.open_req_rial), net_rial: num(b.req_rial), docs: b.req_docs }));
      }
      const title = key === "sales" ? `فروش خالص ${src.monthLabel}` : key === "gross" ? `فروش ناخالص ${src.monthLabel}` : `سفارش فاکتورنشده ${src.monthLabel}`;
      return { ...base, title, rows, error: src.comb.error || src.mCur.error, amount: (x) => x.amount_rial, rowKey: (x) => x.id, initialSort: "amount",
        subtitle: key === "openreq" ? "درخواست‌های فروش شعب کارآمد که هنوز فاکتور نشده‌اند." : "کارآمد به تفکیک شعبه، نمایندگان B2B به تفکیک استان و صادرات به تفکیک مشتری.",
        filters: key === "openreq" ? undefined : [{ key: "karamad", label: "کارآمد", match: (x) => x.channel === "karamad" }, { key: "b2b", label: "نمایندگان B2B", match: (x) => x.channel === "b2b" },
          { key: "export", label: "صادرات", match: (x) => x.channel === "export" }],
        columns: [
          { key: "name", label: key === "sales" ? "شعبه / استان / مشتری" : "شعبه", value: (x) => x.name, render: (x) => <NameCell name={x.name} sub={x.sub} /> },
          { key: "ch", label: "کانال", value: (x) => CH[x.channel], render: (x) => <StatusBadge tone={x.channel === "karamad" ? "karamad" : x.channel === "export" ? "warn" : "rahkaran"} label={CH[x.channel]} /> },
          moneyCol("amount", key === "sales" ? "فروش خالص" : key === "gross" ? "فروش ناخالص" : "درخواست باز", (x) => x.amount_rial),
          ...(key === "gross" ? [moneyCol<R>("net", "فروش خالص", (x) => x.net_rial),
            { key: "disc", label: "تخفیف و برگشت", value: (x: R) => (x.net_rial == null || !x.amount_rial ? 0 : 1 - num(x.net_rial) / x.amount_rial), render: (x: R) => (x.net_rial == null || !x.amount_rial ? "—" : `${fa(Math.round(100 * (1 - num(x.net_rial) / x.amount_rial)))}٪`) }] : []),
          ...(key === "openreq" ? [moneyCol<R>("req", "کل درخواست ماه", (x) => x.net_rial), { key: "docs", label: "سند درخواست", value: (x: R) => num(x.docs), render: (x: R) => fa(x.docs) }] : []),
        ] };
    }
    case "gp": {
      const ready = src.pnl.every((c) => c.rep);
      const rows = ready ? src.pnl.flatMap((c) => {
        const gp = c.rep.rows?.find((r: any) => r.canon === "gp"), net = c.rep.rows?.find((r: any) => r.canon === "net");
        const total = num(gp?.periods?.[c.rep.periods?.[0]?.key]?.value) * 1e6;
        const list = Object.entries(gp?.values || {}).map(([b, v]) => ({ id: `${c.key}:${b}`, channel: c.key, channel_label: c.label, brand: b, gp: num(v) * 1e6, net: num(net?.values?.[b]) * 1e6 }));
        return withRest(list, total, (r) => r.gp, (v) => ({ id: `${c.key}:rest`, channel: c.key, channel_label: c.label, brand: "بدون برند / تعدیل", gp: v, net: 0 }));
      }) : null;
      return { ...base, title: "سود ناخالص فصل", subtitle: "سود ناخالص هر برند در هر کانال (فروش منهای بهای تمام‌شده) از صورت سود و زیان زنده.",
        rows, amount: (x) => x.gp, rowKey: (x) => x.id, initialSort: "gp", rowTone: (x) => (x.gp < 0 ? "critical" : undefined),
        filters: src.pnl.map((c) => ({ key: c.key, label: c.label.split(" ")[0], match: (x: any) => x.channel === c.key })),
        columns: [
          { key: "brand", label: "برند", value: (x) => x.brand, render: (x) => <b>{x.brand}</b> },
          { key: "ch", label: "کانال", value: (x) => x.channel_label, render: (x) => <StatusBadge tone={x.channel === "hybrid" ? "karamad" : x.channel === "export" ? "warn" : "rahkaran"} label={x.channel_label} /> },
          moneyCol("net", "فروش خالص", (x) => x.net),
          moneyCol("gp", "سود ناخالص", (x) => x.gp),
          { key: "m", label: "حاشیه", value: (x) => (x.net ? x.gp / x.net : 0), render: (x) => (x.net ? <span className={x.gp < 0 ? "cdm-due late" : undefined}>{fa(Math.round((100 * x.gp) / x.net))}٪</span> : "—") },
        ] };
    }
    case "slow": {
      const SEV: Record<string, string> = { critical: "اولویت اول", high: "قابل پیگیری", watch: "زیر نظر" };
      return { ...base, title: "فرصت‌های بهبود روندها", subtitle: "روندهای سه ماه اخیر از SQL؛ عدد کارت تعداد موارد «اولویت اول» است.", countLabel: "تعداد روند",
        rows: src.slowItems, rowKey: (x) => x.key, initialFilter: "critical", initialSort: "amount",
        rowTone: (x) => (x.severity === "critical" ? "critical" : x.severity === "high" ? "danger" : undefined),
        filters: Object.entries(SEV).map(([k, label]) => ({ key: k, label, match: (x: any) => x.severity === k })),
        columns: [
          { key: "title", label: "روند", value: (x) => x.title, render: (x) => <NameCell name={x.title} sub={faDigits(x.headline)} /> },
          { key: "sev", label: "اولویت", value: (x) => x.severity, render: (x) => <StatusBadge tone={x.severity === "critical" ? "bad" : x.severity === "high" ? "warn" : "karamad"} label={SEV[x.severity] || x.severity} sub={`${x.system || ""} · ${x.domain || ""}`} /> },
          { key: "stat", label: "شاخص", value: (x) => num(x.stat?.value), render: (x) => `${nf1.format(num(x.stat?.value))}${x.stat?.unit || ""} ${x.stat?.label || ""}` },
          moneyCol("amount", "مبلغ درگیر", (x) => x.amount_rial),
          { key: "old", label: "قدیمی‌ترین", value: (x) => num(x.oldest_days), render: (x) => (x.oldest_days ? `${fa(x.oldest_days)} روز` : "—") },
          { key: "fix", label: "پیشنهاد", value: (x) => x.fix, render: (x) => <span className="cdm-name"><small>{x.fix}</small></span> },
        ] };
    }
    default:
      return null;
  }
}
