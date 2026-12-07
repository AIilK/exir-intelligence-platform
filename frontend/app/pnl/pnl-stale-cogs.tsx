"use client";
import { useEffect, useMemo, useState } from "react";

type Unit = "mrial" | "btoman";
type AlarmLevel = "critical" | "warning" | "ok" | "missing";
type ComponentStatus = "stale" | "fresh" | "missing";

type BomComponent = {
  code: string;
  name: string;
  qty_per_unit: number;
  unit_price: number;
  cost_per_unit: number;
  cost_share: number;
  invoice_date_jalali: string;
  invoice_no: string;
  age_days: number | null;
  status: ComponentStatus;
};

type StaleSku = {
  code: string;
  name: string;
  group: string;
  brands: string[];
  channels: string[];
  qty: number;
  material_cost_unit: number;
  unit_cost_m2: number;
  cogs_mrial: number;
  stale_cogs_mrial: number;
  stale_cost_share: number;
  total_components: number;
  stale_components: number;
  missing_components: number;
  is_bom: boolean;
  oldest_invoice_jalali: string;
  max_age_days: number | null;
  alarm_level: AlarmLevel;
  needs_repricing: boolean;
  components: BomComponent[];
};

type StaleMaterial = {
  code: string;
  name: string;
  unit_price: number;
  invoice_date_jalali: string;
  invoice_no: string;
  age_days: number | null;
  affected_sku_count: number;
  cogs_impact_mrial: number;
  affected_skus: { code: string; name: string; cogs_impact_mrial: number }[];
};

type StaleSummary = {
  as_of_jalali: string;
  threshold_days: number;
  total_skus: number;
  alarm_skus: number;
  critical_skus: number;
  warning_skus: number;
  ok_skus: number;
  total_cogs_mrial: number;
  alarm_cogs_mrial: number;
  stale_weighted_cogs_mrial: number;
  stale_cogs_ratio: number;
  stale_materials_count: number;
};

type PeriodItem = { key: string; label: string; complete?: boolean; default?: boolean };

type StaleResponse = {
  status: string;
  period?: { key: string; label: string };
  periods?: PeriodItem[];
  generated_at?: string;
  warnings?: string[];
  summary: StaleSummary;
  skus: StaleSku[];
  stale_materials: StaleMaterial[];
};

const nf0 = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
const faDigits = (s: unknown) => String(s ?? "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);
const pct = (v: number | null | undefined) =>
  v == null || !isFinite(v) ? "—" : `${nf1.format(v * 100)}٪`;
const fmtMoney = (v: number | null | undefined, unit: Unit) => {
  if (v == null || !isFinite(v)) return "—";
  return unit === "btoman" ? nf1.format(v / 1e4) : nf0.format(v);
};
const unitLabel = (u: Unit) => (u === "mrial" ? "میلیون ریال" : "میلیارد تومان");

const ALARM_LABELS: Record<AlarmLevel, string> = {
  critical: "بحرانی (نیاز فوری)",
  warning: "نیاز به بازبینی",
  ok: "به‌روز",
  missing: "بدون فاکتور خرید",
};

const COMP_STATUS_LABELS: Record<ComponentStatus, string> = {
  stale: "قدیمی (نیاز به قیمت‌گذاری)",
  fresh: "به‌روز",
  missing: "بدون فاکتور",
};

function csvEscape(v: unknown): string {
  const s = String(v ?? "").replace(/"/g, '""');
  return /[",\n\r]/.test(s) ? `"${s}"` : s;
}

export default function PnlStaleCogs({
  period,
  unit,
  refreshKey,
  onPeriodsLoaded,
}: {
  period: string | null;
  unit: Unit;
  refreshKey: number;
  onPeriodsLoaded?: (periods: PeriodItem[]) => void;
}) {
  const [days, setDays] = useState<number>(90);
  const [viewMode, setViewMode] = useState<"skus" | "materials">("skus");
  const [alarmFilter, setAlarmFilter] = useState<"alarm" | "critical" | "all">("alarm");
  const [brandFilter, setBrandFilter] = useState<string>("all");
  const [groupFilter, setGroupFilter] = useState<string>("all");
  const [q, setQ] = useState("");
  const [openCode, setOpenCode] = useState<string | null>(null);
  const [data, setData] = useState<StaleResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string>("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    const params = new URLSearchParams({ days: String(days) });
    if (period) params.set("period", period);
    if (refreshKey > 0) params.set("refresh", "true");
    fetch(`/api/v1/finance/pnl/stale-cogs?${params}`)
      .then(async (r) => {
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`);
        return j as StaleResponse;
      })
      .then((j) => {
        if (active) {
          setData(j);
          setOpenCode(null);
          if (j.periods && j.periods.length > 0 && onPeriodsLoaded) {
            onPeriodsLoaded(j.periods);
          }
        }
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : "خطا در بارگذاری");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [period, days, refreshKey]);

  const brands = useMemo(() => {
    if (!data) return [];
    const s = new Set<string>();
    data.skus.forEach((r) => r.brands.forEach((b) => s.add(b)));
    return Array.from(s).sort();
  }, [data]);

  const groups = useMemo(() => {
    if (!data) return [];
    const s = new Set<string>();
    data.skus.forEach((r) => s.add(r.group));
    return Array.from(s).sort();
  }, [data]);

  const filteredSkus = useMemo(() => {
    if (!data) return [];
    const s = q.trim().toLowerCase();
    return data.skus.filter((r) => {
      if (alarmFilter === "alarm" && !r.needs_repricing) return false;
      if (alarmFilter === "critical" && r.alarm_level !== "critical") return false;
      if (brandFilter !== "all" && !r.brands.includes(brandFilter)) return false;
      if (groupFilter !== "all" && r.group !== groupFilter) return false;
      if (s) {
        const hay = `${r.code} ${r.name} ${r.group} ${r.brands.join(" ")} ${r.oldest_invoice_jalali}`.toLowerCase();
        if (!hay.includes(s)) return false;
      }
      return true;
    });
  }, [data, alarmFilter, brandFilter, groupFilter, q]);

  const filteredMaterials = useMemo(() => {
    if (!data) return [];
    const s = q.trim().toLowerCase();
    return data.stale_materials.filter((m) => {
      if (!s) return true;
      const hay = `${m.code} ${m.name} ${m.invoice_no} ${m.invoice_date_jalali} ${m.affected_skus.map((x) => `${x.code} ${x.name}`).join(" ")}`.toLowerCase();
      return hay.includes(s);
    });
  }, [data, q]);

  const exportCsv = () => {
    if (!data) return;
    let lines: string[][] = [];
    let filename = `stale-cogs-${days}d.csv`;
    if (viewMode === "skus") {
      lines = [
        [
          "وضعیت آلارم",
          "کد کالا (SKU)",
          "نام کالا",
          "گروه کالا",
          "برندها",
          "کانال‌ها",
          "تعداد خالص",
          "بهای واحد روش دوم (ریال)",
          "بهای تمام شده کل (م.ر)",
          "سهم هزینه قدیمی",
          "بهای تمام شده با قیمت قدیمی (م.ر)",
          "اقلام قدیمی",
          "کل اقلام BOM",
          "قدیمی‌ترین تاریخ فاکتور خرید",
          "بیشترین سن فاکتور (روز)",
        ],
        ...filteredSkus.map((r) => [
          ALARM_LABELS[r.alarm_level],
          r.code,
          r.name,
          r.group,
          r.brands.join("، "),
          r.channels.join("، "),
          String(r.qty),
          String(Math.round(r.unit_cost_m2)),
          String(r.cogs_mrial),
          `${(r.stale_cost_share * 100).toFixed(1)}%`,
          String(r.stale_cogs_mrial),
          String(r.stale_components),
          String(r.total_components),
          r.oldest_invoice_jalali,
          r.max_age_days != null ? String(r.max_age_days) : "",
        ]),
      ];
      filename = `stale-cogs-skus-${data.period?.key || "all"}-${days}d.csv`;
    } else {
      lines = [
        [
          "کد ماده اولیه / قلم خریدنی",
          "نام کالا",
          "قیمت آخرین فاکتور (ریال)",
          "شماره فاکتور",
          "تاریخ آخرین فاکتور",
          "سن فاکتور (روز)",
          "تعداد SKU متأثر",
          "اثر روی بهای تمام شده (م.ر)",
          "نمونه SKUهای متأثر",
        ],
        ...filteredMaterials.map((m) => [
          m.code,
          m.name,
          String(Math.round(m.unit_price)),
          m.invoice_no,
          m.invoice_date_jalali,
          m.age_days != null ? String(m.age_days) : "",
          String(m.affected_sku_count),
          String(m.cogs_impact_mrial),
          m.affected_skus.map((x) => `${x.code} (${x.name})`).join(" | "),
        ]),
      ];
      filename = `stale-cogs-materials-${data.period?.key || "all"}-${days}d.csv`;
    }
    const csv = "\uFEFF" + lines.map((row) => row.map(csvEscape).join(",")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (loading && !data) {
    return (
      <div className="pnl-skeleton">
        {Array.from({ length: 4 }).map((_, i) => (
          <i key={i} style={{ animationDelay: `${i * 90}ms` }} />
        ))}
      </div>
    );
  }

  if (error && !data) {
    return <div className="profile-warning">{error}</div>;
  }

  if (!data) return null;
  const s = data.summary;

  return (
    <div className="pnl-stale">
      {error && <div className="profile-warning">{error}</div>}
      {data.warnings && data.warnings.length > 0 && (
        <details className="pnl-notes">
          <summary>ⓘ {faDigits(data.warnings.length)} هشدار در خواندن فروش</summary>
          <ul>
            {data.warnings.map((w) => (
              <li key={w}>{faDigits(w)}</li>
            ))}
          </ul>
        </details>
      )}

      <div className="pnl-kpis">
        <article className="pnl-kpi cost">
          <small>SKU نیازمند قیمت‌گذاری جدید</small>
          <b>{faDigits(nf0.format(s.alarm_skus))}</b>
          <span>
            از {faDigits(nf0.format(s.total_skus))} SKU فعال · <em>{faDigits(nf0.format(s.critical_skus))} بحرانی</em> (سهم ≥۵۰٪)
          </span>
        </article>
        <article className="pnl-kpi sales">
          <small>بهای تمام شده با فاکتور قدیمی</small>
          <b>{faDigits(fmtMoney(s.stale_weighted_cogs_mrial, unit))}</b>
          <span>
            {unitLabel(unit)} · <em>{faDigits(pct(s.stale_cogs_ratio))}</em> از کل بهای تمام شده
          </span>
        </article>
        <article className="pnl-kpi good">
          <small>اقلام خریدنی بالای {faDigits(s.threshold_days)} روز</small>
          <b>{faDigits(nf0.format(s.stale_materials_count))}</b>
          <span>قلم ماده اولیه / کالای بازرگانی با آخرین فاکتور قدیمی</span>
        </article>
        <article className="pnl-kpi profit">
          <small>مبنای بررسی قدمت فاکتور</small>
          <b>{faDigits(s.as_of_jalali)}</b>
          <span>
            دوره فروش: {faDigits(data.period?.label || "—")} · آستانه: {faDigits(s.threshold_days)} روز
          </span>
        </article>
      </div>

      <article className="pnl-card">
        <header>
          <h3>آلارم بازبینی قیمت‌گذاری بهای تمام شده (بر اساس تاریخ آخرین فاکتور خرید راهکاران)</h3>
          <small>
            روی هر ردیف SKU کلیک کنید تا ریز اجزای روش ساخت (BOM) و تاریخ آخرین فاکتور خرید هر ماده اولیه نمایش داده شود.
          </small>
        </header>

        <div className="pnl-alarm-bar">
          <div className="pnl-seg" role="tablist" aria-label="نمای بررسی">
            <button type="button" className={viewMode === "skus" ? "on" : ""} onClick={() => setViewMode("skus")}>
              بر حسب SKU ({faDigits(nf0.format(filteredSkus.length))})
            </button>
            <button type="button" className={viewMode === "materials" ? "on" : ""} onClick={() => setViewMode("materials")}>
              بر حسب اقلام خریدنی ({faDigits(nf0.format(filteredMaterials.length))})
            </button>
          </div>

          <select
            className="pnl-period"
            aria-label="آستانه قدمت فاکتور"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            <option value={60}>آستانه: ۶۰ روز (۲ ماه)</option>
            <option value={90}>آستانه: ۹۰ روز (۳ ماه)</option>
            <option value={180}>آستانه: ۱۸۰ روز (۶ ماه)</option>
          </select>

          {viewMode === "skus" && (
            <>
              <select
                className="pnl-period"
                aria-label="وضعیت آلارم"
                value={alarmFilter}
                onChange={(e) => setAlarmFilter(e.target.value as "alarm" | "critical" | "all")}
              >
                <option value="alarm">فقط دارای آلارم ({faDigits(s.alarm_skus)})</option>
                <option value="critical">فقط بحرانی ≥۵۰٪ ({faDigits(s.critical_skus)})</option>
                <option value="all">همه کالاهای فعال ({faDigits(s.total_skus)})</option>
              </select>

              <select
                className="pnl-period"
                aria-label="فیلتر برند"
                value={brandFilter}
                onChange={(e) => setBrandFilter(e.target.value)}
              >
                <option value="all">همه برندها</option>
                {brands.map((b) => (
                  <option key={b} value={b}>
                    {b}
                  </option>
                ))}
              </select>

              <select
                className="pnl-period"
                aria-label="فیلتر گروه کالا"
                value={groupFilter}
                onChange={(e) => setGroupFilter(e.target.value)}
              >
                <option value="all">همه گروه‌ها</option>
                {groups.map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </select>
            </>
          )}

          <input
            className="pnl-alarm-search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="جستجوی کد، نام کالا یا تاریخ…"
            aria-label="جستجو"
          />

          <button type="button" className="pnl-refresh" onClick={exportCsv}>
            ⬇ خروجی اکسل (CSV)
          </button>
        </div>

        {loading && (
          <div className="pnl-building" style={{ marginBottom: 10 }}>
            <i className="pnl-spin" /> در حال به‌روزرسانی داده‌ها…
          </div>
        )}

        {viewMode === "skus" ? (
          <div className="pnl-pivot">
            <div className="pnl-pivot-wrap pnl-stale-wrap">
              <table>
                <thead>
                  <tr>
                    <th aria-hidden />
                    <th>وضعیت</th>
                    <th>کد SKU</th>
                    <th>نام کالا</th>
                    <th>گروه</th>
                    <th>برند</th>
                    <th className="num">تعداد خالص</th>
                    <th className="num">بهای واحد روش دوم (ریال)</th>
                    <th className="num">بهای تمام شده ({unitLabel(unit)})</th>
                    <th className="num">اقلام قدیمی</th>
                    <th className="num">سهم هزینه قدیمی</th>
                    <th>قدیمی‌ترین فاکتور</th>
                    <th className="num">سن (روز)</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredSkus.slice(0, 300).map((r) => {
                    const isOpen = openCode === r.code;
                    return [
                      <tr
                        key={r.code}
                        className={`pnl-stale-row${isOpen ? " open" : ""}`}
                        onClick={() => setOpenCode(isOpen ? null : r.code)}
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setOpenCode(isOpen ? null : r.code);
                          }
                        }}
                        aria-expanded={isOpen}
                      >
                        <td className="pnl-tree-caret">{isOpen ? "▾" : "▸"}</td>
                        <td>
                          <span className={`pnl-alarm-badge ${r.alarm_level}`}>{ALARM_LABELS[r.alarm_level]}</span>
                        </td>
                        <td className="ltr-cell">{r.code}</td>
                        <td className="wrap-cell">{r.name || "—"}</td>
                        <td>{r.group}</td>
                        <td>{r.brands.join("، ")}</td>
                        <td className="num">{faDigits(nf0.format(r.qty))}</td>
                        <td className="num">{faDigits(nf0.format(r.unit_cost_m2))}</td>
                        <td className="num">{faDigits(fmtMoney(r.cogs_mrial, unit))}</td>
                        <td className="num">
                          {faDigits(r.stale_components)} از {faDigits(r.total_components)}
                        </td>
                        <td className="num">
                          {r.stale_cost_share > 0 && (
                            <i className="pnl-inbar" style={{ width: `${Math.min(100, r.stale_cost_share * 100)}%` }} />
                          )}
                          <span>{faDigits(pct(r.stale_cost_share))}</span>
                        </td>
                        <td className="ltr-cell">{faDigits(r.oldest_invoice_jalali || "—")}</td>
                        <td className="num">
                          {r.max_age_days != null ? (
                            <span className={r.max_age_days >= days ? "neg" : ""}>{faDigits(nf0.format(r.max_age_days))}</span>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>,
                      isOpen ? (
                        <tr key={`${r.code}-kids`} className="pnl-stale-kids">
                          <td />
                          <td colSpan={12}>
                            <div className="pnl-stale-subhead">
                              <b>اجزای تشکیل‌دهنده بهای مواد «{r.name || r.code}»</b>
                              <span>
                                کانال‌ها: {r.channels.join("، ")} · جمع بهای مواد واحد: {faDigits(nf0.format(r.material_cost_unit))} ریال
                              </span>
                            </div>
                            <table>
                              <thead>
                                <tr>
                                  <th>وضعیت</th>
                                  <th>کد قلم خریدنی</th>
                                  <th>نام ماده اولیه / قلم</th>
                                  <th className="num">ضریب مصرف در واحد</th>
                                  <th className="num">قیمت آخرین فاکتور (ریال)</th>
                                  <th className="num">سهم از بهای مواد</th>
                                  <th>شماره فاکتور</th>
                                  <th>تاریخ فاکتور</th>
                                  <th className="num">سن (روز)</th>
                                </tr>
                              </thead>
                              <tbody>
                                {r.components.map((c) => (
                                  <tr key={c.code}>
                                    <td>
                                      <span className={`pnl-alarm-badge ${c.status === "stale" ? "critical" : c.status}`}>
                                        {COMP_STATUS_LABELS[c.status]}
                                      </span>
                                    </td>
                                    <td className="ltr-cell">{c.code}</td>
                                    <td className="wrap-cell">{c.name || "—"}</td>
                                    <td className="num">{faDigits(c.qty_per_unit)}</td>
                                    <td className="num">{faDigits(nf0.format(c.unit_price))}</td>
                                    <td className="num">{faDigits(pct(c.cost_share))}</td>
                                    <td className="ltr-cell">{faDigits(c.invoice_no || "—")}</td>
                                    <td className="ltr-cell">{faDigits(c.invoice_date_jalali || "—")}</td>
                                    <td className="num">
                                      {c.age_days != null ? (
                                        <span className={c.status === "stale" ? "neg" : ""}>{faDigits(nf0.format(c.age_days))}</span>
                                      ) : (
                                        "—"
                                      )}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </td>
                        </tr>
                      ) : null,
                    ];
                  })}
                  {filteredSkus.length === 0 && (
                    <tr>
                      <td colSpan={13} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
                        موردی با فیلترهای انتخاب‌شده پیدا نشد.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {filteredSkus.length > 300 && (
              <small className="muted" style={{ display: "block", marginTop: 8 }}>
                {faDigits(nf0.format(filteredSkus.length - 300))} ردیف دیگر وجود دارد؛ با جستجو یا فیلتر محدود کنید یا خروجی اکسل بگیرید.
              </small>
            )}
          </div>
        ) : (
          <div className="pnl-pivot">
            <div className="pnl-pivot-wrap pnl-stale-wrap">
              <table>
                <thead>
                  <tr>
                    <th>کد قلم خریدنی</th>
                    <th>نام ماده اولیه / کالا</th>
                    <th className="num">قیمت آخرین فاکتور (ریال)</th>
                    <th>شماره فاکتور</th>
                    <th>تاریخ آخرین فاکتور</th>
                    <th className="num">سن (روز)</th>
                    <th className="num">تعداد SKU متأثر</th>
                    <th className="num">اثر روی بهای تمام شده ({unitLabel(unit)})</th>
                    <th>بیشترین SKUهای متأثر</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredMaterials.slice(0, 300).map((m) => (
                    <tr key={m.code}>
                      <td className="ltr-cell">{m.code}</td>
                      <td className="wrap-cell">{m.name || "—"}</td>
                      <td className="num">{faDigits(nf0.format(m.unit_price))}</td>
                      <td className="ltr-cell">{faDigits(m.invoice_no || "—")}</td>
                      <td className="ltr-cell">{faDigits(m.invoice_date_jalali || "—")}</td>
                      <td className="num">
                        <span className="neg">{m.age_days != null ? faDigits(nf0.format(m.age_days)) : "—"}</span>
                      </td>
                      <td className="num">{faDigits(nf0.format(m.affected_sku_count))}</td>
                      <td className="num">{faDigits(fmtMoney(m.cogs_impact_mrial, unit))}</td>
                      <td className="wrap-cell">
                        {m.affected_skus
                          .slice(0, 3)
                          .map((x) => x.name || x.code)
                          .join("، ")}
                      </td>
                    </tr>
                  ))}
                  {filteredMaterials.length === 0 && (
                    <tr>
                      <td colSpan={9} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
                        موردی با فیلترهای انتخاب‌شده پیدا نشد.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {filteredMaterials.length > 300 && (
              <small className="muted" style={{ display: "block", marginTop: 8 }}>
                {faDigits(nf0.format(filteredMaterials.length - 300))} ردیف دیگر وجود دارد؛ با جستجو محدود کنید یا خروجی اکسل بگیرید.
              </small>
            )}
          </div>
        )}
      </article>
    </div>
  );
}
