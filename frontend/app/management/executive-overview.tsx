"use client";
// خلاصه مدیریتی — نمای کلان با متن کوتاه: هر کارت = عنوان چندکلمه‌ای + عدد + یک خط راهنما + «مشاهده ←».
// چک‌ها: دریافتی (آینده / برگشتی = راهکاران «واخواست» + کارآمد «برگشتی نزد مشتری» / تعیین تکلیف نشده = هر سررسیدگذشته دیگر) و پرداختی (آینده / گذشته تا ۲۰ روز / وضعیت به‌روزنشده).
// لحن: واژه «بحرانی» استفاده نمی‌شود؛ اولویت‌ها با «اولویت اول/دوم» و «نیازمند پیگیری» بیان می‌شوند.
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import type { MouseEvent, ReactNode } from "react";
import { ModuleAlarms } from "../alarms/alarms";
import { sendChatLink } from "../chatbot/chat-link";
import { daysToDue, futureReceivedCheques, issuedChequeBuckets, isReturnedReceivedCheque } from "../dashboard/shared";
import type { TreasuryCheque } from "../dashboard/types";
import ChequeStatusDrawer, { type ChequeStatusKind } from "./cheque-status-drawer";
import { isRahkaranOnline, rahkaranOnlineBalance, splitKaramadBalance } from "./receivables-split";
import { PeekContext, PeekPanel, usePeek, type Peek } from "./peek-panel";
import { ChartCard, DivergingRows, FlowCompare, MonthBars, NetWeeks, PALETTE, StackBar } from "./mini-charts";
import "./executive-overview.css";
import { shortTomanText } from "../money-unit";

const nf = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
const fa = (v: number | null | undefined = 0) => nf.format(v || 0);
const fullToman = (rial: number | null | undefined) => nf.format(Math.round(Number(rial || 0) / 10));
/** ریال ← «۱۲٫۳ میلیارد» تومان */
const shortToman = (rial: number | null | undefined) => shortTomanText(rial);
const faDigits = (v: string | null | undefined) => String(v || "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);
async function getJson(url: string) {
  const r = await fetch(url);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(j.detail || `خطای ${r.status}`);
  return j;
}
const LIQ = () => `/api/v1/liquidity`;

// رنگ‌ها: دسته‌ای ثابت (اعتبارسنجی‌شده روی سطح تیره #0f1d2a): دریافتی/قطعی، پرداختی/اتکا، بدبینانه.
const C_RECEIVED = "#0d9488", C_ISSUED = "#d97706", C_THIRD = "#8b5cf6";

export type ChequeBucket = { label: string; received: number; issued: number; receivedCount: number; issuedCount: number; overdue?: boolean };
export type ChequeTotals = { amount: number; count: number; rahkaran: number; karamad: number };
export type ChequeOverview = {
  receivedReady?: boolean;
  receivedFuture: ChequeTotals; receivedOverdue: ChequeTotals; issuedFuture: ChequeTotals; issuedOverdue: ChequeTotals; buckets: ChequeBucket[];
  /** false تا وقتی سبد رسمی چک (همان عدد صفحه چک‌ها) نرسیده؛ تا آن موقع «…» نشان داده می‌شود نه یک عدد موقت. */
  ready: boolean;
};
type View = "receivedCheques" | "issuedCheques" | "payables" | "expenses" | "liquidity" | "distribution" | "customers";
type Tone = "neutral" | "good" | "watch" | "follow";

type PeekSpec = Omit<Peek, "onGo" | "title" | "tone" | "unit"> & { title?: string };
const PAGE_NAMES: Record<View, string> = {
  receivedCheques: "چک‌های دریافتی", issuedCheques: "چک‌های پرداختی", payables: "پرداخت تجاری", expenses: "هزینه‌ها", liquidity: "نقدینگی", distribution: "توزیع بار",
  customers: "پرونده مشتری",
};
/** ردیف‌های فهرست کوتاه پنل با نوار سهم نسبت به بزرگ‌ترین مورد. */
export function peekRows<T>(items: T[], label: (x: T) => string, amount: (x: T) => number, sub?: (x: T) => string, n = 5) {
  const top = items.slice(0, n);
  const max = Math.max(1, ...top.map(amount));
  return top.map((x) => ({ label: label(x) || "—", sub: sub?.(x), value: shortToman(amount(x)), share: (100 * amount(x)) / max }));
}

/** کارت ساده: عنوان کوتاه، عدد، یک خط راهنما. با peek اول خلاصه کوتاه باز می‌شود و دکمه آن به صفحه کامل می‌رود. */
export function Stat({ label, value, unit = "تومان", hint, go, goLabel = "مشاهده", tone = "neutral", dot, peek }: {
  label: string; value: ReactNode; unit?: string; hint?: ReactNode; go?: () => void; goLabel?: string; tone?: Tone; dot?: string; peek?: PeekSpec | null;
}) {
  const showPeek = usePeek();
  const body = <>
    <small>{dot && <i style={{ background: dot }} />}{label}</small>
    <b>{value}</b>
    {unit && <span>{unit}</span>}
    {hint && <em>{hint}</em>}
    {go && <u>{peek ? "جزئیات" : goLabel} ←</u>}
  </>;
  const onClick = peek ? () => showPeek({ ...peek, title: peek.title || label, unit: unit || undefined, tone, onGo: go }) : go;
  return onClick ? <button type="button" className={`xo-stat ${tone}`} onClick={onClick}>{body}</button> : <div className={`xo-stat ${tone} static`}>{body}</div>;
}

/** فقط نزدیک‌ترین ظرف اسکرول‌شونده را جابه‌جا می‌کند (scrollIntoView کل صفحه و منو را هم می‌کشد). */
export function jumpTo(id: string) {
  const target = document.getElementById(id);
  if (!target) return;
  let box: HTMLElement | null = target.parentElement;
  while (box && !(box.scrollHeight > box.clientHeight + 4 && /(auto|scroll)/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
  const scroller = box || (document.scrollingElement as HTMLElement);
  const offset = target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 12;
  scroller.scrollTo({ top: scroller.scrollTop + offset, behavior: "smooth" });
}

// الارم‌های کنار هر بلوک: رفتن به صفحه هر الارم
let goToView: ((view: string) => void) | undefined;

export default function ExecutiveOverview({ cheques, receivedReport, issuedReport, open, go }: {
  cheques: ChequeOverview; receivedReport?: TreasuryCheque[]; issuedReport?: TreasuryCheque[]; open: (view: View) => void; go?: (view: string) => void;
}) {
  goToView = go;
  const receivables = useReceivablesSummary();
  const [peek, setPeek] = useState<Peek | null>(null);
  const closePeek = useCallback(() => setPeek(null), []);
  return <PeekContext.Provider value={setPeek}><section className="xo">
    <header className="xo-head">
      <h2>نمای کلان مالی</h2>
      <p>برای جزئیات، روی هر کارت بزنید.</p>
      {/* نه <nav>: استایل سراسری منوی کناری روی nav اعمال می‌شود. */}
      <div className="xo-jump" role="navigation" aria-label="پرش به بخش">
        {([["xo-cheques", "چک‌ها"], ["xo-receivables", "مطالبات"], ["xo-payables", "پرداخت تجاری"], ["xo-expenses", "هزینه‌ها"], ["xo-liquidity", "نقدینگی"], ["xo-distribution", "توزیع بار"]] as [string, string][]).map(([id, label]) =>
          // محتوای اپ داخل ظرف اسکرول خودش است؛ لینک «#» صفحه را جابه‌جا نمی‌کند، پس مستقیم اسکرول می‌کنیم.
          <a key={id} href={`#${id}`} onClick={(e) => { e.preventDefault(); jumpTo(id); }}>{label}</a>)}
      </div>
    </header>
    <ChequeBlock data={cheques} open={open} receivedReport={receivedReport} issuedReport={issuedReport} receivables={receivables.data} />
    <ReceivablesBlock open={open} receivedReport={receivedReport} report={receivables} />
    <PayablesBlock open={open} />
    <ExpensesBlock open={open} />
    <LiquidityBlock open={open} />
    <DistributionBlock open={open} />
    <PeekPanel peek={peek} onClose={closePeek} />
  </section></PeekContext.Provider>;
}

// ------------------------------------------------------------------ cheques
function ChequeBlock({ data, open, receivedReport, issuedReport, receivables }: { data: ChequeOverview; open: (view: View) => void; receivedReport?: TreasuryCheque[]; issuedReport?: TreasuryCheque[]; receivables?: ReceivablesSummary }) {
  const [iss, setIss] = useState<any>(null);
  const [drawer, setDrawer] = useState<ChequeStatusKind | null>(null);
  const [undDetail, setUndDetail] = useState<any>(null);
  const [undError, setUndError] = useState(false);
  useEffect(() => {
    getJson(`${LIQ()}/received-cheques/status/undetermined`).then(setUndDetail).catch(() => setUndError(true));
    getJson(`${LIQ()}/issued-cheques?channel=b2b`).then((j) => setIss(j.data)).catch(() => setIss({}));
  }, []);
  const returned = receivables?.rahkaran && receivables.karamad_return_report ? {
    amount_rial: receivables.rahkaran.returned_rial + receivables.karamad_return_report.remaining_rial,
    rahkaran: receivables.rahkaran.returned_rial,
    karamad: receivables.karamad_return_report.remaining_rial,
  } : undefined;
  const returnedPeek: PeekSpec | null = returned && receivables ? {
    value: shortToman(returned.amount_rial), page: PAGE_NAMES.customers, wide: true,
    content: <ReceivablesBreakdown data={receivables} initialMetric="returned_rial" detailed useReturnReport />,
  } : null;
  const recent = undDetail?.by_age?.[0];
  const issuedBuckets = issuedChequeBuckets(issuedReport || []);
  const sumIssued = (rows: TreasuryCheque[]) => rows.reduce((sum, cheque) => sum + (cheque.amount || 0), 0);
  const issuedRecent = issuedReport === undefined ? undefined : { amount_rial: sumIssued(issuedBuckets.overdue), count: issuedBuckets.overdue.length };
  const issuedReview = iss?.needs_status_review;
  const issuedReady = issuedReport !== undefined;
  const wait = <span className="xo-wait">…</span>;
  const undStatus: any[] = undDetail?.by_status || [];
  const days = (v: any) => `${fa(Number(v || 0))} روز`;
  const futureRows = futureReceivedCheques(receivedReport || []);
  const futureCustomers = new Map<string, { name: string; amount: number; count: number }>();
  for (const cheque of futureRows) {
    const name = cheque.counterpart_name || "مشتری نامشخص";
    const key = `${cheque.source_system}:${cheque.counterpart_ref ?? name}`;
    const customer = futureCustomers.get(key) || { name, amount: 0, count: 0 };
    customer.amount += cheque.amount || 0;
    customer.count += 1;
    futureCustomers.set(key, customer);
  }
  const nextSeven = futureRows.filter((cheque) => (daysToDue(cheque) ?? 0) <= 7);
  const recFuturePeek: PeekSpec | null = data.receivedReady ? {
    value: shortToman(data.receivedFuture.amount), page: PAGE_NAMES.receivedCheques,
    facts: [
      { label: "تعداد چک", value: fa(data.receivedFuture.count) },
      { label: "۷ روز آینده", value: `${shortToman(nextSeven.reduce((sum, cheque) => sum + (cheque.amount || 0), 0))} (${fa(nextSeven.length)} چک)` },
      { label: "راهکاران (B2B)", value: shortToman(data.receivedFuture.rahkaran) },
      { label: "کارآمد (هیبرید)", value: shortToman(data.receivedFuture.karamad) },
    ],
    list: { title: "بزرگ‌ترین مشتریان چک‌های آینده", rows: peekRows([...futureCustomers.values()].sort((a, b) => b.amount - a.amount),
      (customer) => customer.name, (customer) => customer.amount, (customer) => `${fa(customer.count)} چک`) },
  } : null;
  const issuedList = (rows: TreasuryCheque[]) => peekRows([...rows].sort((a, b) => (b.amount || 0) - (a.amount || 0)),
    (cheque) => cheque.counterpart_name || "طرف حساب نامشخص", (cheque) => cheque.amount || 0,
    (cheque) => `شماره ${faDigits(cheque.serial_number || cheque.cheque_id)} · سررسید ${faDigits(cheque.due_date_jalali)}`);
  const issFuturePeek: PeekSpec | null = issuedReady ? {
    value: shortToman(sumIssued(issuedBuckets.future)), page: PAGE_NAMES.issuedCheques,
    facts: [
      { label: "تعداد چک", value: fa(issuedBuckets.future.length) },
      { label: "۳۰ روز آینده", value: shortToman(sumIssued(issuedBuckets.future.filter((cheque) => (daysToDue(cheque) ?? 0) < 30))) },
      { label: "۷ روز آینده", value: shortToman(sumIssued(issuedBuckets.future.filter((cheque) => (daysToDue(cheque) ?? 0) < 7))) },
      { label: "راهکاران", value: shortToman(sumIssued(issuedBuckets.future.filter((cheque) => cheque.source_system === "rahkaran"))) },
      { label: "کارآمد", value: shortToman(sumIssued(issuedBuckets.future.filter((cheque) => cheque.source_system === "karamad"))) },
    ],
    list: { title: "بزرگ‌ترین چک‌های امروز و آینده", rows: issuedList(issuedBuckets.future) },
  } : null;
  const issOverduePeek: PeekSpec | null = issuedRecent ? {
    value: shortToman(issuedRecent.amount_rial), page: PAGE_NAMES.issuedCheques,
    facts: [{ label: "تعداد چک", value: fa(issuedRecent.count) }, { label: "بازه", value: "۱ تا ۲۰ روز گذشته" }],
    list: { title: "بزرگ‌ترین چک‌های معوق تا ۲۰ روز", rows: issuedList(issuedBuckets.overdue) },
  } : null;
  const issReviewPeek: PeekSpec | null = issuedReview ? {
    value: shortToman(issuedReview.amount_rial), page: PAGE_NAMES.issuedCheques,
    facts: [
      { label: "تعداد چک", value: fa(issuedReview.count) },
      ...(issuedReview.age_buckets || []).map((b: any) => ({ label: b.label, value: `${shortToman(b.amount_rial)} (${fa(b.count)})` })),
    ].slice(0, 4),
    list: { title: "بزرگ‌ترین چک‌ها", rows: peekRows([...(issuedReview.cheques || [])].sort((a: any, b: any) => b.amount_rial - a.amount_rial),
      (c: any) => c.payee_name, (c: any) => Number(c.amount_rial || 0), (c: any) => `سررسید ${faDigits(c.due_date_jalali)} · ${days(-c.days_to_due)} گذشته`) },
    note: "سررسید گذشته و چک هنوز باز و فاقد سند تاییدشده تعیین وضعیت یا وصول است؛ از یک روز تاخیر و بدون چک‌های تضمینی.",
  } : null;
  return <article className="xo-block" id="xo-cheques">
    <div className="xo-block-title"><h3>چک‌ها</h3></div>
    <div className="xo-grid">
      <div className="xo-main">
        <div className="xo-row-label">دریافتی</div>
        <div className="xo-stats">
          <Stat dot={C_RECEIVED} label="دریافتی آینده" value={data.receivedReady ? shortToman(data.receivedFuture.amount) : wait}
            hint={data.receivedReady ? `${fa(data.receivedFuture.count)} چک · بعد از امروز` : "در حال دریافت"} go={() => open("receivedCheques")} peek={recFuturePeek} />
          <Stat tone="follow" label="مانده برگشتی" value={returned ? shortToman(returned.amount_rial) : wait}
            hint={returned ? `راهکاران ${shortToman(returned.rahkaran)} · کارآمد ${shortToman(returned.karamad)} تومان · همان گزارش مطالبات` : "در حال دریافت مانده برگشتی"}
            go={() => open("customers")} peek={returnedPeek} />
          <Stat tone="watch" label="تعیین تکلیف نشده" value={undDetail ? shortToman(undDetail.amount_rial) : undError ? "—" : wait}
            hint={undDetail ? `${fa(undDetail.count)} چک${recent ? ` · ${fa(recent.count)} چک تا ۳۰ روز` : ""}${undDetail.warnings?.length ? " · داده ناقص" : ""}` : undError ? "دریافت داده ناموفق بود" : "در حال دریافت"}
            go={() => setDrawer("undetermined")} goLabel="جزئیات و تعیین وضعیت" />
        </div>
        <div className="xo-row-label">پرداختی</div>
        <div className="xo-stats">
          <Stat dot={C_ISSUED} label="پرداختی آینده" value={issuedReady ? shortToman(data.issuedFuture.amount) : wait}
            hint={issuedReady ? `${fa(data.issuedFuture.count)} چک · امروز به بعد` : "در حال دریافت"} go={() => open("issuedCheques")} peek={issFuturePeek} />
          <Stat tone="watch" label="سررسید گذشته (تا ۲۰ روز)" value={issuedRecent ? shortToman(issuedRecent.amount_rial) : wait}
            hint={issuedRecent ? `${fa(issuedRecent.count)} چک · در خروجی امروز` : "در حال دریافت"} go={() => open("issuedCheques")} peek={issOverduePeek} />
          <Stat tone="follow" label="وضعیت به‌روز نشده" value={issuedReview ? shortToman(issuedReview.amount_rial) : wait}
            hint={issuedReview ? `${fa(issuedReview.count)} چک سررسیدگذشته · هنوز تعیین تکلیف نشده` : "در حال دریافت"}
            go={() => {
              sendChatLink({ view: "issuedCheques", source: "rahkaran", tab: "status-review" });
              open("issuedCheques");
            }} goLabel="بررسی در راهکاران" peek={issReviewPeek} />
        </div>
        <div className="mc-grid">
          <ChartCard title="ترکیب چک‌های دریافتی" note="از هر ۱۰۰ تومان چک دریافتی باز، چقدر سالم، چقدر برگشتی و چقدر بلاتکلیف است."
            legend={[{ label: "آینده", color: PALETTE.teal }, { label: "تعیین تکلیف نشده", color: PALETTE.violet }, { label: "برگشتی ۱۴۰۵", color: PALETTE.amber }]}>
            {data.ready && returned && undDetail ? <StackBar segments={[
              { label: "آینده", value: data.receivedFuture.amount, color: PALETTE.teal, hint: `${fa(data.receivedFuture.count)} چک` },
              { label: "تعیین تکلیف نشده", value: undDetail.amount_rial, color: PALETTE.violet, hint: `${fa(undDetail.count)} چک` },
              { label: "مانده برگشتی", value: returned.amount_rial, color: PALETTE.amber },
            ]} /> : <div className="xo-loading">در حال دریافت…</div>}
          </ChartCard>
          <ChartCard title="مانده برگشتی به تفکیک سیستم" note="همان مانده گزارش مطالبات؛ کارآمد شامل سه چک انتقالی مشخص از ۱۴۰۴ است.">
            {returned ? <StackBar segments={[
              { label: "راهکاران", value: returned.rahkaran, color: PALETTE.teal },
              { label: "کارآمد", value: returned.karamad, color: PALETTE.amber },
            ]} /> : <div className="xo-loading">در حال دریافت…</div>}
          </ChartCard>
          <ChartCard title="تعیین تکلیف نشده: الان کجاست؟" note="چک‌های سررسید گذشته به تفکیک آخرین وضعیت در هر سیستم">
            {undDetail ? <FlowCompare rows={undStatus.map((g: any) => ({ label: `${g.label} (${fa(g.count)})`, parts: [{ label: g.label, value: g.amount_rial, color: PALETTE.violet }] }))} />
              : <div className="xo-loading">در حال دریافت…</div>}
          </ChartCard>
          <ChequeMonthsChart buckets={data.buckets} />
        </div>
      </div>
      <div className="xo-side">
        <ModuleAlarms agents={["received_cheques", "issued_cheques", "management"]} title="چک‌ها" onGo={goToView} />
      </div>
    </div>
    <ChequeStatusDrawer kind={drawer} onClose={() => setDrawer(null)} onOpenPage={() => { setDrawer(null); open("receivedCheques"); }} />
  </article>;
}

function ChequeMonthsChart({ buckets }: { buckets: ChequeBucket[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640, H = 220, padL = 8, padR = 56, padT = 14, padB = 34;
  const max = Math.max(1, ...buckets.map((b) => Math.max(b.received, b.issued)));
  const ticks = [0, 0.5, 1].map((f) => f * max);
  const band = (W - padL - padR) / Math.max(buckets.length, 1);
  const barW = Math.min(22, band / 2 - 5);
  const y = (v: number) => padT + (H - padT - padB) * (1 - v / max);
  const h = hover !== null ? buckets[hover] : null;
  return <figure className="xo-chart">
    <figcaption>سررسید چک‌های باز به تفکیک ماه <span className="xo-legend"><i style={{ background: C_RECEIVED }} />دریافتی <i style={{ background: C_ISSUED }} />پرداختی</span></figcaption>
    <div className="xo-chart-wrap" onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="سررسید چک‌های دریافتی و پرداختی در هر ماه">
        {ticks.map((t) => <g key={t}><line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} className="xo-grid-line" />
          <text x={W - padR + 6} y={y(t) + 4} className="xo-axis">{shortToman(t)}</text></g>)}
        {buckets.map((b, i) => {
          const cx = padL + band * i + band / 2;
          return <g key={b.label} onMouseEnter={() => setHover(i)}>
            <rect x={padL + band * i} y={padT} width={band} height={H - padT - padB} fill="transparent" />
            {hover === i && <rect x={padL + band * i + 2} y={padT} width={band - 4} height={H - padT - padB} className="xo-hover-band" />}
            <path d={barPath(cx - barW - 1, y(b.received), barW, H - padB - y(b.received))} fill={C_RECEIVED} />
            <path d={barPath(cx + 1, y(b.issued), barW, H - padB - y(b.issued))} fill={C_ISSUED} />
            <text x={cx} y={H - padB + 16} className={`xo-axis center${b.overdue ? " warn" : ""}`}>{b.label}</text>
          </g>;
        })}
        <line x1={padL} x2={W - padR} y1={H - padB} y2={H - padB} className="xo-base-line" />
      </svg>
      {h && <div className="xo-tooltip" style={{ left: `${((padL + band * (hover as number) + band / 2) / W) * 100}%` }}>
        <b>{h.label}</b>
        <span><i style={{ background: C_RECEIVED }} />دریافتی: {fullToman(h.received)} تومان ({fa(h.receivedCount)} فقره)</span>
        <span><i style={{ background: C_ISSUED }} />پرداختی: {fullToman(h.issued)} تومان ({fa(h.issuedCount)} فقره)</span>
      </div>}
    </div>
  </figure>;
}
/** میله با سر گرد ۴px و پایه صاف روی خط مبنا */
function barPath(x: number, top: number, w: number, h: number) {
  if (h <= 0.5) return "";
  const r = Math.min(4, w / 2, h);
  return `M${x},${top + h} V${top + r} Q${x},${top} ${x + r},${top} H${x + w - r} Q${x + w},${top} ${x + w},${top + r} V${top + h} Z`;
}


// ------------------------------------------------------------------ receivables
type BalanceParts = { balance_rial: number; returned_rial: number };
type ReturnReportCheque = { cheque_id: number; cheque_number: string; due_date_jalali: string; original_rial: number; remaining_rial: number };
type ReturnReportRow = {
  cheques?: ReturnReportCheque[];
  branch_id: number | null;
  branch_name: string;
  dl_ref: number | null;
  customer_code: string;
  customer_name: string;
  remaining_rial: number;
  ledger_balance_rial?: number;
  in_ledger_rial?: number;
  outside_ledger_rial?: number;
};
type ReceivablesSummary = {
  errors: string[];
  karamad_return_report?: {
    remaining_rial: number;
    in_ledger_rial?: number;
    outside_ledger_rial?: number;
    rows: ReturnReportRow[];
  } | null;
  rahkaran?: BalanceParts & {
    debtor_count: number;
    top: (BalanceParts & { code: string; name: string })[];
    customers: (BalanceParts & { code: string; name: string })[];
  };
  karamad?: BalanceParts & {
    active_customer_count: number;
    branches: (BalanceParts & { branch_id: number; branch_name: string; debtor_count: number })[];
  };
};
type BalanceMetric = keyof BalanceParts;
const balanceMetrics: { key: BalanceMetric; label: string }[] = [
  { key: "balance_rial", label: "مانده حساب" },
  { key: "returned_rial", label: "چک‌های برگشتی" },
];
const sumBalance = (parts: BalanceParts) => parts.balance_rial + parts.returned_rial;

type ReceivableSystem = "rahkaran" | "karamad" | "chain" | "rahkaranOnline" | "karamadOnline";
const isRahkaranSystem = (system?: ReceivableSystem) => system === "rahkaran" || system === "rahkaranOnline";

function reconcileKaramadReceivables(data: ReceivablesSummary): ReceivablesSummary["karamad"] {
  if (!data.karamad || !data.karamad_return_report) return undefined;
  const branches = new Map(data.karamad.branches.map((branch) => [
    branch.branch_id, { ...branch, balance_rial: sumBalance(branch), returned_rial: 0 },
  ]));
  for (const row of data.karamad_return_report.rows) {
    const id = row.branch_id ?? -1;
    const inLedger = row.in_ledger_rial ?? row.remaining_rial;
    if (inLedger <= 0) continue;
    const branch = branches.get(id) ?? {
      branch_id: id, branch_name: row.branch_name || "شعبه نامشخص", debtor_count: 0, balance_rial: 0, returned_rial: 0,
    };
    branch.returned_rial += inLedger;
    branch.balance_rial -= inLedger;
    branches.set(id, branch);
  }
  const returned = data.karamad_return_report.in_ledger_rial ?? data.karamad_return_report.remaining_rial;
  return {
    ...data.karamad,
    branches: [...branches.values()],
    returned_rial: returned,
    balance_rial: sumBalance(data.karamad) - returned,
  };
}

function ReceivablesBreakdown({ data, initialMetric, detailed = false, useReturnReport = false }: { data: ReceivablesSummary; initialMetric?: BalanceMetric; detailed?: boolean; useReturnReport?: boolean }) {
  const [detail, setDetail] = useState<{ system: ReceivableSystem; metric: BalanceMetric } | null>(
    initialMetric && initialMetric !== "balance_rial" ? { system: data.rahkaran ? "rahkaran" : "karamad", metric: initialMetric } : null,
  );
  const [branch, setBranch] = useState<number | null>(null);
  const report = data.karamad_return_report;
  const combined = detailed && !initialMetric;
  const splitChain = detailed && initialMetric === "balance_rial";
  const splitDetails = splitChain || combined;
  const { chainBranches, chainBalance, onlineBranches, onlineBalance: karamadOnlineBalance } = splitKaramadBalance(data.karamad);
  const allKaramadBranches = data.karamad?.branches || [];
  const karamadOnlineBranches = splitDetails ? onlineBranches : [];
  const karamadBranches = allKaramadBranches.filter((branch) =>
    (!splitDetails || !chainBranches.includes(branch)) && !karamadOnlineBranches.includes(branch));
  const branchGroup = (branches: typeof allKaramadBranches) => ({
    balance: branches.reduce((sum, row) => sum + row.balance_rial, 0),
    returned: branches.reduce((sum, row) => sum + row.returned_rial, 0),
  });
  const systems: { key: ReceivableSystem; label: string }[] = [
    { key: "rahkaran", label: "راهکاران" }, { key: "karamad", label: "کارآمد" },
  ];
  if (splitChain) systems.push({ key: "chain", label: "زنجیره‌ای" }, { key: "rahkaranOnline", label: "اینترنتی راهکاران" }, { key: "karamadOnline", label: "اینترنتی کارآمد" });
  const fields = initialMetric ? balanceMetrics.filter(({ key }) => key === initialMetric) : balanceMetrics;
  const onlineBalance = rahkaranOnlineBalance(data.rahkaran);
  const rows = isRahkaranSystem(detail?.system)
    ? (data.rahkaran?.customers || []).filter((r) => !splitDetails || isRahkaranOnline(r) === (detail?.system === "rahkaranOnline")).map((r) => ({ ...r, name: `${r.name} · ${faDigits(r.code)}`, id: r.code }))
    : (detail?.system === "chain" ? chainBranches : detail?.system === "karamadOnline" ? karamadOnlineBranches : karamadBranches).map((b) => ({ ...b, name: b.branch_name, id: b.branch_id }));
  const metric = detail?.metric;
  const selectedAmount = (r: BalanceParts) => combined ? sumBalance(r) : metric ? r[metric] : 0;
  const sorted = metric ? rows.filter((r) => selectedAmount(r) > 0 || (combined && !isRahkaranSystem(detail?.system) && r.returned_rial !== 0))
    .sort((a, b) => selectedAmount(b) - selectedAmount(a)) : [];
  return <>
    <div className={`pk-facts receivables-systems${splitChain ? " five" : ""}`}>
      {systems.map(({ key, label }) => {
        if (useReturnReport && key === "karamad") {
          const active = detail?.system === key;
          return <div key={key}><b>{label}</b>
            {report ? <button type="button" className="pk-go" aria-expanded={active}
              onClick={() => { setBranch(null); setDetail(active ? null : { system: key, metric: "returned_rial" }); }}>
              مانده چک برگشتی · {shortToman(report.remaining_rial)} تومان ←
            </button> : <small>مانده گزارش چک برگشتی در دسترس نیست</small>}
          </div>;
        }
        const source = key === "karamadOnline"
          ? (data.karamad ? { balance_rial: karamadOnlineBalance, returned_rial: 0 } : undefined)
          : key === "rahkaranOnline"
          ? (data.rahkaran ? { balance_rial: onlineBalance, returned_rial: 0 } : undefined)
          : key === "rahkaran" && splitChain && data.rahkaran
            ? { ...data.rahkaran, balance_rial: data.rahkaran.balance_rial - onlineBalance }
            : key === "chain"
          ? (data.karamad ? { balance_rial: chainBalance, returned_rial: 0 } : undefined)
          : key === "karamad" && splitChain && data.karamad
            ? { ...data.karamad, balance_rial: data.karamad.balance_rial - chainBalance - karamadOnlineBalance }
            : data[key];
        return <div key={key}>
          <b>{label}</b>
          {combined && source && <small>کل مطالبات {shortToman(sumBalance(source))} تومان
            {sumBalance(source) > 0 && ` · سهم برگشتی ${nf1.format(100 * source.returned_rial / sumBalance(source))}٪`}
          </small>}
          {combined && source && <>
            {fields.map(({ key: field, label: caption }) => <small key={field}>{caption} · {shortToman(source[field])} تومان</small>)}
            {(key === "rahkaran" ? [
              { id: "rahkaranOnline", title: "اینترنتی راهکاران", balance: onlineBalance,
                returned: (data.rahkaran?.customers || []).filter(isRahkaranOnline).reduce((sum, row) => sum + row.returned_rial, 0) },
              { id: "rahkaran", title: "راهکاران بدون اینترنتی" },
            ] as const : [
              { id: "chain", title: "زنجیره‌ای", ...branchGroup(chainBranches) },
              { id: "karamadOnline", title: "اینترنتی کارآمد", ...branchGroup(karamadOnlineBranches) },
              { id: "karamad", title: "سایر شعب کارآمد", ...branchGroup(karamadBranches) },
            ] as const).map((group, _index, groups) => {
              const first = groups[0];
              const balance = "balance" in group ? group.balance : source.balance_rial - first.balance;
              const returned = "returned" in group ? group.returned : source.returned_rial - first.returned;
              const active = detail?.system === group.id;
              return <button key={group.id} type="button" className="pk-go pk-receivable-subgroup" aria-expanded={active}
                onClick={() => { setBranch(null); setDetail(active ? null : { system: group.id, metric: "balance_rial" }); }}>
                <strong>{group.title} · {shortToman(balance + returned)} تومان ←</strong>
                <small>مانده حساب {shortToman(balance)} · برگشتی {shortToman(returned)} تومان</small>
              </button>;
            })}
          </>}
          {source && !combined ? fields.map(({ key: field, label: caption }) => {
            const active = detail?.system === key && detail.metric === field;
            return <button type="button" className="pk-go" key={field} aria-expanded={active}
              onClick={() => { setBranch(null); setDetail(active ? null : { system: key, metric: field }); }}>
              {caption} · {shortToman(source[field])} تومان ←
            </button>;
          }) : !source ? <small>داده در دسترس نیست</small> : null}
        </div>;
      })}
    </div>
    {splitChain && <MonthlyReceivables data={data} selected={detail?.system} />}
    {useReturnReport && detail?.system === "karamad" && report && <KaramadReturnReport report={report} />}
    {detail && !splitChain && !(useReturnReport && detail.system === "karamad") && <section className="pk-list">
      <h4>{combined ? "کل مطالبات" : balanceMetrics.find(({ key }) => key === detail.metric)?.label} به تفکیک {isRahkaranSystem(detail.system) ? "مشتری" : "شعبه"}</h4>
      <div className="csd-table-wrap">
        <table className="csd-table">
          <thead><tr><th scope="col">{isRahkaranSystem(detail.system) ? "مشتری" : "شعبه"}</th>
            {fields.map(({ key, label }) => <th scope="col" key={key}>{label} (تومان)</th>)}
            {combined && <th scope="col">کل مطالبات (تومان)</th>}
          </tr></thead>
          <tbody>{sorted.map((row) => {
            const expandable = typeof row.id === "number" && row.id >= 0 && detailed && (!combined || sumBalance(row) > 0);
            const expanded = expandable && branch === row.id;
            return <Fragment key={row.id}>
              <tr className={expanded ? "pk-branch-open" : undefined}><td>{expandable
                ? <button type="button" className="pk-branch-toggle" aria-expanded={expanded}
                    onClick={() => setBranch(expanded ? null : Number(row.id))}>
                    <span aria-hidden="true">{expanded ? "▾" : "◂"}</span>
                    <span>{row.name}</span>
                  </button>
                : row.name}</td>
                {fields.map(({ key }) => <td className="num" key={key}>{fullToman(row[key])}</td>)}
                {combined && <td className="num">{fullToman(sumBalance(row))}</td>}
              </tr>
              {expanded && metric && <tr className="pk-branch-detail"><td colSpan={1 + fields.length + Number(combined)}>
                <BranchReceivables id={Number(row.id)} metric={combined ? "total" : metric} name={row.name} />
              </td></tr>}
            </Fragment>;
          })}</tbody>
        </table>
        {!sorted.length && <p className="csd-empty">مبلغی برای این مورد ثبت نشده است.</p>}
      </div>
    </section>}
    {combined && <p className="pk-note">برگشتی کارآمد بر اساس مانده چک‌ها و شعبه ثبت‌شده در گزارش کارآمد است. مانده حساب از کسر این مبلغ از کل مطالبات دفتر کل به دست می‌آید.</p>}
  </>;
}

const BALANCE_MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"];
type MonthlyBalanceRow = { code?: string; branch_id?: number; months: Record<string, number> };
const periodLabel = (period: string) => {
  if (period === "before_1405") return "بدهی از ۱۴۰۴";
  if (period === "unattributed") return "مانده بدون ماه قابل انتساب";
  return `${BALANCE_MONTHS[Number(period.slice(5, 7)) - 1]} ${faDigits(period.slice(0, 4))}`;
};
const sortPeriods = (periods: Iterable<string>) => [...new Set(periods)].sort((a, b) =>
  a === "before_1405" ? -1 : b === "before_1405" ? 1 : a.localeCompare(b));

function useMonthlyReceivables(hasRahkaran: boolean, hasKaramad: boolean) {
  const [reports, setReports] = useState<Partial<Record<"rahkaran" | "karamad", MonthlyBalanceRow[] | null>>>({});
  useEffect(() => {
    const controller = new AbortController();
    const load = async (system: "rahkaran" | "karamad") => {
      try {
        const response = await fetch(`/api/v1/finance/receivables-summary/monthly?system=${system}`, { signal: controller.signal });
        if (!response.ok) throw Error();
        const report = await response.json();
        if (!Array.isArray(report.rows)) throw Error();
        if (!controller.signal.aborted) setReports((previous) => ({ ...previous, [system]: report.rows }));
      } catch {
        if (!controller.signal.aborted) setReports((previous) => ({ ...previous, [system]: null }));
      }
    };
    if (hasRahkaran) void load("rahkaran");
    if (hasKaramad) void load("karamad");
    return () => controller.abort();
  }, [hasRahkaran, hasKaramad]);
  const pending = (hasRahkaran && reports.rahkaran === undefined) || (hasKaramad && reports.karamad === undefined);
  const incomplete = !hasRahkaran || !hasKaramad || reports.rahkaran === null || reports.karamad === null;
  return { reports, pending, incomplete };
}

function MonthlyReceivables({ data, selected, monthly }: {
  data: ReceivablesSummary;
  selected?: ReceivableSystem;
  monthly?: ReturnType<typeof useMonthlyReceivables>;
}) {
  const hasRahkaran = Boolean(data.rahkaran);
  const hasKaramad = Boolean(data.karamad);
  const ownMonthly = useMonthlyReceivables(monthly ? false : hasRahkaran, monthly ? false : hasKaramad);
  const { reports, pending, incomplete } = monthly ?? ownMonthly;

  const online = new Set(data.rahkaran?.customers.filter(isRahkaranOnline).map((row) => row.code));
  const { chainBranches, chainBalance, onlineBranches, onlineBalance: karamadOnlineBalance } = splitKaramadBalance(data.karamad);
  const chain = new Set(chainBranches.map((row) => row.branch_id));
  const karamadOnline = new Set(onlineBranches.map((row) => row.branch_id));
  const onlineBalance = rahkaranOnlineBalance(data.rahkaran);
  const groups = [
    { label: "راهکاران", rows: reports.rahkaran?.filter((row) => !online.has(row.code!)), expected: (data.rahkaran?.balance_rial ?? 0) - onlineBalance },
    { label: "کارآمد", rows: reports.karamad?.filter((row) => !chain.has(row.branch_id!) && !karamadOnline.has(row.branch_id!)), expected: (data.karamad?.balance_rial ?? 0) - chainBalance - karamadOnlineBalance },
    { label: "زنجیره‌ای", rows: reports.karamad?.filter((row) => chain.has(row.branch_id!)), expected: chainBalance },
    { label: "اینترنتی راهکاران", rows: reports.rahkaran?.filter((row) => online.has(row.code!)), expected: onlineBalance },
    { label: "اینترنتی کارآمد", rows: reports.karamad?.filter((row) => karamadOnline.has(row.branch_id!)), expected: karamadOnlineBalance },
  ].map(({ rows, ...group }) => {
    if (!rows) return { ...group, months: undefined, total: undefined };
    const months = new Map<string, number>();
    for (const row of rows) {
      for (const [period, amount] of Object.entries(row.months)) months.set(period, (months.get(period) ?? 0) + amount);
    }
    return { ...group, months, total: [...months.values()].reduce((sum, amount) => sum + amount, 0) };
  });
  const periods = sortPeriods(groups.flatMap(({ months }) => months ? [...months.keys()] : []));
  const customerSelected = isRahkaranSystem(selected);
  const selectedReport = customerSelected ? reports.rahkaran : reports.karamad;
  const monthlyById = new Map(selectedReport?.map((row) => [customerSelected ? row.code : row.branch_id, row.months]));
  const detailRows = customerSelected
    ? (data.rahkaran?.customers || []).filter((row) => isRahkaranOnline(row) === (selected === "rahkaranOnline"))
        .map((row) => ({ id: row.code, name: row.name, amount: row.balance_rial }))
    : (data.karamad?.branches || []).filter((row) => selected === "chain" ? chain.has(row.branch_id)
        : selected === "karamadOnline" ? karamadOnline.has(row.branch_id)
        : !chain.has(row.branch_id) && !karamadOnline.has(row.branch_id))
        .map((row) => ({ id: row.branch_id, name: row.branch_name, amount: row.balance_rial }));
  const sortedDetails = detailRows.filter((row) => row.amount > 0).sort((a, b) => b.amount - a.amount);
  const detailPeriods = sortPeriods(sortedDetails.flatMap((row) => Object.keys(monthlyById.get(row.id) ?? {})));
  const selectedLabel = selected === "karamadOnline" ? "اینترنتی کارآمد" : selected === "karamad" ? "کارآمد به‌جز زنجیره‌ای و اینترنتی" : selected === "chain" ? "زنجیره‌ای"
    : selected === "rahkaranOnline" ? "اینترنتی راهکاران" : "راهکاران بدون اینترنتی";
  const complete = groups.every((group) => group.months);
  const cell = (amount: number | undefined) => amount === undefined ? "—" : fullToman(amount);

  return <section className="pk-list">
    <h4>مانده حساب به تفکیک ماه</h4>
    <p className="pk-note">مانده فعلی بر اساس ماه ثبت بدهی در دفتر حساب و با فرض تسویه بدهی‌های قدیمی‌تر (FIFO) توزیع شده است.</p>
    {pending && <p className="xo-loading">در حال دریافت تفکیک ماهانه…</p>}
    {incomplete && <p className="profile-warning">تفکیک ماهانه برای یکی از سیستم‌ها در دسترس نیست.</p>}
    {groups.some(({ months }) => months) && <div className="csd-table-wrap"><table className="csd-table pk-monthly-table">
      <thead><tr><th scope="col">ماه</th>{groups.map((group) => <th scope="col" key={group.label}>{group.label} (تومان)</th>)}<th scope="col">جمع (تومان)</th></tr></thead>
      <tbody>{periods.map((period) => <tr key={period}><th scope="row">{periodLabel(period)}</th>
        {groups.map((group) => <td className="num" key={group.label}>{cell(group.months ? group.months.get(period) ?? 0 : undefined)}</td>)}
        <td className="num">{cell(complete ? groups.reduce((sum, group) => sum + (group.months?.get(period) ?? 0), 0) : undefined)}</td>
      </tr>)}</tbody>
      <tfoot><tr><th scope="row">جمع مانده</th>{groups.map((group) => <td className="num" key={group.label}>{cell(group.total)}</td>)}
        <td className="num">{cell(complete ? groups.reduce((sum, group) => sum + (group.total ?? 0), 0) : undefined)}</td></tr></tfoot>
    </table></div>}
    {groups.some(({ total, expected }) => total !== undefined && Math.abs(total - expected) > 10)
      && <p className="pk-note">جمع گزارش ماهانه با مبلغ کارت اختلاف دارد.</p>}
    {selected && <section aria-label={`جزئیات ماهانه ${selectedLabel}`}>
      <h4>مانده ماهانه {selectedLabel} به تفکیک {customerSelected ? "مشتری" : "هیبرید و شعبه"} (تومان)</h4>
      {selectedReport === undefined && <p className="xo-loading">در حال دریافت جزئیات…</p>}
      {selectedReport === null && <p className="profile-warning">جزئیات ماهانه در دسترس نیست.</p>}
      {selectedReport && !sortedDetails.length && <p className="csd-empty">مانده‌ای برای این گروه ثبت نشده است.</p>}
      {selectedReport && sortedDetails.length > 0 && <div className="csd-table-wrap"><table className="csd-table pk-monthly-table pk-monthly-detail">
        <thead><tr><th scope="col">{customerSelected ? "مشتری" : "هیبرید / شعبه"}</th>
          {detailPeriods.map((period) => <th scope="col" key={period}>{periodLabel(period)}</th>)}
          <th scope="col">جمع (تومان)</th>
        </tr></thead>
        <tbody>{sortedDetails.map((row) => {
          const months = monthlyById.get(row.id);
          return <tr key={row.id}>
            <th scope="row">{customerSelected
              ? <>{row.name}<small>{faDigits(String(row.id))}</small></>
              : <a className="pk-branch-toggle" href={`/files/hybrids/${encodeURIComponent(row.name)}?tab=debt#largest-debtors`}>{row.name} ←</a>}</th>
            {detailPeriods.map((period) => <td className="num" key={period}>{cell(months ? months[period] ?? 0 : undefined)}</td>)}
            <td className="num">{cell(months && Object.values(months).reduce((sum, amount) => sum + amount, 0))}</td>
          </tr>;
        })}</tbody>
        <tfoot><tr>
          <th scope="row">جمع کل</th>
          {detailPeriods.map((period) => <td className="num" key={period}>
            {cell(sortedDetails.reduce((sum, row) => sum + (monthlyById.get(row.id)?.[period] ?? 0), 0))}
          </td>)}
          <td className="num">{cell(sortedDetails.reduce((sum, row) => {
            const months = monthlyById.get(row.id);
            return sum + (months ? Object.values(months).reduce((s, a) => s + a, 0) : 0);
          }, 0))}</td>
        </tr></tfoot>
      </table></div>}
    </section>}
  </section>;
}

function BranchReceivables({ id, metric, name, showSplit = false }: {
  id: number; metric: BalanceMetric | "total"; name?: string; showSplit?: boolean;
}) {
  type Customer = { dl_ref: number; customer_code: string; customer_name: string; debt_rial: number; returned_cheque_rial: number };
  const [rows, setRows] = useState<Customer[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    setRows(null);
    setError(false);
    getJson(`/api/v1/finance/sales-network/branches/${id}/debt-detail`)
      .then((result) => setRows(result.customers || [])).catch(() => setError(true));
  }, [id]);
  const amount = (r: Customer) => metric === "total" ? r.debt_rial : metric === "returned_rial" ? r.returned_cheque_rial : r.debt_rial - r.returned_cheque_rial;
  if (error) return <p className="profile-warning">ریز مشتریان شعبه خوانده نشد.</p>;
  if (!rows) return <p className="xo-loading">در حال دریافت ریز مشتریان…</p>;
  const debtors = rows
    .filter((r) => amount(r) > 0 || (showSplit && r.returned_cheque_rial !== 0))
    .sort((a, b) => amount(b) - amount(a));
  return <section className="pk-list"><h4>مشتریان {name} · {fa(debtors.length)} ردیف</h4>
    {!debtors.length && <p className="csd-empty">مانده‌ای برای این بخش ثبت نشده است.</p>}
    {debtors.length > 0 && <div className="csd-table-wrap"><table className="csd-table">
      <thead><tr><th>کد مشتری</th><th>نام مشتری</th>
        {showSplit ? <><th>مانده حساب (تومان)</th><th>چک برگشتی (تومان)</th><th>کل مطالبات (تومان)</th></> : <th>مانده (تومان)</th>}
      </tr></thead>
      <tbody>{debtors.map((r) => <tr key={r.dl_ref}><td>{faDigits(r.customer_code)}</td><td>{r.customer_name}</td>
        {showSplit ? <>
          <td className="num">{fullToman(r.debt_rial - r.returned_cheque_rial)}</td>
          <td className="num">{fullToman(r.returned_cheque_rial)}</td>
          <td className="num">{fullToman(r.debt_rial)}</td>
        </> : <td className="num">{fullToman(amount(r))}</td>}
      </tr>)}</tbody>
    </table></div>}
  </section>;
}

function KaramadReturnReport({ report }: { report: NonNullable<ReceivablesSummary["karamad_return_report"]> }) {
  const [selected, setSelected] = useState<number | null>();
  const branches = new Map<number | null, { name: string; amount: number; rows: ReturnReportRow[] }>();
  for (const row of report.rows) {
    const branch = branches.get(row.branch_id) || { name: row.branch_name || "شعبه نامشخص", amount: 0, rows: [] };
    branch.amount += row.remaining_rial;
    branch.rows.push(row);
    branches.set(row.branch_id, branch);
  }
  return <section className="pk-list">
    <h4>مانده چک برگشتی کارآمد · برگشتی نزد مشتری · سررسید ۱۴۰۵ و سه چک انتقالی مشخص از ۱۴۰۴</h4>
    <div className="csd-table-wrap"><table className="csd-table">
      <thead><tr><th>شعبه / مشتری</th><th>مانده (تومان)</th></tr></thead>
      <tbody>{[...branches].sort((a, b) => b[1].amount - a[1].amount).map(([id, branch]) => <Fragment key={id ?? "unknown"}>
        <tr className={selected === id ? "pk-branch-open" : undefined}><td>
          <button type="button" className="pk-branch-toggle" aria-expanded={selected === id}
            onClick={() => setSelected(selected === id ? undefined : id)}>{selected === id ? "▾" : "◂"} {branch.name}</button>
        </td><td className="num">{fullToman(branch.amount)}</td></tr>
        {selected === id && branch.rows.slice().sort((a, b) => b.remaining_rial - a.remaining_rial).map((row) =>
          <tr key={row.dl_ref ?? "unknown"} className="pk-branch-detail">
            <td>{row.customer_name || "مشتری نامشخص"} · {faDigits(row.customer_code)}
              {!!row.cheques?.length && <details><summary>ریز چک‌ها و سررسید</summary>
                <table className="csd-table"><thead><tr><th>شناسه / شماره چک</th><th>سررسید</th><th>مبلغ اولیه (تومان)</th><th>مانده (تومان)</th></tr></thead>
                  <tbody>{row.cheques.map((c) => <tr key={c.cheque_id}><td>{fa(c.cheque_id)} / {faDigits(c.cheque_number)}</td><td>{faDigits(c.due_date_jalali)}</td><td>{fullToman(c.original_rial)}</td><td>{fullToman(c.remaining_rial)}</td></tr>)}</tbody>
                </table>
              </details>}
            </td>
            <td className="num">{fullToman(row.remaining_rial)}</td>
          </tr>)}
      </Fragment>)}</tbody>
    </table></div>
  </section>;
}

type ExplorerRootTab = "all" | "balance" | "returned";
type ExplorerChannelMode = "combined" | "monthly" | "returned";
type ExplorerView =
  | { kind: "root"; tab: ExplorerRootTab }
  | { kind: "channel"; system: ReceivableSystem; mode: ExplorerChannelMode; allKaramadReturned?: boolean }
  | { kind: "branch"; system: ReceivableSystem; branchId: number; branchName: string; mode: "customers" | "returned" };

const CHANNEL_LABELS: Record<ReceivableSystem, string> = {
  rahkaran: "راهکاران بدون اینترنتی",
  rahkaranOnline: "اینترنتی راهکاران",
  karamad: "سایر شعب کارآمد",
  chain: "زنجیره‌ای",
  karamadOnline: "اینترنتی کارآمد",
};

const CHANNEL_SHORT_LABELS: Record<ReceivableSystem, string> = {
  rahkaran: "راهکاران",
  rahkaranOnline: "اینترنتی راهکاران",
  karamad: "کارآمد",
  chain: "زنجیره‌ای",
  karamadOnline: "اینترنتی کارآمد",
};

function rootPath(tab: ExplorerRootTab): ExplorerView[] {
  return tab === "all"
    ? [{ kind: "root", tab: "all" }]
    : [{ kind: "root", tab: "all" }, { kind: "root", tab }];
}

function ReceivablesExplorer({ data, initialTab, receivedReport, open, onClose }: {
  data: ReceivablesSummary;
  initialTab: ExplorerRootTab;
  receivedReport?: TreasuryCheque[];
  open: (view: View) => void;
  onClose: () => void;
}) {
  const [history, setHistory] = useState<ExplorerView[]>(() => rootPath(initialTab));
  const [exporting, setExporting] = useState<ReceivableSystem | "all" | null>(null);
  const [exportError, setExportError] = useState("");
  useEffect(() => {
    setHistory(rootPath(initialTab));
  }, [initialTab]);

  const downloadExcel = async (channel: ReceivableSystem | "all") => {
    setExportError("");
    setExporting(channel);
    try {
      const response = await fetch(`/api/v1/finance/receivables-summary/monthly.xlsx?channel=${encodeURIComponent(channel)}`);
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `خطای ${response.status}`);
      }
      const blob = await response.blob();
      const disp = response.headers.get("Content-Disposition") || "";
      const utfMatch = disp.match(/filename\*=UTF-8''([^;]+)/i);
      const asciiMatch = disp.match(/filename="?([^";]+)"?/i);
      let filename = `receivables-monthly-${channel}.xlsx`;
      if (utfMatch?.[1]) {
        try { filename = decodeURIComponent(utfMatch[1]); } catch { /* keep fallback */ }
      } else if (asciiMatch?.[1]) {
        filename = asciiMatch[1];
      }
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "خروجی اکسل آماده نشد. دوباره تلاش کنید.");
    } finally {
      setExporting(null);
    }
  };

  const rr = data.rahkaran;
  const km = reconcileKaramadReceivables(data);
  const report = data.karamad_return_report;
  const monthly = useMonthlyReceivables(Boolean(rr), Boolean(data.karamad));

  const current = history[history.length - 1];
  const openChannel = (view: Extract<ExplorerView, { kind: "channel" }>) =>
    setHistory((prev) => [...prev.filter((item) => item.kind === "root"), view]);
  const openBranch = (view: Extract<ExplorerView, { kind: "branch" }>) =>
    setHistory((prev) => [...prev.filter((item) => item.kind !== "branch"), view]);
  const replaceTop = (view: ExplorerView) => setHistory((prev) => [...prev.slice(0, -1), view]);
  const goBack = () => {
    if (history.length > 1) setHistory((prev) => prev.slice(0, -1));
    else onClose();
  };
  const jumpToCrumb = (idx: number) => setHistory((prev) => prev.slice(0, idx + 1));

  const { chainBranches, chainBalance, onlineBranches, onlineBalance: karamadOnlineBalance } = splitKaramadBalance(km);
  const allKaramadBranches = km?.branches || [];
  const otherKaramadBranches = allKaramadBranches.filter((b) => !chainBranches.includes(b) && !onlineBranches.includes(b));
  const onlineBalance = rahkaranOnlineBalance(rr);
  const rahkaranOnlineReturned = (rr?.customers || []).filter(isRahkaranOnline).reduce((sum, r) => sum + r.returned_rial, 0);

  const branchGroup = (branches: typeof allKaramadBranches): BalanceParts => ({
    balance_rial: branches.reduce((sum, b) => sum + b.balance_rial, 0),
    returned_rial: branches.reduce((sum, b) => sum + b.returned_rial, 0),
  });
  const chainGroup = branchGroup(chainBranches);
  const kmOnlineGroup = branchGroup(onlineBranches);

  const channelSource = (system: ReceivableSystem, allKaramadReturned = false): BalanceParts | undefined => {
    if (system === "rahkaranOnline") return rr ? { balance_rial: onlineBalance, returned_rial: rahkaranOnlineReturned } : undefined;
    if (system === "rahkaran") return rr ? { balance_rial: rr.balance_rial - onlineBalance, returned_rial: rr.returned_rial - rahkaranOnlineReturned } : undefined;
    if (!km) {
      if (allKaramadReturned && system === "karamad" && report) return { balance_rial: 0, returned_rial: report.remaining_rial };
      return undefined;
    }
    if (system === "chain") return chainGroup;
    if (system === "karamadOnline") return kmOnlineGroup;
    if (allKaramadReturned) return { balance_rial: km.balance_rial, returned_rial: report?.remaining_rial ?? km.returned_rial };
    return {
      balance_rial: km.balance_rial - chainBalance - karamadOnlineBalance,
      returned_rial: km.returned_rial - chainGroup.returned_rial - kmOnlineGroup.returned_rial,
    };
  };

  const totalRial = rr && km ? sumBalance(rr) + sumBalance(km) : undefined;
  const balanceRial = rr && km ? rr.balance_rial + km.balance_rial : undefined;
  const returnedRial = rr && report ? rr.returned_rial + report.remaining_rial : undefined;

  const pct = (part?: number, whole?: number) => part !== undefined && whole && whole > 0 ? `${nf1.format((100 * part) / whole)}٪` : "";
  const money = (rial: number) => `${shortToman(rial)} تومان`;

  const crumbLabel = (v: ExplorerView) => {
    if (v.kind === "root") return v.tab === "all" ? "کل مطالبات باز" : v.tab === "balance" ? "مانده حساب مشتریان" : "مانده چک برگشتی";
    if (v.kind === "channel") return v.allKaramadReturned ? "کارآمد (چک برگشتی)" : CHANNEL_LABELS[v.system];
    return v.branchName;
  };

  const openRoot = (tab: ExplorerRootTab) => {
    if (current.kind === "root" && current.tab === tab) return;
    setHistory(rootPath(tab));
  };

  // محاسبه گروه‌های تفکیک ماهانه (FIFO)
  const monthlyContext = useMemo(() => {
    const onlineSet = new Set(rr?.customers.filter(isRahkaranOnline).map((r) => r.code));
    const rawSplit = splitKaramadBalance(data.karamad);
    const chainSet = new Set(rawSplit.chainBranches.map((r) => r.branch_id));
    const kmOnlineSet = new Set(rawSplit.onlineBranches.map((r) => r.branch_id));
    const baseBalance = (data.karamad?.balance_rial ?? 0) - rawSplit.chainBalance - rawSplit.onlineBalance;
    const groups = [
      { system: "rahkaran" as ReceivableSystem, label: "راهکاران", rows: monthly.reports.rahkaran?.filter((r) => !onlineSet.has(r.code!)), expected: (rr?.balance_rial ?? 0) - onlineBalance },
      { system: "karamad" as ReceivableSystem, label: "کارآمد", rows: monthly.reports.karamad?.filter((r) => !chainSet.has(r.branch_id!) && !kmOnlineSet.has(r.branch_id!)), expected: baseBalance },
      { system: "chain" as ReceivableSystem, label: "زنجیره‌ای", rows: monthly.reports.karamad?.filter((r) => chainSet.has(r.branch_id!)), expected: rawSplit.chainBalance },
      { system: "rahkaranOnline" as ReceivableSystem, label: "اینترنتی راهکاران", rows: monthly.reports.rahkaran?.filter((r) => onlineSet.has(r.code!)), expected: onlineBalance },
      { system: "karamadOnline" as ReceivableSystem, label: "اینترنتی کارآمد", rows: monthly.reports.karamad?.filter((r) => kmOnlineSet.has(r.branch_id!)), expected: rawSplit.onlineBalance },
    ].map(({ rows, ...group }) => {
      if (!rows) return { ...group, months: undefined, total: undefined };
      const months = new Map<string, number>();
      for (const row of rows) {
        for (const [period, amount] of Object.entries(row.months)) months.set(period, (months.get(period) ?? 0) + amount);
      }
      return { ...group, months, total: [...months.values()].reduce((s, a) => s + a, 0) };
    });
    const periods = sortPeriods(groups.flatMap(({ months }) => (months ? [...months.keys()] : [])));
    return { groups, periods, onlineSet, chainSet, kmOnlineSet };
  }, [data.karamad, monthly.reports.karamad, monthly.reports.rahkaran, onlineBalance, rr]);

  const cell = (amount: number | undefined) => amount === undefined ? "—" : fullToman(amount);

  const renderChannelView = (view: Extract<ExplorerView, { kind: "channel" }>) => {
    const src = channelSource(view.system, view.allKaramadReturned);
    const customerSelected = isRahkaranSystem(view.system);
    const title = view.allKaramadReturned ? "کارآمد · کل چک‌های برگشتی" : CHANNEL_LABELS[view.system];

    const channelKaramadBranches = view.system === "chain" ? chainBranches : view.system === "karamadOnline" ? onlineBranches : otherKaramadBranches;
    const channelBranchIds = new Set(channelKaramadBranches.map((b) => b.branch_id));

    const combinedRows = customerSelected
      ? (rr?.customers || [])
          .filter((r) => isRahkaranOnline(r) === (view.system === "rahkaranOnline"))
          .map((r) => ({ id: r.code, name: `${r.name} · ${faDigits(r.code)}`, balance_rial: r.balance_rial, returned_rial: r.returned_rial }))
          .filter((r) => sumBalance(r) > 0 || r.returned_rial !== 0)
          .sort((a, b) => sumBalance(b) - sumBalance(a))
      : channelKaramadBranches
          .map((b) => ({ id: b.branch_id, name: b.branch_name, balance_rial: b.balance_rial, returned_rial: b.returned_rial }))
          .filter((r) => sumBalance(r) !== 0 || r.returned_rial !== 0)
          .sort((a, b) => sumBalance(b) - sumBalance(a));

    const selectedMonthlyReport = customerSelected ? monthly.reports.rahkaran : monthly.reports.karamad;
    const monthlyById = new Map(selectedMonthlyReport?.map((row) => [customerSelected ? row.code : row.branch_id, row.months]));
    const monthlyRows = (customerSelected
      ? (rr?.customers || [])
          .filter((r) => isRahkaranOnline(r) === (view.system === "rahkaranOnline"))
          .map((r) => ({ id: r.code, name: r.name, amount: r.balance_rial }))
      : (data.karamad?.branches || [])
          .filter((r) => view.system === "chain"
            ? monthlyContext.chainSet.has(r.branch_id)
            : view.system === "karamadOnline"
              ? monthlyContext.kmOnlineSet.has(r.branch_id)
              : !monthlyContext.chainSet.has(r.branch_id) && !monthlyContext.kmOnlineSet.has(r.branch_id))
          .map((r) => ({ id: r.branch_id, name: r.branch_name, amount: r.balance_rial }))
    ).filter((r) => r.amount > 0).sort((a, b) => b.amount - a.amount);
    const detailPeriods = sortPeriods(monthlyRows.flatMap((r) => Object.keys(monthlyById.get(r.id) ?? {})));

    const karamadReturnedBranches = (() => {
      if (!report) return [];
      const map = new Map<number, { id: number; name: string; amount: number; count: number }>();
      for (const row of report.rows) {
        const id = row.branch_id ?? -1;
        if (!view.allKaramadReturned && !channelBranchIds.has(id)) continue;
        const entry = map.get(id) || { id, name: row.branch_name || "شعبه نامشخص", amount: 0, count: 0 };
        entry.amount += row.remaining_rial;
        entry.count += 1;
        map.set(id, entry);
      }
      return [...map.values()].sort((a, b) => b.amount - a.amount);
    })();

    const rahkaranReturnedRows = customerSelected
      ? (rr?.customers || [])
          .filter((r) => isRahkaranOnline(r) === (view.system === "rahkaranOnline") && r.returned_rial > 0)
          .sort((a, b) => b.returned_rial - a.returned_rial)
      : [];

    return <>
      <div className="rx-channel-head">
        <div className="rx-channel-title">
          <h4>{title}</h4>
          {src && <div className="rx-channel-stats">
            <span>کل مطالبات: <b>{money(sumBalance(src))}</b></span>
            <span>مانده حساب: <b>{money(src.balance_rial)}</b></span>
            <span>چک برگشتی: <b>{money(src.returned_rial)}</b></span>
          </div>}
        </div>
        <div className="rx-mode-tabs" role="tablist" aria-label="حالت نمایش کانال">
          {([
            ["combined", "نمای ترکیبی"],
            ["monthly", "تفکیک ماهانه (FIFO)"],
            ["returned", "چک‌های برگشتی"],
          ] as [ExplorerChannelMode, string][]).map(([modeKey, modeLabel]) => (
            <button key={modeKey} type="button" role="tab" aria-selected={view.mode === modeKey}
              className={`rx-mode-tab${view.mode === modeKey ? " active" : ""}`}
              onClick={() => replaceTop({ ...view, mode: modeKey, allKaramadReturned: modeKey === "returned" ? view.allKaramadReturned : false })}>
              {modeLabel}
            </button>
          ))}
          <button type="button" className="rx-export-btn" disabled={exporting !== null}
            onClick={() => void downloadExcel(view.system)}>
            {exporting === view.system ? "در حال ساخت اکسل…" : "⬇ اکسل این کانال"}
          </button>
        </div>
      </div>

      {view.mode === "combined" && <section className="pk-list">
        <h4>کل مطالبات و اجزا به تفکیک {customerSelected ? "مشتری" : "شعبه (برای ریز مشتریان روی شعبه بزنید)"}</h4>
        <div className="csd-table-wrap">
          <table className="csd-table">
            <thead><tr>
              <th scope="col">{customerSelected ? "مشتری" : "شعبه"}</th>
              <th scope="col">مانده حساب (تومان)</th>
              <th scope="col">چک برگشتی (تومان)</th>
              <th scope="col">کل مطالبات (تومان)</th>
            </tr></thead>
            <tbody>{combinedRows.map((row) => <tr key={row.id}>
              <td>{customerSelected
                ? row.name
                : <button type="button" className="pk-branch-toggle"
                    onClick={() => openBranch({ kind: "branch", system: view.system, branchId: Number(row.id), branchName: row.name, mode: "customers" })}>
                    <span aria-hidden="true">◂</span><span>{row.name}</span>
                  </button>}</td>
              <td className="num">{fullToman(row.balance_rial)}</td>
              <td className="num">{fullToman(row.returned_rial)}</td>
              <td className="num">{fullToman(sumBalance(row))}</td>
            </tr>)}</tbody>
          </table>
          {!combinedRows.length && <p className="csd-empty">مبلغی برای این بخش ثبت نشده است.</p>}
        </div>
      </section>}

      {view.mode === "monthly" && <section className="pk-list">
        <h4>مانده ماهانه {title} به تفکیک {customerSelected ? "مشتری" : "هیبرید و شعبه"} (تومان)</h4>
        {selectedMonthlyReport === undefined && <p className="xo-loading">در حال دریافت جزئیات ماهانه…</p>}
        {selectedMonthlyReport === null && <p className="profile-warning">جزئیات ماهانه در دسترس نیست.</p>}
        {selectedMonthlyReport && !monthlyRows.length && <p className="csd-empty">مانده‌ای برای این گروه ثبت نشده است.</p>}
        {selectedMonthlyReport && monthlyRows.length > 0 && <div className="csd-table-wrap">
          <table className="csd-table pk-monthly-table pk-monthly-detail">
            <thead><tr>
              <th scope="col">{customerSelected ? "مشتری" : "هیبرید / شعبه"}</th>
              {detailPeriods.map((period) => <th scope="col" key={period}>{periodLabel(period)}</th>)}
              <th scope="col">جمع (تومان)</th>
            </tr></thead>
            <tbody>{monthlyRows.map((row) => {
              const months = monthlyById.get(row.id);
              return <tr key={row.id}>
                <th scope="row">{customerSelected
                  ? <>{row.name}<small>{faDigits(String(row.id))}</small></>
                  : <div className="rx-branch-actions">
                      <button type="button" className="pk-branch-toggle"
                        onClick={() => openBranch({ kind: "branch", system: view.system, branchId: Number(row.id), branchName: row.name, mode: "customers" })}>
                        <span aria-hidden="true">◂</span><span>{row.name}</span>
                      </button>
                      <a className="rx-ext-link" href={`/files/hybrids/${encodeURIComponent(row.name)}?tab=debt#largest-debtors`}>پرونده ←</a>
                    </div>}</th>
                {detailPeriods.map((period) => <td className="num" key={period}>{cell(months ? months[period] ?? 0 : undefined)}</td>)}
                <td className="num">{cell(months && Object.values(months).reduce((sum, a) => sum + a, 0))}</td>
              </tr>;
            })}</tbody>
            <tfoot><tr>
              <th scope="row">جمع کل</th>
              {detailPeriods.map((period) => <td className="num" key={period}>
                {cell(monthlyRows.reduce((sum, row) => sum + (monthlyById.get(row.id)?.[period] ?? 0), 0))}
              </td>)}
              <td className="num">{cell(monthlyRows.reduce((sum, row) => {
                const months = monthlyById.get(row.id);
                return sum + (months ? Object.values(months).reduce((s, a) => s + a, 0) : 0);
              }, 0))}</td>
            </tr></tfoot>
          </table>
        </div>}
      </section>}

      {view.mode === "returned" && <section className="pk-list">
        {customerSelected ? <>
          <h4>چک‌های برگشتی {title} به تفکیک مشتری</h4>
          <div className="csd-table-wrap">
            <table className="csd-table">
              <thead><tr><th>مشتری</th><th>چک برگشتی (تومان)</th><th>کل مطالبات (تومان)</th></tr></thead>
              <tbody>{rahkaranReturnedRows.map((r) => <tr key={r.code}>
                <td>{r.name} · {faDigits(r.code)}</td>
                <td className="num">{fullToman(r.returned_rial)}</td>
                <td className="num">{fullToman(sumBalance(r))}</td>
              </tr>)}</tbody>
            </table>
            {!rahkaranReturnedRows.length && <p className="csd-empty">چک برگشتی برای این گروه ثبت نشده است.</p>}
          </div>
        </> : <>
          <h4>مانده چک برگشتی کارآمد به تفکیک شعبه · برای ریز چک‌ها روی شعبه بزنید</h4>
          {!report && <p className="profile-warning">مانده گزارش چک برگشتی کارآمد در دسترس نیست.</p>}
          {report && <div className="csd-table-wrap">
            <table className="csd-table">
              <thead><tr><th>شعبه</th><th>تعداد مشتری</th><th>مانده چک برگشتی (تومان)</th></tr></thead>
              <tbody>{karamadReturnedBranches.map((b) => <tr key={b.id}>
                <td><button type="button" className="pk-branch-toggle"
                  onClick={() => openBranch({ kind: "branch", system: view.system, branchId: b.id, branchName: b.name, mode: "returned" })}>
                  <span aria-hidden="true">◂</span><span>{b.name}</span>
                </button></td>
                <td className="num">{fa(b.count)}</td>
                <td className="num">{fullToman(b.amount)}</td>
              </tr>)}</tbody>
            </table>
            {!karamadReturnedBranches.length && <p className="csd-empty">چک برگشتی برای این گروه ثبت نشده است.</p>}
          </div>}
        </>}
      </section>}
    </>;
  };

  const renderBranchView = (view: Extract<ExplorerView, { kind: "branch" }>) => {
    const branchInfo = allKaramadBranches.find((b) => b.branch_id === view.branchId);
    const branchReturnRows = (report?.rows || [])
      .filter((r) => (r.branch_id ?? -1) === view.branchId)
      .sort((a, b) => b.remaining_rial - a.remaining_rial);
    const branchReturnTotal = branchReturnRows.reduce((s, r) => s + r.remaining_rial, 0);
    const canShowCustomers = view.branchId >= 0;
    const effectiveMode = canShowCustomers ? view.mode : "returned";

    return <>
      <div className="rx-channel-head">
        <div className="rx-channel-title">
          <h4>{view.branchName}</h4>
          <div className="rx-channel-stats">
            {branchInfo && <>
              <span>کل مطالبات: <b>{money(sumBalance(branchInfo))}</b></span>
              <span>مانده حساب: <b>{money(branchInfo.balance_rial)}</b></span>
              <span>چک برگشتی: <b>{money(branchInfo.returned_rial)}</b></span>
            </>}
            {!branchInfo && report && <span>چک برگشتی: <b>{money(branchReturnTotal)}</b></span>}
            {view.branchId >= 0 && <a className="rx-ext-link" href={`/files/hybrids/${encodeURIComponent(view.branchName)}?tab=debt#largest-debtors`}>پرونده کامل هیبرید ←</a>}
          </div>
        </div>
        <div className="rx-mode-tabs" role="tablist" aria-label="حالت نمایش شعبه">
          {canShowCustomers && <button type="button" role="tab" aria-selected={effectiveMode === "customers"}
            className={`rx-mode-tab${effectiveMode === "customers" ? " active" : ""}`}
            onClick={() => replaceTop({ ...view, mode: "customers" })}>
            مشتریان شعبه
          </button>}
          <button type="button" role="tab" aria-selected={effectiveMode === "returned"}
            className={`rx-mode-tab${effectiveMode === "returned" ? " active" : ""}`}
            onClick={() => replaceTop({ ...view, mode: "returned" })}>
            چک‌های برگشتی شعبه
          </button>
        </div>
      </div>

      {effectiveMode === "customers" && <BranchReceivables id={view.branchId} metric="total" name={view.branchName} showSplit />}

      {effectiveMode === "returned" && <section className="pk-list">
        <h4>چک‌های برگشتی {view.branchName} · {fa(branchReturnRows.length)} مشتری</h4>
        {!report && <p className="profile-warning">گزارش چک برگشتی کارآمد در دسترس نیست.</p>}
        {report && !branchReturnRows.length && <p className="csd-empty">چک برگشتی فعالی برای این شعبه ثبت نشده است.</p>}
        {report && branchReturnRows.length > 0 && <div className="csd-table-wrap">
          <table className="csd-table">
            <thead><tr><th>مشتری و ریز چک‌ها</th><th>مانده برگشتی (تومان)</th></tr></thead>
            <tbody>{branchReturnRows.map((row) => <tr key={row.dl_ref ?? row.customer_code}>
              <td>
                {row.customer_name || "مشتری نامشخص"} · {faDigits(row.customer_code)}
                {!!row.cheques?.length && <details>
                  <summary>ریز چک‌ها و سررسید ({fa(row.cheques.length)} فقره)</summary>
                  <table className="csd-table">
                    <thead><tr><th>شناسه / شماره چک</th><th>سررسید</th><th>مبلغ اولیه (تومان)</th><th>مانده (تومان)</th></tr></thead>
                    <tbody>{row.cheques.map((c) => <tr key={c.cheque_id}>
                      <td>{fa(c.cheque_id)} / {faDigits(c.cheque_number)}</td>
                      <td>{faDigits(c.due_date_jalali)}</td>
                      <td className="num">{fullToman(c.original_rial)}</td>
                      <td className="num">{fullToman(c.remaining_rial)}</td>
                    </tr>)}</tbody>
                  </table>
                </details>}
              </td>
              <td className="num">{fullToman(row.remaining_rial)}</td>
            </tr>)}</tbody>
          </table>
        </div>}
      </section>}
    </>;
  };

  const balShareNum = totalRial && balanceRial !== undefined && totalRial > 0 ? (100 * balanceRial) / totalRial : 0;
  const retShareNum = totalRial && returnedRial !== undefined && totalRial > 0 ? Math.max(0, 100 - balShareNum) : 0;

  return <div className="rx-explorer">
    <div className="rx-nav">
      <div className="rx-nav-actions">
        <button type="button" className="rx-back" onClick={goBack}>
          {history.length > 1 ? "→ بازگشت" : "→ بازگشت به خلاصه"}
        </button>
        <button type="button" className="rx-export-btn" disabled={exporting !== null}
          onClick={() => void downloadExcel("all")}>
          {exporting === "all" ? "در حال ساخت اکسل…" : "⬇ خروجی اکسل (کل به جز)"}
        </button>
      </div>
      <div className="rx-crumbs" role="navigation" aria-label="مسیر کل به جز">
        {history.map((item, idx) => {
          const isLast = idx === history.length - 1;
          return <Fragment key={`${item.kind}-${idx}`}>
            {idx > 0 && <span className="rx-crumb-sep" aria-hidden="true">/</span>}
            {isLast
              ? <span className="rx-crumb-current">{crumbLabel(item)}</span>
              : <button type="button" className="rx-crumb-btn" onClick={() => jumpToCrumb(idx)}>{crumbLabel(item)}</button>}
          </Fragment>;
        })}
      </div>
    </div>
    {exportError && <p role="alert" className="profile-warning">{exportError}</p>}

    <div className="rx-kpi-strip">
      <button type="button"
        className={`rx-kpi-card watch${current.kind === "root" && current.tab === "all" ? " active" : ""}`}
        onClick={() => openRoot("all")}>
        <small>کل مطالبات باز</small>
        <b>{totalRial !== undefined ? shortToman(totalRial) : "—"}</b>
        <span>{totalRial !== undefined ? "تومان · نمای ترکیبی ۲ سیستم و ۵ کانال" : "داده کامل در دسترس نیست"}</span>
      </button>
      <button type="button"
        className={`rx-kpi-card neutral${(current.kind === "root" && current.tab === "balance") || (current.kind === "channel" && current.mode === "monthly") ? " active" : ""}`}
        onClick={() => openRoot("balance")}>
        <small>مانده حساب مشتریان {pct(balanceRial, totalRial) ? `(${pct(balanceRial, totalRial)})` : ""}</small>
        <b>{balanceRial !== undefined ? shortToman(balanceRial) : "—"}</b>
        <span>{balanceRial !== undefined ? "تومان · تفکیک ۵ کانال و ماهانه FIFO" : "داده در دسترس نیست"}</span>
      </button>
      <button type="button"
        className={`rx-kpi-card follow${(current.kind === "root" && current.tab === "returned") || (current.kind === "channel" && current.mode === "returned") ? " active" : ""}`}
        onClick={() => openRoot("returned")}>
        <small>مانده چک برگشتی {pct(returnedRial, totalRial) ? `(${pct(returnedRial, totalRial)})` : ""}</small>
        <b>{returnedRial !== undefined ? shortToman(returnedRial) : "—"}</b>
        <span>{returnedRial !== undefined ? "تومان · ریز چک‌ها و مشتریان برگشتی" : "داده در دسترس نیست"}</span>
      </button>
    </div>

    {current.kind === "root" && current.tab === "all" && <>
      {totalRial !== undefined && totalRial > 0 && balanceRial !== undefined && returnedRial !== undefined && (
        <div className="rx-split-bar">
          <div className="rx-split-head">
            <span>ساختار کل مطالبات باز (برای ورود به هر بخش کلیک کنید)</span>
            <span>{shortToman(totalRial)} تومان</span>
          </div>
          <div className="rx-split-track">
            <button type="button" className="rx-split-seg balance" style={{ width: `${balShareNum}%` }}
              title={`مانده حساب مشتریان: ${shortToman(balanceRial)} تومان`} onClick={() => openRoot("balance")} />
            <button type="button" className="rx-split-seg returned" style={{ width: `${retShareNum}%` }}
              title={`مانده چک برگشتی: ${shortToman(returnedRial)} تومان`} onClick={() => openRoot("returned")} />
          </div>
          <div className="rx-split-legend">
            <button type="button" onClick={() => openRoot("balance")}>
              <i style={{ background: "#0d9488" }} /> مانده حساب مشتریان: {shortToman(balanceRial)} تومان ({pct(balanceRial, totalRial)})
            </button>
            <button type="button" onClick={() => openRoot("returned")}>
              <i style={{ background: "#d97706" }} /> مانده چک برگشتی: {shortToman(returnedRial)} تومان ({pct(returnedRial, totalRial)})
            </button>
          </div>
        </div>
      )}

      <div className="pk-facts receivables-systems">
        {([
          {
            key: "rahkaran", label: "راهکاران", source: rr,
            groups: [
              { id: "rahkaranOnline" as ReceivableSystem, title: "اینترنتی راهکاران" },
              { id: "rahkaran" as ReceivableSystem, title: "راهکاران بدون اینترنتی" },
            ],
          },
          {
            key: "karamad", label: "کارآمد", source: km,
            groups: [
              { id: "chain" as ReceivableSystem, title: "زنجیره‌ای" },
              { id: "karamadOnline" as ReceivableSystem, title: "اینترنتی کارآمد" },
              { id: "karamad" as ReceivableSystem, title: "سایر شعب کارآمد" },
            ],
          },
        ] as const).map(({ key, label, source, groups }) => (
          <div key={key}>
            <b>{label}</b>
            {source ? <>
              <small>کل مطالبات {shortToman(sumBalance(source))} تومان
                {sumBalance(source) > 0 && ` · سهم برگشتی ${nf1.format((100 * source.returned_rial) / sumBalance(source))}٪`}
              </small>
              <small>مانده حساب · {shortToman(source.balance_rial)} تومان</small>
              <small>چک‌های برگشتی · {shortToman(source.returned_rial)} تومان</small>
              {groups.map((g) => {
                const part = channelSource(g.id);
                if (!part) return null;
                return <button key={g.id} type="button" className="pk-go pk-receivable-subgroup"
                  onClick={() => openChannel({ kind: "channel", system: g.id, mode: "combined" })}>
                  <strong>{g.title} · {shortToman(sumBalance(part))} تومان ←</strong>
                  <small>مانده حساب {shortToman(part.balance_rial)} · برگشتی {shortToman(part.returned_rial)} تومان</small>
                </button>;
              })}
            </> : <small>داده در دسترس نیست</small>}
          </div>
        ))}
      </div>
      <p className="pk-note">برگشتی کارآمد بر اساس مانده چک‌ها و شعبه ثبت‌شده در گزارش کارآمد است. مانده حساب از کسر این مبلغ از کل مطالبات دفتر کل به دست می‌آید.</p>
    </>}

    {current.kind === "root" && current.tab === "balance" && <>
      <div className="pk-facts receivables-systems five">
        {(["rahkaran", "karamad", "chain", "rahkaranOnline", "karamadOnline"] as ReceivableSystem[]).map((sys) => {
          const src = channelSource(sys);
          return <div key={sys}>
            <b>{CHANNEL_SHORT_LABELS[sys]}</b>
            {src ? <button type="button" className="pk-go"
              onClick={() => openChannel({ kind: "channel", system: sys, mode: "monthly" })}>
              مانده حساب · {shortToman(src.balance_rial)} تومان ←
            </button> : <small>داده در دسترس نیست</small>}
          </div>;
        })}
      </div>

      <section className="pk-list">
        <h4>مانده حساب به تفکیک ماه (برای جزئیات مشتریان یا شعب روی نام کانال بزنید)</h4>
        <p className="pk-note">مانده فعلی بر اساس ماه ثبت بدهی در دفتر حساب و با فرض تسویه بدهی‌های قدیمی‌تر (FIFO) توزیع شده است.</p>
        {monthly.pending && <p className="xo-loading">در حال دریافت تفکیک ماهانه…</p>}
        {monthly.incomplete && <p className="profile-warning">تفکیک ماهانه برای یکی از سیستم‌ها در دسترس نیست.</p>}
        {monthlyContext.groups.some(({ months }) => months) && <div className="csd-table-wrap">
          <table className="csd-table pk-monthly-table">
            <thead><tr>
              <th scope="col">ماه</th>
              {monthlyContext.groups.map((group) => <th scope="col" key={group.system}>
                <button type="button" className="rx-col-btn"
                  onClick={() => openChannel({ kind: "channel", system: group.system, mode: "monthly" })}>
                  {group.label} (تومان)
                </button>
              </th>)}
              <th scope="col">جمع (تومان)</th>
            </tr></thead>
            <tbody>{monthlyContext.periods.map((period) => <tr key={period}>
              <th scope="row">{periodLabel(period)}</th>
              {monthlyContext.groups.map((group) => <td className="num" key={group.system}>{cell(group.months ? group.months.get(period) ?? 0 : undefined)}</td>)}
              <td className="num">{cell(monthlyContext.groups.every((g) => g.months)
                ? monthlyContext.groups.reduce((sum, g) => sum + (g.months?.get(period) ?? 0), 0) : undefined)}</td>
            </tr>)}</tbody>
            <tfoot><tr>
              <th scope="row">جمع مانده</th>
              {monthlyContext.groups.map((group) => <td className="num" key={group.system}>{cell(group.total)}</td>)}
              <td className="num">{cell(monthlyContext.groups.every((g) => g.months)
                ? monthlyContext.groups.reduce((sum, g) => sum + (g.total ?? 0), 0) : undefined)}</td>
            </tr></tfoot>
          </table>
        </div>}
        {monthlyContext.groups.some(({ total, expected }) => total !== undefined && Math.abs(total - expected) > 10)
          && <p className="pk-note">جمع گزارش ماهانه با مبلغ کارت اختلاف دارد.</p>}
      </section>
    </>}

    {current.kind === "root" && current.tab === "returned" && <>
      <div className="pk-facts receivables-systems">
        <div>
          <b>راهکاران</b>
          {rr ? <button type="button" className="pk-go"
            onClick={() => openChannel({ kind: "channel", system: "rahkaran", mode: "returned" })}>
            مانده چک برگشتی · {shortToman(rr.returned_rial)} تومان ←
          </button> : <small>داده در دسترس نیست</small>}
        </div>
        <div>
          <b>کارآمد</b>
          {report ? <button type="button" className="pk-go"
            onClick={() => openChannel({ kind: "channel", system: "karamad", mode: "returned", allKaramadReturned: true })}>
            مانده چک برگشتی · {shortToman(report.remaining_rial)} تومان ←
          </button> : <small>مانده گزارش چک برگشتی در دسترس نیست</small>}
        </div>
      </div>
      <p className="pk-note">
        مانده کارآمد در این کارت از گزارش چک برگشتی می‌آید؛ در تفکیک «کل مطالبات» فقط سهمی از چک‌های برگشتی که در مانده بدهکار دفتر کل مشتری باز است از مانده حساب کسر می‌شود.
        {(report?.outside_ledger_rial ?? 0) > 0 && ` (${money(report!.outside_ledger_rial!)} از چک‌های برگشتی روی مشتریانی با مانده صفر یا بستانکار است و پس از بستن یا سند خوردن چک‌ها در کارآمد به‌صورت خودکار تطبیق می‌یابد.)`}
      </p>
    </>}

    {current.kind === "channel" && renderChannelView(current)}
    {current.kind === "branch" && renderBranchView(current)}
  </div>;
}

function ReceivablesCards({ data, open, receivedReport }: {
  data: ReceivablesSummary; open: (view: View) => void; receivedReport?: TreasuryCheque[];
}) {
  const showPeek = usePeek();
  const combinedData = { ...data, karamad: reconcileKaramadReceivables(data) };
  const cards = [
    { title: "کل مطالبات باز", tone: "watch", tab: "all" as ExplorerRootTab, amount: sumBalance },
    { title: "مانده حساب مشتریان", tone: "neutral", tab: "balance" as ExplorerRootTab, metric: "balance_rial" as BalanceMetric, amount: (r: BalanceParts) => r.balance_rial },
    { title: "مانده چک برگشتی", tone: "follow", tab: "returned" as ExplorerRootTab, metric: "returned_rial" as BalanceMetric, amount: (r: BalanceParts) => r.returned_rial },
  ];
  const money = (rial: number) => `${shortToman(rial)} تومان`;
  return <div className="xo-stats">{cards.map(({ title, tone, tab, metric, amount }) => {
        const rr = data.rahkaran;
        const returnedCard = metric === "returned_rial";
        const report = data.karamad_return_report;
        const km = returnedCard ? (report ? { balance_rial: 0, returned_rial: report.remaining_rial } : undefined) : combinedData.karamad;
        const splitChain = metric === "balance_rial";
        const { chainBalance, onlineBalance: karamadOnlineBalance } = splitKaramadBalance(combinedData.karamad);
        const onlineBalance = splitChain ? rahkaranOnlineBalance(rr) : 0;
        const value = rr && km ? shortToman(amount(rr) + amount(km)) : "—";
        return <Stat key={title} label={title} tone={tone} value={value} unit={rr && km ? "تومان" : ""}
          hint={`راهکاران ${rr ? money(amount(rr) - onlineBalance) : "—"} · کارآمد ${km ? money(amount(km) - (splitChain ? chainBalance + karamadOnlineBalance : 0)) : "—"}${splitChain ? ` · زنجیره‌ای ${km ? money(chainBalance) : "—"} · اینترنتی راهکاران ${rr ? money(onlineBalance) : "—"} · اینترنتی کارآمد ${km ? money(karamadOnlineBalance) : "—"}` : ""}`}
          go={() => open("customers")} peek={{
            title: "مطالبات · نمای کل به جز",
            value: "",
            wide: true,
            fullWidth: true,
            page: PAGE_NAMES.customers,
            content: <ReceivablesExplorer key={tab} data={data} initialTab={tab} receivedReport={receivedReport} open={open} onClose={() => showPeek(null)} />,
          }} />;
      })}</div>;
}

function useReceivablesSummary() {
  const [sources, setSources] = useState<Partial<Record<"rahkaran" | "karamad", ReceivablesSummary>>>({});
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const url = "/api/v1/finance/receivables-summary";
    for (const system of ["rahkaran", "karamad"] as const) {
      const label = system === "rahkaran" ? "راهکاران" : "کارآمد";
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(system === "rahkaran" ? 20_000 : 45_000)]);
      const endpoint = `${url}?system=${system}`;
      const load = async () => {
        let response = await fetch(system === "karamad" ? `${endpoint}&include_karamad_return_report=true` : endpoint, { signal });
        if (system === "karamad" && response.status === 403) response = await fetch(endpoint, { signal });
        if (!response.ok) throw Error(`خطای ${response.status}`);
        return response.json() as Promise<ReceivablesSummary>;
      };
      load().then((payload) => {
        if (!controller.signal.aborted) setSources((value) => ({ ...value, [system]: payload }));
      }).catch(() => {
        if (!controller.signal.aborted) setSources((value) => ({
          ...value, [system]: { errors: [`پاسخ سرویس مطالبات ${label} دریافت نشد.`] },
        }));
      });
    }
    return () => controller.abort();
  }, [attempt]);
  const pending = !sources.rahkaran || !sources.karamad;
  const data: ReceivablesSummary | undefined = sources.rahkaran || sources.karamad ? {
    rahkaran: sources.rahkaran?.rahkaran,
    karamad: sources.karamad?.karamad,
    karamad_return_report: sources.karamad?.karamad_return_report,
    errors: [...(sources.rahkaran?.errors || []), ...(sources.karamad?.errors || [])],
  } : undefined;
  const retry = () => { setSources({}); setAttempt((value) => value + 1); };
  return { data, pending, retry };
}

function ReceivablesBlock({ open, receivedReport, report }: {
  open: (view: View) => void; receivedReport?: TreasuryCheque[]; report: ReturnType<typeof useReceivablesSummary>;
}) {
  const { data, pending, retry } = report;
  const rr = data?.rahkaran, km = data?.karamad;
  const balance = rr?.balance_rial ?? 0, returned = rr?.returned_rial ?? 0;
  const combinedKaramad = data && reconcileKaramadReceivables(data);
  const kmBalance = combinedKaramad?.balance_rial ?? 0, kmReturned = combinedKaramad?.returned_rial ?? 0;
  const branches = (km?.branches || []).filter((b) => b.balance_rial > 0).sort((a, b) => b.balance_rial - a.balance_rial);
  const maxBranch = Math.max(1, ...branches.slice(0, 6).map((b) => b.balance_rial));
  const partial = (data?.errors || []).length > 0;
  return <article className="xo-block" id="xo-receivables">
    <div className="xo-block-title"><h3>مطالبات</h3></div>
    <div className="xo-grid">
      <div className="xo-main">
        {pending && <div className="xo-loading" role="status">در حال دریافت {[
          !data?.rahkaran && "راهکاران", !data?.karamad && "کارآمد",
        ].filter(Boolean).join(" و ")}…</div>}
        {data && <>
          {partial && <div className="profile-warning">{data.errors.join(" · ")}
            {!pending && <button type="button" className="pk-go" onClick={retry}>تلاش مجدد</button>}
          </div>}
          <ReceivablesCards data={data} open={open} receivedReport={receivedReport} />
          <div className="mc-grid">
            {rr && combinedKaramad && <ChartCard title="ترکیب مطالبات باز" note="سهم مانده حساب هر سیستم و سهم چک‌های برگشتی از مطالبات."
              legend={[{ label: "مانده حساب راهکاران", color: PALETTE.teal }, { label: "چک‌های برگشتی", color: PALETTE.amber }, { label: "مانده حساب کارآمد", color: PALETTE.violet }]}>
              <StackBar segments={[
                { label: "مانده حساب راهکاران", value: balance, color: PALETTE.teal, hint: `${fa(rr?.debtor_count)} مشتری بدهکار` },
                { label: "چک‌های برگشتی", value: returned + kmReturned, color: PALETTE.amber },
                { label: "مانده حساب کارآمد", value: kmBalance, color: PALETTE.violet },
              ]} />
            </ChartCard>}
            <ChartCard title="بیشترین مانده مشتریان شعب" note="مانده حساب مشتریان هر شعبه کارآمد پس از کسر چک برگشتی.">
              <div className="xo-hbars">
                {branches.slice(0, 6).map((b) => <button key={b.branch_id} className="xo-hbar" onClick={() => open("customers")} title={`${b.branch_name}: ${fullToman(b.balance_rial)} تومان`}>
                  <span className="xo-hbar-label">{b.branch_name}<small>{fa(b.debtor_count)} مشتری</small></span>
                  <span className="xo-hbar-track"><i style={{ width: `${(100 * b.balance_rial) / maxBranch}%`, background: PALETTE.violet }} /></span>
                  <span className="xo-hbar-value">{shortToman(b.balance_rial)}</span>
                </button>)}
                {!branches.length && <p className="xo-loading">مانده بازی ثبت نشده است.</p>}
              </div>
            </ChartCard>
          </div>
        </>}
      </div>
      <div className="xo-side"><ModuleAlarms agents={["customer_behavior"]} title="مطالبات" onGo={goToView} /></div>
    </div>
  </article>;
}

// ------------------------------------------------------------------ payables
function PayablesBlock({ open }: { open: (view: View) => void }) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getJson(`/api/v1/finance/payables`).then(setData).catch((e) => setError(e instanceof Error ? e.message : "خطا"));
  }, []);
  const m = data?.modules;
  const top = useMemo(() => {
    if (!m) return [];
    return [...m.trade.counterparties.map((p: any) => ({ ...p, module: "تجاری" })), ...m.nontrade.counterparties.map((p: any) => ({ ...p, module: "غیرتجاری" }))]
      .filter((p: any) => p.credit_balance_rial > 0).sort((a: any, b: any) => b.credit_balance_rial - a.credit_balance_rial).slice(0, 5);
  }, [m]);
  const maxTop = Math.max(1, ...top.map((p: any) => p.credit_balance_rial));
  const topAdvance = useMemo(() => {
    if (!m) return [];
    return [...m.trade.counterparties.map((p: any) => ({ ...p, module: "تجاری" })), ...m.nontrade.counterparties.map((p: any) => ({ ...p, module: "غیرتجاری" }))]
      .filter((p: any) => p.debit_balance_rial > 0).sort((a: any, b: any) => b.debit_balance_rial - a.debit_balance_rial).slice(0, 5);
  }, [m]);
  const maxAdvance = Math.max(1, ...topAdvance.map((p: any) => p.debit_balance_rial));
  const creditorPeek = (mod: any, name: string): PeekSpec => ({
    value: shortToman(mod.credit_balance_rial), page: PAGE_NAMES.payables,
    facts: [
      { label: "طرف حساب بستانکار", value: fa(mod.creditor_count) },
      { label: "سهم ۵ طرف اول", value: `${fa(Math.round((100 * [...mod.counterparties].sort((a: any, b: any) => b.credit_balance_rial - a.credit_balance_rial).slice(0, 5)
        .reduce((s2: number, p: any) => s2 + Math.max(0, p.credit_balance_rial), 0)) / Math.max(1, mod.credit_balance_rial)))}٪` },
    ],
    list: { title: `بزرگ‌ترین بدهی‌های ${name}`, rows: peekRows([...mod.counterparties].filter((p: any) => p.credit_balance_rial > 0).sort((a: any, b: any) => b.credit_balance_rial - a.credit_balance_rial),
      (p: any) => p.title, (p: any) => Number(p.credit_balance_rial || 0), (p: any) => faDigits(p.dl_code)) },
  });
  return <article className="xo-block" id="xo-payables">
    <div className="xo-block-title"><h3>پرداخت تجاری</h3><small>بدهی شرکت به تأمین‌کنندگان</small></div>
    <div className="xo-grid">
      <div className="xo-main">
        {error ? <div className="profile-warning">{error}</div> : !m ? <div className="xo-loading">در حال دریافت…</div> : <>
          <div className="xo-stats">
            <Stat label="بدهی تجاری" value={shortToman(m.trade.credit_balance_rial)} hint={`${fa(m.trade.creditor_count)} طرف حساب`} go={() => open("payables")}
              peek={creditorPeek(m.trade, "تجاری (۵۱۱۰۰۲)")} />
            <Stat label="بدهی غیرتجاری" value={shortToman(m.nontrade.credit_balance_rial)} hint={`${fa(m.nontrade.creditor_count)} طرف حساب`} go={() => open("payables")}
              peek={creditorPeek(m.nontrade, "غیرتجاری (۵۱۲۰۰۱)")} />
            <Stat tone="watch" label="پیش‌پرداخت باز" value={shortToman(m.trade.debit_balance_rial + m.nontrade.debit_balance_rial)}
              hint={`${fa(m.trade.debtor_count + m.nontrade.debtor_count)} طرف حساب · کالا یا فاکتورش مانده`} go={() => open("payables")} goLabel="پیگیری با خرید"
              peek={{ value: shortToman(m.trade.debit_balance_rial + m.nontrade.debit_balance_rial), page: PAGE_NAMES.payables,
                facts: [{ label: "تجاری", value: `${shortToman(m.trade.debit_balance_rial)} (${fa(m.trade.debtor_count)})` },
                  { label: "غیرتجاری", value: `${shortToman(m.nontrade.debit_balance_rial)} (${fa(m.nontrade.debtor_count)})` }],
                list: { title: "بزرگ‌ترین پیش‌پرداخت‌ها", rows: peekRows(topAdvance, (p: any) => p.title, (p: any) => Number(p.debit_balance_rial || 0), (p: any) => p.module) },
                note: "پولی که داده شده و هنوز کالا یا فاکتورش ثبت نشده؛ با واحد خرید پیگیری شود." }} />
          </div>
          <div className="mc-grid">
          <ChartCard title="بدهی شرکت در برابر پیش‌پرداخت" note="راست: پیش‌پرداختی که داده‌ایم (کالا یا فاکتورش مانده)؛ چپ: بدهی‌ای که باید بپردازیم."
            legend={[{ label: "پیش‌پرداخت", color: PALETTE.teal }, { label: "بدهی شرکت", color: PALETTE.amber }]}>
            <DivergingRows left={{ label: "بدهی شرکت", color: PALETTE.amber }} right={{ label: "پیش‌پرداخت", color: PALETTE.teal }}
              rows={[
                { label: "تجاری", sub: "۵۱۱۰۰۲", left: m.trade.credit_balance_rial, right: m.trade.debit_balance_rial },
                { label: "غیرتجاری", sub: "۵۱۲۰۰۱", left: m.nontrade.credit_balance_rial, right: m.nontrade.debit_balance_rial },
                { label: "جمع", left: m.trade.credit_balance_rial + m.nontrade.credit_balance_rial, right: m.trade.debit_balance_rial + m.nontrade.debit_balance_rial },
              ]} />
          </ChartCard>
          <ChartCard title="بزرگ‌ترین پیش‌پرداخت‌ها" note="پولی که داده شده و هنوز کالا یا فاکتورش ثبت نشده.">
            <div className="xo-hbars">
              {topAdvance.map((p: any) => <button key={`${p.module}-${p.dl_code}`} className="xo-hbar" onClick={() => open("payables")} title={`${p.title}: ${fullToman(p.debit_balance_rial)} تومان`}>
                <span className="xo-hbar-label">{p.title}<small>{p.module}</small></span>
                <span className="xo-hbar-track"><i style={{ width: `${(100 * p.debit_balance_rial) / maxAdvance}%`, background: PALETTE.teal }} /></span>
                <span className="xo-hbar-value">{shortToman(p.debit_balance_rial)}</span>
              </button>)}
            </div>
          </ChartCard>
          </div>
          <figure className="xo-chart">
            <figcaption>بزرگ‌ترین بدهی‌ها</figcaption>
            <div className="xo-hbars">
              {top.map((p: any) => <button key={`${p.module}-${p.dl_code}`} className="xo-hbar" onClick={() => open("payables")} title={`${p.title}: ${fullToman(p.credit_balance_rial)} تومان`}>
                <span className="xo-hbar-label">{p.title}<small>{p.module}</small></span>
                <span className="xo-hbar-track"><i style={{ width: `${(100 * p.credit_balance_rial) / maxTop}%`, background: C_ISSUED }} /></span>
                <span className="xo-hbar-value">{shortToman(p.credit_balance_rial)}</span>
              </button>)}
              {!top.length && <p className="xo-loading">بدهی بازی ثبت نشده است.</p>}
            </div>
          </figure>
        </>}
      </div>
      <div className="xo-side"><ModuleAlarms agents={["payables"]} title="پرداخت تجاری" onGo={goToView} /></div>
    </div>
  </article>;
}

// ------------------------------------------------------------------ expenses
function ExpensesBlock({ open }: { open: (view: View) => void }) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getJson(`/api/v1/finance/expenses`).then(setData).catch((e) => setError(e instanceof Error ? e.message : "خطا"));
  }, []);
  const gls: any[] = data?.gls || [];
  const top3 = gls.slice(0, 3);
  const glColors = [PALETTE.teal, PALETTE.amber, PALETTE.violet, PALETTE.slate];
  return <article className="xo-block" id="xo-expenses">
    <div className="xo-block-title">
      <h3>هزینه‌ها</h3>
      <small>مرور حساب‌های گروه ۷۱ راهکاران (بدون ۷۱۶۰، ۷۱۷۰ و ۷۱۸۰)</small>
      <button type="button" className="xo-block-link" onClick={() => open("expenses")}>مشاهده صفحه هزینه‌ها ←</button>
    </div>
    <div className="xo-main">
      {error ? <div className="profile-warning">{error}</div> : !data ? <div className="xo-loading">در حال دریافت…</div> : <>
        <div className="xo-stats four">
          <Stat tone="neutral" label="جمع کل هزینه‌ها" value={shortToman(data.total_net_rial)}
            hint={`سال مالی ${faDigits(data.fiscal_year_title)} · ${fa(data.sl_count)} معین · ${fa(data.item_count)} ردیف`}
            go={() => open("expenses")} goLabel="مشاهده صفحه هزینه‌ها"
            peek={{
              value: shortToman(data.total_net_rial), page: PAGE_NAMES.expenses,
              facts: [
                { label: "سال مالی", value: faDigits(data.fiscal_year_title) },
                { label: "سرفصل کل فعال", value: fa(data.gl_count) },
                { label: "حساب معین فعال", value: fa(data.sl_count) },
              ],
              list: {
                title: "سرفصل‌های کل هزینه",
                rows: peekRows(gls, (g: any) => `${faDigits(g.code)} · ${g.title}`, (g: any) => Math.max(0, Number(g.net_rial || 0)),
                  (g: any) => `${nf1.format(g.share_percent || 0)}٪ · ${fa(g.sl_count)} معین`),
              },
              note: data.note,
            }} />
          {top3.map((gl: any, idx: number) => (
            <Stat key={gl.code} tone={idx === 0 ? "watch" : "neutral"} label={gl.title} value={shortToman(gl.net_rial)}
              hint={`کل ${faDigits(gl.code)} · ${nf1.format(gl.share_percent || 0)}٪ · ${fa(gl.sl_count)} معین`}
              go={() => open("expenses")} goLabel="ریز معین‌ها"
              peek={{
                value: shortToman(gl.net_rial), page: PAGE_NAMES.expenses,
                facts: [
                  { label: "کد کل", value: faDigits(gl.code) },
                  { label: "سهم از کل هزینه‌ها", value: `${nf1.format(gl.share_percent || 0)}٪` },
                  { label: "تعداد ردیف سند", value: fa(gl.item_count) },
                ],
                list: {
                  title: "بیشترین معین‌های این سرفصل",
                  rows: peekRows(gl.sls || [], (s: any) => s.title, (s: any) => Math.max(0, Number(s.net_rial || 0)),
                    (s: any) => `معین ${faDigits(s.code)} · ${nf1.format(s.share_of_gl_percent || 0)}٪`),
                },
              }} />
          ))}
        </div>
        {gls.length > 0 && (
          <ChartCard title="ترکیب هزینه‌ها به تفکیک حساب کل" note="سهم هر حساب کل از جمع هزینه‌های گروه ۷۱ (برای ورود به سطح معین و اسناد، روی دکمه صفحه هزینه‌ها بزنید).">
            <FlowCompare rows={gls.map((g: any, i: number) => ({
              label: `${g.title} (${nf1.format(g.share_percent || 0)}٪)`,
              parts: [{ label: g.title, value: Math.max(0, Number(g.net_rial || 0)), color: glColors[i % glColors.length] }],
            }))} />
          </ChartCard>
        )}
      </>}
    </div>
  </article>;
}

// ------------------------------------------------------------------ liquidity
const SCENARIO_COLORS: Record<string, string> = { definite: C_RECEIVED, reliance: C_ISSUED, pessimistic: C_THIRD };
function LiquidityBlock({ open }: { open: (view: View) => void }) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getJson(`${LIQ()}/summary?horizon_days=30`).then((j) => setData(j.data)).catch((e) => setError(e instanceof Error ? e.message : "خطا"));
  }, []);
  const scenarios: any[] = data?.scenarios || [];
  const base = scenarios.find((s) => s.key === (data?.base_scenario || "reliance")) || scenarios[0];
  const short = base && base.financing_need_rial > 0;
  // خالص هفتگی سناریوی اتکا: روزهای پیش‌بینی در بسته‌های ۷ روزه
  const weeks = (() => {
    const days: any[] = base?.days || [];
    const out: { label: string; net: number; inflow: number; outflow: number }[] = [];
    for (let i = 0; i < days.length; i += 7) {
      const chunk = days.slice(i, i + 7);
      out.push({
        label: `هفته ${fa(out.length + 1)} · ${faDigits(String(chunk[0]?.date_jalali || "").slice(5))}`,
        net: chunk.reduce((s2, d) => s2 + Number(d.net_rial || 0), 0),
        inflow: chunk.reduce((s2, d) => s2 + Number(d.inflow_rial || 0), 0),
        outflow: chunk.reduce((s2, d) => s2 + Number(d.outflow_rial || 0), 0),
      });
    }
    return out;
  })();
  const tot = base?.totals || {};
  const flowFacts = base ? [
    { label: "سناریو", value: base.label },
    { label: "پوشش خروجی", value: `${nf1.format(base.coverage_percent || 0)}٪` },
  ] : [];
  const flowList = (title: string, parts: [string, number][]) => {
    const max = Math.max(1, ...parts.map(([, v]) => v));
    return { title, rows: parts.map(([label, v]) => ({ label, value: shortToman(v), share: (100 * v) / max })) };
  };
  const weekRows = (key: "inflow" | "outflow" | "net") => ({ title: "به تفکیک هفته", rows: weeks.map((w) => ({ label: w.label, value: `${w[key] < 0 ? "−" : ""}${shortToman(Math.abs(w[key]))}` })) });
  const liqPeek = (value: string, extra: Partial<PeekSpec>): PeekSpec => ({ value, page: PAGE_NAMES.liquidity, facts: flowFacts, ...extra });
  return <article className="xo-block" id="xo-liquidity">
    <div className="xo-block-title"><h3>نقدینگی ۳۰ روز آینده</h3><small>پیش‌بینی ورودی و خروجی (بدون موجودی بانک)</small></div>
    <div className="xo-grid">
      <div className="xo-main">
        {error ? <div className="profile-warning">{error}</div> : !base ? <div className="xo-loading">در حال ساخت پیش‌بینی (حدود ۱۵ ثانیه)…</div> : <>
          <div className="xo-stats four">
            <Stat label="ورودی" value={shortToman(base.inflow_rial)} hint="چک دریافتی + نقد و حواله" go={() => open("liquidity")}
              peek={liqPeek(shortToman(base.inflow_rial), { list: flowList("از چه ساخته شده", [["چک دریافتی (با درصد اتکا)", tot.received_cheques_rial || 0], ["نقد و حواله (میانگین)", tot.estimated_inflow_rial || 0]]),
                note: weeks.map((w) => `${w.label}: ${shortToman(w.inflow)}`).join(" · ") })} />
            <Stat label="خروجی" value={shortToman(base.outflow_rial)} hint={`چک ${shortToman(base.totals?.issued_cheques_rial)} · حقوق ${shortToman(base.totals?.payroll_rial)}`} go={() => open("liquidity")}
              peek={liqPeek(shortToman(base.outflow_rial), { list: flowList("از چه ساخته شده", [["چک پرداختی", tot.issued_cheques_rial || 0], ["حقوق", tot.payroll_rial || 0], ["هزینه‌های روزانه (میانگین)", tot.estimated_outflow_rial || 0]]),
                note: weeks.map((w) => `${w.label}: ${shortToman(w.outflow)}`).join(" · ") })} />
            <Stat tone={base.coverage_percent < 100 ? "watch" : "good"} label="پوشش خروجی" value={`${nf1.format(base.coverage_percent || 0)}٪`} unit="" hint={base.coverage_percent < 100 ? "ورودی کمتر از خروجی" : "ورودی کافی است"} go={() => open("liquidity")}
              peek={liqPeek(`${nf1.format(base.coverage_percent || 0)}٪`, { facts: scenarios.map((s) => ({ label: `سناریوی ${s.label}`, value: `${nf1.format(s.coverage_percent || 0)}٪` })),
                list: weekRows("net"), note: "پوشش = ورودی ÷ خروجی ۳۰ روز. زیر ۱۰۰٪ یعنی بدون موجودی بانک، ورودی کفاف خروجی را نمی‌دهد." })} />
            <Stat tone={short ? "follow" : "good"} label={short ? "نیاز به تأمین" : "بدون کسری"} value={short ? shortToman(base.financing_need_rial) : "—"}
              hint={short && base.worst_balance?.date_jalali ? `کمترین مانده ${faDigits(base.worst_balance.date_jalali)}` : "در ۳۰ روز آینده"} go={() => open("liquidity")} goLabel="برنامه تأمین"
              peek={liqPeek(short ? shortToman(base.financing_need_rial) : "—", {
                facts: [
                  { label: "اولین روز کسری", value: base.first_shortage?.date_jalali ? faDigits(base.first_shortage.date_jalali) : "—" },
                  { label: "کمترین مانده", value: base.worst_balance?.date_jalali ? `${faDigits(base.worst_balance.date_jalali)}` : "—" },
                  ...scenarios.map((s) => ({ label: `نیاز در سناریوی ${s.label}`, value: s.financing_need_rial > 0 ? shortToman(s.financing_need_rial) : "بدون کسری" })),
                ],
                list: weekRows("net"), note: "بدون احتساب موجودی فعلی بانک؛ اگر موجودی بیش از این عدد باشد کسری پوشش داده می‌شود." })} />
          </div>
          <div className="mc-grid">
            <ChartCard title="ورودی در برابر خروجی ۳۰ روز" note="هر نوار از چه چیزی ساخته شده (سناریوی اتکا).">
              <FlowCompare rows={[
                { label: "ورودی", parts: [
                  { label: "چک دریافتی", value: base.totals?.received_cheques_rial || 0, color: PALETTE.teal },
                  { label: "نقد و حواله", value: base.totals?.estimated_inflow_rial || 0, color: PALETTE.violet },
                ] },
                { label: "خروجی", parts: [
                  { label: "چک پرداختی", value: base.totals?.issued_cheques_rial || 0, color: PALETTE.amber },
                  { label: "حقوق", value: base.totals?.payroll_rial || 0, color: "#2563eb" },
                  { label: "هزینه‌های روزانه", value: base.totals?.estimated_outflow_rial || 0, color: "#db2777" },
                ] },
              ]} />
            </ChartCard>
            <ChartCard title="خالص هر هفته" note="بالای خط: ورودی بیشتر؛ پایین خط: خروجی بیشتر.">
              <NetWeeks pos={PALETTE.teal} neg={PALETTE.amber} weeks={weeks} />
            </ChartCard>
          </div>
          <LiquidityChart scenarios={scenarios} />
        </>}
      </div>
      <div className="xo-side"><ModuleAlarms agents={["liquidity", "cashflow", "scenario"]} title="نقدینگی" onGo={goToView} /></div>
    </div>
  </article>;
}

function LiquidityChart({ scenarios }: { scenarios: any[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const days: any[] = scenarios[0]?.days || [];
  const W = 640, H = 240, padL = 8, padR = 64, padT = 14, padB = 30;
  const values = scenarios.flatMap((s) => (s.days || []).map((d: any) => d.closing_rial as number));
  const lo = Math.min(0, ...values), hi = Math.max(0, ...values);
  const span = hi - lo || 1;
  const x = (i: number) => padL + ((W - padL - padR) * i) / Math.max(days.length - 1, 1);
  const y = (v: number) => padT + (H - padT - padB) * (1 - (v - lo) / span);
  const ticks = [lo, 0, hi].filter((v, i, a) => a.indexOf(v) === i);
  const order = ["definite", "reliance", "pessimistic"];
  const sorted = [...scenarios].sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
  const onMove = (e: MouseEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    const i = Math.round(((px - padL) / (W - padL - padR)) * (days.length - 1));
    setHover(Math.max(0, Math.min(days.length - 1, i)));
  };
  return <figure className="xo-chart">
    <figcaption>مانده تجمعی جریان نقد در سه سناریو
      <span className="xo-legend">{sorted.map((s) => <span key={s.key}><i style={{ background: SCENARIO_COLORS[s.key] || C_THIRD }} />{s.label}</span>)}</span>
    </figcaption>
    <div className="xo-chart-wrap" onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="مانده تجمعی جریان نقد ۳۰ روز آینده در سناریوهای قطعی، اتکا و بدبینانه" onMouseMove={onMove}>
        {ticks.map((t) => <g key={t}><line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} className={t === 0 ? "xo-zero-line" : "xo-grid-line"} />
          <text x={W - padR + 6} y={y(t) + 4} className="xo-axis">{t === 0 ? "صفر" : shortToman(t)}</text></g>)}
        {[0, Math.floor((days.length - 1) / 2), days.length - 1].filter((i) => days[i]).map((i) =>
          <text key={i} x={x(i)} y={H - 8} className="xo-axis center">{faDigits(days[i].date_jalali.slice(5))}</text>)}
        {sorted.map((s) => <polyline key={s.key} fill="none" stroke={SCENARIO_COLORS[s.key] || C_THIRD} strokeWidth={2} strokeLinejoin="round"
          points={(s.days || []).map((d: any, i: number) => `${x(i)},${y(d.closing_rial)}`).join(" ")} />)}
        {sorted.map((s) => { const last = (s.days || [])[days.length - 1]; return last ? <text key={`l-${s.key}`} x={x(days.length - 1) + 4} y={y(last.closing_rial) - 6} className="xo-direct">{s.label}</text> : null; })}
        {hover !== null && <g>
          <line x1={x(hover)} x2={x(hover)} y1={padT} y2={H - padB} className="xo-crosshair" />
          {sorted.map((s) => s.days?.[hover] ? <circle key={s.key} cx={x(hover)} cy={y(s.days[hover].closing_rial)} r={4.5} fill={SCENARIO_COLORS[s.key] || C_THIRD} className="xo-dot" /> : null)}
        </g>}
      </svg>
      {hover !== null && days[hover] && <div className="xo-tooltip" style={{ left: `${(x(hover) / W) * 100}%` }}>
        <b>{faDigits(days[hover].date_jalali)}</b>
        {sorted.map((s) => <span key={s.key}><i style={{ background: SCENARIO_COLORS[s.key] || C_THIRD }} />{s.label}: {s.days[hover].closing_rial < 0 ? "−" : ""}{shortToman(Math.abs(s.days[hover].closing_rial))}</span>)}
        <span className="muted">ورودی روز (اتکا): {shortToman(scenarios.find((s) => s.key === "reliance")?.days?.[hover]?.inflow_rial)} · خروجی: {shortToman(days[hover].outflow_rial)}</span>
      </div>}
    </div>
  </figure>;
}

// ------------------------------------------------------------------ distribution
const MONTHS_FA = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"];
function currentJalaliMonth() {
  const parts = new Intl.DateTimeFormat("en-US-u-ca-persian", { year: "numeric", month: "numeric" }).formatToParts(new Date());
  return { year: Number(parts.find((x) => x.type === "year")?.value), month: Number(parts.find((x) => x.type === "month")?.value) };
}
function DistributionBlock({ open }: { open: (view: View) => void }) {
  const ym = useMemo(currentJalaliMonth, []);
  const [month, setMonth] = useState<any>(null);
  const [today, setToday] = useState<any>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const api = `/api/v1/finance`;
    getJson(`${api}/distribution/monthly?year=${ym.year}&month=${ym.month}`).then(setMonth).catch((e) => setError(e instanceof Error ? e.message : "خطا"));
    getJson(`${api}/distribution`).then(setToday).catch(() => setToday({}));
  }, [ym.year, ym.month]);
  const t = month?.totals || {};
  const company = month?.company_sales || {};
  const undistributed: any[] = today?.undistributed || [];
  const staleList = undistributed.filter((x) => Number(x.days_waiting || 0) > 14);
  const lead: any[] = today?.lead_time || [];
  const leadCount = lead.reduce((s2, l) => s2 + Number(l.invoice_count || 0), 0);
  const avgLead = leadCount ? lead.reduce((s2, l) => s2 + Number(l.average_days || 0) * Number(l.invoice_count || 0), 0) / leadCount : 0;
  const sumAmount = (rows: any[]) => rows.reduce((s2, x) => s2 + Number(x.amount_rial || 0), 0);
  const branches: any[] = (month?.branches || []).filter((b: any) => Number(b.sales_rial || 0) > 0)
    .sort((a: any, b: any) => Number(b.sales_rial) - Number(a.sales_rial)).slice(0, 8);
  const label = `${MONTHS_FA[ym.month - 1]} ${faDigits(String(ym.year))}`;
  const distPct = t.sales_rial ? Math.round((100 * Number(t.distributed_rial || 0)) / Number(t.sales_rial)) : 0;
  const allBranches: any[] = (month?.branches || []).filter((b: any) => Number(b.sales_rial || 0) > 0);
  const byDesc = (key: string) => [...allBranches].sort((a, b) => Number(b[key] || 0) - Number(a[key] || 0));
  const pct = (a: any, b: any) => (Number(b || 0) ? Math.round((100 * Number(a || 0)) / Number(b)) : 0);
  const todayByBranch = (rows: any[]) => {
    const map = new Map<string, { branch: string; amount: number; count: number }>();
    rows.forEach((x) => { const g = map.get(x.branch_name) || { branch: x.branch_name, amount: 0, count: 0 }; g.amount += Number(x.amount_rial || 0); g.count += 1; map.set(x.branch_name, g); });
    return [...map.values()].sort((a, b) => b.amount - a.amount);
  };
  const distPeek = (value: string, extra: Partial<PeekSpec>): PeekSpec => ({ value, page: PAGE_NAMES.distribution, ...extra });
  return <article className="xo-block" id="xo-distribution">
    <div className="xo-block-title"><h3>فروش و توزیع بار</h3><small>{label} و وضعیت امروز (کارآمد)</small></div>
    <div className="xo-grid">
      <div className="xo-main">
        {error ? <div className="profile-warning">{error}</div> : !month ? <div className="xo-loading">در حال ساخت گزارش ماه…</div> : <>
          <div className="xo-row-label">{label}</div>
          <div className="xo-stats four">
            <Stat label="فروش کل ماه" value={shortToman(company.net_rial ?? t.sales_rial)}
              hint={company.net_rial != null ? `همه شعب · فاکتور ${shortToman(company.invoices_rial)} منهای برگشتی ${shortToman(company.returns_rial)}` : "در حال دریافت"}
              go={() => open("distribution")}
              peek={distPeek(shortToman(company.net_rial ?? t.sales_rial), {
                facts: [{ label: "فاکتور فروش همه شعب", value: shortToman(company.invoices_rial) }, { label: "برگشتی ثبت‌شده در ماه", value: shortToman(company.returns_rial) },
                  { label: "فاکتور هیبریدها", value: shortToman(t.sales_rial) }, { label: "سهم برگشتی", value: `${fa(pct(company.returns_rial, company.invoices_rial))}٪` }],
                list: { title: "بیشترین فروش خالص شعب", rows: peekRows(company.by_branch || [], (b: any) => b.branch_name, (b: any) => Number(b.net_rial || 0)) },
                note: company.rule })} />
            <Stat tone={distPct < 70 ? "watch" : "good"} label="توزیع شده (هیبریدها)" value={`${fa(distPct)}٪`} unit=""
              hint={`${shortToman(t.distributed_rial)} از ${shortToman(t.sales_rial)} فاکتور هیبریدها`} go={() => open("distribution")}
              peek={distPeek(`${fa(distPct)}٪`, {
                facts: [{ label: "توزیع شده", value: shortToman(t.distributed_rial) }, { label: "فاکتور هیبریدها", value: shortToman(t.sales_rial) }],
                list: { title: "کمترین درصد توزیع (هیبریدها)", rows: [...allBranches].sort((a, b) => pct(a.distributed_rial, a.sales_rial) - pct(b.distributed_rial, b.sales_rial)).slice(0, 5)
                  .map((b) => ({ label: b.branch_name, sub: `${shortToman(b.distributed_rial)} از ${shortToman(b.sales_rial)}`, value: `${fa(pct(b.distributed_rial, b.sales_rial))}٪`, share: pct(b.distributed_rial, b.sales_rial) })) } })} />
            <Stat tone="follow" label="توزیع نشده" value={shortToman(t.undistributed_rial)} hint="فاکتور بدون حواله خروج" go={() => open("distribution")} goLabel="پیگیری خروج بار"
              peek={distPeek(shortToman(t.undistributed_rial), {
                facts: [{ label: "تعداد فاکتور", value: fa(allBranches.reduce((s2, b) => s2 + Number(b.undistributed_count || 0), 0)) },
                  { label: "سهم از فروش هیبریدها", value: `${fa(pct(t.undistributed_rial, t.sales_rial))}٪` }],
                list: { title: "بیشترین توزیع‌نشده ماه", rows: peekRows(byDesc("undistributed_rial"), (b: any) => b.branch_name, (b: any) => Number(b.undistributed_rial || 0), (b: any) => `${fa(b.undistributed_count)} فاکتور`) } })} />
            <Stat label="وصول / مانده ماه" value={shortToman(t.collected_rial)} hint={`مانده ${shortToman(t.remaining_rial)}`} go={() => open("distribution")}
              peek={distPeek(shortToman(t.collected_rial), {
                facts: [{ label: "وصول‌شده", value: shortToman(t.collected_rial) }, { label: "مانده فاکتورهای ماه", value: shortToman(t.remaining_rial) },
                  { label: "درصد وصول از توزیع‌شده", value: `${fa(pct(t.collected_rial, t.distributed_rial))}٪` }],
                list: { title: "بیشترین مانده وصول", rows: peekRows(byDesc("remaining_rial"), (b: any) => b.branch_name, (b: any) => Number(b.remaining_rial || 0), (b: any) => `وصول ${shortToman(b.collected_rial)}`) } })} />
          </div>
          <div className="xo-row-label">امروز</div>
          <div className="xo-stats">
            <Stat tone={staleList.length ? "follow" : "good"} label="مانده بیش از ۱۴ روز" value={today ? shortToman(sumAmount(staleList)) : <span className="xo-wait">…</span>}
              hint={today ? `${fa(staleList.length)} فاکتور از ${fa(undistributed.length)} توزیع‌نشده` : "در حال دریافت"} go={() => open("distribution")}
              peek={today ? distPeek(shortToman(sumAmount(staleList)), {
                facts: [{ label: "تعداد فاکتور", value: fa(staleList.length) }, { label: "قدیمی‌ترین", value: staleList.length ? `${fa(Math.max(...staleList.map((x) => Number(x.days_waiting || 0))))} روز` : "—" }],
                list: { title: "به تفکیک هیبرید", rows: peekRows(todayByBranch(staleList), (g) => g.branch, (g) => g.amount, (g) => `${fa(g.count)} فاکتور`) } }) : null} />
            <Stat tone="watch" label="کل توزیع‌نشده امروز" value={today ? shortToman(sumAmount(undistributed)) : <span className="xo-wait">…</span>}
              hint={today ? `${fa(undistributed.length)} فاکتور امسال · بدون حواله یا حواله «۰»` : "در حال دریافت"} go={() => open("distribution")}
              peek={today ? distPeek(shortToman(sumAmount(undistributed)), {
                facts: [{ label: "تعداد فاکتور", value: fa(undistributed.length) }, { label: "بیش از ۱۴ روز", value: `${shortToman(sumAmount(staleList))} (${fa(staleList.length)})` }],
                list: { title: "به تفکیک هیبرید", rows: peekRows(todayByBranch(undistributed), (g) => g.branch, (g) => g.amount, (g) => `${fa(g.count)} فاکتور`) } }) : null} />
            <Stat label="فاکتور تا خروج بار" value={today ? `${nf1.format(Math.round(avgLead * 10) / 10)} روز` : <span className="xo-wait">…</span>} unit=""
              hint={today ? `میانگین ${fa(leadCount)} فاکتور امسال` : "در حال دریافت"} go={() => open("distribution")}
              peek={today ? distPeek(`${nf1.format(Math.round(avgLead * 10) / 10)} روز`, {
                facts: [{ label: "فاکتورهای بررسی‌شده", value: fa(leadCount) }, { label: "بیش از ۷ روز", value: fa(lead.reduce((s2, l) => s2 + Number(l.over_7_days || 0), 0)) }],
                list: { title: "کندترین هیبریدها (میانگین روز)", rows: [...lead].sort((a, b) => b.average_days - a.average_days).slice(0, 5).map((l) => ({
                  label: l.branch_name, sub: `${fa(l.invoice_count)} فاکتور · ${nf1.format(l.within_3_days_percent || 0)}٪ تا ۳ روز`, value: `${nf1.format(l.average_days)} روز`,
                  share: (100 * l.average_days) / Math.max(1, ...lead.map((x) => x.average_days)) })) } }) : null} />
          </div>
          <div className="mc-grid">
            <ChartCard title={`فاکتورهای هیبریدها ${label}: توزیع‌شده و مانده`} legend={[{ label: "توزیع‌شده", color: PALETTE.teal }, { label: "توزیع‌نشده", color: PALETTE.amber }]}>
              <StackBar segments={[
                { label: "توزیع‌شده", value: Number(t.distributed_rial || 0), color: PALETTE.teal },
                { label: "توزیع‌نشده", value: Number(t.undistributed_rial || 0), color: PALETTE.amber },
              ]} />
              <FlowCompare rows={[
                { label: "وصول و مانده", parts: [
                  { label: "وصول‌شده", value: Number(t.collected_rial || 0), color: PALETTE.teal },
                  { label: "مانده ماه", value: Number(t.remaining_rial || 0), color: PALETTE.violet },
                ] },
              ]} />
            </ChartCard>
            <ChartCard title="هیبریدها: فروش ماه و سهم توزیع‌نشده" legend={[{ label: "توزیع‌شده", color: PALETTE.teal }, { label: "توزیع‌نشده", color: PALETTE.amber }]}
              note="۸ هیبرید با بیشترین فروش؛ برای جزئیات روی صفحه توزیع بار بروید.">
              <FlowCompare rows={branches.map((b: any) => ({ label: b.branch_name, parts: [
                { label: "توزیع‌شده", value: Number(b.distributed_rial || 0), color: PALETTE.teal },
                { label: "توزیع‌نشده", value: Number(b.undistributed_rial || 0), color: PALETTE.amber },
              ] }))} />
            </ChartCard>
          </div>
        </>}
      </div>
      <div className="xo-side"><ModuleAlarms agents={["distribution"]} title="توزیع بار" onGo={goToView} /></div>
    </div>
  </article>;
}
