"use client";
// تب مستقل «بهای تمام شده کالا» در بخش مالی: بررسی بهای تمام شده بر حسب SKU
// و هشدار کالاهایی که آخرین فاکتور خرید مواد اولیه یا کالای بازرگانی آن‌ها از آستانه (پیش‌فرض ۳ ماه) گذشته است.
import { useCallback, useState } from "react";
import "../pnl/pnl.css";
import PnlStaleCogs from "../pnl/pnl-stale-cogs";

type Unit = "mrial" | "btoman";
type PeriodItem = { key: string; label: string; complete?: boolean; default?: boolean };

const faDigits = (s: unknown) => String(s ?? "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);

export default function CogsPage() {
  const [periods, setPeriods] = useState<PeriodItem[]>([]);
  const [period, setPeriod] = useState<string | null>(null);
  const [unit, setUnit] = useState<Unit>("mrial");
  const [refreshKey, setRefreshKey] = useState(0);

  const handlePeriodsLoaded = useCallback((list: PeriodItem[]) => {
    setPeriods(list);
    setPeriod((cur) => cur || (list.find((p) => p.default) || list[0])?.key || null);
  }, []);

  return (
    <section className="pnl">
      <header className="pnl-hero">
        <span className="pnl-orb a" />
        <span className="pnl-orb b" />
        <div>
          <small>Exir Kadus · Cost of Goods Sold (SKU)</small>
          <h2>بهای تمام شده کالا</h2>
          <p>
            محاسبه بهای تمام شده بر حسب SKU از روش ساخت و آخرین فاکتور خرید راهکاران؛ با کنترل خودکار تاریخ آخرین
            فاکتور خرید و هشدار کالاهایی که بیش از ۳ ماه (۹۰ روز) از قیمت خریدشان گذشته و نیازمند قیمت‌گذاری جدید هستند.
          </p>
        </div>
        <div className="pnl-hero-tools">
          {periods.length > 0 && (
            <select
              className="pnl-period"
              value={period || ""}
              onChange={(e) => setPeriod(e.target.value)}
              aria-label="دوره"
            >
              {periods.map((p) => (
                <option key={p.key} value={p.key}>
                  {faDigits(p.label)}
                  {p.complete === false ? " (جاری)" : ""}
                </option>
              ))}
            </select>
          )}
          <div className="pnl-seg" role="tablist" aria-label="واحد">
            {(
              [
                ["btoman", "میلیارد تومان"],
                ["mrial", "میلیون ریال"],
              ] as [Unit, string][]
            ).map(([u, label]) => (
              <button key={u} type="button" className={unit === u ? "on" : ""} onClick={() => setUnit(u)}>
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="pnl-refresh"
            onClick={() => setRefreshKey((n) => n + 1)}
            title="دوباره خواندن از SQL"
          >
            ↻ خواندن دوباره از SQL
          </button>
        </div>
      </header>

      <PnlStaleCogs
        period={period}
        unit={unit}
        refreshKey={refreshKey}
        onPeriodsLoaded={handlePeriodsLoaded}
      />
    </section>
  );
}
