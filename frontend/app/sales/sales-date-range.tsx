"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { MONTH_NAMES, WEEK_DAYS, addDays, faDigits, fmtDate, monthEnd, monthLength, parseDate, toJdn, todayJalali, weekIndex } from "./sales-jalali";

export type SalesMonthMeta = {
  month: string;
  from: string;
  to: string;
  loaded?: boolean;
};

export type SalesDateMeta = {
  month?: string | null;
  today?: string | null;
  month_to?: string | null;
  months?: SalesMonthMeta[] | null;
  dates?: string[] | null;
};

const pad = (n: number) => String(n).padStart(2, "0");
const monthLabel = (m: string) => {
  const [y, mm] = m.split("/");
  return `${MONTH_NAMES[+mm - 1]} ${faDigits(y)}`;
};
const dayLabel = (s: string, withYear = true) => {
  const d = parseDate(s);
  return d ? `${faDigits(d.jd)} ${MONTH_NAMES[d.jm - 1]}${withYear ? ` ${faDigits(d.jy)}` : ""}` : "";
};

function fallbackMonths(now: { jy: number; jm: number }): SalesMonthMeta[] {
  const startIdx = 1404 * 12;
  const endIdx = now.jy * 12 + (now.jm - 1);
  const out: SalesMonthMeta[] = [];
  for (let idx = endIdx; idx >= startIdx; idx -= 1) {
    const jy = Math.floor(idx / 12);
    const jm = (idx % 12) + 1;
    const month = `${jy}/${pad(jm)}`;
    out.push({ month, from: `${month}/01`, to: monthEnd(jy, jm), loaded: true });
  }
  return out;
}

/** متن دکمه: «ماه جاری · آذر ۱۴۰۵»، «شهریور ۱۴۰۵»، «سال ۱۴۰۴» یا «۱ شهریور تا ۱۵ مهر ۱۴۰۵» */
function summary(from: string, to: string, months: SalesMonthMeta[], cur: string) {
  if (!from && !to) return `ماه جاری · ${monthLabel(cur)}`;
  const m = months.find((x) => x.from === from && x.to === to);
  if (m) return monthLabel(m.month);
  const f = parseDate(from);
  const t = parseDate(to);
  if (f && t && f.jy === t.jy && from === `${f.jy}/01/01` && to === monthEnd(t.jy, 12)) return `سال ${faDigits(f.jy)}`;
  if (f && t) {
    if (from === to) return dayLabel(from);
    if (f.jd === 1 && to === monthEnd(t.jy, t.jm)) {
      const a = f.jy === t.jy ? MONTH_NAMES[f.jm - 1] : `${MONTH_NAMES[f.jm - 1]} ${faDigits(f.jy)}`;
      return `${a} تا ${MONTH_NAMES[t.jm - 1]} ${faDigits(t.jy)}`;
    }
    return `${dayLabel(from, f.jy !== t.jy)} تا ${dayLabel(to)}`;
  }
  return f ? `از ${dayLabel(from)}` : `تا ${dayLabel(to)}`;
}

export default function SalesDateRange({
  dateFrom,
  dateTo,
  onChange,
  meta,
  label = "تاریخ",
}: {
  dateFrom: string;
  dateTo: string;
  onChange: (from: string, to: string) => void;
  meta?: SalesDateMeta | null;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"month" | "day">("month");
  const [pending, setPending] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [anchor, setAnchor] = useState<SalesMonthMeta | null>(null);
  const [hoverMonth, setHoverMonth] = useState<SalesMonthMeta | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  const now = useMemo(todayJalali, []);
  const fallbackCur = `${now.jy}/${pad(now.jm)}`;
  const cur = meta?.month || fallbackCur;
  const months = useMemo(() => {
    const raw = (meta?.months || []).filter((m) => m.loaded !== false);
    const list = raw.length ? [...raw] : fallbackMonths(now);
    return list.sort((a, b) => b.month.localeCompare(a.month));
  }, [meta, now]);

  const minDate = months.length ? months[months.length - 1].from : `${cur}/01`;
  const maxDate = meta?.month_to || (months[0]?.to ?? monthEnd(now.jy, now.jm));
  const today = meta?.today || maxDate;
  const hasDataDays = Boolean(meta?.dates && meta.dates.length > 0);
  const dataDays = useMemo(() => new Set(meta?.dates || []), [meta]);

  const startView = () => {
    const d = parseDate(dateTo || dateFrom || today) || now;
    return { jy: d.jy, jm: d.jm };
  };
  const [view, setView] = useState(startView);

  useEffect(() => {
    if (!open) return;
    setView(startView());
    setPending(null);
    setAnchor(null);
    setHoverMonth(null);
    const out = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", out);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", out);
      document.removeEventListener("keydown", esc);
    };
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const apply = (f: string, t: string, close = true) => {
    const curM = months.find((m) => m.month === cur);
    const isCur = Boolean(curM && f === curM.from && t === curM.to);
    onChange(isCur ? "" : f, isCur ? "" : t);
    if (close) setOpen(false);
  };
  const clamp = (s: string) => (s < minDate ? minDate : s > maxDate ? maxDate : s);

  const loaded = new Map(months.map((m) => [m.month, m]));
  const years = [...new Set(months.map((m) => +m.month.slice(0, 4)))].sort((a, b) => b - a);

  const cy = (parseDate(today) || now).jy;
  const presets = [
    { label: "ماه جاری", hint: null as string | null, f: "", t: "" },
    months[1] ? { label: "ماه قبل", hint: null, f: months[1].from, t: months[1].to } : null,
    { label: "۷ روز اخیر", hint: null, f: clamp(addDays(today, -6)), t: today },
    { label: "۳۰ روز اخیر", hint: null, f: clamp(addDays(today, -29)), t: today },
    months[2] ? { label: "۳ ماه اخیر", hint: "دو ماه قبل + ماه جاری", f: months[2].from, t: maxDate } : null,
    { label: `از ابتدای ${faDigits(cy)}`, hint: null, f: clamp(`${cy}/01/01`), t: today },
    years.includes(cy - 1) ? { label: `سال ${faDigits(cy - 1)}`, hint: null, f: `${cy - 1}/01/01`, t: monthEnd(cy - 1, 12) } : null,
    { label: "کل تاریخچه", hint: `از ${dayLabel(minDate)}`, f: minDate, t: maxDate },
  ].filter((x): x is { label: string; hint: string | null; f: string; t: string } => Boolean(x));

  const isActive = (p: { f: string; t: string }) => (p.f || "") === (dateFrom || "") && (p.t || "") === (dateTo || "");
  const inRange = (s: string) => Boolean(dateFrom && dateTo && s >= dateFrom && s <= dateTo);

  const [mSelA, mSelB] = anchor
    ? [anchor, hoverMonth || anchor].sort((x, y) => x.from.localeCompare(y.from))
    : [null, null];

  const pickMonth = (m: SalesMonthMeta) => {
    if (!anchor) {
      setAnchor(m);
      apply(m.from, m.to, false);
      return;
    }
    if (m.month === anchor.month) {
      setAnchor(null);
      setHoverMonth(null);
      setOpen(false);
      return;
    }
    const [a, b] = [anchor, m].sort((x, y) => x.from.localeCompare(y.from));
    setAnchor(null);
    setHoverMonth(null);
    apply(a.from, b.to, true);
  };

  const pickYear = (y: number) => {
    setAnchor(null);
    setHoverMonth(null);
    apply(`${y}/01/01`, y === cy ? maxDate : monthEnd(y, 12));
  };

  // تقویم روزانه
  const first = toJdn(view.jy, view.jm, 1);
  const len = monthLength(view.jy, view.jm);
  const cells: (string | null)[] = [
    ...Array<null>(weekIndex(first)).fill(null),
    ...Array.from({ length: len }, (_, i) => fmtDate({ ...view, jd: i + 1 })),
  ];
  const move = (n: number) => setView(({ jy, jm }) => {
    const k = jy * 12 + (jm - 1) + n;
    return { jy: Math.floor(k / 12), jm: (k % 12) + 1 };
  });
  const viewKey = `${view.jy}/${pad(view.jm)}`;
  const canPrev = viewKey > minDate.slice(0, 7);
  const canNext = viewKey < maxDate.slice(0, 7);
  const [selA, selB] = pending ? [pending, hover || pending].sort() : [dateFrom, dateTo];

  const pickDay = (s: string) => {
    if (!pending) {
      setPending(s);
      return;
    }
    const [a, b] = [pending, s].sort();
    setPending(null);
    apply(a, b);
  };

  return (
    <div className={`sc-ms sc-dr ${dateFrom || dateTo ? "on" : ""}`} ref={ref}>
      <button type="button" className="sc-ms-btn sc-dr-btn" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="sc-ms-label">{label}:</span>{" "}
        <span className="sc-ms-val">{summary(dateFrom, dateTo, months, cur)}</span>{" "}
        <span className="sc-caret">▾</span>
      </button>
      {open && (
        <div className="sc-ms-pop sc-dr-pop" role="dialog" aria-label="انتخاب بازه تاریخ">
          <div className="sc-dr-presets">
            {presets.map((p) => (
              <button
                type="button"
                key={p.label}
                className={`sc-dr-preset ${isActive(p) ? "active" : ""}`}
                onClick={() => apply(p.f, p.t)}
              >
                {p.label}
                {p.hint && <span className="sc-dr-muted sc-dr-small">{p.hint}</span>}
              </button>
            ))}
          </div>
          <div className="sc-dr-main">
            <div className="sc-dr-tabs" role="tablist">
              {([["month", "انتخاب ماه"], ["day", "انتخاب روز"]] as const).map(([k, l]) => (
                <button
                  type="button"
                  key={k}
                  role="tab"
                  aria-selected={tab === k}
                  className={tab === k ? "active" : ""}
                  onClick={() => {
                    setTab(k);
                    setPending(null);
                    setAnchor(null);
                    setHoverMonth(null);
                  }}
                >
                  {l}
                </button>
              ))}
            </div>
            {tab === "month" ? (
              <div onMouseLeave={() => setHoverMonth(null)}>
                {years.map((y) => (
                  <div key={y} className="sc-dr-year">
                    <button
                      type="button"
                      className="sc-dr-year-label"
                      title={`انتخاب کل سال ${faDigits(y)}`}
                      onClick={() => pickYear(y)}
                    >
                      {faDigits(y)}
                    </button>
                    <div className="sc-dr-months">
                      {MONTH_NAMES.map((n, i) => {
                        const m = loaded.get(`${y}/${pad(i + 1)}`);
                        const sel = Boolean(
                          m && (anchor && mSelA && mSelB
                            ? (m.from >= mSelA.from && m.to <= mSelB.to)
                            : ((!dateFrom && !dateTo && m.month === cur) || (inRange(m.from) && inRange(m.to))))
                        );
                        return (
                          <button
                            type="button"
                            key={n}
                            disabled={!m}
                            className={`sc-dr-month ${sel ? "sel" : ""} ${m?.month === cur ? "cur" : ""}`}
                            onMouseEnter={() => m && anchor && setHoverMonth(m)}
                            onClick={() => m && pickMonth(m)}
                          >
                            {n}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ))}
                <div className="sc-dr-muted sc-dr-small sc-dr-hint">
                  {anchor
                    ? `${monthLabel(anchor.month)} انتخاب شد — برای بازه چندماهه، ماه دوم را بزنید.`
                    : "روی یک ماه کلیک کنید. برای بازه چندماهه، ماه دوم را هم بزنید."}
                </div>
              </div>
            ) : (
              <>
                <div className="sc-dr-cal-head">
                  <button type="button" className="sc-dr-nav" disabled={!canPrev} onClick={() => move(-1)} aria-label="ماه قبل">›</button>
                  <b>{MONTH_NAMES[view.jm - 1]} {faDigits(view.jy)}</b>
                  <button type="button" className="sc-dr-nav" disabled={!canNext} onClick={() => move(1)} aria-label="ماه بعد">‹</button>
                </div>
                <div className="sc-dr-grid" onMouseLeave={() => setHover(null)}>
                  {WEEK_DAYS.map((w) => <div key={w} className="sc-dr-wd">{w}</div>)}
                  {cells.map((s, i) => {
                    if (!s) return <div key={`e${i}`} />;
                    const off = s < minDate || s > maxDate;
                    const cls = [
                      "sc-dr-day",
                      hasDataDays && !dataDays.has(s) && "nodata",
                      s === today && "today",
                      selA && selB && s >= selA && s <= selB && "in",
                      (s === selA || s === selB) && "edge",
                    ].filter(Boolean).join(" ");
                    return (
                      <button
                        type="button"
                        key={s}
                        className={cls}
                        disabled={off}
                        onClick={() => pickDay(s)}
                        onMouseEnter={() => pending && setHover(s)}
                        title={!hasDataDays || dataDays.has(s) ? "" : "بدون فاکتور و درخواست"}
                      >
                        {faDigits(+s.slice(8))}
                      </button>
                    );
                  })}
                </div>
                <div className="sc-dr-muted sc-dr-small sc-dr-hint">
                  {pending
                    ? `از ${dayLabel(pending)} — روز پایان را انتخاب کنید (برای یک روز، همان روز را دوباره بزنید).`
                    : "روز شروع و بعد روز پایان را بزنید. روزهای کم‌رنگ فاکتور یا درخواستی ندارند."}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
