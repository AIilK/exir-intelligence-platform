"use client";
import { useEffect, useMemo, useRef, useState } from "react";

type InputMode = "usd" | "toman" | "rial";
type PreviewUnit = "rial" | "toman";
type ViewMode = "skus" | "semi_finished";

type OverrideMeta = {
  id?: number;
  note?: string;
  updated_by?: string;
  effective_date_jalali?: string;
  usd_price?: number | null;
  usd_rate_rial?: number | null;
};

type SkuSemiFinished = {
  code: string;
  name: string;
  unit: string;
  qty_per_sku: number;
  qty_kg: number;
  price_per_kg_rial: number;
  system_price_per_kg_rial: number;
  cost_per_sku: number;
  price_source: "rahkaran" | "manual" | "manual_components";
  usd_price?: number | null;
  usd_rate_rial?: number | null;
  override_meta?: OverrideMeta | null;
};

type SkuRow = {
  code: string;
  name: string;
  group: string;
  brands: string[];
  channels: string[];
  qty: number;
  packaging_cost_unit: number;
  semi_finished_cost_unit: number;
  unit_cost_m2: number;
  semi_finished_codes?: SkuSemiFinished[];
};

type SemiFinishedCatalogSku = {
  code: string;
  name: string;
  group: string;
  brands: string[];
  qty_per_sku: number;
  qty_kg: number;
  packaging_cost_unit: number;
  semi_finished_cost_unit: number;
  unit_cost_m2: number;
};

type SemiFinishedCatalogItem = {
  code: string;
  name: string;
  unit: string;
  sku_count: number;
  price_per_kg_rial: number;
  system_price_per_kg_rial: number;
  price_source: "rahkaran" | "manual" | "manual_components";
  usd_price?: number | null;
  usd_rate_rial?: number | null;
  override_meta?: OverrideMeta | null;
  skus: SemiFinishedCatalogSku[];
};

type UsdRateInfo = {
  usd_rate_rial: number | null;
  usd_rate_toman: number | null;
  saved_usd_rate_rial?: number | null;
  saved_usd_rate_toman?: number | null;
  live_usd_rate_rial?: number | null;
  live_usd_rate_toman?: number | null;
  live_date?: string;
  live_time_fa?: string;
  live_is_realtime?: boolean;
  live_source?: string;
  updated_by?: string;
  updated_at_jalali?: string;
};

type PeriodItem = { key: string; label: string; complete?: boolean; default?: boolean };

type CogsResponse = {
  status: string;
  period: PeriodItem;
  periods: PeriodItem[];
  generated_at: string;
  warnings: string[];
  usd_rate?: UsdRateInfo;
  skus: SkuRow[];
  semi_finished_catalog?: SemiFinishedCatalogItem[];
};

type HistoryItem = {
  id: number;
  scope: string;
  part_code: string;
  part_name: string;
  action: string;
  old_price: number | null;
  new_price: number | null;
  system_price: number | null;
  usd_price: number | null;
  usd_rate_rial: number | null;
  batch_id: string;
  source_sku: string;
  note: string;
  user_display: string;
  created_at_jalali: string;
};

const OVERHEAD_FACTOR = 1.3;

const faDigits = (s: unknown) => String(s ?? "").replace(/[0-9]/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);
const fmtRial = (v: number) => `${Math.round(v || 0).toLocaleString("en-US")}`;
const fmtToman = (v: number) => `${Math.round((v || 0) / 10).toLocaleString("en-US")}`;
const fmtNum = (v: number, digits = 3) =>
  Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: digits });

const ONES = ["", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه"];
const TEENS = ["ده", "یازده", "دوازده", "سیزده", "چهارده", "پانزده", "شانزده", "هفده", "هجده", "نوزده"];
const TENS = ["", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود"];
const HUNDREDS = ["", "یکصد", "دویست", "سیصد", "چهارصد", "پانصد", "ششصد", "هفتصد", "هشتصد", "نهصد"];
const SCALES = ["", "هزار", "میلیون", "میلیارد", "تریلیون"];

function threeDigitsToWords(n: number): string {
  const parts: string[] = [];
  const h = Math.floor(n / 100);
  const rem = n % 100;
  if (h > 0) parts.push(HUNDREDS[h]);
  if (rem >= 10 && rem < 20) {
    parts.push(TEENS[rem - 10]);
  } else {
    const t = Math.floor(rem / 10);
    const o = rem % 10;
    if (t > 0) parts.push(TENS[t]);
    if (o > 0) parts.push(ONES[o]);
  }
  return parts.join(" و ");
}

function integerToPersianWords(n: number): string {
  if (!Number.isFinite(n) || n < 0) return "";
  const whole = Math.floor(n);
  if (whole === 0) return "صفر";
  const groups: string[] = [];
  let rem = whole;
  let scaleIdx = 0;
  while (rem > 0 && scaleIdx < SCALES.length) {
    const chunk = rem % 1000;
    if (chunk > 0) {
      const w = threeDigitsToWords(chunk);
      groups.unshift(SCALES[scaleIdx] ? `${w} ${SCALES[scaleIdx]}` : w);
    }
    rem = Math.floor(rem / 1000);
    scaleIdx += 1;
  }
  return groups.join(" و ");
}

function numberToPersianWords(val: number): string {
  if (!Number.isFinite(val) || val <= 0) return "";
  const fixed = val.toFixed(2).replace(/\.?0+$/, "");
  const [intStr, fracStr] = fixed.split(".");
  const intWords = integerToPersianWords(Number(intStr));
  if (!fracStr) return intWords;
  const fracNum = Number(fracStr);
  if (!fracNum) return intWords;
  return `${intWords} ممیز ${integerToPersianWords(fracNum)}`;
}

function amountInWords(val: number, unit: "دلار" | "تومان" | "ریال"): string {
  const w = numberToPersianWords(val);
  return w ? `${w} ${unit}` : "";
}

function parseNumInput(raw: string): number {
  const english = String(raw || "")
    .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .replace(/[,٬\s_]/g, "");
  return Number(english);
}

function calcSkuFinalCost(row: { packaging_cost_unit: number; semi_finished_cost_unit: number }): number {
  return ((row.packaging_cost_unit || 0) + (row.semi_finished_cost_unit || 0)) * OVERHEAD_FACTOR;
}

function actionLabel(action: string): string {
  if (action === "set_semi_finished") return "قیمت کیلویی نیمه‌ساخته";
  if (action === "set_usd_rate") return "تغییر نرخ دلار";
  if (action === "reprice_usd_rate") return "بروزرسانی با نرخ دلار";
  if (action === "allocate_semi_finished") return "تسهیم نیمه‌ساخته";
  if (action === "reset") return "بازگشت به راهکاران";
  return "تغییر دستی";
}

function scopeLabel(scope: string): string {
  if (scope === "semi_finished") return "نیمه‌ساخته (کیلویی)";
  if (scope === "setting") return "نرخ دلار";
  if (scope === "sku") return "کالا (SKU)";
  return "ماده اولیه";
}

function csvCell(v: unknown): string {
  const s = String(v ?? "");
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export default function CogsManagement({
  period,
  refreshKey,
  onPeriodsLoaded,
}: {
  period: string | null;
  refreshKey: number;
  onPeriodsLoaded?: (periods: PeriodItem[]) => void;
}) {
  const [viewMode, setViewMode] = useState<ViewMode>("skus");
  const [groupFilter, setGroupFilter] = useState<string>("all");
  const [brandFilter, setBrandFilter] = useState<string>("all");
  const [onlyManual, setOnlyManual] = useState<boolean>(false);
  const [q, setQ] = useState("");
  const [data, setData] = useState<CogsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [toast, setToast] = useState<{ text: string; err?: boolean } | null>(null);
  const lastRefreshKey = useRef(refreshKey);

  // نوار نرخ دلار (پیش‌فرض از نرخ روزانه لایو TGJU خوانده می‌شود)
  const [usdRateTomanInput, setUsdRateTomanInput] = useState("");
  const usdInputTouched = useRef(false);
  const [usdSaving, setUsdSaving] = useState(false);
  const [usdRefreshingLive, setUsdRefreshingLive] = useState(false);

  // مودال قیمت‌گذاری نیمه‌ساخته (همیشه پیش‌فرض دلاری)
  const [sfModal, setSfModal] = useState<SemiFinishedCatalogItem | null>(null);
  const [sfInputMode, setSfInputMode] = useState<InputMode>("usd");
  const [sfPriceInput, setSfPriceInput] = useState("");
  const [sfModalRateToman, setSfModalRateToman] = useState("");
  const [sfNote, setSfNote] = useState("");
  const [sfSaving, setSfSaving] = useState(false);
  const [previewUnit, setPreviewUnit] = useState<PreviewUnit>("rial");

  // مودال تاریخچه
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyPartFilter, setHistoryPartFilter] = useState<string | null>(null);
  const [historyItems, setHistoryItems] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  const showToast = (text: string, isErr = false) => {
    setToast({ text, err: isErr });
    setTimeout(() => setToast(null), 4500);
  };

  useEffect(() => {
    let cancelled = false;
    const isManualRefresh = refreshKey !== lastRefreshKey.current;
    lastRefreshKey.current = refreshKey;
    setLoading(true);
    setErr(null);

    const params = new URLSearchParams({ days: "90", profile: "cogs" });
    if (period) params.set("period", period);
    if (isManualRefresh) params.set("refresh", "true");

    fetch(`/api/v1/finance/pnl/stale-cogs?${params}`)
      .then(async (r) => {
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`);
        return j as CogsResponse;
      })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        onPeriodsLoaded?.(res.periods || []);
        if (!usdInputTouched.current) {
          const defaultToman = res.usd_rate?.live_usd_rate_toman || res.usd_rate?.usd_rate_toman;
          if (defaultToman && defaultToman > 0) {
            setUsdRateTomanInput(String(Math.round(defaultToman)));
          }
        }
      })
      .catch((e) => {
        if (!cancelled) setErr(e instanceof Error ? e.message : "خطا در دریافت داده‌ها");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [period, refreshKey, reloadTick, onPeriodsLoaded]);

  const sfCatalogMap = useMemo(() => {
    const m = new Map<string, SemiFinishedCatalogItem>();
    for (const item of data?.semi_finished_catalog || []) {
      m.set(item.code, item);
    }
    return m;
  }, [data]);

  const brands = useMemo(() => {
    const s = new Set<string>();
    (data?.skus || []).forEach((r) => (r.brands || []).forEach((b) => s.add(b)));
    return Array.from(s).sort();
  }, [data]);

  const groups = useMemo(() => {
    const s = new Set<string>();
    (data?.skus || []).forEach((r) => r.group && s.add(r.group));
    return Array.from(s).sort();
  }, [data]);

  const filteredSkus = useMemo(() => {
    const list = data?.skus || [];
    const term = q.trim().toLowerCase();
    return list.filter((r) => {
      if (brandFilter !== "all" && !(r.brands || []).includes(brandFilter)) return false;
      if (groupFilter !== "all" && r.group !== groupFilter) return false;
      if (onlyManual && !(r.semi_finished_codes || []).some((sf) => sf.price_source === "manual")) return false;
      if (term) {
        const hay = `${r.code} ${r.name} ${r.group} ${(r.brands || []).join(" ")} ${(r.semi_finished_codes || [])
          .map((x) => `${x.code} ${x.name}`)
          .join(" ")}`.toLowerCase();
        if (!hay.includes(term)) return false;
      }
      return true;
    });
  }, [data, brandFilter, groupFilter, onlyManual, q]);

  const filteredSfCatalog = useMemo(() => {
    const list = data?.semi_finished_catalog || [];
    const term = q.trim().toLowerCase();
    return list.filter((sf) => {
      if (onlyManual && sf.price_source !== "manual") return false;
      if (groupFilter !== "all" && !sf.skus.some((s) => s.group === groupFilter)) return false;
      if (brandFilter !== "all" && !sf.skus.some((s) => (s.brands || []).includes(brandFilter))) return false;
      if (term) {
        const hay = `${sf.code} ${sf.name} ${sf.skus.map((s) => `${s.code} ${s.name}`).join(" ")}`.toLowerCase();
        if (!hay.includes(term)) return false;
      }
      return true;
    });
  }, [data, groupFilter, brandFilter, onlyManual, q]);

  const manualSfCount = useMemo(
    () => (data?.semi_finished_catalog || []).filter((sf) => sf.price_source === "manual").length,
    [data],
  );

  const usdInputRateToman = useMemo(() => {
    const n = parseNumInput(usdRateTomanInput);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }, [usdRateTomanInput]);

  const usdInputRateRial = usdInputRateToman * 10;

  const refreshLiveUsd = async () => {
    setUsdRefreshingLive(true);
    try {
      const res = await fetch("/api/v1/finance/cogs/usd-rate?refresh=true&profile=cogs");
      const j = (await res.json().catch(() => ({}))) as UsdRateInfo & { detail?: string };
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      if (!j.live_usd_rate_toman || j.live_usd_rate_toman <= 0) {
        showToast("دریافت نرخ لحظه‌ای دلار در حال حاضر ناموفق بود.", true);
        return;
      }
      const rounded = Math.round(j.live_usd_rate_toman);
      usdInputTouched.current = false;
      setUsdRateTomanInput(String(rounded));
      setData((prev) => (prev ? { ...prev, usd_rate: j } : prev));
      showToast(`نرخ لحظه‌ای دلار (${faDigits(fmtToman(j.live_usd_rate_rial || 0))} تومان) دریافت شد.`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "خطا در دریافت نرخ لحظه‌ای دلار", true);
    } finally {
      setUsdRefreshingLive(false);
    }
  };

  const saveUsdRate = async (applyToUsdOverrides: boolean) => {
    if (usdInputRateRial <= 0) {
      showToast("لطفاً نرخ دلار معتبر (به تومان) وارد کنید.", true);
      return;
    }
    setUsdSaving(true);
    try {
      const res = await fetch("/api/v1/finance/cogs/usd-rate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          usd_rate_rial: usdInputRateRial,
          apply_to_usd_overrides: applyToUsdOverrides,
          note: applyToUsdOverrides ? "تغییر نرخ دلار و بروزرسانی کدهای نیمه‌ساخته دلاری" : "ثبت نرخ دلار مرجع",
          profile: "cogs",
        }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      showToast(
        applyToUsdOverrides
          ? `نرخ دلار ذخیره شد و ${faDigits(j.recalculated_count || 0)} کد نیمه‌ساخته دلاری بروزرسانی شد.`
          : "نرخ دلار مرجع ذخیره شد.",
      );
      setReloadTick((n) => n + 1);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "خطا در ذخیره نرخ دلار", true);
    } finally {
      setUsdSaving(false);
    }
  };

  const openSfModal = (sfItem: SemiFinishedCatalogItem) => {
    // پیش‌فرض همیشه روی حالت دلاری ($ / کیلوگرم) و نرخ پیش‌فرض از نوار بالا / نرخ لحظه‌ای روزانه
    const defaultRateToman =
      usdInputRateToman > 0
        ? Math.round(usdInputRateToman)
        : data?.usd_rate?.live_usd_rate_toman
          ? Math.round(data.usd_rate.live_usd_rate_toman)
          : data?.usd_rate?.usd_rate_toman
            ? Math.round(data.usd_rate.usd_rate_toman)
            : sfItem.usd_rate_rial && sfItem.usd_rate_rial > 0
              ? Math.round(sfItem.usd_rate_rial / 10)
              : 0;

    setSfModal(sfItem);
    setSfInputMode("usd");
    setSfModalRateToman(defaultRateToman > 0 ? String(defaultRateToman) : "");
    if (sfItem.usd_price && sfItem.usd_price > 0) {
      setSfPriceInput(String(sfItem.usd_price));
    } else if (defaultRateToman > 0 && sfItem.price_per_kg_rial > 0) {
      setSfPriceInput(String(Math.round((sfItem.price_per_kg_rial / (defaultRateToman * 10)) * 100) / 100));
    } else {
      setSfPriceInput("");
    }
    setSfNote(sfItem.override_meta?.note || "");
  };

  const sfPreview = useMemo(() => {
    const val = parseNumInput(sfPriceInput);
    const rateToman = parseNumInput(sfModalRateToman);
    const validRateToman = Number.isFinite(rateToman) && rateToman > 0 ? rateToman : 0;
    const rateRial = validRateToman * 10;
    const validVal = Number.isFinite(val) && val > 0 ? val : 0;
    if (!validVal) {
      return {
        inputVal: 0,
        rateToman: validRateToman,
        pricePerKgRial: 0,
        usdPrice: null as number | null,
        rateRial,
      };
    }
    if (sfInputMode === "usd") {
      return {
        inputVal: validVal,
        rateToman: validRateToman,
        pricePerKgRial: rateRial > 0 ? Math.round(validVal * rateRial * 100) / 100 : 0,
        usdPrice: validVal,
        rateRial,
      };
    }
    if (sfInputMode === "toman") {
      return {
        inputVal: validVal,
        rateToman: validRateToman,
        pricePerKgRial: Math.round(validVal * 10 * 100) / 100,
        usdPrice: null,
        rateRial: 0,
      };
    }
    return {
      inputVal: validVal,
      rateToman: validRateToman,
      pricePerKgRial: Math.round(validVal * 100) / 100,
      usdPrice: null,
      rateRial: 0,
    };
  }, [sfPriceInput, sfModalRateToman, sfInputMode]);

  const submitSfPrice = async () => {
    if (!sfModal) return;
    if (sfInputMode === "usd" && sfPreview.rateRial <= 0) {
      showToast("لطفاً نرخ دلار (به تومان) را وارد کنید.", true);
      return;
    }
    if (sfPreview.pricePerKgRial <= 0) {
      showToast("لطفاً قیمت معتبر (بزرگ‌تر از صفر) وارد کنید.", true);
      return;
    }
    setSfSaving(true);
    try {
      const res = await fetch("/api/v1/finance/cogs/semi-finished/price", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sf_code: sfModal.code,
          part_name: sfModal.name,
          price_per_kg_rial: sfInputMode === "usd" ? null : sfPreview.pricePerKgRial,
          usd_price_per_kg: sfInputMode === "usd" ? sfPreview.usdPrice : null,
          usd_rate_rial: sfInputMode === "usd" ? sfPreview.rateRial : null,
          system_price_per_kg: sfModal.system_price_per_kg_rial,
          old_price_per_kg: sfModal.price_per_kg_rial,
          note: sfNote.trim(),
          save_usd_rate: true,
          profile: "cogs",
        }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      showToast(`قیمت نیمه‌ساخته ${sfModal.code} روی ${faDigits(sfModal.sku_count)} کالا اعمال و ذخیره شد.`);
      setSfModal(null);
      setReloadTick((n) => n + 1);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "خطا در ثبت قیمت نیمه‌ساخته", true);
    } finally {
      setSfSaving(false);
    }
  };

  const resetSfOverride = async (sfItem: SemiFinishedCatalogItem) => {
    try {
      const params = new URLSearchParams({
        system_price: String(sfItem.system_price_per_kg_rial || 0),
        note: "بازگشت به قیمت راهکاران",
        profile: "cogs",
      });
      const res = await fetch(`/api/v1/finance/cogs/overrides/semi_finished/${encodeURIComponent(sfItem.code)}?${params}`, {
        method: "DELETE",
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      showToast(`قیمت نیمه‌ساخته ${sfItem.code} به حالت راهکاران برگشت.`);
      setReloadTick((n) => n + 1);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "خطا در بازگردانی قیمت", true);
    }
  };

  const openHistory = async (partCode?: string) => {
    setHistoryPartFilter(partCode || null);
    setHistoryOpen(true);
    setHistoryLoading(true);
    try {
      const params = new URLSearchParams({ limit: "200", profile: "cogs" });
      if (partCode) params.set("part_code", partCode);
      const res = await fetch(`/api/v1/finance/cogs/price-history?${params}`);
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      setHistoryItems(j.items || []);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "خطا در دریافت تاریخچه", true);
    } finally {
      setHistoryLoading(false);
    }
  };

  const exportCsv = () => {
    if (!data) return;
    const headers = [
      "کد کالا",
      "نام کالا",
      "گروه",
      "برند",
      "کد نیمه‌ساخته",
      "مجموع پکیجینگ (ریال)",
      "مجموع نیمه‌ساخته (ریال)",
      "بهای تمام شده با ۳۰٪ سربار (ریال)",
    ];
    const rows = filteredSkus.map((r) => [
      r.code,
      r.name,
      r.group,
      (r.brands || []).join(" / "),
      (r.semi_finished_codes || []).map((x) => x.code).join(" / "),
      Math.round(r.packaging_cost_unit || 0),
      Math.round(r.semi_finished_cost_unit || 0),
      Math.round(calcSkuFinalCost(r)),
    ]);
    const csv = "\uFEFF" + [headers, ...rows].map((row) => row.map(csvCell).join(",")).join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `cogs-summary-${data.period?.key || "all"}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (loading && !data) return <div className="pnl-empty">در حال خواندن اطلاعات بهای تمام شده کالا…</div>;
  if (err && !data) return <div className="pnl-err">{err}</div>;
  if (!data) return null;

  const usd = data.usd_rate;
  const topRateWords = amountInWords(usdInputRateToman, "تومان");
  const modalPriceUnitLabel = sfInputMode === "usd" ? "دلار" : sfInputMode === "toman" ? "تومان" : "ریال";
  const modalPriceWords = amountInWords(sfPreview.inputVal, modalPriceUnitLabel);
  const modalRateWords = amountInWords(sfPreview.rateToman, "تومان");
  const previewResultToman = sfPreview.pricePerKgRial > 0 ? Math.round(sfPreview.pricePerKgRial / 10) : 0;
  const previewResultWords = amountInWords(previewResultToman, "تومان");
  const previewUnitLabel = previewUnit === "toman" ? "تومان" : "ریال";
  const fmtPreviewMoney = (rialVal: number) => (previewUnit === "toman" ? fmtToman(rialVal) : fmtRial(rialVal));

  return (
    <div className="pnl-stale">
      {toast && <div className={toast.err ? "pnl-err" : "pnl-warn"}>{toast.text}</div>}
      {data.warnings?.length > 0 && (
        <div className="pnl-warn">{data.warnings.map((w, i) => <div key={i}>{w}</div>)}</div>
      )}

      {/* نوار نرخ دلار روزانه و مرجع */}
      <div className="cogs-usd-bar">
        <div className="cogs-usd-info">
          <b>نرخ دلار برای قیمت‌گذاری نیمه‌ساخته</b>
          <small>
            {usd?.live_usd_rate_rial ? (
              <span className="cogs-live-pill">
                {usd.live_is_realtime ? "● لایو TGJU" : "TGJU"}: {faDigits(fmtToman(usd.live_usd_rate_rial))} تومان
                {usd.live_time_fa ? ` (${faDigits(usd.live_time_fa)})` : usd.live_date ? ` (${faDigits(usd.live_date)})` : ""}
              </span>
            ) : null}
            {usd?.saved_usd_rate_rial
              ? `نرخ ذخیره‌شده: ${faDigits(fmtToman(usd.saved_usd_rate_rial))} تومان (${faDigits(fmtRial(usd.saved_usd_rate_rial))} ریال)${usd.updated_at_jalali ? ` · ${faDigits(usd.updated_at_jalali)}` : ""}`
              : "امکان ویرایش نرخ پیش‌فرض به صورت دستی نیز وجود دارد."}
            {manualSfCount > 0 ? ` · ${faDigits(manualSfCount)} کد نیمه‌ساخته دارای قیمت دستی` : ""}
          </small>
        </div>
        <div className="cogs-usd-controls">
          <div className="cogs-usd-input-wrap">
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <input
                type="text"
                value={usdRateTomanInput}
                onChange={(e) => {
                  usdInputTouched.current = true;
                  setUsdRateTomanInput(e.target.value);
                }}
                placeholder="نرخ دلار (تومان)"
                aria-label="نرخ دلار به تومان"
              />
              <span style={{ fontSize: 12, color: "#9fb4bd" }}>
                تومان {usdInputRateRial > 0 ? `= ${faDigits(fmtRial(usdInputRateRial))} ریال` : ""}
              </span>
            </div>
            {topRateWords && <span className="cogs-words-hint">به حروف: {topRateWords}</span>}
          </div>
          <button
            type="button"
            className="pnl-act-btn"
            disabled={usdRefreshingLive}
            onClick={() => void refreshLiveUsd()}
            title="دریافت نرخ لحظه‌ای دلار از TGJU و قرار دادن در کادر"
          >
            {usdRefreshingLive ? "در حال دریافت…" : "↺ نرخ لحظه‌ای"}
          </button>
          <button
            type="button"
            className="pnl-act-btn"
            disabled={usdSaving}
            onClick={() => void saveUsdRate(false)}
          >
            ذخیره نرخ دلار
          </button>
          <button
            type="button"
            className="pnl-act-btn accent"
            disabled={usdSaving}
            onClick={() => void saveUsdRate(true)}
            title="نرخ دلار را ذخیره کرده و قیمت همه کدهای نیمه‌ساخته دلاری را با نرخ جدید بروزرسانی می‌کند"
          >
            {usdSaving ? "در حال بروزرسانی…" : "ذخیره و بروزرسانی کدهای دلاری"}
          </button>
        </div>
      </div>

      {/* جدول اصلی */}
      <section className="pnl-card">
        <div className="pnl-alarm-bar">
          <div className="pnl-tabs" role="tablist">
            <button type="button" className={viewMode === "skus" ? "on" : ""} onClick={() => setViewMode("skus")}>
              بر حسب کالا ({faDigits(filteredSkus.length)})
            </button>
            <button
              type="button"
              className={viewMode === "semi_finished" ? "on" : ""}
              onClick={() => setViewMode("semi_finished")}
            >
              بر حسب کد نیمه‌ساخته ({faDigits(filteredSfCatalog.length)})
            </button>
          </div>

          <select className="pnl-period" value={brandFilter} onChange={(e) => setBrandFilter(e.target.value)}>
            <option value="all">همه برندها</option>
            {brands.map((b) => (
              <option key={b} value={b}>{b}</option>
            ))}
          </select>

          <select className="pnl-period" value={groupFilter} onChange={(e) => setGroupFilter(e.target.value)}>
            <option value="all">همه گروه‌ها</option>
            {groups.map((g) => (
              <option key={g} value={g}>{g}</option>
            ))}
          </select>

          <button
            type="button"
            className={`pnl-act-btn${onlyManual ? " accent" : ""}`}
            onClick={() => setOnlyManual((v) => !v)}
          >
            {onlyManual ? "✓ فقط قیمت دستی" : "فقط قیمت دستی"}
          </button>

          <input
            className="pnl-alarm-search"
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="جستجوی کد کالا، نام کالا یا کد نیمه‌ساخته…"
          />

          <button type="button" className="pnl-act-btn" onClick={() => void openHistory()}>
            ◷ تاریخچه تغییرات
          </button>

          <button type="button" className="pnl-refresh" onClick={exportCsv}>
            ↓ خروجی اکسل (CSV)
          </button>
        </div>

        {viewMode === "skus" ? (
          <div className="pnl-table-wrap pnl-stale-wrap">
            <table className="pnl-table pnl-pivot">
              <thead>
                <tr>
                  <th>کد کالا</th>
                  <th>نام کالا</th>
                  <th>گروه</th>
                  <th>برند</th>
                  <th className="num">مجموع پکیجینگ (ریال)</th>
                  <th className="num">مجموع نیمه‌ساخته (ریال)</th>
                  <th className="num" title="فرمول: (مجموع پکیجینگ + مجموع نیمه‌ساخته) × ۱.۳">
                    بهای تمام شده (ریال)
                    <span className="cogs-col-sub">پکیجینگ + نیمه‌ساخته + ۳۰٪ سربار</span>
                  </th>
                  <th>عملیات</th>
                </tr>
              </thead>
              <tbody>
                {filteredSkus.slice(0, 500).map((r) => {
                  const sfList = r.semi_finished_codes || [];
                  const primarySf = sfList[0];
                  const primaryCatalog = primarySf ? sfCatalogMap.get(primarySf.code) : undefined;
                  const hasManualSf = sfList.some((x) => x.price_source === "manual");
                  const finalCost = calcSkuFinalCost(r);
                  return (
                    <tr key={r.code}>
                      <td className="ltr-cell">
                        {faDigits(r.code)}
                        {hasManualSf && (
                          <span className="pnl-manual-tag" title="قیمت نیمه‌ساخته این کالا تغییر یافته است">
                            تغییر یافته
                          </span>
                        )}
                      </td>
                      <td className="wrap-cell">
                        {r.name || "—"}
                        {primarySf && (
                          <span className="cogs-sf-sub">
                            نیمه‌ساخته: {faDigits(primarySf.code)} ({faDigits(fmtNum(primarySf.qty_per_sku, 2))}{" "}
                            {primarySf.unit || "واحد"})
                            {sfList.length > 1 ? ` + ${faDigits(sfList.length - 1)} کد دیگر` : ""}
                          </span>
                        )}
                      </td>
                      <td>{r.group}</td>
                      <td>{(r.brands || []).join("، ") || "—"}</td>
                      <td className="num">{faDigits(fmtRial(r.packaging_cost_unit))}</td>
                      <td className="num">{faDigits(fmtRial(r.semi_finished_cost_unit))}</td>
                      <td className="num">
                        <b>{faDigits(fmtRial(finalCost))}</b>
                      </td>
                      <td>
                        <div className="pnl-actions-cell">
                          {primaryCatalog ? (
                            <>
                              <button
                                type="button"
                                className="pnl-act-btn accent"
                                onClick={() => openSfModal(primaryCatalog)}
                                title={`ثبت قیمت کیلویی برای کد نیمه‌ساخته ${primaryCatalog.code} (${primaryCatalog.sku_count} کالا)`}
                              >
                                قیمت نیمه‌ساخته
                              </button>
                              {primaryCatalog.price_source === "manual" && (
                                <button
                                  type="button"
                                  className="pnl-act-btn danger"
                                  onClick={() => void resetSfOverride(primaryCatalog)}
                                  title="بازگشت قیمت نیمه‌ساخته به راهکاران"
                                >
                                  بازگشت
                                </button>
                              )}
                              <button
                                type="button"
                                className="pnl-act-btn"
                                onClick={() => void openHistory(primaryCatalog.code)}
                                title="تاریخچه تغییرات این کد نیمه‌ساخته"
                              >
                                تاریخچه
                              </button>
                            </>
                          ) : (
                            <span style={{ color: "#64748b", fontSize: 11 }}>بدون کد نیمه‌ساخته</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {filteredSkus.length === 0 && (
                  <tr>
                    <td colSpan={8} style={{ textAlign: "center", padding: 24, color: "#9fb4bd" }}>
                      کالایی با این فیلتر یافت نشد.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="pnl-table-wrap pnl-stale-wrap">
            <table className="pnl-table pnl-pivot">
              <thead>
                <tr>
                  <th>کد نیمه‌ساخته</th>
                  <th>نام نیمه‌ساخته</th>
                  <th className="num">تعداد SKU مشمول</th>
                  <th className="num">قیمت هر کیلوگرم (ریال)</th>
                  <th className="num">قیمت دلاری / تومانی</th>
                  <th>منبع و آخرین تغییر</th>
                  <th>عملیات</th>
                </tr>
              </thead>
              <tbody>
                {filteredSfCatalog.slice(0, 500).map((sf) => (
                  <tr key={sf.code}>
                    <td className="ltr-cell">
                      {faDigits(sf.code)}
                      {sf.price_source === "manual" && <span className="pnl-manual-tag">دستی</span>}
                    </td>
                    <td className="wrap-cell">{sf.name || "—"}</td>
                    <td className="num">{faDigits(sf.sku_count)} کالا</td>
                    <td className="num">
                      <b>{faDigits(fmtRial(sf.price_per_kg_rial))}</b>
                    </td>
                    <td className="num">
                      {sf.usd_price ? `$${faDigits(sf.usd_price)} × ${faDigits(fmtToman(sf.usd_rate_rial || 0))} ت` : `${faDigits(fmtToman(sf.price_per_kg_rial))} تومان`}
                    </td>
                    <td>
                      {sf.price_source === "manual" ? (
                        <small style={{ color: "#67e8f9" }}>
                          {sf.override_meta?.effective_date_jalali ? faDigits(sf.override_meta.effective_date_jalali) : "دستی"}
                          {sf.override_meta?.updated_by ? ` · ${sf.override_meta.updated_by}` : ""}
                        </small>
                      ) : (
                        <small style={{ color: "#9fb4bd" }}>راهکاران</small>
                      )}
                    </td>
                    <td>
                      <div className="pnl-actions-cell">
                        <button type="button" className="pnl-act-btn accent" onClick={() => openSfModal(sf)}>
                          تغییر قیمت کیلویی
                        </button>
                        {sf.price_source === "manual" && (
                          <button type="button" className="pnl-act-btn danger" onClick={() => void resetSfOverride(sf)}>
                            بازگشت
                          </button>
                        )}
                        <button type="button" className="pnl-act-btn" onClick={() => void openHistory(sf.code)}>
                          تاریخچه
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
                {filteredSfCatalog.length === 0 && (
                  <tr>
                    <td colSpan={7} style={{ textAlign: "center", padding: 24, color: "#9fb4bd" }}>
                      کد نیمه‌ساخته‌ای با این فیلتر یافت نشد.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* مودال قیمت‌گذاری کیلویی کد نیمه‌ساخته و پیش‌نمایش تخصیص روی SKUها */}
      {sfModal && (
        <div className="pnl-modal-backdrop" onClick={() => !sfSaving && setSfModal(null)}>
          <div className="pnl-modal wide" onClick={(e) => e.stopPropagation()}>
            <div className="pnl-modal-head">
              <h4>
                قیمت‌گذاری هر کیلوگرم نیمه‌ساخته: {sfModal.name || sfModal.code} ({faDigits(sfModal.code)})
              </h4>
              <button type="button" className="pnl-modal-close" onClick={() => !sfSaving && setSfModal(null)}>
                ×
              </button>
            </div>
            <div className="pnl-modal-body">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                <span style={{ fontSize: 12.5, color: "#b8cbd1" }}>
                  این کد در <b>{faDigits(sfModal.sku_count)}</b> کالای نهایی (SKU) استفاده شده و قیمت جدید به تناسب وزن
                  مصرفی به همه آن‌ها تخصیص داده می‌شود.
                </span>
                <div className="cogs-seg-sm">
                  {(
                    [
                      ["usd", "دلاری ($ / کیلوگرم)"],
                      ["toman", "تومانی / کیلوگرم"],
                      ["rial", "ریالی / کیلوگرم"],
                    ] as [InputMode, string][]
                  ).map(([m, label]) => (
                    <button key={m} type="button" className={sfInputMode === m ? "on" : ""} onClick={() => setSfInputMode(m)}>
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="pnl-price-row" style={{ alignItems: "start" }}>
                <div className="pnl-field" style={{ flex: 1, minWidth: 180 }}>
                  <label>
                    {sfInputMode === "usd"
                      ? "قیمت هر کیلوگرم به دلار ($)"
                      : sfInputMode === "toman"
                        ? "قیمت هر کیلوگرم (تومان)"
                        : "قیمت هر کیلوگرم (ریال)"}
                  </label>
                  <input
                    type="text"
                    value={sfPriceInput}
                    onChange={(e) => setSfPriceInput(e.target.value)}
                    placeholder={sfInputMode === "usd" ? "مثلاً 12.5" : "قیمت"}
                  />
                  {modalPriceWords && <span className="cogs-words-hint">به حروف: {modalPriceWords}</span>}
                </div>
                {sfInputMode === "usd" && (
                  <div className="pnl-field" style={{ flex: 1, minWidth: 180 }}>
                    <label>نرخ دلار (تومان) — پیش‌فرض روزانه (قابل تغییر)</label>
                    <input
                      type="text"
                      value={sfModalRateToman}
                      onChange={(e) => setSfModalRateToman(e.target.value)}
                      placeholder="مثلاً 85000"
                    />
                    {modalRateWords && <span className="cogs-words-hint">به حروف: {modalRateWords}</span>}
                  </div>
                )}
              </div>

              <div className="pnl-preview-box">
                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                  <span>
                    قیمت فعلی هر کیلوگرم: <b>{faDigits(fmtRial(sfModal.price_per_kg_rial))}</b> ریال (
                    {faDigits(fmtToman(sfModal.price_per_kg_rial))} تومان)
                  </span>
                  <span>
                    قیمت جدید هر کیلوگرم:{" "}
                    <b style={{ color: "#5eead4" }}>
                      {sfPreview.pricePerKgRial > 0
                        ? `${faDigits(fmtRial(sfPreview.pricePerKgRial))} ریال (${faDigits(fmtToman(sfPreview.pricePerKgRial))} تومان)`
                        : "—"}
                    </b>
                  </span>
                </div>
                {previewResultWords && (
                  <span className="cogs-words-hint">معادل به حروف: {previewResultWords} هر کیلوگرم</span>
                )}
              </div>

              <div className="pnl-field">
                <label>توضیح / یادداشت (در تاریخچه ثبت می‌شود)</label>
                <input
                  type="text"
                  value={sfNote}
                  onChange={(e) => setSfNote(e.target.value)}
                  placeholder="مثلاً: قیمت جدید بالک وارداتی"
                />
              </div>

              <div className="pnl-preview-box" style={{ maxHeight: 280, overflow: "auto" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                  <b>
                    پیش‌نمایش تغییر روی {faDigits(sfModal.sku_count)} کالای مشمول (بهای تمام شده با ۳۰٪ سربار — واحد:{" "}
                    {previewUnitLabel}):
                  </b>
                  <div className="cogs-seg-sm" aria-label="واحد پیش‌نمایش">
                    <button
                      type="button"
                      className={previewUnit === "rial" ? "on" : ""}
                      onClick={() => setPreviewUnit("rial")}
                    >
                      ریال
                    </button>
                    <button
                      type="button"
                      className={previewUnit === "toman" ? "on" : ""}
                      onClick={() => setPreviewUnit("toman")}
                    >
                      تومان
                    </button>
                  </div>
                </div>
                <table className="pnl-preview-table">
                  <thead>
                    <tr>
                      <th>کد کالا</th>
                      <th>نام کالا</th>
                      <th className="num">مصرف نیمه‌ساخته</th>
                      <th className="num">نیمه‌ساخته فعلی ← جدید ({previewUnitLabel})</th>
                      <th className="num">بهای تمام شده فعلی ← جدید ({previewUnitLabel})</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sfModal.skus.map((s) => {
                      const oldSfCostForCode = s.qty_kg * sfModal.price_per_kg_rial;
                      const otherSfCost = Math.max(0, (s.semi_finished_cost_unit || 0) - oldSfCostForCode);
                      const newSfCost =
                        sfPreview.pricePerKgRial > 0
                          ? otherSfCost + s.qty_kg * sfPreview.pricePerKgRial
                          : s.semi_finished_cost_unit;
                      const oldFinal = calcSkuFinalCost(s);
                      const newFinal = (s.packaging_cost_unit + newSfCost) * OVERHEAD_FACTOR;
                      return (
                        <tr key={s.code}>
                          <td className="ltr-cell">{faDigits(s.code)}</td>
                          <td>{s.name || "—"}</td>
                          <td className="num">
                            {faDigits(fmtNum(s.qty_per_sku, 2))} {sfModal.unit || "واحد"} ({faDigits(fmtNum(s.qty_kg, 4))} ک‌گ)
                          </td>
                          <td className="num">
                            {faDigits(fmtPreviewMoney(s.semi_finished_cost_unit))} ←{" "}
                            <b style={{ color: "#5eead4" }}>{faDigits(fmtPreviewMoney(newSfCost))}</b>
                          </td>
                          <td className="num">
                            {faDigits(fmtPreviewMoney(oldFinal))} ←{" "}
                            <b className={newFinal > oldFinal ? "pnl-diff-up" : newFinal < oldFinal ? "pnl-diff-down" : ""}>
                              {faDigits(fmtPreviewMoney(newFinal))}
                            </b>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="pnl-modal-foot">
              <button type="button" className="pnl-act-btn" disabled={sfSaving} onClick={() => setSfModal(null)}>
                انصراف
              </button>
              <button type="button" className="pnl-act-btn accent" disabled={sfSaving} onClick={() => void submitSfPrice()}>
                {sfSaving ? "در حال ذخیره…" : "ثبت و تخصیص به همه کالاها"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* مودال تاریخچه تغییرات */}
      {historyOpen && (
        <div className="pnl-modal-backdrop" onClick={() => setHistoryOpen(false)}>
          <div className="pnl-modal wide" onClick={(e) => e.stopPropagation()}>
            <div className="pnl-modal-head">
              <h4>
                تاریخچه تغییرات بهای تمام شده
                {historyPartFilter ? ` — کد ${faDigits(historyPartFilter)}` : " (کل تغییرات)"}
              </h4>
              <button type="button" className="pnl-modal-close" onClick={() => setHistoryOpen(false)}>
                ×
              </button>
            </div>
            <div className="pnl-modal-body">
              {historyLoading ? (
                <div className="pnl-empty">در حال بارگذاری تاریخچه…</div>
              ) : historyItems.length === 0 ? (
                <div className="pnl-empty">هنوز تغییری ثبت نشده است.</div>
              ) : (
                <div className="pnl-table-wrap" style={{ maxHeight: 440 }}>
                  <table className="pnl-preview-table">
                    <thead>
                      <tr>
                        <th>تاریخ و ساعت</th>
                        <th>کاربر</th>
                        <th>نوع عملیات</th>
                        <th>بخش / کد</th>
                        <th className="num">دلار / نرخ</th>
                        <th className="num">قیمت قبلی (ریال)</th>
                        <th className="num">قیمت جدید (ریال)</th>
                        <th>توضیح</th>
                      </tr>
                    </thead>
                    <tbody>
                      {historyItems.map((h) => (
                        <tr key={h.id}>
                          <td>{faDigits(h.created_at_jalali || "—")}</td>
                          <td>{h.user_display || "سیستم"}</td>
                          <td>{actionLabel(h.action)}</td>
                          <td>
                            <small style={{ color: "#9fb4bd" }}>{scopeLabel(h.scope)}: </small>
                            <b>{faDigits(h.part_code)}</b>
                            {h.part_name ? <div style={{ fontSize: 11, color: "#9fb4bd" }}>{h.part_name}</div> : null}
                          </td>
                          <td className="num">
                            {h.usd_price != null ? `$${faDigits(h.usd_price)}` : ""}
                            {h.usd_rate_rial != null ? ` (${faDigits(fmtToman(h.usd_rate_rial))} ت)` : ""}
                            {h.usd_price == null && h.usd_rate_rial == null ? "—" : ""}
                          </td>
                          <td className="num">{h.old_price != null ? faDigits(fmtRial(h.old_price)) : "—"}</td>
                          <td className="num">
                            <b>{h.new_price != null ? faDigits(fmtRial(h.new_price)) : "—"}</b>
                          </td>
                          <td>{h.note || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
            <div className="pnl-modal-foot">
              {historyPartFilter && (
                <button type="button" className="pnl-act-btn" onClick={() => void openHistory()}>
                  نمایش همه تغییرات
                </button>
              )}
              <button type="button" className="pnl-act-btn accent" onClick={() => setHistoryOpen(false)}>
                بستن
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
