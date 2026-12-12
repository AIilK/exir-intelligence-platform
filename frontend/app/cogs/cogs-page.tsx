"use client";
// تب اصلی «بهای تمام شده کالا» در بخش مالی: قیمت‌گذاری کیلویی کدهای نیمه‌ساخته (دلاری / ریالی) و تخصیص خودکار به SKUها.
import { useCallback, useState } from "react";
import "../pnl/pnl.css";
import CogsManagement from "./cogs-management";

type PeriodItem = { key: string; label: string; complete?: boolean; default?: boolean };

const faDigits = (s: unknown) => String(s ?? "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);

export default function CogsPage() {
  const [periods, setPeriods] = useState<PeriodItem[]>([]);
  const [period, setPeriod] = useState<string | null>(null);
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
            نمای مدیریتی بهای تمام شده کالاها با تفکیک مجموع پکیجینگ، مجموع نیمه‌ساخته و ۳۰٪ سربار؛ امکان قیمت‌گذاری
            کیلویی کدهای نیمه‌ساخته بر اساس دلار و تخصیص خودکار روی تمام SKUهای مشمول همراه با ثبت تاریخچه.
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

      <CogsManagement
        period={period}
        refreshKey={refreshKey}
        onPeriodsLoaded={handlePeriodsLoaded}
      />
    </section>
  );
}
