"use client";
// «هزینه‌ها»: مرور حساب‌های هزینه راهکاران (گروه ۷۱)، کارآمد (گروه ۸) و تجمیع کل در ۳ سطح (کل ← معین ← ریز اسناد و تفصیلی).
import { useEffect, useMemo, useState } from "react";
import { shortTomanText } from "../money-unit";
import "./expenses.css";

const API = () => `/api/v1/finance`;
const nf = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
const fa = (v: number | null | undefined = 0) => nf.format(v || 0);
const toman = (rial: number | null | undefined) => nf.format(Math.round(Number(rial || 0) / 10));
const faDigits = (v: string | null | undefined) => String(v || "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);

type ExpenseSource = "rahkaran" | "karamad" | "all";
type ExpenseTab = ExpenseSource | "analysis";
const SOURCE_TABS: { id: ExpenseTab; label: string }[] = [
  { id: "rahkaran", label: "راهکاران" },
  { id: "karamad", label: "کارآمد" },
  { id: "all", label: "کل (تجمیعی)" },
  { id: "analysis", label: "تحلیل فروش و هزینه" },
];
const ANALYSIS_SOURCE_TABS: { id: ExpenseSource; label: string }[] = [
  { id: "all", label: "کل (تجمیعی)" },
  { id: "rahkaran", label: "راهکاران" },
  { id: "karamad", label: "کارآمد" },
];

type FiscalYear = { id: number; title: string };
type ExpenseSL = {
  code: string;
  title: string;
  gl_code: string;
  gl_title: string;
  source?: "rahkaran" | "karamad";
  source_label?: string;
  debit_rial: number;
  credit_rial: number;
  net_rial: number;
  share_of_gl_percent: number;
  share_of_total_percent: number;
  item_count: number;
  last_date_jalali: string;
};
type ExpenseGL = {
  code: string;
  title: string;
  source?: "rahkaran" | "karamad" | "all";
  source_label?: string;
  is_consolidated?: boolean;
  source_totals?: {
    rahkaran_net_rial: number;
    karamad_net_rial: number;
  };
  debit_rial: number;
  credit_rial: number;
  net_rial: number;
  share_percent: number;
  sl_count: number;
  item_count: number;
  last_date_jalali: string;
  sls: ExpenseSL[];
};
type CategorySalesRatio = {
  code: string;
  title: string;
  source?: "rahkaran" | "karamad" | "all";
  source_label?: string;
  is_consolidated?: boolean;
  net_rial: number;
  share_of_expenses_pct: number;
  pct_of_sales: number;
};
type MonthlySalesExpense = {
  month: number;
  month_label: string;
  sales_rial: number;
  expenses_rial: number;
  expense_to_sales_pct: number;
};
type YearSalesAnalysis = {
  fiscal_year: string;
  total_sales_rial: number;
  total_expenses_rial: number;
  expense_to_sales_pct: number;
  net_after_expenses_rial: number;
  sales_per_expense_ratio: number;
  top_categories: CategorySalesRatio[];
  monthly: MonthlySalesExpense[];
};
type SalesAnalysisResponse = {
  status: string;
  source: ExpenseSource;
  source_label: string;
  years: Record<string, YearSalesAnalysis>;
  comparison: {
    current_year: string;
    previous_year: string;
    ratio_diff_pp: number;
    status: "improved" | "worsened" | "stable";
    insights: string[];
  };
  generated_at_jalali: string;
};
type SourceSummary = {
  label: string;
  debit_rial: number;
  credit_rial: number;
  net_rial: number;
  share_percent: number;
  gl_count: number;
  sl_count: number;
  item_count: number;
};
type ExpenseOverview = {
  source: ExpenseSource;
  source_label: string;
  fiscal_year_id: number;
  fiscal_year_title: string;
  fiscal_years: FiscalYear[];
  excluded_gl_codes: string[];
  total_debit_rial: number;
  total_credit_rial: number;
  total_net_rial: number;
  gl_count: number;
  sl_count: number;
  item_count: number;
  gls: ExpenseGL[];
  source_breakdown?: {
    rahkaran: SourceSummary;
    karamad: SourceSummary;
  };
  generated_at_jalali: string;
  note: string;
};
type DLBreakdown = {
  dl_code: string;
  dl_title: string;
  debit_rial: number;
  credit_rial: number;
  net_rial: number;
  item_count: number;
};
type ExpenseItem = {
  voucher_item_id: number;
  voucher_number: string;
  date_iso: string;
  date_jalali: string;
  row_number: number;
  description: string;
  voucher_description: string;
  voucher_type: string;
  dl4_code: string;
  dl4_title: string;
  dl5_code: string;
  dl5_title: string;
  debit_rial: number;
  credit_rial: number;
  net_rial: number;
};
type SLDetailResponse = {
  source?: "rahkaran" | "karamad";
  source_label?: string;
  sl_code: string;
  sl_title: string;
  gl_code: string;
  gl_title: string;
  fiscal_year_id: number;
  fiscal_year_title: string;
  debit_rial: number;
  credit_rial: number;
  net_rial: number;
  item_count: number;
  filtered_count: number;
  by_dl: DLBreakdown[];
  items: ExpenseItem[];
  has_more: boolean;
  limit: number;
  offset: number;
};

async function getJson(path: string) {
  const r = await fetch(`${API()}${path}`);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(j.detail || `خطای ${r.status}`);
  return j;
}

export default function ExpensesPage() {
  const [activeTab, setActiveTab] = useState<ExpenseTab>("rahkaran");
  const [source, setSource] = useState<ExpenseSource>("rahkaran");
  const [data, setData] = useState<ExpenseOverview | null>(null);
  const [fiscalYear, setFiscalYear] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [activeSL, setActiveSL] = useState<ExpenseSL | null>(null);

  const [analysisSource, setAnalysisSource] = useState<ExpenseSource>("all");
  const [analysisYear, setAnalysisYear] = useState<"1405" | "1404">("1405");
  const [analysis, setAnalysis] = useState<SalesAnalysisResponse | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [analysisError, setAnalysisError] = useState("");

  useEffect(() => {
    if (activeTab === "analysis") return;
    let active = true;
    setLoading(true);
    setError("");
    const params = new URLSearchParams({ source });
    if (fiscalYear) params.set("fiscal_year", fiscalYear);
    getJson(`/expenses?${params.toString()}`)
      .then((res: ExpenseOverview) => {
        if (!active) return;
        setData(res);
        setExpanded((prev) => {
          if (Object.keys(prev).length > 0) return prev;
          const first = res.gls?.[0];
          return first ? { [`${first.source || res.source}-${first.code}`]: true } : {};
        });
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : "خطا");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeTab, source, fiscalYear]);

  useEffect(() => {
    if (activeTab !== "analysis") return;
    let active = true;
    setAnalysisLoading(true);
    setAnalysisError("");
    const params = new URLSearchParams({ source: analysisSource, years: "1405,1404" });
    getJson(`/expenses/sales-analysis?${params.toString()}`)
      .then((res: SalesAnalysisResponse) => {
        if (active) setAnalysis(res);
      })
      .catch((e) => {
        if (active) setAnalysisError(e instanceof Error ? e.message : "خطا در تحلیل فروش و هزینه‌ها");
      })
      .finally(() => {
        if (active) setAnalysisLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeTab, analysisSource]);

  const switchTab = (next: ExpenseTab) => {
    if (next === activeTab) return;
    setActiveSL(null);
    setActiveTab(next);
    if (next !== "analysis") {
      setExpanded({});
      setSource(next);
    }
  };

  const filteredGLs = useMemo(() => {
    const gls = data?.gls || [];
    const q = search.trim().toLocaleLowerCase("fa-IR");
    if (!q) return gls;
    return gls
      .map((gl) => {
        const glMatch = `${gl.code} ${gl.title} ${gl.source_label || ""}`.toLocaleLowerCase("fa-IR").includes(q);
        const matchingSLs = gl.sls.filter((sl) => `${sl.code} ${sl.title} ${sl.source_label || ""}`.toLocaleLowerCase("fa-IR").includes(q));
        if (glMatch) return gl;
        if (matchingSLs.length > 0) return { ...gl, sls: matchingSLs };
        return null;
      })
      .filter((g): g is ExpenseGL => g !== null);
  }, [data, search]);

  const topGL = useMemo(() => {
    const gls = data?.gls || [];
    return gls.reduce<ExpenseGL | null>((best, g) => (!best || g.net_rial > best.net_rial ? g : best), null);
  }, [data]);
  const searching = search.trim().length > 0;
  const toggleGL = (glKey: string) => setExpanded((prev) => ({ ...prev, [glKey]: !prev[glKey] }));

  const isAnalysisTab = activeTab === "analysis";

  if (!isAnalysisTab && error) return <div className="profile-warning">دریافت گزارش هزینه‌ها ناموفق بود: {error}</div>;
  if (!isAnalysisTab && loading && !data) return <div className="exp-loading">در حال دریافت حساب‌های هزینه…</div>;
  if (!isAnalysisTab && !data) return null;

  const badgeText = isAnalysisTab
    ? "تحلیل نسبت هزینه‌ها به فروش (۱۴۰۵ و ۱۴۰۴)"
    : data?.source === "karamad"
    ? "گروه ۸ کارآمد (اسناد قطعی و موقت)"
    : data?.source === "all"
    ? "تجمیع راهکاران (گروه ۷۱) + کارآمد (گروه ۸)"
    : "گروه ۷۱ راهکاران به‌جز ۷۱۶۰، ۷۱۷۰ و ۷۱۸۰";

  const pageBusy = isAnalysisTab ? analysisLoading : loading;

  return (
    <div className={`exp-page ${pageBusy ? "is-loading" : ""}`}>
      <section className="exp-hero">
        <div className="exp-hero-head">
          <div className="exp-hero-top">
            <span className="exp-badge">{badgeText}</span>
            <div className="exp-source-tabs" role="tablist" aria-label="بخش هزینه‌ها">
              {SOURCE_TABS.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === tab.id}
                  className={`exp-source-tab ${activeTab === tab.id ? "active" : ""}`}
                  onClick={() => switchTab(tab.id)}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>
          <h2>
            {isAnalysisTab
              ? `تحلیل فروش و هزینه‌ها (${ANALYSIS_SOURCE_TABS.find((t) => t.id === analysisSource)?.label})`
              : `هزینه‌ها (${data?.source_label || SOURCE_TABS.find((t) => t.id === activeTab)?.label})`}
          </h2>
          <p>
            {isAnalysisTab
              ? "مقایسه کل هزینه‌ها با فروش خالص ۵ کانال (هیبرید، B2B، صادرات، زنجیره‌ای و اینترنتی) در سال‌های مالی ۱۴۰۵ و ۱۴۰۴ به تفکیک ماه و سرفصل هزینه."
              : data?.note}
          </p>
        </div>
        {!isAnalysisTab && data && (
          <div className="exp-controls">
            <select
              aria-label="سال مالی"
              value={fiscalYear ?? data.fiscal_year_title}
              onChange={(e) => {
                setActiveSL(null);
                setFiscalYear(e.target.value);
              }}
            >
              {data.fiscal_years.map((fy) => (
                <option key={fy.title} value={fy.title}>
                  سال مالی {faDigits(fy.title)}
                </option>
              ))}
            </select>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="جستجوی کد یا عنوان کل و معین…"
            />
          </div>
        )}
      </section>

      {isAnalysisTab ? (
        <section className="exp-analysis" aria-label="تحلیل نسبت هزینه‌ها به فروش">
          <div className="exp-analysis-head">
            <div>
              <div className="exp-analysis-title-row">
                <h3>تحلیل نسبت هزینه‌ها به فروش</h3>
                {analysis?.comparison && analysis.years?.["1405"]?.total_sales_rial > 0 && analysis.years?.["1404"]?.total_sales_rial > 0 && (
                  <span className={`exp-delta-pill ${analysis.comparison.status}`}>
                    {analysis.comparison.ratio_diff_pp > 0.1
                      ? `افزایش ${nf1.format(analysis.comparison.ratio_diff_pp)} واحد درصدی سهم هزینه نسبت به ۱۴۰۴`
                      : analysis.comparison.ratio_diff_pp < -0.1
                      ? `کاهش ${nf1.format(Math.abs(analysis.comparison.ratio_diff_pp))} واحد درصدی سهم هزینه نسبت به ۱۴۰۴`
                      : "بدون تغییر محسوس نسبت به ۱۴۰۴"}
                  </span>
                )}
              </div>
              <small>مقایسه فروش خالص ۵ کانال (هیبرید، B2B، صادرات، زنجیره‌ای و اینترنتی) و هزینه‌های ثبت‌شده به تفکیک سال مالی ۱۴۰۵ و ۱۴۰۴</small>
            </div>
            <div className="exp-analysis-controls">
              <div className="exp-year-tabs" role="tablist" aria-label="منبع تحلیل">
                {ANALYSIS_SOURCE_TABS.map((st) => (
                  <button
                    key={st.id}
                    type="button"
                    role="tab"
                    aria-selected={analysisSource === st.id}
                    className={`exp-year-tab ${analysisSource === st.id ? "active" : ""}`}
                    onClick={() => setAnalysisSource(st.id)}
                  >
                    {st.label}
                  </button>
                ))}
              </div>
              <div className="exp-year-tabs" role="tablist" aria-label="انتخاب سال تحلیل">
                {(["1405", "1404"] as const).map((yr) => (
                  <button
                    key={yr}
                    type="button"
                    role="tab"
                    aria-selected={analysisYear === yr}
                    className={`exp-year-tab ${analysisYear === yr ? "active" : ""}`}
                    onClick={() => setAnalysisYear(yr)}
                  >
                    سال {faDigits(yr)}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {analysisLoading && !analysis && <div className="exp-analysis-state">در حال محاسبه تحلیل فروش و هزینه‌ها…</div>}
          {analysisError && <div className="exp-analysis-state err">{analysisError}</div>}

          {analysis?.years?.[analysisYear] && (() => {
            const yrData = analysis.years[analysisYear];
            const otherYr = analysisYear === "1405" ? "1404" : "1405";
            const otherData = analysis.years[otherYr];
            return (
              <>
                <div className="exp-analysis-kpis">
                  <div className="exp-kpi">
                    <small>فروش خالص ({faDigits(analysisYear)})</small>
                    <b>{toman(yrData.total_sales_rial)} تومان</b>
                    <span>{shortTomanText(yrData.total_sales_rial)} تومان</span>
                  </div>
                  <div className="exp-kpi">
                    <small>جمع هزینه‌ها ({faDigits(analysisYear)})</small>
                    <b>{toman(yrData.total_expenses_rial)} تومان</b>
                    <span>{shortTomanText(yrData.total_expenses_rial)} تومان</span>
                  </div>
                  <div className="exp-kpi accent">
                    <small>نسبت هزینه به فروش ({faDigits(analysisYear)})</small>
                    <b>{nf1.format(yrData.expense_to_sales_pct)}٪</b>
                    <span>
                      {otherData && otherData.total_sales_rial > 0
                        ? `در سال ${faDigits(otherYr)}: ${nf1.format(otherData.expense_to_sales_pct)}٪`
                        : "سهم هزینه از فروش"}
                    </span>
                  </div>
                  <div className="exp-kpi">
                    <small>فروش به‌ازای هر ۱ تومان هزینه</small>
                    <b>{nf1.format(yrData.sales_per_expense_ratio)} تومان</b>
                    <span>مازاد فروش پس از کسر هزینه: {shortTomanText(yrData.net_after_expenses_rial)} تومان</span>
                  </div>
                </div>

                {analysis.comparison?.insights?.length > 0 && (
                  <ul className="exp-insights">
                    {analysis.comparison.insights.map((line, i) => (
                      <li key={i}>{faDigits(line)}</li>
                    ))}
                  </ul>
                )}

                <div className="exp-analysis-grid">
                  <div className="exp-analysis-box">
                    <h4>سهم سرفصل‌های هزینه از فروش ({faDigits(analysisYear)})</h4>
                    {yrData.top_categories.length === 0 ? (
                      <div className="exp-analysis-state">سرفصل هزینه‌ای ثبت نشده است.</div>
                    ) : (
                      <div className="exp-cat-bars">
                        {yrData.top_categories.map((cat) => (
                          <div key={`${cat.source || "all"}-${cat.code}`} className="exp-cat-row">
                            <div className="exp-cat-row-top">
                              <span className="exp-cat-name">
                                <b>{cat.title}</b>
                                {analysisSource === "all" && (
                                  <span className={`exp-source-pill ${cat.is_consolidated ? "consolidated" : cat.source || "rahkaran"}`}>
                                    {cat.is_consolidated ? "تجمیعی" : cat.source_label}
                                  </span>
                                )}
                              </span>
                              <span className="exp-cat-vals">
                                <b>{nf1.format(cat.pct_of_sales)}٪ از فروش</b>
                                <small>{shortTomanText(cat.net_rial)} تومان</small>
                              </span>
                            </div>
                            <span className="exp-share-bar">
                              <i style={{ width: `${Math.min(100, Math.max(2, cat.share_of_expenses_pct))}%` }} />
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="exp-analysis-box">
                    <h4>روند ماهانه فروش و هزینه ({faDigits(analysisYear)})</h4>
                    {yrData.monthly.length === 0 ? (
                      <div className="exp-analysis-state">داده ماهانه‌ای برای این سال یافت نشد.</div>
                    ) : (
                      <div className="exp-monthly-wrap">
                        <table className="exp-table">
                          <thead>
                            <tr>
                              <th>ماه</th>
                              <th>فروش (تومان)</th>
                              <th>هزینه (تومان)</th>
                              <th>نسبت هزینه/فروش</th>
                            </tr>
                          </thead>
                          <tbody>
                            {yrData.monthly.map((m) => (
                              <tr key={m.month}>
                                <td><strong>{m.month_label}</strong></td>
                                <td>
                                  <b>{shortTomanText(m.sales_rial)}</b>
                                </td>
                                <td>
                                  <b>{shortTomanText(m.expenses_rial)}</b>
                                </td>
                                <td>
                                  <span className="exp-ratio-badge">{nf1.format(m.expense_to_sales_pct)}٪</span>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </div>
              </>
            );
          })()}
        </section>
      ) : data ? (
        <>
          <section className="exp-kpis">
            <div className="exp-kpi accent">
              <small>جمع کل هزینه‌ها (سال مالی {faDigits(data.fiscal_year_title)})</small>
              <b>{toman(data.total_net_rial)} تومان</b>
              <span>{shortTomanText(data.total_net_rial)} تومان</span>
            </div>
            <div className="exp-kpi">
              <small>بیشترین سرفصل کل</small>
              <b>{topGL ? `${shortTomanText(topGL.net_rial)} تومان` : "—"}</b>
              <span>
                {topGL
                  ? `${faDigits(topGL.code)} · ${topGL.title}${data.source === "all" && topGL.source_label ? ` (${topGL.source_label})` : ""} (${nf1.format(topGL.share_percent)}٪)`
                  : "بدون داده"}
              </span>
            </div>
            <div className="exp-kpi">
              <small>تعداد حساب کل و معین فعال</small>
              <b>{fa(data.gl_count)} کل · {fa(data.sl_count)} معین</b>
              <span>به‌روزرسانی تا {data.generated_at_jalali || "امروز"}</span>
            </div>
            <div className="exp-kpi">
              <small>تعداد ردیف اسناد هزینه</small>
              <b>{fa(data.item_count)} ردیف</b>
              <span>کلیک روی حساب کل ← معین ← ریز تفصیلی و اسناد</span>
            </div>
          </section>

          {data.source === "all" && data.source_breakdown && (
            <section className="exp-breakdown-strip" aria-label="تفکیک بر اساس سیستم">
              <button
                type="button"
                className="exp-breakdown-card rahkaran"
                onClick={() => switchTab("rahkaran")}
              >
                <div className="exp-breakdown-head">
                  <span className="exp-source-pill rahkaran">راهکاران</span>
                  <b>{nf1.format(data.source_breakdown.rahkaran.share_percent)}٪ از کل</b>
                </div>
                <strong>{toman(data.source_breakdown.rahkaran.net_rial)} تومان</strong>
                <small>
                  {shortTomanText(data.source_breakdown.rahkaran.net_rial)} تومان ·{" "}
                  {fa(data.source_breakdown.rahkaran.gl_count)} کل ·{" "}
                  {fa(data.source_breakdown.rahkaran.sl_count)} معین ·{" "}
                  {fa(data.source_breakdown.rahkaran.item_count)} ردیف
                </small>
              </button>
              <button
                type="button"
                className="exp-breakdown-card karamad"
                onClick={() => switchTab("karamad")}
              >
                <div className="exp-breakdown-head">
                  <span className="exp-source-pill karamad">کارآمد</span>
                  <b>{nf1.format(data.source_breakdown.karamad.share_percent)}٪ از کل</b>
                </div>
                <strong>{toman(data.source_breakdown.karamad.net_rial)} تومان</strong>
                <small>
                  {shortTomanText(data.source_breakdown.karamad.net_rial)} تومان ·{" "}
                  {fa(data.source_breakdown.karamad.gl_count)} کل ·{" "}
                  {fa(data.source_breakdown.karamad.sl_count)} معین ·{" "}
                  {fa(data.source_breakdown.karamad.item_count)} ردیف
                </small>
              </button>
            </section>
          )}

          <section className="exp-gl-list" aria-label="حساب‌های کل و معین هزینه‌ها">
            {filteredGLs.map((gl) => {
              const glSource = gl.source || (data.source === "karamad" ? "karamad" : "rahkaran");
              const glKey = `${glSource}-${gl.code}`;
              const isOpen = searching || Boolean(expanded[glKey]);
              return (
                <div key={glKey} className={`exp-gl-card ${isOpen ? "open" : ""}`}>
                  <button
                    type="button"
                    className="exp-gl-btn"
                    aria-expanded={isOpen}
                    onClick={() => toggleGL(glKey)}
                  >
                    <span className="exp-chevron">{isOpen ? "▾" : "◂"}</span>
                    <span className="exp-code">{faDigits(gl.code)}</span>
                    <span className="exp-gl-title">
                      <strong className="exp-gl-title-row">
                        <span>{gl.title}</span>
                        {data.source === "all" && (
                          <span className={`exp-source-pill ${gl.is_consolidated ? "consolidated" : glSource}`}>
                            {gl.is_consolidated ? "تجمیعی" : gl.source_label || (glSource === "karamad" ? "کارآمد" : "راهکاران")}
                          </span>
                        )}
                      </strong>
                      <small>
                        {gl.is_consolidated && gl.source_totals
                          ? `راهکاران: ${shortTomanText(gl.source_totals.rahkaran_net_rial)} · کارآمد: ${shortTomanText(gl.source_totals.karamad_net_rial)} · آخرین سند: ${gl.last_date_jalali || "—"}`
                          : `آخرین سند: ${gl.last_date_jalali || "—"}`}
                      </small>
                    </span>
                    <span className="exp-gl-amount">
                      <b className={gl.net_rial < 0 ? "exp-neg" : ""}>{toman(gl.net_rial)} تومان</b>
                      <small>{shortTomanText(gl.net_rial)} تومان</small>
                    </span>
                    <span className="exp-share">
                      <span className="exp-share-bar">
                        <i style={{ width: `${Math.min(100, Math.max(2, Math.abs(gl.share_percent)))}%` }} />
                      </span>
                      <span>{nf1.format(gl.share_percent)}٪ از کل هزینه‌ها</span>
                    </span>
                    <span className="exp-meta-num">{fa(gl.sl_count)} معین</span>
                    <span className="exp-meta-num">{fa(gl.item_count)} ردیف</span>
                  </button>

                  {isOpen && (
                    <div className="exp-sl-wrap">
                      <table className="exp-table">
                        <thead>
                          <tr>
                            <th>کد معین</th>
                            <th>عنوان معین</th>
                            <th>سهم از سرفصل</th>
                            <th>تعداد ردیف</th>
                            <th>آخرین تاریخ</th>
                            <th>خالص (تومان)</th>
                            <th />
                          </tr>
                        </thead>
                        <tbody>
                          {gl.sls.map((sl) => {
                            const slSource = sl.source || (glSource === "karamad" ? "karamad" : "rahkaran");
                            const slKey = `${slSource}-${sl.code}`;
                            const activeKey = activeSL ? `${activeSL.source || data.source}-${activeSL.code}` : "";
                            return (
                              <tr
                                key={slKey}
                                className={`exp-sl-row ${activeKey === slKey ? "selected" : ""}`}
                                onClick={() => setActiveSL({ ...sl, source: slSource })}
                                onDoubleClick={() => setActiveSL({ ...sl, source: slSource })}
                              >
                                <td><span className="exp-code">{faDigits(sl.code)}</span></td>
                                <td className="desc">
                                  <strong className="exp-gl-title-row">
                                    <span>{sl.title}</span>
                                    {data.source === "all" && gl.is_consolidated && (
                                      <span className={`exp-source-pill ${slSource}`}>
                                        {sl.source_label || (slSource === "karamad" ? "کارآمد" : "راهکاران")}
                                      </span>
                                    )}
                                  </strong>
                                  <small>{nf1.format(sl.share_of_total_percent)}٪ از کل هزینه‌ها</small>
                                </td>
                                <td>
                                  <div className="exp-share" style={{ minWidth: 110 }}>
                                    <span className="exp-share-bar">
                                      <i style={{ width: `${Math.min(100, Math.max(2, Math.abs(sl.share_of_gl_percent)))}%` }} />
                                    </span>
                                    <span>{nf1.format(sl.share_of_gl_percent)}٪</span>
                                  </div>
                                </td>
                                <td>{fa(sl.item_count)}</td>
                                <td>{sl.last_date_jalali || "—"}</td>
                                <td className={sl.net_rial < 0 ? "exp-neg" : ""}>
                                  <b>{toman(sl.net_rial)}</b>
                                  <small>{shortTomanText(sl.net_rial)} تومان</small>
                                </td>
                                <td>
                                  <button
                                    type="button"
                                    className="exp-detail-btn"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setActiveSL({ ...sl, source: slSource });
                                    }}
                                  >
                                    ریز هزینه‌ها ←
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              );
            })}
            {!filteredGLs.length && <p className="exp-empty">حساب هزینه‌ای با این جستجو یا سال مالی یافت نشد.</p>}
          </section>

          <SLDetailDrawer
            sl={activeSL}
            fallbackSource={data.source === "karamad" ? "karamad" : "rahkaran"}
            fiscalYearTitle={data.fiscal_year_title}
            onClose={() => setActiveSL(null)}
          />
        </>
      ) : null}
    </div>
  );
}

function SLDetailDrawer({
  sl,
  fallbackSource,
  fiscalYearTitle,
  onClose,
}: {
  sl: ExpenseSL | null;
  fallbackSource: "rahkaran" | "karamad";
  fiscalYearTitle: string;
  onClose: () => void;
}) {
  const slSource = sl?.source || fallbackSource;
  const [detail, setDetail] = useState<SLDetailResponse | null>(null);
  const [items, setItems] = useState<ExpenseItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [dlFilter, setDlFilter] = useState<string | null>(null);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(searchInput.trim()), 250);
    return () => clearTimeout(t);
  }, [searchInput]);

  useEffect(() => {
    setDlFilter(null);
    setSearchInput("");
    setDebouncedSearch("");
    setDetail(null);
    setItems([]);
  }, [sl?.code, slSource, fiscalYearTitle]);

  useEffect(() => {
    if (!sl) return;
    let active = true;
    setLoading(true);
    setError("");
    const params = new URLSearchParams({
      source: slSource,
      fiscal_year: fiscalYearTitle,
      limit: "300",
      offset: "0",
    });
    if (dlFilter !== null) params.set("dl_code", dlFilter === "" ? "__none__" : dlFilter);
    if (debouncedSearch) params.set("search", debouncedSearch);

    getJson(`/expenses/sl/${encodeURIComponent(sl.code)}?${params.toString()}`)
      .then((res: SLDetailResponse) => {
        if (!active) return;
        setDetail(res);
        setItems(res.items || []);
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : "خطا");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [sl, slSource, fiscalYearTitle, dlFilter, debouncedSearch]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const loadMore = () => {
    if (!sl || !detail?.has_more || loadingMore) return;
    setLoadingMore(true);
    const params = new URLSearchParams({
      source: slSource,
      fiscal_year: fiscalYearTitle,
      limit: "300",
      offset: String(items.length),
    });
    if (dlFilter !== null) params.set("dl_code", dlFilter === "" ? "__none__" : dlFilter);
    if (debouncedSearch) params.set("search", debouncedSearch);
    getJson(`/expenses/sl/${encodeURIComponent(sl.code)}?${params.toString()}`)
      .then((res: SLDetailResponse) => {
        setDetail(res);
        setItems((prev) => [...prev, ...(res.items || [])]);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "خطا"))
      .finally(() => setLoadingMore(false));
  };

  const open = Boolean(sl);
  const sourceLabel = detail?.source_label || sl?.source_label || (slSource === "karamad" ? "کارآمد" : "راهکاران");
  return (
    <>
      <div className={`exp-overlay ${open ? "open" : ""}`} onClick={onClose} />
      <div className={`exp-drawer ${open ? "open" : ""}`} role="dialog" aria-modal="true" aria-hidden={!open}>
        {sl && (
          <>
            <div className="exp-drawer-head">
              <div>
                <small className="exp-drawer-meta">
                  <span className={`exp-source-pill ${slSource}`}>{sourceLabel}</span>
                  <span>کل {faDigits(sl.gl_code)} · {sl.gl_title} · معین {faDigits(sl.code)}</span>
                </small>
                <h3>{sl.title}</h3>
              </div>
              <button type="button" className="exp-close" onClick={onClose} aria-label="بستن">
                ✕
              </button>
            </div>

            <div className="exp-drawer-kpis">
              <div>
                <small>خالص هزینه (سال مالی {faDigits(detail?.fiscal_year_title || fiscalYearTitle)})</small>
                <b className={(detail?.net_rial ?? sl.net_rial) < 0 ? "exp-neg" : "exp-pos"}>
                  {toman(detail?.net_rial ?? sl.net_rial)}
                </b>
                <span>تومان · {shortTomanText(detail?.net_rial ?? sl.net_rial)}</span>
              </div>
              <div>
                <small>جمع بدهکار</small>
                <b>{toman(detail?.debit_rial ?? sl.debit_rial)}</b>
                <span>تومان</span>
              </div>
              <div>
                <small>جمع بستانکار</small>
                <b>{toman(detail?.credit_rial ?? sl.credit_rial)}</b>
                <span>تومان</span>
              </div>
              <div>
                <small>تعداد کل ردیف سند</small>
                <b>{fa(detail?.item_count ?? sl.item_count)}</b>
                <span>{detail ? `${fa(detail.filtered_count)} ردیف مطابق فیلتر` : "…"}</span>
              </div>
            </div>

            {detail?.by_dl && detail.by_dl.length > 0 && (
              <div className="exp-dl-section">
                <div className="exp-dl-title">
                  <span>تفکیک مرکز هزینه / تفصیلی سطح ۴ ({fa(detail.by_dl.length)} مورد)</span>
                  {dlFilter !== null && (
                    <button type="button" className="exp-dl-chip" onClick={() => setDlFilter(null)}>
                      حذف فیلتر تفصیلی
                    </button>
                  )}
                </div>
                <div className="exp-dl-chips">
                  <button
                    type="button"
                    className={`exp-dl-chip ${dlFilter === null ? "active" : ""}`}
                    onClick={() => setDlFilter(null)}
                  >
                    همه <em>({fa(detail.item_count)})</em>
                  </button>
                  {detail.by_dl.map((d) => {
                    const key = d.dl_code;
                    const active = dlFilter === key;
                    return (
                      <button
                        type="button"
                        key={key || "__none__"}
                        className={`exp-dl-chip ${active ? "active" : ""}`}
                        onClick={() => setDlFilter(active ? null : key)}
                        title={`${d.dl_title}${d.dl_code ? ` (${d.dl_code})` : ""}: ${toman(d.net_rial)} تومان`}
                      >
                        <span>{d.dl_title}{d.dl_code ? ` · ${faDigits(d.dl_code)}` : ""}</span>
                        <b>{shortTomanText(d.net_rial)}</b>
                        <em>({fa(d.item_count)})</em>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="exp-drawer-filters">
              <input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="جستجو در شرح سند، شماره سند یا مرکز هزینه…"
              />
              {detail && (
                <span className="exp-drawer-count">
                  نمایش {fa(items.length)} از {fa(detail.filtered_count)} ردیف
                </span>
              )}
            </div>

            {error && <div className="profile-warning">{error}</div>}
            {loading && !detail && <div className="exp-loading">در حال دریافت ریز اسناد…</div>}

            {detail && (
              <div className="exp-drawer-table-wrap">
                <table className="exp-table">
                  <thead>
                    <tr>
                      <th>تاریخ</th>
                      <th>شماره سند</th>
                      <th>مرکز هزینه / تفصیلی</th>
                      <th>شرح</th>
                      <th>بدهکار</th>
                      <th>بستانکار</th>
                      <th>خالص (تومان)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((it, idx) => (
                      <tr key={`${it.voucher_item_id}-${idx}`}>
                        <td>{it.date_jalali || "—"}</td>
                        <td>
                          {faDigits(it.voucher_number)}
                          {it.row_number ? <small>ردیف {fa(it.row_number)}</small> : null}
                        </td>
                        <td>
                          {it.dl4_title || "بدون تفصیلی"}
                          {it.dl4_code ? <small>کد {faDigits(it.dl4_code)}</small> : null}
                          {it.dl5_title ? <small>سطح ۵: {it.dl5_title}</small> : null}
                        </td>
                        <td className="desc">
                          {it.description || "—"}
                          {it.voucher_type ? <small>{it.voucher_type}</small> : null}
                        </td>
                        <td>{it.debit_rial ? toman(it.debit_rial) : "—"}</td>
                        <td>{it.credit_rial ? toman(it.credit_rial) : "—"}</td>
                        <td className={it.net_rial < 0 ? "exp-neg" : ""}>
                          <b>{toman(it.net_rial)}</b>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {!loading && !items.length && <p className="exp-empty">ردیفی با این فیلتر یافت نشد.</p>}
                {detail.has_more && (
                  <div className="exp-more-wrap">
                    <button type="button" className="exp-more-btn" onClick={loadMore} disabled={loadingMore}>
                      {loadingMore ? "در حال دریافت…" : `بارگذاری موارد بیشتر (${fa(detail.filtered_count - items.length)} باقی‌مانده)`}
                    </button>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </>
  );
}
