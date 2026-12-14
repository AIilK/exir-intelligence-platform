"use client";
// جدول ریز کارت‌های «فرصت‌های بهبود روندها»: ردیف‌ها از /finance/process-health/detail/{key} می‌آیند
// (همان گزارشی که عدد کارت از آن ساخته شده)، و در همان پنجره عمومی CardDetailModal نشان داده می‌شوند.
import type { SortCol } from "../sort-table";
import { type CardDetail, NameCell, StatusBadge, faDigits, moneyCol } from "./card-detail-modal";
import { useRemote } from "./manager-card-details";

const nf = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
const fa = (v: number | null | undefined) => nf.format(v || 0);
const num = (v: unknown) => Number(v || 0);

/** چیپ چند روز (بیش از ۳۰ قرمز، بیش از ۷ کهربایی، بقیه سبز) */
function AgeChip({ days, suffix = "روز" }: { days: number | null | undefined; suffix?: string }) {
  if (days == null) return <span className="cdm-due unknown">—</span>;
  return <span className={`cdm-due ${days > 30 ? "late" : days > 7 ? "soon" : "normal"}`}>{fa(days)} {suffix}</span>;
}
const toneAge = (days: number | null | undefined) =>
  days == null ? undefined : days > 30 ? "critical" as const : days > 7 ? "danger" as const : undefined;

const dateCol = (key: string, label: string, get: (x: any) => unknown): SortCol<any> =>
  ({ key, label, value: (x) => String(get(x) || ""), render: (x) => <span className="cdm-num">{faDigits(get(x)) || "—"}</span> });
const daysCol = (label: string, suffix?: string): SortCol<any> =>
  ({ key: "days", label, value: (x) => num(x.days), render: (x) => <AgeChip days={x.days} suffix={suffix} /> });
const noCol = (label: string): SortCol<any> =>
  ({ key: "number", label, value: (x) => String(x.number ?? ""), render: (x) => <b className="cdm-num">{faDigits(x.number) || "—"}</b> });
const custCol: SortCol<any> = { key: "customer", label: "مشتری", value: (x) => x.customer,
  render: (x) => <NameCell name={x.customer} sub={x.customer_code ? `کد ${faDigits(x.customer_code)}` : undefined} /> };
const textCol = (key: string, label: string): SortCol<any> =>
  ({ key, label, value: (x) => x[key] || "", render: (x) => <span className="cdm-text">{faDigits(x[key]) || "—"}</span> });

const DAY_FILTERS = (word: string) => [
  { key: "d30", label: `بیش از ۳۰ ${word}`, match: (x: any) => num(x.days) > 30 },
  { key: "d8", label: `۸ تا ۳۰ ${word}`, match: (x: any) => num(x.days) > 7 && num(x.days) <= 30 },
  { key: "d7", label: `تا ۷ ${word}`, match: (x: any) => num(x.days) <= 7 },
];

type Spec = Omit<CardDetail, "key" | "title" | "rows" | "loading" | "error" | "subtitle">;

function spec(p: any): Spec {
  switch (p.key) {
    case "return_drafts": return {
      totalRial: p.amount_rial ?? null, amount: (x) => num(x.amount_rial), rowTone: (x) => toneAge(x.days),
      rowKey: (x, i) => `${x.number}-${i}`, initialSort: "days", countLabel: "تعداد فاکتور برگشت",
      filters: [{ key: "stocked", label: "کالا به انبار رسیده", match: (x) => x.stocked },
        { key: "nostock", label: "بدون سند انبار", match: (x) => !x.stocked }, ...DAY_FILTERS("روز")],
      columns: [noCol("شماره برگشت"), custCol, dateCol("date", "تاریخ برگشت", (x) => x.date_jalali),
        daysCol("در پیش‌نویس"), moneyCol("amount", "مبلغ", (x) => x.amount_rial),
        { key: "status", label: "وضعیت", value: (x) => (x.stocked ? 1 : 0), render: (x) => <StatusBadge tone={x.stocked ? "warn" : "rahkaran"}
          label={x.stocked ? "سند انبار دارد" : "پیش‌نویس"} sub={x.stocked ? "فقط قطعی کردن فاکتور مانده" : faDigits(x.description) || undefined} /> }],
    };
    case "unposted_payments": return {
      totalRial: p.amount_rial ?? null, amount: (x) => num(x.amount_rial), rowTone: (x) => toneAge(x.days),
      rowKey: (x, i) => `${x.number}-${i}`, initialSort: "days", initialFilter: "d30", countLabel: "تعداد دریافت",
      filters: [...DAY_FILTERS("روز"), { key: "debtor", label: "مشتری بدهکار دیده می‌شود", match: (x) => x.debtor }],
      columns: [noCol("شماره دریافت"), custCol, textCol("branch", "شعبه"), dateCol("date", "تاریخ دریافت", (x) => x.date_jalali),
        daysCol("در صف سند"), moneyCol("amount", "مبلغ", (x) => x.amount_rial),
        { key: "bank", label: "نوع / بانک", value: (x) => `${x.kind || ""} ${x.bank || ""}`, render: (x) => <NameCell name={x.kind} sub={x.bank} /> },
        textCol("registered_by", "ثبت‌کننده"),
        { key: "status", label: "وضعیت", value: (x) => (x.debtor ? 1 : 0), render: (x) => <StatusBadge tone={x.debtor ? "bad" : "karamad"}
          label="بدون سند حسابداری" sub={x.debtor ? "مشتری فعلاً در حسابداری بدهکار است" : undefined} /> }],
    };
    case "undistributed": return {
      totalRial: null, amount: (x) => num(x.amount_rial), rowTone: (x) => toneAge(x.days),
      rowKey: (x, i) => `${x.number}-${i}`, initialSort: "days", initialFilter: "d8plus", countLabel: "تعداد فاکتور",
      note: "مبلغ و تعداد سرخط کارت همان فیلتر «بیش از ۷ روز» است؛ «همه» یعنی همه فاکتورهای سه ماه اخیر که هنوز حواله خروج ندارند.",
      filters: [{ key: "d8plus", label: "بیش از ۷ روز", match: (x) => num(x.days) > 7 }, ...DAY_FILTERS("روز")],
      columns: [noCol("شماره فاکتور"), custCol, textCol("branch", "شعبه"), textCol("visitor", "ویزیتور"),
        dateCol("date", "تاریخ فاکتور", (x) => x.date_jalali), daysCol("در انتظار خروج"),
        moneyCol("amount", "مبلغ", (x) => x.amount_rial), textCol("invoice_user", "صادرکننده")],
    };
    case "lead_time": return {
      totalRial: null, rowTone: (x) => toneAge(x.days),
      rowKey: (x, i) => `${x.number}-${i}`, initialSort: "days", countLabel: "تعداد فاکتور ارسال‌شده",
      filters: [{ key: "in3", label: "تا ۳ روز", match: (x) => num(x.days) <= 3 },
        { key: "d47", label: "۴ تا ۷ روز", match: (x) => num(x.days) > 3 && num(x.days) <= 7 },
        { key: "d8plus", label: "بیش از ۷ روز", match: (x) => num(x.days) > 7 }],
      columns: [noCol("شماره فاکتور"), custCol, textCol("branch", "شعبه"), dateCol("date", "تاریخ فاکتور", (x) => x.date_jalali),
        dateCol("exit", "تاریخ خروج", (x) => x.exit_date_jalali), daysCol("فاکتور تا خروج"),
        moneyCol("amount", "مبلغ", (x) => x.amount_rial), textCol("visitor", "ویزیتور")],
    };
    case "voucher_lag": return {
      totalRial: null, rowTone: (x) => toneAge(x.days),
      // همه ردیف‌ها با هم؛ مرتب به فاصله صعودی تا دیر ثبت‌شده‌ها آخر جدول بیایند
      rowKey: (x, i) => `${x.system}-${x.number}-${x.date_jalali}-${i}`, initialSort: "days", initialDesc: false, countLabel: "تعداد سند",
      note: "اول اسناد امروز، و آخر جدول اسنادی که دیر (بیش از یک هفته بعد از تاریخشان) ثبت شده‌اند. کارآمد = فاکتورهای فروش.",
      filters: [{ key: "rk", label: "راهکاران", match: (x) => x.system === "راهکاران" },
        { key: "km", label: "کارآمد", match: (x) => x.system === "کارآمد" },
        { key: "today", label: "امروز ثبت شده", match: (x) => x.today },
        { key: "late", label: "بیش از یک هفته بعد ثبت شده", match: (x) => x.late },
        { key: "late30", label: "بیش از ۳۰ روز بعد", match: (x) => x.late && num(x.days) > 30 }],
      columns: [{ key: "system", label: "سیستم", value: (x) => x.system, render: (x) => <StatusBadge tone={x.system === "کارآمد" ? "karamad" : "rahkaran"} label={x.system} sub={x.type} /> },
        noCol("شماره سند / فاکتور"), dateCol("date", "تاریخ سند", (x) => x.date_jalali),
        { key: "created", label: "زمان ثبت", value: (x) => `${x.created_jalali} ${x.created_time || ""}`,
          render: (x) => <NameCell name={faDigits(x.created_jalali)} sub={x.created_time ? faDigits(x.created_time) : undefined} /> },
        daysCol("فاصله تا ثبت"), textCol("creator", "ثبت‌کننده"), textCol("description", "شرح")],
    };
    case "cost_calc": return {
      totalRial: null, rowKey: (x, i) => `${x.number}-${i}`, initialSort: "days", initialDesc: false, countLabel: "تعداد دوره",
      columns: [noCol("شماره دوره"), textCol("title", "عنوان دوره"), dateCol("end", "پایان دوره", (x) => x.end_jalali),
        daysCol("گذشته از پایان دوره"), dateCol("created", "تاریخ ایجاد", (x) => x.created_jalali),
        dateCol("modified", "آخرین تغییر", (x) => x.modified_jalali)],
    };
    default: return { totalRial: null, rowKey: (_x, i) => i, columns: [] };
  }
}

/** ریز یک کارت فرصت بهبود؛ p = آیتم همان کارت (یا null وقتی پنجره بسته است) */
export function useProcessDetail(p: any | null): CardDetail | null {
  const remote = useRemote(p ? `/api/v1/finance/process-health/detail/${p.key}` : null);
  if (!p) return null;
  return {
    key: `proc:${p.key}`, title: p.title,
    subtitle: [p.system, p.domain, "سه ماه اخیر", remote.data ? `${faDigits(remote.data.from_jalali)} تا ${faDigits(remote.data.to_jalali)}` : ""].filter(Boolean).join(" · "),
    rows: remote.data?.rows ?? null, error: remote.error || undefined,
    ...spec(p),
  };
}
