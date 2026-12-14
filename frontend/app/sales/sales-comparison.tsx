"use client";

import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { ChartCard, FlowCompare, PALETTE, StackBar } from "../management/mini-charts";
import { Stat } from "../management/executive-overview";
import { moneyParts } from "../money-unit";
import "./sales-comparison.css";

const CHANNELS = [["hybrid", "هیبرید"], ["b2b", "B2B"], ["export", "صادرات"]] as const;
const CHANNEL_COLORS = { hybrid: "#24c5af", b2b: "#8baaff", export: "#f3b660" } as const;
const CORE_GROUPS = ["رنگ مو", "اکسیدان", "پودر دکلره", "اسپری مو", "چسب مو"] as const;
const MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"];
const numbers = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 2 });
const years = new Intl.NumberFormat("fa-IR", { useGrouping: false });
const percent = new Intl.NumberFormat("fa-IR", { style: "percent", maximumFractionDigits: 1 });
const exactRial = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
type ChannelKey = typeof CHANNELS[number][0];
type Split = { key: string; net: number; qty: number };
type SalesLeader = { key: string; net: number; label: string; province: string };
type Channel = { leaders?: SalesLeader[]; gross: number; net: number; net_cash: number; discount: number; qty: number; returns: number | null; groups: Split[]; brands: Split[] };
type Report = { channels: Record<ChannelKey, Channel | null> };
type Metric = "gross" | "net" | "net_cash" | "qty" | "returns" | "discount_rate";
const METRICS: [Metric, string][] = [
  ["gross", "فروش ناخالص"], ["net", "فروش خالص"], ["net_cash", "خالص + تخفیف نقدی"],
  ["qty", "فروش تعدادی"], ["discount_rate", "نرخ تخفیف"], ["returns", "برگشت از فروش"],
];

function Amount({ value }: { value: number }) {
  const { v, u } = moneyParts(value);
  const roundedToZero = value !== 0 && !/[۱-۹]/.test(v);
  return <span className="sales-compare-amount" title={`${exactRial.format(value)} ریال`}>
    <bdi>{roundedToZero ? numbers.format(value / 10) : v}</bdi> <span>{u && !roundedToZero ? `${u} تومان` : "تومان"}</span>
  </span>;
}

function SalesAmountStat({ label, value, tone, hint }: {
  label: string; value: number | null; tone?: "neutral" | "good"; hint?: ReactNode;
}) {
  if (value === null) return <Stat label={label} value="—" unit="" tone={tone} hint={hint} />;
  const { v, u } = moneyParts(value);
  const roundedToZero = value !== 0 && !/[۱-۹]/.test(v);
  return <Stat label={label} tone={tone} hint={hint} unit="تومان" value={
    <bdi title={`${exactRial.format(value)} ریال`}>{roundedToZero ? numbers.format(value / 10) : [v, u].filter(Boolean).join(" ")}</bdi>
  } />;
}

function recentPeriods() {
  const parts = new Intl.DateTimeFormat("en-US-u-ca-persian", { year: "numeric", month: "numeric", timeZone: "Asia/Tehran" }).formatToParts(new Date());
  const current = Number(parts.find((p) => p.type === "year")?.value) * 12 + Number(parts.find((p) => p.type === "month")?.value) - 1;
  return Array.from({ length: 12 }, (_, offset) => {
    const index = current - offset;
    const year = Math.floor(index / 12);
    const month = index % 12;
    return { value: `${year}/${month + 1}`, label: `${MONTHS[month]} ${years.format(year)}` };
  });
}

export default function SalesComparison() {
  const [periods] = useState(recentPeriods);
  const [period, setPeriod] = useState(periods[0].value);
  const [result, setResult] = useState<{ period: string; report?: Report; error?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    const [year, month] = period.split("/");
    fetch(`/api/v1/finance/management-sales?year=${year}&month=${month}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        return response.json() as Promise<Report>;
      })
      .then((report) => setResult({ period, report }))
      .catch(() => { if (!controller.signal.aborted) setResult({ period, error: "دریافت گزارش فروش ناموفق بود." }); });
    return () => controller.abort();
  }, [period]);
  const current = result?.period === period ? result : undefined;
  return <section className="xo sales-compare" dir="rtl">
    <div className="sales-compare-toolbar">
      <label>ماه گزارش <select value={period} onChange={(e) => setPeriod(e.target.value)}>
        {periods.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
      </select></label>
    </div>
    {!current ? <p role="status">در حال دریافت فروش کانال‌ها…</p> : current.error ? <p role="alert">{current.error}</p>
      : current.report && <ComparisonReport channels={current.report.channels} />}
    <HybridInsights period={period} b2b={current?.report?.channels.b2b} />
  </section>;
}

function ComparisonReport({ channels }: Report) {
  const [rank, setRank] = useState<"net" | "qty">("net");
  const items = CHANNELS.map(([key]) => channels[key]);
  const available = items.filter((item): item is Channel => item !== null);
  if (!available.length) return <p>برای این ماه داده‌ای در دسترس نیست.</p>;
  const totalGross = available.reduce((sum, item) => sum + item.gross, 0);
  const overall = (metric: Metric) => {
    if (metric === "discount_rate") return totalGross > 0 ? available.reduce((s, c) => s + c.discount, 0) / totalGross : null;
    const values = available.map((c) => c[metric]).filter((v): v is number => v !== null);
    return values.length ? values.reduce((sum, v) => sum + v, 0) : null;
  };
  const display = (metric: Metric, value: number | null) => value === null ? "—" :
    metric === "discount_rate" ? <bdi>{percent.format(value)}</bdi> : metric === "qty" ? <><bdi>{numbers.format(value)}</bdi> عدد</> : <Amount value={value} />;
  const unavailable = CHANNELS.filter(([key]) => !channels[key]).map(([, label]) => label);
  const segments = CHANNELS.flatMap(([key, label]) => {
    const item = channels[key];
    return item ? [{ label, value: item.net, color: CHANNEL_COLORS[key] }] : [];
  });
  const showShare = segments.every((s) => s.value >= 0) && segments.some((s) => s.value > 0);
  const amountMax = Math.max(1, ...segments.map((s) => Math.abs(s.value)));
  return <>
    {unavailable.length > 0 && <p role="status">دادهٔ {unavailable.join("، ")} در دسترس نیست. جمع‌ها بر اساس کانال‌های در دسترس‌اند.</p>}
    <div className="sales-compare-kpis">
      {([["net", "فروش خالص کل"], ["net_cash", "خالص + تخفیف نقدی"], ["qty", "فروش تعدادی کل"], ["discount_rate", "نرخ تخفیف کل"]] as [Metric, string][]).map(([key, label]) =>
        key === "net" || key === "net_cash"
          ? <SalesAmountStat key={key} label={label} value={overall(key)} tone={key === "net" ? "good" : "neutral"} />
          : <Stat key={key} label={label} value={overall(key) == null ? "—" :
            <bdi>{key === "qty" ? numbers.format(overall(key)!) : percent.format(overall(key)!)}</bdi>}
            unit={key === "qty" ? "عدد" : ""} />)}
    </div>
    <section className="xo-block sales-compare-panel sales-compare-core">
      <h3>فروش تعدادی گروه‌های اصلی</h3>
      <div className="sales-compare-kpis">{CORE_GROUPS.map((group) => {
        const qty = available.reduce((total, channel) =>
          total + channel.groups.filter((row) => row.key === group).reduce((sum, row) => sum + row.qty, 0), 0);
        return <Stat key={group} label={group} value={<bdi>{numbers.format(qty)}</bdi>} unit="عدد" />;
      })}</div>
    </section>
    <div className="sales-compare-grid">
      <ChartCard title="فروش خالص هر کانال">
        <div className="sales-compare-bars">{segments.map(({ label, value, color }) => <div key={label}>
          <div><span>{label}</span><Amount value={value} /></div>
          <div className="sales-compare-bar" aria-hidden="true"><i style={{ width: `${100 * Math.abs(value) / amountMax}%`, background: color }} /></div>
        </div>)}</div>
      </ChartCard>
      <ChartCard title="سهم کانال‌ها از فروش خالص" note={showShare ? "سهم هر کانال از جمع مبالغ موجود" : undefined}>
        {showShare ? <StackBar segments={segments} /> : <p>سهم از جمع برای این مقادیر قابل نمایش نیست.</p>}
      </ChartCard>
    </div>
    <section className="xo-block sales-compare-panel">
      <h3>شاخص‌های فروش</h3>
      <div className="sales-compare-scroll"><table>
        <thead><tr><th scope="col">شاخص</th><th scope="col">جمع</th>{CHANNELS.map(([key, label]) => <th scope="col" key={key}><ChannelLabel name={label} channel={key} /></th>)}</tr></thead>
        <tbody>{METRICS.map(([metric, title]) => <tr key={metric}>
          <th scope="row">{title}</th><td>{display(metric, overall(metric))}</td>
          {items.map((item, i) => <td key={CHANNELS[i][0]}>{display(metric, item
            ? metric === "discount_rate" ? item.gross > 0 ? item.discount / item.gross : null : item[metric]
            : null)}</td>)}
        </tr>)}</tbody>
      </table></div>
      <p>خالص با ارزش افزوده و پس از کسر برگشتی‌های ثبت‌شده است. برگشتی صادرات در منبع موجود نیست. نرخ تخفیف کل از تقسیم مجموع تخفیف بر مجموع فروش ناخالص به‌دست می‌آید.</p>
    </section>
    <section className="xo-block sales-compare-panel">
      <div className="sales-compare-section-head"><h3>۵ گروه اول کالا</h3>
        <label>رتبه‌بندی بر اساس <select value={rank} onChange={(e) => setRank(e.target.value as "net" | "qty")}>
          <option value="net">فروش ریالی</option><option value="qty">فروش تعدادی</option>
        </select></label>
      </div>
      <Breakdown channels={channels} field="groups" rank={rank} limit={5} />
    </section>
    <section className="xo-block sales-compare-panel">
      <h3>فروش به تفکیک برند</h3>
      <Breakdown channels={channels} field="brands" rank="net" />
    </section>
  </>;
}

function ChannelLabel({ name, channel }: { name: string; channel: ChannelKey }) {
  return <span className="sales-compare-channel"><i style={{ background: CHANNEL_COLORS[channel] }} />{name}</span>;
}

function Breakdown({ channels, field, rank, limit }: { channels: Report["channels"]; field: "groups" | "brands"; rank: "net" | "qty"; limit?: number }) {
  const entries = new Map<string, { total: Split; channels: Partial<Record<ChannelKey, Split>> }>();
  for (const [key] of CHANNELS) for (const item of channels[key]?.[field] ?? []) {
    const entry = entries.get(item.key) ?? { total: { key: item.key, net: 0, qty: 0 }, channels: {} };
    entry.channels[key] = item;
    entry.total.net += item.net;
    entry.total.qty += item.qty;
    entries.set(item.key, entry);
  }
  const rows = [...entries.values()].sort((a, b) => b.total[rank] - a.total[rank]).slice(0, limit ?? entries.size);
  const highest = Math.max(1, ...rows.map(({ total }) => Math.abs(total[rank])));
  const cell = (item: Pick<Split, "net" | "qty"> | null) => {
    if (!item) return "—";
    if (field === "groups" && rank === "qty") return <><bdi>{numbers.format(item.qty)}</bdi> عدد</>;
    return <><Amount value={item.net} /><small><bdi>{numbers.format(item.qty)}</bdi> عدد</small></>;
  };
  return rows.length ? <div className="sales-compare-scroll"><table>
    <thead><tr><th scope="col">{field === "groups" ? "گروه کالا" : "برند"}</th><th scope="col">جمع</th>
      {CHANNELS.map(([key, label]) => <th scope="col" key={key}><ChannelLabel name={label} channel={key} /></th>)}</tr></thead>
    <tbody>{rows.map(({ total, channels: split }) => <tr key={total.key}>
      <th scope="row">{total.key}
        <div className="sales-compare-bar sales-compare-row-bar" aria-hidden="true"><i style={{ width: `${100 * Math.abs(total[rank]) / highest}%` }} /></div>
      </th><td>{cell(total)}</td>
      {CHANNELS.map(([key]) => <td key={key}>{cell(channels[key] ? split[key] ?? { net: 0, qty: 0 } : null)}</td>)}
    </tr>)}</tbody>
  </table></div> : <p>فروشی در این بخش ثبت نشده است.</p>;
}

type Distribution = {
  totals: { sales_rial: number; distributed_rial: number; undistributed_rial: number; collected_rial: number; remaining_rial: number };
  company_sales: { net_rial: number; returns_rial: number; by_branch: { branch_name: string; net_rial: number }[] };
  branches: { branch_name: string; sales_rial: number; distributed_rial: number; undistributed_rial: number }[];
};

function HybridInsights({ period, b2b }: { period: string; b2b?: Channel | null }) {
  const [state, setState] = useState<{ period: string; months: { label: string; data: Distribution | null }[] }>();
  useEffect(() => {
    const [year, month] = period.split("/").map(Number);
    const index = year * 12 + month - 1;
    const controller = new AbortController();
    Promise.all([2, 1, 0].map(async (offset) => {
      const i = index - offset;
      const label = MONTHS[i % 12];
      try {
        const response = await fetch(`/api/v1/finance/distribution/monthly?year=${Math.floor(i / 12)}&month=${i % 12 + 1}`, { signal: controller.signal });
        return { label, data: response.ok ? await response.json() as Distribution : null };
      } catch {
        return { label, data: null };
      }
    })).then((months) => { if (!controller.signal.aborted) setState({ period, months }); });
    return () => controller.abort();
  }, [period]);
  const months = state?.period === period ? state.months : undefined;
  const current = months?.[2].data;
  const totals = current?.totals;
  const branches = (current?.company_sales?.by_branch ?? []).filter((branch) => branch.net_rial > 0).sort((a, b) => b.net_rial - a.net_rial).slice(0, 6);
  const distribution = (current?.branches ?? []).filter((branch) => branch.sales_rial > 0)
    .sort((a, b) => b.sales_rial - a.sales_rial).slice(0, 6);
  const trend = (months ?? []).map(({ label, data }) => ({ label, sale: data?.company_sales?.net_rial, returned: data?.company_sales?.returns_rial }));
  return <section className="xo-block sales-compare-panel sales-compare-hybrid">
    <h3>عملکرد شعب کارآمد</h3>
    <p>فروش شعب، توزیع و وصول بر اساس گزارش ماهانهٔ کارآمد</p>
    {!months ? <p role="status">در حال دریافت عملکرد شعب…</p> : <>
      {totals ? <div className="sales-compare-kpis">
        {([
          ["distributed_rial", "توزیع‌شده", totals.sales_rial, "از مبلغ فاکتورها"],
          ["undistributed_rial", "توزیع‌نشده", totals.sales_rial, "از مبلغ فاکتورها"],
          ["collected_rial", "وصول‌شده", totals.distributed_rial, "از مبلغ توزیع‌شده"],
        ] as const).map(([key, label, denominator, note]) =>
          <SalesAmountStat key={key} label={label} value={totals[key]}
            hint={denominator > 0 ? <><bdi>{percent.format(totals[key] / denominator)}</bdi> {note}</> : undefined} />)}
      </div> : <p>گزارش توزیع و وصول ماه انتخابی در دسترس نیست.</p>}
      <div className="sales-trend-panel"><ChartCard title="روند سه‌ماهه فروش خالص کارآمد" note="تا ماه انتخابی · تومان">
        <SalesTrend items={trend} />
      </ChartCard></div>
      <div className="sales-compare-grid">
        <ChartCard title="شعب کارآمد با بیشترین فروش خالص" note="ماه انتخابی · تومان">
          {branches.length ? <FlowCompare rows={branches.map((branch) => ({
            label: branch.branch_name, parts: [{ label: "فروش خالص", value: branch.net_rial, color: PALETTE.teal }],
          }))} /> : <p>فروش مثبت شعب در این ماه در دسترس نیست.</p>}
        </ChartCard>
        <ChartCard title="نمایندگان برتر B2B" note="رتبه‌بندی بر اساس فروش خالص ماه انتخابی">
          {b2b?.leaders?.length ? <ol className="sales-rank">{b2b.leaders.map((row, index) =>
            <li key={row.key}><span className="sales-rank-number">{numbers.format(index + 1)}</span><div>
              <strong>{row.label}</strong><small>{row.province ? `${row.province} · ` : ""}{row.key}</small>
            </div><Amount value={row.net} /></li>)}</ol> : <p>دادهٔ رتبه‌بندی B2B برای این ماه در دسترس نیست.</p>}
        </ChartCard>
      </div>
      {distribution.length > 0 && <div className="sales-compare-grid">
        <ChartCard title="وضعیت توزیع شعب پرفروش" note="شش شعبه با بیشترین مبلغ فاکتور در ماه انتخابی · تومان"
          legend={[{ label: "توزیع‌شده", color: CHANNEL_COLORS.hybrid }, { label: "توزیع‌نشده", color: CHANNEL_COLORS.export }]}>
          <FlowCompare rows={distribution.map((branch) => ({ label: branch.branch_name, parts: [
            { label: "توزیع‌شده", value: branch.distributed_rial, color: CHANNEL_COLORS.hybrid },
            { label: "توزیع‌نشده", value: branch.undistributed_rial, color: CHANNEL_COLORS.export },
          ] }))} />
        </ChartCard>
      </div>}
    </>}
  </section>;
}


function SalesTrend({ items }: { items: { label: string; sale?: number; returned?: number }[] }) {
  const values = items.flatMap(({ sale }) => sale == null ? [] : [sale]);
  if (!values.length) return <p>داده‌ای برای روند فروش در دسترس نیست.</p>;
  const low = Math.min(0, ...values), high = Math.max(1, ...values);
  const y = (value: number) => 106 - 92 * (value - low) / (high - low);
  const x = (index: number) => 300 - index * 130;
  return <div className="sales-trend">
    <svg viewBox="0 0 340 120" preserveAspectRatio="none" aria-hidden="true">
      {[14, 60, 106].map((line) => <line key={line} x1="14" x2="326" y1={line} y2={line} className="sales-trend-guide" />)}
      {items.map(({ sale }, i) => sale == null ? null : <g key={i}>
        {i > 0 && items[i - 1].sale != null &&
          <line x1={x(i - 1)} x2={x(i)} y1={y(items[i - 1].sale!)} y2={y(sale)} className="sales-trend-line" />}
        <circle cx={x(i)} cy={y(sale)} r="4.5" className="sales-trend-dot" />
      </g>)}
    </svg>
    <div className="sales-trend-months">{items.map(({ label, sale, returned }) => <div key={label}>
      <strong>{label}</strong><span>{sale == null ? "داده در دسترس نیست" : <Amount value={sale} />}</span>
      {returned != null && <small>برگشت از فروش · <Amount value={returned} /></small>}
    </div>)}</div>
  </div>;
}
