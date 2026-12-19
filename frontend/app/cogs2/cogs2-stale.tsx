"use client";
import { useEffect, useMemo, useRef, useState } from "react";

type Unit = "mrial" | "btoman";
type AlarmLevel = "critical" | "warning" | "ok" | "missing";
type ComponentStatus = "stale" | "fresh" | "missing";
type ComponentCategory = "packaging" | "semi_finished" | "other";
type InputUnit = "toman" | "rial";

type OverrideMeta = {
  id?: number;
  note?: string;
  updated_by?: string;
  effective_date_jalali?: string;
  usd_price?: number | null;
  usd_rate_rial?: number | null;
};

type BomComponent = {
  code: string;
  name: string;
  unit?: string;
  category: ComponentCategory;
  qty_per_unit: number;
  unit_price: number;
  system_unit_price: number;
  price_source: "rahkaran" | "manual" | "missing";
  override_meta?: OverrideMeta | null;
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
  packaging_cost_unit: number;
  semi_finished_cost_unit: number;
  other_cost_unit: number;
  packaging_components: number;
  semi_finished_components: number;
  unit_cost_m2: number;
  system_unit_cost_m2: number;
  price_source: "rahkaran" | "manual" | "manual_components";
  override_meta?: OverrideMeta | null;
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
  category?: ComponentCategory;
  unit_price: number;
  system_unit_price?: number;
  price_source?: "rahkaran" | "manual" | "missing";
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
  manual_overrides_count?: number;
};

type PeriodItem = { key: string; label: string; complete?: boolean; default?: boolean };

type UsdRateInfo = {
  usd_rate_rial: number | null;
  usd_rate_toman: number | null;
  saved_usd_rate_rial?: number | null;
  saved_usd_rate_toman?: number | null;
  live_usd_rate_rial?: number | null;
  live_usd_rate_toman?: number | null;
  live_date?: string;
  updated_at_jalali?: string;
};

type StaleResponse = {
  status: string;
  period?: { key: string; label: string };
  periods?: PeriodItem[];
  generated_at?: string;
  warnings?: string[];
  usd_rate?: UsdRateInfo;
  summary: StaleSummary;
  skus: StaleSku[];
  stale_materials: StaleMaterial[];
};

type PriceHistoryItem = {
  id: number;
  scope: "material" | "sku";
  part_code: string;
  part_name: string;
  action:
    | "set"
    | "allocate_semi_finished"
    | "batch_packaging"
    | "import_raw_materials_excel"
    | "reprice_usd_rate"
    | "set_usd_rate"
    | "reset";
  old_price: number | null;
  new_price: number | null;
  system_price: number | null;
  batch_id: string;
  source_sku: string;
  target_total_rial: number | null;
  note: string;
  user_display: string;
  created_at_jalali: string;
};

type PackagingSkuRef = {
  code: string;
  name: string;
  group: string;
  brands: string[];
  qty_per_unit: number;
};

type PackagingCatalogItem = {
  code: string;
  name: string;
  unit: string;
  unit_price: number;
  system_unit_price: number;
  price_source: "rahkaran" | "manual" | "missing";
  override_meta?: OverrideMeta | null;
  invoice_date_jalali: string;
  invoice_no: string;
  age_days: number | null;
  status: ComponentStatus;
  groups: string[];
  brands: string[];
  skus: PackagingSkuRef[];
};

type SimilarPackagingCandidate = {
  item: PackagingCatalogItem;
  score: number;
  reasons: string[];
};

type RawMaterialCatalogItem = PackagingCatalogItem & {
  divisor: number;
  usd_per_kg: number | null;
};

type ExcelPreviewMatchedRow = {
  row: number;
  part_code: string;
  part_name: string;
  unit: string;
  divisor: number;
  usd_per_kg: number;
  current_price_rial: number;
  system_price_rial: number;
  affected_sku_count: number;
  sample_skus: string[];
  note: string;
};

type ExcelPreviewIssueRow = {
  row: number;
  code: string;
  name?: string;
  raw_price?: string;
  usd_per_kg?: number;
  reason: string;
};

type ExcelPreviewResponse = {
  status: string;
  matched: ExcelPreviewMatchedRow[];
  unmatched: ExcelPreviewIssueRow[];
  invalid: ExcelPreviewIssueRow[];
  skipped_empty: number;
  total_rows: number;
};

type EditModalState = {
  scope: "material" | "sku";
  category?: ComponentCategory;
  code: string;
  name: string;
  currentPriceRial: number;
  systemPriceRial: number;
  isManual: boolean;
  existingNote: string;
  sourceSku?: string;
} | null;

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

const CATEGORY_LABELS: Record<ComponentCategory, string> = {
  semi_finished: "نیمه‌ساخته",
  packaging: "پکیجینگ",
  other: "سایر",
};

const ACTION_LABELS: Record<PriceHistoryItem["action"], string> = {
  set: "ثبت دستی",
  allocate_semi_finished: "تسهیم نیمه‌ساخته",
  batch_packaging: "بروزرسانی گروهی پکیجینگ",
  import_raw_materials_excel: "آپلود اکسل مواد اولیه (دلاری)",
  reprice_usd_rate: "بروزرسانی با نرخ دلار",
  set_usd_rate: "تغییر نرخ دلار",
  reset: "بازگشت به راهکاران",
};

const CHANGED_ROW_STYLE = {
  background: "rgba(16, 185, 129, 0.09)",
  boxShadow: "inset -3px 0 0 #10b981",
};

const CHANGED_BADGE_STYLE = {
  display: "inline-flex",
  alignItems: "center",
  gap: 4,
  padding: "1px 7px",
  borderRadius: 999,
  fontSize: 11,
  fontWeight: 600,
  background: "rgba(16, 185, 129, 0.18)",
  color: "#6ee7b7",
  border: "1px solid rgba(16, 185, 129, 0.45)",
  marginInlineStart: 6,
};

type PackagingSortKey =
  | "sku_desc"
  | "invoice_date_asc"
  | "invoice_date_desc"
  | "invoice_no_desc"
  | "invoice_no_asc"
  | "status_urgent";

function getPackagingAlarmLevel(item: PackagingCatalogItem, thresholdDays: number): AlarmLevel {
  if (item.status === "missing") return "missing";
  if (item.status === "stale") {
    if (item.age_days != null && item.age_days >= thresholdDays * 2) return "critical";
    return "warning";
  }
  return "ok";
}

function compareInvoiceNo(a: string, b: string, dir: 1 | -1): number {
  const sa = String(a || "").trim();
  const sb = String(b || "").trim();
  if (!sa && !sb) return 0;
  if (!sa) return 1;
  if (!sb) return -1;
  const na = /^\d+$/.test(sa) ? Number(sa) : NaN;
  const nb = /^\d+$/.test(sb) ? Number(sb) : NaN;
  if (isFinite(na) && isFinite(nb) && na !== nb) return (na - nb) * dir;
  return sa.localeCompare(sb) * dir;
}

function compareJalaliDate(a: string, b: string, dir: 1 | -1): number {
  const sa = String(a || "").trim();
  const sb = String(b || "").trim();
  if (!sa && !sb) return 0;
  if (!sa) return 1;
  if (!sb) return -1;
  return sa.localeCompare(sb) * dir;
}

function csvEscape(v: unknown): string {
  const s = String(v ?? "").replace(/"/g, '""');
  return /[",\n\r]/.test(s) ? `"${s}"` : s;
}

function parseNumericInput(raw: string): number {
  const english = raw
    .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .replace(/[,٬\s_]/g, "");
  return Number(english);
}

const PACKAGING_TYPE_KEYWORDS = [
  "جعبه",
  "کارتن",
  "لیبل",
  "برچسب",
  "تیوپ",
  "قوطی",
  "بطری",
  "شیشه",
  "درب",
  "پمپ",
  "والو",
  "شیرینگ",
  "سلفون",
  "بروشور",
  "کاتالوگ",
  "کیسه",
  "پلمپ",
  "فویل",
  "استند",
  "کاور",
  "ساشه",
  "اسپری",
  "اسلیو",
  "واشر",
  "سرنگ",
  "پوکه",
];

const PACKAGING_STOP_WORDS = new Set([
  "و",
  "در",
  "با",
  "برای",
  "از",
  "به",
  "یا",
  "نوع",
  "مدل",
  "سایز",
  "طرح",
  "رنگ",
  "سری",
  "کد",
  "جدید",
  "قدیمی",
  "اصلی",
  "چاپی",
  "چاپ",
  "خام",
  "میل",
  "میلی",
  "گرم",
  "گرمی",
  "سی",
  "لیتر",
  "ml",
  "gr",
  "g",
  "cc",
  "l",
]);

function normalizeFa(s: string): string {
  return String(s || "")
    .replace(/ي/g, "ی")
    .replace(/ك/g, "ک")
    .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .replace(/[\u200c\u200f\u200e_.,/\\()[\]{}:;+*"'`~!@#$%^&|<>?،؛]/g, " ")
    .toLowerCase()
    .replace(/\s+/g, " ")
    .trim();
}

function extractPackagingType(norm: string): string | null {
  for (const kw of PACKAGING_TYPE_KEYWORDS) {
    if (norm.includes(kw)) return kw;
  }
  return null;
}

function extractSizeNumbers(norm: string): Set<string> {
  const sizes = new Set<string>();
  const unitRe = /(\d{1,4})\s*(?:میل|میلی|گرم|گرمی|سی\s*سی|لیتر|ml|gr|g|cc|l)\b/g;
  let m: RegExpExecArray | null;
  while ((m = unitRe.exec(norm)) !== null) {
    sizes.add(m[1]);
  }
  // اعداد مستقل ۲ تا ۴ رقمی (بدون کد شیدهایی مثل 0-1 یا 3-0)
  const masked = norm.replace(/\b\d+\s*-\s*\d+\b/g, " ");
  const numRe = /\b(\d{2,4})\b/g;
  while ((m = numRe.exec(masked)) !== null) {
    sizes.add(m[1]);
  }
  return sizes;
}

function extractMeaningfulTokens(norm: string): Set<string> {
  const masked = norm.replace(/\b\d+\s*-\s*\d+\b/g, " ");
  const out = new Set<string>();
  for (const tok of masked.split(" ")) {
    if (!tok || tok.length <= 1) continue;
    if (PACKAGING_STOP_WORDS.has(tok)) continue;
    if (/^\d+$/.test(tok)) continue;
    out.add(tok);
  }
  return out;
}

function findSimilarPackaging(
  target: PackagingCatalogItem,
  catalog: PackagingCatalogItem[]
): SimilarPackagingCandidate[] {
  const tNorm = normalizeFa(target.name);
  const tType = extractPackagingType(tNorm);
  const tSizes = extractSizeNumbers(tNorm);
  const tTokens = extractMeaningfulTokens(tNorm);
  const tGroups = new Set(target.groups);
  const tBrands = new Set(target.brands);

  const results: SimilarPackagingCandidate[] = [];
  for (const cand of catalog) {
    if (cand.code === target.code) continue;

    const cNorm = normalizeFa(cand.name);
    const cType = extractPackagingType(cNorm);
    if (tType && cType && tType !== cType) continue;

    const cSizes = extractSizeNumbers(cNorm);
    if (tSizes.size > 0 && cSizes.size > 0) {
      let hasCommonSize = false;
      for (const sz of tSizes) {
        if (cSizes.has(sz)) {
          hasCommonSize = true;
          break;
        }
      }
      if (!hasCommonSize) continue;
    }

    const sameGroup = cand.groups.some((g) => tGroups.has(g));
    const sameBrand = cand.brands.some((b) => tBrands.has(b));
    const sameType = Boolean(tType && cType && tType === cType);

    const cTokens = extractMeaningfulTokens(cNorm);
    let commonTokens = 0;
    for (const tok of tTokens) {
      if (cTokens.has(tok)) commonTokens += 1;
    }
    const tokenOverlap =
      tTokens.size > 0 && cTokens.size > 0
        ? (2 * commonTokens) / (tTokens.size + cTokens.size)
        : 0;

    const similarPrice =
      target.unit_price > 0 &&
      cand.unit_price > 0 &&
      Math.abs(cand.unit_price - target.unit_price) / target.unit_price <= 0.15;

    const qualifies =
      (sameGroup && tokenOverlap >= 0.45) ||
      (sameGroup && sameBrand && sameType && (tokenOverlap >= 0.3 || similarPrice)) ||
      tokenOverlap >= 0.65;

    if (!qualifies) continue;

    const reasons: string[] = [];
    if (sameGroup) reasons.push("هم‌گروه");
    if (sameBrand) reasons.push("هم‌برند");
    if (tokenOverlap >= 0.4) reasons.push("نام مشابه");
    if (similarPrice) reasons.push("هم‌قیمت فعلی");

    const score =
      tokenOverlap * 100 +
      (sameGroup ? 25 : 0) +
      (sameBrand ? 20 : 0) +
      (sameType ? 15 : 0) +
      (similarPrice ? 15 : 0);

    results.push({ item: cand, score, reasons });
  }

  results.sort((a, b) => b.score - a.score || a.item.code.localeCompare(b.item.code));
  return results;
}

export default function Cogs2Stale({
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
  const [viewMode, setViewMode] = useState<"skus" | "packaging" | "raw_materials">("skus");
  const [alarmFilter, setAlarmFilter] = useState<"alarm" | "critical" | "changed" | "all">("alarm");
  const [packagingSourceFilter, setPackagingSourceFilter] = useState<
    "all" | "manual" | "critical" | "warning" | "rahkaran" | "missing"
  >("all");
  const [packagingSort, setPackagingSort] = useState<PackagingSortKey>("sku_desc");
  const [brandFilter, setBrandFilter] = useState<string>("all");
  const [groupFilter, setGroupFilter] = useState<string>("all");
  const [q, setQ] = useState("");
  const [openCode, setOpenCode] = useState<string | null>(null);
  const [data, setData] = useState<StaleResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string>("");
  const [reloadTrigger, setReloadTrigger] = useState<number>(0);
  const prevRefreshKeyRef = useRef<number>(refreshKey);

  // Edit Single Price Modal (+ Batch Similar Packaging)
  const [editModal, setEditModal] = useState<EditModalState>(null);
  const [editInput, setEditInput] = useState<string>("");
  const [editInputUnit, setEditInputUnit] = useState<InputUnit>("toman");
  const [editNote, setEditNote] = useState<string>("");
  const [editSaving, setEditSaving] = useState<boolean>(false);
  const [editError, setEditError] = useState<string>("");
  const [selectedSimilarCodes, setSelectedSimilarCodes] = useState<string[]>([]);
  const [similarSearch, setSimilarSearch] = useState<string>("");

  // USD Rate & Raw Material Excel Import
  const rawFileInputRef = useRef<HTMLInputElement | null>(null);
  const [usdRateTomanInput, setUsdRateTomanInput] = useState<string>("");
  const [usdSaving, setUsdSaving] = useState<boolean>(false);
  const [usdMsg, setUsdMsg] = useState<string>("");
  const [excelPreview, setExcelPreview] = useState<ExcelPreviewResponse | null>(null);
  const [excelUploading, setExcelUploading] = useState<boolean>(false);
  const [excelImporting, setExcelImporting] = useState<boolean>(false);
  const [excelError, setExcelError] = useState<string>("");
  const [excelNote, setExcelNote] = useState<string>("");
  const [excelSelectedCodes, setExcelSelectedCodes] = useState<string[]>([]);
  const [excelUsdTomanInput, setExcelUsdTomanInput] = useState<string>("");

  // Price History Modal
  const [historyOpen, setHistoryOpen] = useState<boolean>(false);
  const [historyFilterCode, setHistoryFilterCode] = useState<string>("");
  const [historyActionFilter, setHistoryActionFilter] = useState<string>("all");
  const [historyItems, setHistoryItems] = useState<PriceHistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState<boolean>(false);
  const [historyError, setHistoryError] = useState<string>("");

  useEffect(() => {
    let active = true;
    const forceSqlRefresh = refreshKey !== prevRefreshKeyRef.current && refreshKey > 0;
    prevRefreshKeyRef.current = refreshKey;

    setLoading(true);
    setError("");
    const params = new URLSearchParams({ days: String(days), profile: "cogs2" });
    if (period) params.set("period", period);
    if (forceSqlRefresh) params.set("refresh", "true");
    fetch(`/api/v1/finance/pnl/stale-cogs?${params}`)
      .then(async (r) => {
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || `خطای ${r.status}`);
        return j as StaleResponse;
      })
      .then((j) => {
        if (active) {
          setData(j);
          const initToman = j.usd_rate?.usd_rate_toman ?? j.usd_rate?.live_usd_rate_toman ?? null;
          if (initToman && initToman > 0) {
            setUsdRateTomanInput((cur) => (cur ? cur : String(Math.round(initToman))));
          }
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
  }, [period, days, refreshKey, reloadTrigger]);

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
      if (alarmFilter === "changed" && r.price_source !== "manual" && r.price_source !== "manual_components") {
        return false;
      }
      if (brandFilter !== "all" && !r.brands.includes(brandFilter)) return false;
      if (groupFilter !== "all" && r.group !== groupFilter) return false;
      if (s) {
        const hay = `${r.code} ${r.name} ${r.group} ${r.brands.join(" ")} ${r.oldest_invoice_jalali}`.toLowerCase();
        if (!hay.includes(s)) return false;
      }
      return true;
    });
  }, [data, alarmFilter, brandFilter, groupFilter, q]);

  const changedSkusCount = useMemo(
    () => (data ? data.skus.filter((r) => r.price_source === "manual" || r.price_source === "manual_components").length : 0),
    [data]
  );

  const packagingCatalog = useMemo<PackagingCatalogItem[]>(() => {
    if (!data) return [];
    const map = new Map<
      string,
      {
        code: string;
        name: string;
        unit: string;
        unit_price: number;
        system_unit_price: number;
        price_source: "rahkaran" | "manual" | "missing";
        override_meta?: OverrideMeta | null;
        invoice_date_jalali: string;
        invoice_no: string;
        age_days: number | null;
        status: ComponentStatus;
        groups: Set<string>;
        brands: Set<string>;
        skuMap: Map<string, PackagingSkuRef>;
      }
    >();

    for (const sku of data.skus) {
      for (const c of sku.components) {
        if (c.category !== "packaging") continue;
        let entry = map.get(c.code);
        if (!entry) {
          entry = {
            code: c.code,
            name: c.name || "",
            unit: c.unit || "",
            unit_price: c.unit_price,
            system_unit_price: c.system_unit_price,
            price_source: c.price_source,
            override_meta: c.override_meta || null,
            invoice_date_jalali: c.invoice_date_jalali || "",
            invoice_no: c.invoice_no || "",
            age_days: c.age_days,
            status: c.status,
            groups: new Set<string>(),
            brands: new Set<string>(),
            skuMap: new Map<string, PackagingSkuRef>(),
          };
          map.set(c.code, entry);
        } else {
          if (!entry.name && c.name) entry.name = c.name;
          if (!entry.unit && c.unit) entry.unit = c.unit;
          if (!entry.override_meta && c.override_meta) entry.override_meta = c.override_meta;
        }
        if (sku.group) entry.groups.add(sku.group);
        for (const b of sku.brands) {
          if (b) entry.brands.add(b);
        }
        if (!entry.skuMap.has(sku.code)) {
          entry.skuMap.set(sku.code, {
            code: sku.code,
            name: sku.name || "",
            group: sku.group || "",
            brands: sku.brands || [],
            qty_per_unit: c.qty_per_unit,
          });
        }
      }
    }

    const out: PackagingCatalogItem[] = [];
    for (const e of map.values()) {
      out.push({
        code: e.code,
        name: e.name,
        unit: e.unit,
        unit_price: e.unit_price,
        system_unit_price: e.system_unit_price,
        price_source: e.price_source,
        override_meta: e.override_meta,
        invoice_date_jalali: e.invoice_date_jalali,
        invoice_no: e.invoice_no,
        age_days: e.age_days,
        status: e.status,
        groups: Array.from(e.groups).sort(),
        brands: Array.from(e.brands).sort(),
        skus: Array.from(e.skuMap.values()).sort((a, b) => a.code.localeCompare(b.code)),
      });
    }
    out.sort((a, b) => b.skus.length - a.skus.length || a.code.localeCompare(b.code));
    return out;
  }, [data]);

  const packagingByCode = useMemo(() => {
    const m = new Map<string, PackagingCatalogItem>();
    for (const item of packagingCatalog) m.set(item.code, item);
    return m;
  }, [packagingCatalog]);

  const filteredPackaging = useMemo(() => {
    const s = q.trim().toLowerCase();
    const list = packagingCatalog.filter((item) => {
      if (brandFilter !== "all" && !item.brands.includes(brandFilter)) return false;
      if (groupFilter !== "all" && !item.groups.includes(groupFilter)) return false;
      if (packagingSourceFilter === "critical") {
        if (getPackagingAlarmLevel(item, days) !== "critical") return false;
      } else if (packagingSourceFilter === "warning") {
        if (getPackagingAlarmLevel(item, days) !== "warning") return false;
      } else if (packagingSourceFilter !== "all" && item.price_source !== packagingSourceFilter) {
        return false;
      }
      if (s) {
        const hay = `${item.code} ${item.name} ${item.invoice_no} ${item.invoice_date_jalali} ${item.groups.join(" ")} ${item.brands.join(" ")} ${item.skus.map((x) => `${x.code} ${x.name}`).join(" ")}`.toLowerCase();
        if (!hay.includes(s)) return false;
      }
      return true;
    });

    const urgencyRank: Record<AlarmLevel, number> = {
      critical: 0,
      warning: 1,
      missing: 2,
      ok: 3,
    };

    return [...list].sort((a, b) => {
      if (packagingSort === "invoice_date_asc") {
        return compareJalaliDate(a.invoice_date_jalali, b.invoice_date_jalali, 1) || a.code.localeCompare(b.code);
      }
      if (packagingSort === "invoice_date_desc") {
        return compareJalaliDate(a.invoice_date_jalali, b.invoice_date_jalali, -1) || a.code.localeCompare(b.code);
      }
      if (packagingSort === "invoice_no_desc") {
        return compareInvoiceNo(a.invoice_no, b.invoice_no, -1) || a.code.localeCompare(b.code);
      }
      if (packagingSort === "invoice_no_asc") {
        return compareInvoiceNo(a.invoice_no, b.invoice_no, 1) || a.code.localeCompare(b.code);
      }
      if (packagingSort === "status_urgent") {
        const ra = urgencyRank[getPackagingAlarmLevel(a, days)];
        const rb = urgencyRank[getPackagingAlarmLevel(b, days)];
        if (ra !== rb) return ra - rb;
        const ageDiff = (b.age_days ?? -1) - (a.age_days ?? -1);
        if (ageDiff !== 0) return ageDiff;
        return b.skus.length - a.skus.length || a.code.localeCompare(b.code);
      }
      return b.skus.length - a.skus.length || a.code.localeCompare(b.code);
    });
  }, [packagingCatalog, brandFilter, groupFilter, packagingSourceFilter, packagingSort, days, q]);

  const criticalPackagingCount = useMemo(
    () => packagingCatalog.filter((p) => getPackagingAlarmLevel(p, days) === "critical").length,
    [packagingCatalog, days]
  );

  const warningPackagingCount = useMemo(
    () => packagingCatalog.filter((p) => getPackagingAlarmLevel(p, days) === "warning").length,
    [packagingCatalog, days]
  );

  const rawMaterialsCatalog = useMemo<RawMaterialCatalogItem[]>(() => {
    if (!data) return [];
    const map = new Map<
      string,
      {
        code: string;
        name: string;
        unit: string;
        divisor: number;
        unit_price: number;
        system_unit_price: number;
        price_source: "rahkaran" | "manual" | "missing";
        override_meta?: OverrideMeta | null;
        usd_per_kg: number | null;
        invoice_date_jalali: string;
        invoice_no: string;
        age_days: number | null;
        status: ComponentStatus;
        groups: Set<string>;
        brands: Set<string>;
        skuMap: Map<string, PackagingSkuRef>;
      }
    >();

    for (const sku of data.skus) {
      for (const c of sku.components) {
        if (c.category !== "semi_finished") continue;
        let entry = map.get(c.code);
        if (!entry) {
          const unit = (c.unit || "").trim();
          const isGram = unit.includes("گرم") && !unit.includes("کیلو");
          const divisor = isGram ? 1000 : 1;
          const usdPerUnit = c.override_meta?.usd_price;
          const usdPerKg =
            usdPerUnit != null && isFinite(usdPerUnit)
              ? Math.round(usdPerUnit * divisor * 10000) / 10000
              : null;
          entry = {
            code: c.code,
            name: c.name || "",
            unit,
            divisor,
            unit_price: c.unit_price,
            system_unit_price: c.system_unit_price,
            price_source: c.price_source,
            override_meta: c.override_meta || null,
            usd_per_kg: usdPerKg,
            invoice_date_jalali: c.invoice_date_jalali || "",
            invoice_no: c.invoice_no || "",
            age_days: c.age_days,
            status: c.status,
            groups: new Set<string>(),
            brands: new Set<string>(),
            skuMap: new Map<string, PackagingSkuRef>(),
          };
          map.set(c.code, entry);
        } else {
          if (!entry.name && c.name) entry.name = c.name;
          if (!entry.unit && c.unit) entry.unit = c.unit;
          if (!entry.override_meta && c.override_meta) entry.override_meta = c.override_meta;
        }
        if (sku.group) entry.groups.add(sku.group);
        for (const b of sku.brands) {
          if (b) entry.brands.add(b);
        }
        if (!entry.skuMap.has(sku.code)) {
          entry.skuMap.set(sku.code, {
            code: sku.code,
            name: sku.name || "",
            group: sku.group || "",
            brands: sku.brands || [],
            qty_per_unit: c.qty_per_unit,
          });
        }
      }
    }

    const out: RawMaterialCatalogItem[] = [];
    for (const e of map.values()) {
      out.push({
        code: e.code,
        name: e.name,
        unit: e.unit,
        divisor: e.divisor,
        unit_price: e.unit_price,
        system_unit_price: e.system_unit_price,
        price_source: e.price_source,
        override_meta: e.override_meta,
        usd_per_kg: e.usd_per_kg,
        invoice_date_jalali: e.invoice_date_jalali,
        invoice_no: e.invoice_no,
        age_days: e.age_days,
        status: e.status,
        groups: Array.from(e.groups).sort(),
        brands: Array.from(e.brands).sort(),
        skus: Array.from(e.skuMap.values()).sort((a, b) => a.code.localeCompare(b.code)),
      });
    }
    out.sort((a, b) => b.skus.length - a.skus.length || a.code.localeCompare(b.code));
    return out;
  }, [data]);

  const filteredRawMaterials = useMemo(() => {
    const s = q.trim().toLowerCase();
    return rawMaterialsCatalog.filter((item) => {
      if (brandFilter !== "all" && !item.brands.includes(brandFilter)) return false;
      if (groupFilter !== "all" && !item.groups.includes(groupFilter)) return false;
      if (
        (packagingSourceFilter === "manual" ||
          packagingSourceFilter === "rahkaran" ||
          packagingSourceFilter === "missing") &&
        item.price_source !== packagingSourceFilter
      ) {
        return false;
      }
      if (s) {
        const hay = `${item.code} ${item.name} ${item.invoice_no} ${item.invoice_date_jalali} ${item.groups.join(" ")} ${item.brands.join(" ")} ${item.skus.map((x) => `${x.code} ${x.name}`).join(" ")}`.toLowerCase();
        if (!hay.includes(s)) return false;
      }
      return true;
    });
  }, [rawMaterialsCatalog, brandFilter, groupFilter, packagingSourceFilter, q]);

  const changedPackagingCount = useMemo(
    () => packagingCatalog.filter((p) => p.price_source === "manual").length,
    [packagingCatalog]
  );

  const changedRawCount = useMemo(
    () => rawMaterialsCatalog.filter((m) => m.price_source === "manual").length,
    [rawMaterialsCatalog]
  );

  const editPackagingTarget = useMemo(() => {
    if (!editModal || editModal.scope !== "material" || editModal.category !== "packaging") return null;
    return packagingByCode.get(editModal.code) || null;
  }, [editModal, packagingByCode]);

  const similarPackagingList = useMemo<SimilarPackagingCandidate[]>(() => {
    if (!editPackagingTarget) return [];
    return findSimilarPackaging(editPackagingTarget, packagingCatalog);
  }, [editPackagingTarget, packagingCatalog]);

  const similarSearchResults = useMemo<SimilarPackagingCandidate[]>(() => {
    if (!editModal || editModal.scope !== "material" || editModal.category !== "packaging") return [];
    const term = normalizeFa(similarSearch);
    if (!term) return similarPackagingList;
    const scoreByCode = new Map(similarPackagingList.map((x) => [x.item.code, x]));
    const out: SimilarPackagingCandidate[] = [];
    for (const item of packagingCatalog) {
      if (item.code === editModal.code) continue;
      const hay = normalizeFa(`${item.code} ${item.name} ${item.groups.join(" ")} ${item.brands.join(" ")}`);
      if (!hay.includes(term)) continue;
      const hit = scoreByCode.get(item.code);
      out.push(hit || { item, score: 0, reasons: [] });
    }
    return out.slice(0, 80);
  }, [editModal, similarSearch, similarPackagingList, packagingCatalog]);

  const totalAffectedSkuCount = useMemo(() => {
    if (!editModal || editModal.scope !== "material" || editModal.category !== "packaging") return 0;
    const skuSet = new Set<string>();
    const main = packagingByCode.get(editModal.code);
    if (main) main.skus.forEach((s) => skuSet.add(s.code));
    for (const code of selectedSimilarCodes) {
      const it = packagingByCode.get(code);
      if (it) it.skus.forEach((s) => skuSet.add(s.code));
    }
    return skuSet.size;
  }, [editModal, packagingByCode, selectedSimilarCodes]);

  const openEditModal = (cfg: NonNullable<EditModalState>) => {
    setEditModal(cfg);
    setEditInputUnit("toman");
    const initialToman = cfg.currentPriceRial > 0 ? Math.round((cfg.currentPriceRial / 10) * 100) / 100 : 0;
    setEditInput(initialToman > 0 ? String(initialToman) : "");
    setEditNote(cfg.existingNote || "");
    setEditError("");
    setSelectedSimilarCodes([]);
    setSimilarSearch("");
  };

  const handleEditUnitSwitch = (nextUnit: InputUnit) => {
    if (nextUnit === editInputUnit) return;
    const val = parseNumericInput(editInput);
    if (isFinite(val) && val > 0) {
      const converted = nextUnit === "rial" ? val * 10 : val / 10;
      setEditInput(String(Math.round(converted * 100) / 100));
    }
    setEditInputUnit(nextUnit);
  };

  const editPriceRial = useMemo(() => {
    const val = parseNumericInput(editInput);
    if (!isFinite(val) || val <= 0) return 0;
    return editInputUnit === "toman" ? val * 10 : val;
  }, [editInput, editInputUnit]);

  const saveEditModal = async () => {
    if (!editModal) return;
    if (editPriceRial <= 0) {
      setEditError("لطفاً مبلغ معتبر بزرگ‌تر از صفر وارد کنید.");
      return;
    }
    setEditSaving(true);
    setEditError("");
    try {
      const isBatch = editModal.scope === "material" && selectedSimilarCodes.length > 0;
      const res = isBatch
        ? await fetch("/api/v1/finance/cogs/overrides/batch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              items: [
                {
                  part_code: editModal.code,
                  part_name: editModal.name,
                  system_price: editModal.systemPriceRial,
                  old_price: editModal.currentPriceRial,
                },
                ...selectedSimilarCodes
                  .filter((code) => code !== editModal.code)
                  .map((code) => {
                    const it = packagingByCode.get(code);
                    return {
                      part_code: code,
                      part_name: it?.name || "",
                      system_price: it?.system_unit_price ?? null,
                      old_price: it?.unit_price ?? null,
                    };
                  }),
              ],
              price_rial: editPriceRial,
              note: editNote,
              source_sku: editModal.sourceSku || null,
              profile: "cogs2",
            }),
          })
        : await fetch("/api/v1/finance/cogs/overrides", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              scope: editModal.scope,
              part_code: editModal.code,
              part_name: editModal.name,
              price_rial: editPriceRial,
              system_price: editModal.systemPriceRial,
              old_price: editModal.currentPriceRial,
              note: editNote,
              source_sku: editModal.sourceSku || null,
              profile: "cogs2",
            }),
          });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      setEditModal(null);
      setSelectedSimilarCodes([]);
      setSimilarSearch("");
      setReloadTrigger((n) => n + 1);
    } catch (e) {
      setEditError(e instanceof Error ? e.message : "خطا در ذخیره قیمت");
    } finally {
      setEditSaving(false);
    }
  };

  const resetOverride = async (scope: "material" | "sku", code: string, systemPriceRial?: number) => {
    setError("");
    try {
      const params = new URLSearchParams({ profile: "cogs2" });
      if (systemPriceRial != null) params.set("system_price", String(systemPriceRial));
      const res = await fetch(
        `/api/v1/finance/cogs/overrides/${scope}/${encodeURIComponent(code)}?${params}`,
        { method: "DELETE" }
      );
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      setEditModal(null);
      setReloadTrigger((n) => n + 1);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "خطا در بازگردانی قیمت";
      if (editModal) setEditError(msg);
      else setError(msg);
    }
  };

  const saveUsdRate = async () => {
    const toman = parseNumericInput(usdRateTomanInput);
    if (!isFinite(toman) || toman <= 0) {
      setError("لطفاً نرخ دلار (به تومان) را معتبر و بزرگ‌تر از صفر وارد کنید.");
      return;
    }
    setUsdSaving(true);
    setUsdMsg("");
    setError("");
    try {
      const res = await fetch("/api/v1/finance/cogs/usd-rate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          usd_rate_rial: toman * 10,
          apply_to_usd_overrides: true,
          note: `ثبت نرخ دلار ${Math.round(toman).toLocaleString("en-US")} تومان`,
          profile: "cogs2",
        }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      const cnt = Number(j.recalculated_count || 0);
      setUsdMsg(`نرخ دلار ذخیره شد${cnt > 0 ? ` و ${faDigits(cnt)} ماده اولیه دلاری بازمحاسبه شد.` : "."}`);
      setReloadTrigger((n) => n + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "خطا در ذخیره نرخ دلار");
    } finally {
      setUsdSaving(false);
    }
  };

  const downloadRawExcelTemplate = () => {
    const params = new URLSearchParams({ profile: "cogs2" });
    if (period) params.set("period", period);
    const a = document.createElement("a");
    a.href = `/api/v1/finance/cogs/raw-materials/excel-template?${params}`;
    a.download = "raw-materials-usd-template.xlsx";
    a.click();
  };

  const handleRawExcelUpload = async (file: File | null) => {
    if (!file) return;
    setExcelUploading(true);
    setExcelError("");
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      const params = new URLSearchParams({ profile: "cogs2" });
      if (period) params.set("period", period);
      const res = await fetch(`/api/v1/finance/cogs/raw-materials/excel-preview?${params}`, {
        method: "POST",
        body: form,
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      const preview = j as ExcelPreviewResponse;
      setExcelPreview(preview);
      setExcelSelectedCodes(preview.matched.map((r) => r.part_code));
      const fallbackToman =
        parseNumericInput(usdRateTomanInput) > 0
          ? parseNumericInput(usdRateTomanInput)
          : data?.usd_rate?.usd_rate_toman ?? data?.usd_rate?.live_usd_rate_toman ?? 0;
      setExcelUsdTomanInput(fallbackToman > 0 ? String(Math.round(fallbackToman)) : "");
      setExcelNote(`آپلود اکسل مواد اولیه (${file.name})`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "خطا در خواندن فایل اکسل");
    } finally {
      setExcelUploading(false);
      if (rawFileInputRef.current) rawFileInputRef.current.value = "";
    }
  };

  const excelUsdRateRial = useMemo(() => {
    const val = parseNumericInput(excelUsdTomanInput);
    if (!isFinite(val) || val <= 0) return 0;
    return val * 10;
  }, [excelUsdTomanInput]);

  const saveRawExcelImport = async () => {
    if (!excelPreview) return;
    if (excelUsdRateRial <= 0) {
      setExcelError("لطفاً نرخ دلار (تومان) معتبر وارد کنید.");
      return;
    }
    const chosen = excelPreview.matched.filter((r) => excelSelectedCodes.includes(r.part_code));
    if (chosen.length === 0) {
      setExcelError("حداقل یک ماده اولیه را انتخاب کنید.");
      return;
    }
    setExcelImporting(true);
    setExcelError("");
    try {
      const res = await fetch("/api/v1/finance/cogs/raw-materials/excel-import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items: chosen.map((r) => ({
            part_code: r.part_code,
            part_name: r.part_name,
            unit: r.unit,
            usd_per_kg: r.usd_per_kg,
            system_price: r.system_price_rial,
            old_price: r.current_price_rial,
            note: r.note || "",
          })),
          usd_rate_rial: excelUsdRateRial,
          note: excelNote,
          save_usd_rate: true,
          profile: "cogs2",
        }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      setUsdRateTomanInput(String(Math.round(excelUsdRateRial / 10)));
      setUsdMsg(`${faDigits(j.updated_count || chosen.length)} ماده اولیه با موفقیت بروزرسانی شد.`);
      setExcelPreview(null);
      setExcelSelectedCodes([]);
      setReloadTrigger((n) => n + 1);
    } catch (e) {
      setExcelError(e instanceof Error ? e.message : "خطا در ثبت گروهی مواد اولیه");
    } finally {
      setExcelImporting(false);
    }
  };

  const loadHistory = async (filterCode: string, actionFilter: string) => {
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const params = new URLSearchParams({ limit: "250", profile: "cogs2" });
      if (filterCode.trim()) params.set("part_code", filterCode.trim());
      if (actionFilter !== "all") params.set("action", actionFilter);
      const res = await fetch(`/api/v1/finance/cogs/price-history?${params}`);
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      setHistoryItems(j.items || []);
    } catch (e) {
      setHistoryError(e instanceof Error ? e.message : "خطا در خواندن تاریخچه قیمت‌ها");
    } finally {
      setHistoryLoading(false);
    }
  };

  const openHistoryModal = (partCode = "") => {
    setHistoryFilterCode(partCode);
    setHistoryActionFilter("all");
    setHistoryOpen(true);
    void loadHistory(partCode, "all");
  };

  const exportCsv = () => {
    if (!data) return;
    let lines: string[][] = [];
    let filename = `stale-cogs-${days}d.csv`;
    if (viewMode === "skus") {
      lines = [
        [
          "وضعیت آلارم",
          "منبع قیمت",
          "کد کالا (SKU)",
          "نام کالا",
          "گروه کالا",
          "برندها",
          "کانال‌ها",
          "مجموع پکیجینگ (ریال)",
          "مجموع نیمه‌ساخته (ریال)",
          "بهای تمام شده (ریال)",
        ],
        ...filteredSkus.map((r) => [
          ALARM_LABELS[r.alarm_level],
          r.price_source === "manual" ? "دستی (SKU)" : r.price_source === "manual_components" ? "اجزای دستی" : "راهکاران",
          r.code,
          r.name,
          r.group,
          r.brands.join("، "),
          r.channels.join("، "),
          String(Math.round(r.packaging_cost_unit)),
          String(Math.round(r.semi_finished_cost_unit)),
          String(Math.round((r.packaging_cost_unit + r.semi_finished_cost_unit) * 1.3)),
        ]),
      ];
      filename = `stale-cogs-skus-${data.period?.key || "all"}-${days}d.csv`;
    } else if (viewMode === "packaging") {
      lines = [
        [
          "وضعیت",
          "کد راهکاران",
          "نام قلم پکیجینگ",
          "واحد",
          "قیمت واحد (ریال)",
          "قیمت راهکاران (ریال)",
          "منبع قیمت",
          "شماره فاکتور",
          "تاریخ فاکتور",
          "سن فاکتور (روز)",
          "تعداد SKU مصرف‌کننده",
          "گروه‌ها",
          "برندها",
          "کالاهای مصرف‌کننده",
        ],
        ...filteredPackaging.map((p) => [
          ALARM_LABELS[getPackagingAlarmLevel(p, days)],
          p.code,
          p.name,
          p.unit,
          String(Math.round(p.unit_price)),
          String(Math.round(p.system_unit_price)),
          p.price_source === "manual" ? "دستی" : p.price_source === "rahkaran" ? "راهکاران" : "بدون فاکتور",
          p.invoice_no,
          p.invoice_date_jalali,
          p.age_days != null ? String(p.age_days) : "",
          String(p.skus.length),
          p.groups.join("، "),
          p.brands.join("، "),
          p.skus.map((x) => `${x.code} (${x.name})`).join(" | "),
        ]),
      ];
      filename = `cogs2-packaging-${data.period?.key || "all"}.csv`;
    } else if (viewMode === "raw_materials") {
      lines = [
        [
          "کد راهکاران",
          "نام ماده اولیه",
          "قیمت هر کیلوگرم (دلار)",
          "قیمت راهکاران (ریال)",
          "منبع قیمت",
          "تعداد SKU مصرف‌کننده",
          "کالاهای مصرف‌کننده",
        ],
        ...filteredRawMaterials.map((m) => [
          m.code,
          m.name,
          m.usd_per_kg != null ? String(m.usd_per_kg) : "",
          String(m.system_unit_price),
          m.price_source === "manual" ? "دستی/اکسل" : m.price_source === "rahkaran" ? "راهکاران" : "بدون فاکتور",
          String(m.skus.length),
          m.skus.map((x) => `${x.code} (${x.name})`).join(" | "),
        ]),
      ];
      filename = `cogs2-raw-materials-${data.period?.key || "all"}.csv`;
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
          <span>
            قلم قدیمی · {faDigits(nf0.format(s.manual_overrides_count || 0))} قیمت دستی فعال در تب COGS
          </span>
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
            روی هر ردیف SKU کلیک کنید تا مجموع پکیجینگ، مجموع نیمه‌ساخته، اجزای روش ساخت (BOM) و ویرایش دستی قیمت‌ها نمایش داده شود.
          </small>
        </header>

        <div
          className="pnl-preview-box"
          style={{
            display: "flex",
            flexDirection: "row",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 10,
            marginBottom: 12,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <b style={{ fontSize: 13 }}>نرخ دلار مبنا (تومان):</b>
            <input
              type="text"
              inputMode="numeric"
              className="pnl-alarm-search"
              style={{ marginRight: 0, width: 150, direction: "ltr", textAlign: "left" }}
              value={usdRateTomanInput}
              onChange={(e) => setUsdRateTomanInput(e.target.value)}
              placeholder="مثلاً 105000"
              aria-label="نرخ دلار به تومان"
            />
            <button
              type="button"
              className="pnl-act-btn accent"
              style={{ height: 32, padding: "0 12px" }}
              disabled={usdSaving}
              onClick={() => void saveUsdRate()}
            >
              {usdSaving ? "در حال بروزرسانی…" : "ذخیره نرخ دلار و بازمحاسبه مواد دلاری"}
            </button>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", fontSize: 12 }}>
            {data.usd_rate?.saved_usd_rate_toman && (
              <span className="muted">
                نرخ ذخیره‌شده: <b>{faDigits(nf0.format(data.usd_rate.saved_usd_rate_toman))} ت</b>
              </span>
            )}
            {data.usd_rate?.live_usd_rate_toman && (
              <span className="muted">
                نرخ لحظه‌ای TGJU: <b>{faDigits(nf0.format(data.usd_rate.live_usd_rate_toman))} ت</b>
                <button
                  type="button"
                  className="pnl-refresh"
                  style={{ height: 24, padding: "0 8px", fontSize: 11, marginInlineStart: 6 }}
                  onClick={() => setUsdRateTomanInput(String(Math.round(data.usd_rate!.live_usd_rate_toman!)))}
                >
                  استفاده
                </button>
              </span>
            )}
            {usdMsg && <span style={{ color: "#4ade80" }}>{usdMsg}</span>}
          </div>
        </div>

        <div className="pnl-alarm-bar">
          <div className="pnl-seg" role="tablist" aria-label="نمای بررسی">
            <button type="button" className={viewMode === "skus" ? "on" : ""} onClick={() => setViewMode("skus")}>
              بر حسب SKU ({faDigits(nf0.format(filteredSkus.length))})
            </button>
            <button type="button" className={viewMode === "packaging" ? "on" : ""} onClick={() => setViewMode("packaging")}>
              اقلام پکیجینگ ({faDigits(nf0.format(filteredPackaging.length))})
            </button>
            <button
              type="button"
              className={viewMode === "raw_materials" ? "on" : ""}
              onClick={() => setViewMode("raw_materials")}
            >
              مواد اولیه ({faDigits(nf0.format(filteredRawMaterials.length))})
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
            <select
              className="pnl-period"
              aria-label="وضعیت آلارم"
              value={alarmFilter}
              onChange={(e) => setAlarmFilter(e.target.value as "alarm" | "critical" | "changed" | "all")}
            >
              <option value="alarm">فقط دارای آلارم ({faDigits(s.alarm_skus)})</option>
              <option value="critical">فقط بحرانی ≥۵۰٪ ({faDigits(s.critical_skus)})</option>
              <option value="changed">فقط تغییر داده‌شده‌ها ({faDigits(changedSkusCount)})</option>
              <option value="all">همه کالاهای فعال ({faDigits(s.total_skus)})</option>
            </select>
          )}

          {(viewMode === "packaging" || viewMode === "raw_materials") && (
            <select
              className="pnl-period"
              aria-label="منبع قیمت"
              value={packagingSourceFilter}
              onChange={(e) =>
                setPackagingSourceFilter(
                  e.target.value as "all" | "manual" | "critical" | "warning" | "rahkaran" | "missing"
                )
              }
            >
              <option value="all">همه منابع قیمت</option>
              <option value="manual">
                فقط تغییر داده‌شده‌ها ({faDigits(viewMode === "packaging" ? changedPackagingCount : changedRawCount)})
              </option>
              {viewMode === "packaging" && (
                <>
                  <option value="critical">
                    فقط بحرانی / نیاز فوری ({faDigits(criticalPackagingCount)})
                  </option>
                  <option value="warning">
                    فقط نیاز به بازبینی ({faDigits(warningPackagingCount)})
                  </option>
                </>
              )}
              <option value="rahkaran">فقط قیمت راهکاران</option>
              <option value="missing">بدون فاکتور خرید</option>
            </select>
          )}

          {viewMode === "packaging" && (
            <select
              className="pnl-period"
              aria-label="مرتب‌سازی پکیجینگ"
              value={packagingSort}
              onChange={(e) => setPackagingSort(e.target.value as PackagingSortKey)}
            >
              <option value="sku_desc">مرتب‌سازی: بیشترین SKU</option>
              <option value="invoice_date_asc">مرتب‌سازی: تاریخ فاکتور (قدیمی‌ترین اول)</option>
              <option value="invoice_date_desc">مرتب‌سازی: تاریخ فاکتور (جدیدترین اول)</option>
              <option value="invoice_no_desc">مرتب‌سازی: شماره فاکتور (نزولی)</option>
              <option value="invoice_no_asc">مرتب‌سازی: شماره فاکتور (صعودی)</option>
              <option value="status_urgent">مرتب‌سازی: اولویت فوری / قدیمی</option>
            </select>
          )}

          {(viewMode === "skus" || viewMode === "packaging" || viewMode === "raw_materials") && (
            <>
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

          {viewMode === "raw_materials" && (
            <>
              <input
                ref={rawFileInputRef}
                type="file"
                accept=".xlsx,.xlsm"
                style={{ display: "none" }}
                onChange={(e) => void handleRawExcelUpload(e.target.files?.[0] || null)}
              />
              <button type="button" className="pnl-refresh" onClick={downloadRawExcelTemplate}>
                📥 دانلود قالب اکسل
              </button>
              <button
                type="button"
                className="pnl-act-btn accent"
                style={{ height: 34, padding: "0 12px" }}
                disabled={excelUploading}
                onClick={() => rawFileInputRef.current?.click()}
              >
                {excelUploading ? "در حال بررسی اکسل…" : "📤 آپلود اکسل دلاری (کیلویی)"}
              </button>
            </>
          )}

          <input
            className="pnl-alarm-search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="جستجوی کد، نام کالا یا تاریخ…"
            aria-label="جستجو"
          />

          <button type="button" className="pnl-refresh" onClick={() => openHistoryModal("")}>
            🕒 تاریخچه قیمت‌ها
          </button>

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
                    <th className="num">مجموع پکیجینگ (ریال)</th>
                    <th className="num">مجموع نیمه‌ساخته (ریال)</th>
                    <th className="num">بهای تمام شده (ریال)</th>
                    <th>عملیات</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredSkus.slice(0, 300).map((r) => {
                    const isOpen = openCode === r.code;
                    const isChanged = r.price_source === "manual" || r.price_source === "manual_components";
                    const changedCompCount = r.components.filter((c) => c.price_source === "manual").length;
                    const computedCostRial = (r.packaging_cost_unit + r.semi_finished_cost_unit) * 1.3;
                    const sysPriceHint =
                      r.price_source === "manual"
                        ? `قیمت اصلی راهکاران: ${faDigits(nf0.format(r.system_unit_cost_m2))} ریال${r.override_meta?.note ? ` · ${r.override_meta.note}` : ""}`
                        : "";
                    return [
                      <tr
                        key={r.code}
                        className={`pnl-stale-row${isOpen ? " open" : ""}`}
                        style={isChanged ? CHANGED_ROW_STYLE : undefined}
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
                        <td className="wrap-cell">
                          {r.name || "—"}
                          {r.price_source === "manual" && (
                            <span style={CHANGED_BADGE_STYLE} title={sysPriceHint}>
                              ✓ تغییر داده‌شده
                            </span>
                          )}
                          {r.price_source === "manual_components" && (
                            <span style={CHANGED_BADGE_STYLE}>
                              ✓ {faDigits(changedCompCount)} جزء تغییریافته
                            </span>
                          )}
                        </td>
                        <td>{r.group}</td>
                        <td>{r.brands.join("، ")}</td>
                        <td className="num" title={`${faDigits(nf0.format(r.packaging_cost_unit / 10))} تومان`}>
                          {faDigits(nf0.format(r.packaging_cost_unit))}
                        </td>
                        <td className="num" title={`${faDigits(nf0.format(r.semi_finished_cost_unit / 10))} تومان`}>
                          {faDigits(nf0.format(r.semi_finished_cost_unit))}
                        </td>
                        <td className="num" title={`${faDigits(nf0.format(computedCostRial / 10))} تومان`}>
                          {faDigits(nf0.format(computedCostRial))}
                        </td>
                        <td onClick={(e) => e.stopPropagation()}>
                          <span className="pnl-actions-cell">
                            <button
                              type="button"
                              className="pnl-act-btn"
                              title="ویرایش دستی بهای واحد SKU"
                              onClick={() =>
                                openEditModal({
                                  scope: "sku",
                                  code: r.code,
                                  name: r.name,
                                  currentPriceRial: r.unit_cost_m2,
                                  systemPriceRial: r.system_unit_cost_m2,
                                  isManual: r.price_source === "manual",
                                  existingNote: r.override_meta?.note || "",
                                })
                              }
                            >
                              ✎
                            </button>
                            {r.price_source === "manual" && (
                              <button
                                type="button"
                                className="pnl-act-btn danger"
                                title="حذف قیمت دستی و بازگشت به راهکاران"
                                onClick={() => void resetOverride("sku", r.code, r.system_unit_cost_m2)}
                              >
                                ↺
                              </button>
                            )}
                            <button
                              type="button"
                              className="pnl-act-btn"
                              title="تاریخچه تغییرات قیمت"
                              onClick={() => openHistoryModal(r.code)}
                            >
                              🕒
                            </button>
                          </span>
                        </td>
                      </tr>,
                      isOpen ? (
                        <tr key={`${r.code}-kids`} className="pnl-stale-kids">
                          <td />
                          <td colSpan={9}>
                            <div className="pnl-stale-subhead">
                              <div>
                                <b>اجزای تشکیل‌دهنده بهای مواد «{r.name || r.code}»</b>
                                <span style={{ marginInlineStart: 10 }}>کانال‌ها: {r.channels.join("، ")}</span>
                              </div>
                              <div className="pnl-stale-chips">
                                <span className="pnl-stale-chip pack">
                                  مجموع پکیجینگ ({faDigits(r.packaging_components)}):
                                  <b>{faDigits(nf0.format(r.packaging_cost_unit))} ریال</b>
                                  <small>({faDigits(nf0.format(r.packaging_cost_unit / 10))} تومان)</small>
                                </span>
                                <span className="pnl-stale-chip semi">
                                  مجموع نیمه‌ساخته ({faDigits(r.semi_finished_components)}):
                                  <b>{faDigits(nf0.format(r.semi_finished_cost_unit))} ریال</b>
                                  <small>({faDigits(nf0.format(r.semi_finished_cost_unit / 10))} تومان)</small>
                                </span>
                                <span className="pnl-stale-chip">
                                  جمع بهای مواد:
                                  <b>{faDigits(nf0.format(r.material_cost_unit))} ریال</b>
                                </span>
                              </div>
                            </div>
                            <table>
                              <thead>
                                <tr>
                                  <th>وضعیت</th>
                                  <th>دسته</th>
                                  <th>کد قلم خریدنی</th>
                                  <th>نام ماده اولیه / قلم</th>
                                  <th className="num">مقدار/وزن مصرفی در واحد</th>
                                  <th className="num">قیمت واحد (ریال)</th>
                                  <th className="num">سهم از بهای مواد</th>
                                  <th>شماره فاکتور</th>
                                  <th>تاریخ فاکتور</th>
                                  <th className="num">سن (روز)</th>
                                  <th>عملیات</th>
                                </tr>
                              </thead>
                              <tbody>
                                {r.components.map((c) => {
                                  const compHint =
                                    c.price_source === "manual"
                                      ? `قیمت اصلی راهکاران: ${faDigits(nf0.format(c.system_unit_price))} ریال${c.override_meta?.note ? ` · ${c.override_meta.note}` : ""}`
                                      : "";
                                  return (
                                    <tr key={c.code} style={c.price_source === "manual" ? CHANGED_ROW_STYLE : undefined}>
                                      <td>
                                        <span className={`pnl-alarm-badge ${c.status === "stale" ? "critical" : c.status}`}>
                                          {COMP_STATUS_LABELS[c.status]}
                                        </span>
                                      </td>
                                      <td>
                                        <span className={`pnl-cat-badge ${c.category}`}>
                                          {CATEGORY_LABELS[c.category]}
                                        </span>
                                      </td>
                                      <td className="ltr-cell">{c.code}</td>
                                      <td className="wrap-cell">
                                        {c.name || "—"}
                                        {c.price_source === "manual" && (
                                          <span style={CHANGED_BADGE_STYLE} title={compHint}>
                                            ✓ تغییر داده‌شده
                                          </span>
                                        )}
                                      </td>
                                      <td className="num">
                                        {faDigits(c.qty_per_unit)}
                                        {c.unit ? ` ${c.unit}` : ""}
                                      </td>
                                      <td className="num" title={compHint || undefined}>
                                        {faDigits(nf0.format(c.unit_price))}
                                      </td>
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
                                      <td>
                                        <span className="pnl-actions-cell">
                                          <button
                                            type="button"
                                            className="pnl-act-btn"
                                            title="ویرایش دستی قیمت ماده اولیه"
                                            onClick={() =>
                                              openEditModal({
                                                scope: "material",
                                                category: c.category,
                                                code: c.code,
                                                name: c.name,
                                                currentPriceRial: c.unit_price,
                                                systemPriceRial: c.system_unit_price,
                                                isManual: c.price_source === "manual",
                                                existingNote: c.override_meta?.note || "",
                                                sourceSku: r.code,
                                              })
                                            }
                                          >
                                            ✎
                                          </button>
                                          {c.price_source === "manual" && (
                                            <button
                                              type="button"
                                              className="pnl-act-btn danger"
                                              title="بازگشت به قیمت راهکاران"
                                              onClick={() => void resetOverride("material", c.code, c.system_unit_price)}
                                            >
                                              ↺
                                            </button>
                                          )}
                                          <button
                                            type="button"
                                            className="pnl-act-btn"
                                            title="تاریخچه قیمت این قلم"
                                            onClick={() => openHistoryModal(c.code)}
                                          >
                                            🕒
                                          </button>
                                        </span>
                                      </td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </td>
                        </tr>
                      ) : null,
                    ];
                  })}
                  {filteredSkus.length === 0 && (
                    <tr>
                      <td colSpan={10} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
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
        ) : viewMode === "packaging" ? (
          <div className="pnl-pivot">
            <div className="pnl-pivot-wrap pnl-stale-wrap">
              <table>
                <thead>
                  <tr>
                    <th>وضعیت</th>
                    <th>کد راهکاران</th>
                    <th>نام قلم پکیجینگ</th>
                    <th>واحد</th>
                    <th className="num">قیمت واحد (ریال)</th>
                    <th className="num">قیمت راهکاران (ریال)</th>
                    <th
                      style={{ cursor: "pointer", userSelect: "none" }}
                      title="کلیک برای مرتب‌سازی بر اساس شماره فاکتور"
                      onClick={() =>
                        setPackagingSort((cur) => (cur === "invoice_no_desc" ? "invoice_no_asc" : "invoice_no_desc"))
                      }
                    >
                      شماره فاکتور{packagingSort === "invoice_no_desc" ? " ▼" : packagingSort === "invoice_no_asc" ? " ▲" : ""}
                    </th>
                    <th
                      style={{ cursor: "pointer", userSelect: "none" }}
                      title="کلیک برای مرتب‌سازی بر اساس تاریخ فاکتور"
                      onClick={() =>
                        setPackagingSort((cur) =>
                          cur === "invoice_date_asc" ? "invoice_date_desc" : "invoice_date_asc"
                        )
                      }
                    >
                      تاریخ فاکتور{packagingSort === "invoice_date_asc" ? " ▲" : packagingSort === "invoice_date_desc" ? " ▼" : ""}
                    </th>
                    <th className="num">تعداد SKU</th>
                    <th>کالاهای مصرف‌کننده</th>
                    <th>عملیات</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredPackaging.slice(0, 300).map((p) => {
                    const lvl = getPackagingAlarmLevel(p, days);
                    const packHint =
                      p.price_source === "manual"
                        ? `قیمت اصلی راهکاران: ${faDigits(nf0.format(p.system_unit_price))} ریال${p.override_meta?.note ? ` · ${p.override_meta.note}` : ""}`
                        : "";
                    return (
                      <tr key={p.code} style={p.price_source === "manual" ? CHANGED_ROW_STYLE : undefined}>
                        <td>
                          <span
                            className={`pnl-alarm-badge ${lvl}`}
                            title={p.age_days != null ? `سن فاکتور: ${faDigits(nf0.format(p.age_days))} روز` : undefined}
                          >
                            {ALARM_LABELS[lvl]}
                          </span>
                        </td>
                        <td className="ltr-cell">{p.code}</td>
                        <td className="wrap-cell">
                          {p.name || "—"}
                          {p.price_source === "manual" && (
                            <span style={CHANGED_BADGE_STYLE} title={packHint}>
                              ✓ تغییر داده‌شده
                            </span>
                          )}
                          {p.price_source === "manual" && p.override_meta?.effective_date_jalali && (
                            <small className="muted" style={{ display: "block", fontSize: 10.5 }}>
                              تاریخ تغییر: {faDigits(p.override_meta.effective_date_jalali)}
                            </small>
                          )}
                        </td>
                        <td>{p.unit || "—"}</td>
                        <td className="num" title={`${faDigits(nf0.format(p.unit_price / 10))} تومان`}>
                          {faDigits(nf0.format(p.unit_price))}
                        </td>
                        <td className="num" title={`${faDigits(nf0.format(p.system_unit_price / 10))} تومان`}>
                          {faDigits(nf0.format(p.system_unit_price))}
                        </td>
                        <td className="ltr-cell">{faDigits(p.invoice_no || "—")}</td>
                        <td className="ltr-cell">{faDigits(p.invoice_date_jalali || "—")}</td>
                        <td className="num">{faDigits(nf0.format(p.skus.length))}</td>
                        <td className="wrap-cell" title={p.skus.map((x) => `${x.code} - ${x.name}`).join("\n")}>
                          {p.skus
                            .slice(0, 3)
                            .map((x) => x.name || x.code)
                            .join("، ")}
                          {p.skus.length > 3 && (
                            <small className="muted"> و {faDigits(nf0.format(p.skus.length - 3))} کالای دیگر</small>
                          )}
                        </td>
                        <td>
                          <span className="pnl-actions-cell">
                            <button
                              type="button"
                              className="pnl-act-btn"
                              title="ویرایش قیمت و اعمال روی اقلام پکیجینگ مشابه"
                              onClick={() =>
                                openEditModal({
                                  scope: "material",
                                  category: "packaging",
                                  code: p.code,
                                  name: p.name,
                                  currentPriceRial: p.unit_price,
                                  systemPriceRial: p.system_unit_price,
                                  isManual: p.price_source === "manual",
                                  existingNote: p.override_meta?.note || "",
                                })
                              }
                            >
                              ✎
                            </button>
                            {p.price_source === "manual" && (
                              <button
                                type="button"
                                className="pnl-act-btn danger"
                                title="بازگشت به قیمت راهکاران"
                                onClick={() => void resetOverride("material", p.code, p.system_unit_price)}
                              >
                                ↺
                              </button>
                            )}
                            <button
                              type="button"
                              className="pnl-act-btn"
                              title="تاریخچه تغییرات قیمت"
                              onClick={() => openHistoryModal(p.code)}
                            >
                              🕒
                            </button>
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                  {filteredPackaging.length === 0 && (
                    <tr>
                      <td colSpan={11} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
                        قلم پکیجینگی با فیلترهای انتخاب‌شده پیدا نشد.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {filteredPackaging.length > 300 && (
              <small className="muted" style={{ display: "block", marginTop: 8 }}>
                {faDigits(nf0.format(filteredPackaging.length - 300))} قلم پکیجینگ دیگر وجود دارد؛ با جستجو یا فیلتر محدود کنید یا خروجی اکسل بگیرید.
              </small>
            )}
          </div>
        ) : viewMode === "raw_materials" ? (
          <div className="pnl-pivot">
            <div className="pnl-pivot-wrap pnl-stale-wrap">
              <table>
                <thead>
                  <tr>
                    <th>کد راهکاران</th>
                    <th>نام ماده اولیه</th>
                    <th className="num">قیمت کیلویی (دلار)</th>
                    <th className="num">قیمت راهکاران (ریال)</th>
                    <th className="num">تعداد SKU</th>
                    <th>کالاهای مصرف‌کننده</th>
                    <th>عملیات</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredRawMaterials.slice(0, 300).map((m) => {
                    const matHint =
                      m.price_source === "manual"
                        ? `قیمت اصلی راهکاران: ${faDigits(nf0.format(m.system_unit_price))} ریال${m.override_meta?.note ? ` · ${m.override_meta.note}` : ""}`
                        : "";
                    return (
                      <tr key={m.code} style={m.price_source === "manual" ? CHANGED_ROW_STYLE : undefined}>
                        <td className="ltr-cell">{m.code}</td>
                        <td className="wrap-cell">
                          {m.name || "—"}
                          {m.price_source === "manual" && (
                            <span style={CHANGED_BADGE_STYLE} title={matHint}>
                              {m.usd_per_kg != null ? "✓ اکسل دلاری" : "✓ تغییر داده‌شده"}
                            </span>
                          )}
                          {m.price_source === "manual" && m.override_meta?.effective_date_jalali && (
                            <small className="muted" style={{ display: "block", fontSize: 10.5 }}>
                              تاریخ تغییر: {faDigits(m.override_meta.effective_date_jalali)}
                            </small>
                          )}
                          {m.price_source === "missing" && (
                            <span className="pnl-alarm-badge missing" style={{ marginInlineStart: 6 }}>
                              بدون فاکتور
                            </span>
                          )}
                        </td>
                        <td className="num" style={{ direction: "ltr" }}>
                          {m.usd_per_kg != null ? `$${m.usd_per_kg.toFixed(2)}` : "—"}
                        </td>
                        <td className="num" title={`${faDigits(nf0.format(m.system_unit_price / 10))} تومان`}>
                          {faDigits(nf0.format(m.system_unit_price))}
                        </td>
                        <td className="num">{faDigits(nf0.format(m.skus.length))}</td>
                        <td className="wrap-cell" title={m.skus.map((x) => `${x.code} - ${x.name}`).join("\n")}>
                          {m.skus
                            .slice(0, 3)
                            .map((x) => x.name || x.code)
                            .join("، ")}
                          {m.skus.length > 3 && (
                            <small className="muted"> و {faDigits(nf0.format(m.skus.length - 3))} کالای دیگر</small>
                          )}
                        </td>
                        <td>
                          <span className="pnl-actions-cell">
                            <button
                              type="button"
                              className="pnl-act-btn"
                              title="ویرایش دستی قیمت ماده اولیه"
                              onClick={() =>
                                openEditModal({
                                  scope: "material",
                                  category: "semi_finished",
                                  code: m.code,
                                  name: m.name,
                                  currentPriceRial: m.unit_price,
                                  systemPriceRial: m.system_unit_price,
                                  isManual: m.price_source === "manual",
                                  existingNote: m.override_meta?.note || "",
                                })
                              }
                            >
                              ✎
                            </button>
                            {m.price_source === "manual" && (
                              <button
                                type="button"
                                className="pnl-act-btn danger"
                                title="بازگشت به قیمت راهکاران"
                                onClick={() => void resetOverride("material", m.code, m.system_unit_price)}
                              >
                                ↺
                              </button>
                            )}
                            <button
                              type="button"
                              className="pnl-act-btn"
                              title="تاریخچه تغییرات قیمت"
                              onClick={() => openHistoryModal(m.code)}
                            >
                              🕒
                            </button>
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                  {filteredRawMaterials.length === 0 && (
                    <tr>
                      <td colSpan={7} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
                        ماده اولیه‌ای با فیلترهای انتخاب‌شده پیدا نشد.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {filteredRawMaterials.length > 300 && (
              <small className="muted" style={{ display: "block", marginTop: 8 }}>
                {faDigits(nf0.format(filteredRawMaterials.length - 300))} ماده اولیه دیگر وجود دارد؛ با جستجو یا فیلتر محدود کنید یا خروجی اکسل بگیرید.
              </small>
            )}
          </div>
        ) : null}
      </article>

      {/* مودال ویرایش دستی قیمت تکی (SKU یا ماده اولیه) */}
      {editModal && (
        <div className="pnl-modal-backdrop" onClick={() => !editSaving && setEditModal(null)}>
          <div
            className={`pnl-modal${editModal.scope === "material" && editModal.category === "packaging" ? " wide" : ""}`}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
          >
            <header className="pnl-modal-head">
              <h4>
                ویرایش دستی قیمت (
                {editModal.scope === "sku"
                  ? "واحد SKU"
                  : editModal.category === "packaging"
                    ? "قلم پکیجینگ"
                    : "ماده اولیه / قلم خریدنی"}
                )
              </h4>
              <button type="button" className="pnl-modal-close" onClick={() => setEditModal(null)}>
                ×
              </button>
            </header>
            <div className="pnl-modal-body">
              <div className="pnl-preview-box">
                <div>
                  <b>{editModal.name || "—"}</b>{" "}
                  <small className="muted" style={{ direction: "ltr", display: "inline-block" }}>
                    ({editModal.code})
                  </small>
                </div>
                <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
                  <span>
                    قیمت فعلی: <b>{faDigits(nf0.format(editModal.currentPriceRial))} ریال</b> (
                    {faDigits(nf0.format(editModal.currentPriceRial / 10))} تومان)
                  </span>
                  <span>
                    قیمت اصلی راهکاران: <b>{faDigits(nf0.format(editModal.systemPriceRial))} ریال</b> (
                    {faDigits(nf0.format(editModal.systemPriceRial / 10))} تومان)
                  </span>
                </div>
              </div>

              <div className="pnl-field">
                <label>قیمت جدید</label>
                <div className="pnl-price-row">
                  <input
                    type="text"
                    inputMode="decimal"
                    value={editInput}
                    onChange={(e) => setEditInput(e.target.value)}
                    placeholder={editInputUnit === "toman" ? "مثلاً 125000" : "مثلاً 1250000"}
                    autoFocus
                  />
                  <div className="pnl-seg">
                    <button
                      type="button"
                      className={editInputUnit === "toman" ? "on" : ""}
                      onClick={() => handleEditUnitSwitch("toman")}
                    >
                      تومان
                    </button>
                    <button
                      type="button"
                      className={editInputUnit === "rial" ? "on" : ""}
                      onClick={() => handleEditUnitSwitch("rial")}
                    >
                      ریال
                    </button>
                  </div>
                </div>
                {editPriceRial > 0 && (
                  <small className="muted">
                    معادل دقیق: {faDigits(nf0.format(editPriceRial))} ریال ({faDigits(nf0.format(editPriceRial / 10))} تومان)
                  </small>
                )}
              </div>

              <div className="pnl-field">
                <label>توضیح / منبع قیمت (اختیاری)</label>
                <input
                  type="text"
                  value={editNote}
                  onChange={(e) => setEditNote(e.target.value)}
                  placeholder="مثلاً استعلام جدید تامین‌کننده"
                />
              </div>

              {editModal.scope === "material" && editModal.category === "packaging" && (
                <>
                  {/* کالاهایی که دقیقاً همین کد راهکاران را در BOM دارند */}
                  <div className="pnl-preview-box">
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <b>
                        کالاهای دارای همین کد در راهکاران ({faDigits(editPackagingTarget?.skus.length || 0)} کالا — اعمال خودکار)
                      </b>
                      <small className="muted">کد راهکاران: {editModal.code}</small>
                    </div>
                    {editPackagingTarget && editPackagingTarget.skus.length > 0 ? (
                      <div style={{ maxHeight: 120, overflow: "auto", display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                        {editPackagingTarget.skus.map((sku) => (
                          <span key={sku.code} className="pnl-stale-chip pack" style={{ fontSize: 11.5 }}>
                            <span className="ltr-cell">{sku.code}</span>
                            <span>{sku.name || "—"}</span>
                          </span>
                        ))}
                      </div>
                    ) : (
                      <small className="muted">کالای مصرف‌کننده‌ای در این دوره برای این کد یافت نشد.</small>
                    )}
                  </div>

                  {/* انتخاب امن اقلام پکیجینگ مشابه برای اعمال گروهی */}
                  <div className="pnl-preview-box" style={{ gap: 8 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <b>
                        اعمال هم‌زمان روی اقلام پکیجینگ مشابه ({faDigits(similarPackagingList.length)} پیشنهاد)
                      </b>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="pnl-refresh"
                          style={{ height: 28, padding: "0 10px", fontSize: 11.5 }}
                          disabled={similarPackagingList.length === 0}
                          onClick={() => setSelectedSimilarCodes(similarPackagingList.map((x) => x.item.code))}
                        >
                          انتخاب همه پیشنهادی‌ها
                        </button>
                        <button
                          type="button"
                          className="pnl-refresh"
                          style={{ height: 28, padding: "0 10px", fontSize: 11.5 }}
                          disabled={selectedSimilarCodes.length === 0}
                          onClick={() => setSelectedSimilarCodes([])}
                        >
                          لغو انتخاب ({faDigits(selectedSimilarCodes.length)})
                        </button>
                      </div>
                    </div>
                    <small className="muted">
                      برای جلوگیری از اشتباه، هیچ گزینه‌ای به‌صورت پیش‌فرض تیک ندارد. فقط اقلامی را انتخاب کنید که مطمئن هستید قیمتشان باید یکی شود.
                    </small>
                    <input
                      className="pnl-alarm-search"
                      style={{ marginRight: 0, width: "100%" }}
                      value={similarSearch}
                      onChange={(e) => setSimilarSearch(e.target.value)}
                      placeholder="جستجو با کد راهکاران یا نام قلم پکیجینگ…"
                    />
                    <div style={{ maxHeight: 240, overflow: "auto" }}>
                      <table className="pnl-preview-table">
                        <thead>
                          <tr>
                            <th style={{ width: 34 }} aria-label="انتخاب" />
                            <th>کد راهکاران</th>
                            <th>نام قلم پکیجینگ</th>
                            <th className="num">قیمت فعلی (ریال)</th>
                            <th>کالاهای مصرف‌کننده</th>
                            <th>دلیل شباهت</th>
                          </tr>
                        </thead>
                        <tbody>
                          {similarSearchResults.map(({ item, reasons }) => {
                            const checked = selectedSimilarCodes.includes(item.code);
                            const toggle = () =>
                              setSelectedSimilarCodes((prev) =>
                                prev.includes(item.code) ? prev.filter((c) => c !== item.code) : [...prev, item.code]
                              );
                            return (
                              <tr key={item.code} style={{ cursor: "pointer" }} onClick={toggle}>
                                <td onClick={(e) => e.stopPropagation()}>
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={toggle}
                                    aria-label={`انتخاب ${item.name || item.code}`}
                                  />
                                </td>
                                <td className="ltr-cell">{item.code}</td>
                                <td>
                                  {item.name || "—"}
                                  {item.price_source === "manual" && (
                                    <span className="pnl-manual-tag" style={{ marginInlineStart: 6 }}>
                                      دستی
                                    </span>
                                  )}
                                </td>
                                <td className="num">{faDigits(nf0.format(item.unit_price))}</td>
                                <td>
                                  <span>{faDigits(item.skus.length)} کالا</span>
                                  <small className="muted" style={{ display: "block" }}>
                                    {item.skus
                                      .slice(0, 2)
                                      .map((s) => s.name || s.code)
                                      .join("، ")}
                                  </small>
                                </td>
                                <td>
                                  {reasons.length > 0 ? (
                                    <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                                      {reasons.map((rs) => (
                                        <span key={rs} className="pnl-cat-badge packaging">
                                          {rs}
                                        </span>
                                      ))}
                                    </div>
                                  ) : (
                                    <small className="muted">جستجوی دستی</small>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                          {similarSearchResults.length === 0 && (
                            <tr>
                              <td colSpan={6} style={{ textAlign: "center", padding: "14px", color: "#8ea4af" }}>
                                {similarSearch.trim()
                                  ? "قلم پکیجینگی با این جستجو پیدا نشد."
                                  : "پیشنهاد مشابهی با معیارهای ایمن پیدا نشد؛ می‌توانید با جستجو در بالا قلم دیگری را اضافه کنید."}
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </>
              )}

              {editError && <div className="profile-warning">{editError}</div>}
            </div>
            <footer className="pnl-modal-foot">
              {editModal.isManual && (
                <button
                  type="button"
                  className="pnl-act-btn danger"
                  style={{ marginInlineEnd: "auto", padding: "0 12px", height: 34 }}
                  disabled={editSaving}
                  onClick={() => void resetOverride(editModal.scope, editModal.code, editModal.systemPriceRial)}
                >
                  ↺ بازگشت به قیمت راهکاران
                </button>
              )}
              {editModal.scope === "material" && editModal.category === "packaging" && totalAffectedSkuCount > 0 && (
                <small className="muted" style={{ marginInlineEnd: "auto" }}>
                  اثر نهایی روی {faDigits(nf0.format(totalAffectedSkuCount))} کالا (SKU)
                </small>
              )}
              <button type="button" className="pnl-refresh" disabled={editSaving} onClick={() => setEditModal(null)}>
                انصراف
              </button>
              <button
                type="button"
                className="pnl-act-btn accent"
                style={{ height: 34, padding: "0 16px" }}
                disabled={editSaving}
                onClick={() => void saveEditModal()}
              >
                {editSaving
                  ? "در حال ذخیره…"
                  : editModal.scope === "material" && selectedSimilarCodes.length > 0
                    ? `ذخیره برای ${faDigits(selectedSimilarCodes.length + 1)} قلم پکیجینگ`
                    : "ذخیره قیمت دستی"}
              </button>
            </footer>
          </div>
        </div>
      )}

      {/* مودال پیش‌نمایش و تأیید آپلود اکسل دلاری مواد اولیه */}
      {excelPreview && (
        <div className="pnl-modal-backdrop" onClick={() => !excelImporting && setExcelPreview(null)}>
          <div className="pnl-modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
            <header className="pnl-modal-head">
              <h4>پیش‌نمایش آپلود اکسل مواد اولیه (دلاری به ازای کیلوگرم)</h4>
              <button type="button" className="pnl-modal-close" onClick={() => !excelImporting && setExcelPreview(null)}>
                ×
              </button>
            </header>
            <div className="pnl-modal-body">
              <div className="pnl-preview-box" style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center" }}>
                <span>تطبیق‌شده: <b>{faDigits(excelPreview.matched.length)}</b></span>
                <span>ردیف بدون قیمت (نادیده): <b>{faDigits(excelPreview.skipped_empty)}</b></span>
                {excelPreview.unmatched.length > 0 && (
                  <span style={{ color: "#fbbf24" }}>کد ناموجود: <b>{faDigits(excelPreview.unmatched.length)}</b></span>
                )}
                {excelPreview.invalid.length > 0 && (
                  <span style={{ color: "#f87171" }}>ردیف نامعتبر: <b>{faDigits(excelPreview.invalid.length)}</b></span>
                )}
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                <div className="pnl-field">
                  <label>نرخ دلار مبنا (تومان)</label>
                  <input
                    type="text"
                    inputMode="numeric"
                    style={{ direction: "ltr", textAlign: "left" }}
                    value={excelUsdTomanInput}
                    onChange={(e) => setExcelUsdTomanInput(e.target.value)}
                    placeholder="مثلاً 105000"
                  />
                  {excelUsdRateRial > 0 && (
                    <small className="muted">
                      معادل {faDigits(nf0.format(excelUsdRateRial))} ریال به ازای هر دلار
                    </small>
                  )}
                </div>
                <div className="pnl-field">
                  <label>توضیح دسته (اختیاری)</label>
                  <input
                    type="text"
                    value={excelNote}
                    onChange={(e) => setExcelNote(e.target.value)}
                    placeholder="مثلاً لیست قیمت مواد اولیه آذر"
                  />
                </div>
              </div>

              {(excelPreview.unmatched.length > 0 || excelPreview.invalid.length > 0) && (
                <div className="profile-warning" style={{ maxHeight: 110, overflow: "auto", fontSize: 12 }}>
                  <b>مواردی که اعمال نمی‌شوند:</b>
                  <ul style={{ margin: "4px 0 0", paddingInlineStart: 18 }}>
                    {excelPreview.unmatched.slice(0, 10).map((u) => (
                      <li key={`u-${u.row}`}>
                        ردیف {faDigits(u.row)} — کد {u.code}: {u.reason}
                      </li>
                    ))}
                    {excelPreview.invalid.slice(0, 10).map((iv) => (
                      <li key={`i-${iv.row}`}>
                        ردیف {faDigits(iv.row)} ({iv.code || "بدون کد"}): {iv.reason}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="pnl-preview-box" style={{ maxHeight: 300, overflow: "auto" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 6 }}>
                  <b>مواد اولیه تطبیق‌شده ({faDigits(excelSelectedCodes.length)} از {faDigits(excelPreview.matched.length)} انتخاب‌شده)</b>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button
                      type="button"
                      className="pnl-refresh"
                      style={{ height: 26, padding: "0 8px", fontSize: 11 }}
                      onClick={() => setExcelSelectedCodes(excelPreview.matched.map((r) => r.part_code))}
                    >
                      انتخاب همه
                    </button>
                    <button
                      type="button"
                      className="pnl-refresh"
                      style={{ height: 26, padding: "0 8px", fontSize: 11 }}
                      onClick={() => setExcelSelectedCodes([])}
                    >
                      لغو انتخاب
                    </button>
                  </div>
                </div>
                <table className="pnl-preview-table">
                  <thead>
                    <tr>
                      <th style={{ width: 32 }} aria-label="انتخاب" />
                      <th>کد راهکاران</th>
                      <th>نام ماده اولیه</th>
                      <th className="num">اکسل ($/kg)</th>
                      <th className="num">قیمت جدید واحد (ریال)</th>
                      <th className="num">قیمت فعلی (ریال)</th>
                      <th className="num">تعداد SKU</th>
                    </tr>
                  </thead>
                  <tbody>
                    {excelPreview.matched.map((row) => {
                      const checked = excelSelectedCodes.includes(row.part_code);
                      const newUnitRial =
                        excelUsdRateRial > 0 ? (row.usd_per_kg * excelUsdRateRial) / (row.divisor || 1) : 0;
                      const toggle = () =>
                        setExcelSelectedCodes((prev) =>
                          prev.includes(row.part_code) ? prev.filter((c) => c !== row.part_code) : [...prev, row.part_code]
                        );
                      return (
                        <tr key={row.part_code} style={{ cursor: "pointer" }} onClick={toggle}>
                          <td onClick={(e) => e.stopPropagation()}>
                            <input type="checkbox" checked={checked} onChange={toggle} />
                          </td>
                          <td className="ltr-cell">{row.part_code}</td>
                          <td>{row.part_name || "—"}</td>
                          <td className="num" style={{ direction: "ltr" }}>
                            ${row.usd_per_kg.toFixed(2)}
                          </td>
                          <td className="num">
                            <b>{newUnitRial > 0 ? faDigits(nf0.format(newUnitRial)) : "—"}</b>
                          </td>
                          <td className="num">{faDigits(nf0.format(row.current_price_rial))}</td>
                          <td className="num">{faDigits(nf0.format(row.affected_sku_count))}</td>
                        </tr>
                      );
                    })}
                    {excelPreview.matched.length === 0 && (
                      <tr>
                        <td colSpan={7} style={{ textAlign: "center", padding: "18px", color: "#8ea4af" }}>
                          هیچ ماده اولیه معتبری برای ثبت پیدا نشد.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>

              {excelError && <div className="profile-warning">{excelError}</div>}
            </div>
            <footer className="pnl-modal-foot">
              <button type="button" className="pnl-refresh" disabled={excelImporting} onClick={() => setExcelPreview(null)}>
                انصراف
              </button>
              <button
                type="button"
                className="pnl-act-btn accent"
                style={{ height: 34, padding: "0 16px" }}
                disabled={excelImporting || excelSelectedCodes.length === 0 || excelUsdRateRial <= 0}
                onClick={() => void saveRawExcelImport()}
              >
                {excelImporting
                  ? "در حال ذخیره…"
                  : `تأیید و بروزرسانی ${faDigits(excelSelectedCodes.length)} ماده اولیه`}
              </button>
            </footer>
          </div>
        </div>
      )}

      {/* مودال تاریخچه کامل قیمت‌های ثبت‌شده */}
      {historyOpen && (
        <div className="pnl-modal-backdrop" onClick={() => setHistoryOpen(false)}>
          <div className="pnl-modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
            <header className="pnl-modal-head">
              <h4>تاریخچه کامل قیمت‌های ثبت‌شده و تغییرات دستی</h4>
              <button type="button" className="pnl-modal-close" onClick={() => setHistoryOpen(false)}>
                ×
              </button>
            </header>
            <div className="pnl-modal-body">
              <div className="pnl-alarm-bar" style={{ marginBottom: 0 }}>
                <input
                  className="pnl-alarm-search"
                  style={{ marginRight: 0, flex: 1 }}
                  value={historyFilterCode}
                  onChange={(e) => setHistoryFilterCode(e.target.value)}
                  placeholder="فیلتر بر اساس کد کالا یا ماده اولیه…"
                />
                <select
                  className="pnl-period"
                  value={historyActionFilter}
                  onChange={(e) => {
                    const nextAct = e.target.value;
                    setHistoryActionFilter(nextAct);
                    void loadHistory(historyFilterCode, nextAct);
                  }}
                >
                  <option value="all">همه عملیات‌ها</option>
                  <option value="set">ثبت دستی تکی</option>
                  <option value="batch_packaging">بروزرسانی گروهی پکیجینگ</option>
                  <option value="import_raw_materials_excel">آپلود اکسل مواد اولیه (دلاری)</option>
                  <option value="reprice_usd_rate">بروزرسانی با نرخ دلار</option>
                  <option value="allocate_semi_finished">تسهیم نیمه‌ساخته</option>
                  <option value="reset">بازگشت به راهکاران</option>
                </select>
                <button
                  type="button"
                  className="pnl-refresh"
                  onClick={() => void loadHistory(historyFilterCode, historyActionFilter)}
                >
                  🔍 جستجو در تاریخچه
                </button>
              </div>

              {historyError && <div className="profile-warning">{historyError}</div>}

              {historyLoading ? (
                <div className="pnl-building">
                  <i className="pnl-spin" /> در حال بارگذاری تاریخچه…
                </div>
              ) : (
                <div className="pnl-preview-box" style={{ maxHeight: 420, overflow: "auto", padding: 0 }}>
                  <table className="pnl-preview-table">
                    <thead>
                      <tr>
                        <th>تاریخ و ساعت</th>
                        <th>عملیات</th>
                        <th>سطح</th>
                        <th>کد</th>
                        <th>نام کالا / ماده</th>
                        <th className="num">قیمت قبلی (ریال)</th>
                        <th className="num">قیمت جدید (ریال)</th>
                        <th className="num">قیمت راهکاران (ریال)</th>
                        <th>کاربر</th>
                        <th>توضیح</th>
                      </tr>
                    </thead>
                    <tbody>
                      {historyItems.map((h) => (
                        <tr key={h.id}>
                          <td className="ltr-cell">{faDigits(h.created_at_jalali || "—")}</td>
                          <td>
                            <span
                              className={`pnl-alarm-badge ${
                                h.action === "reset" ? "missing" : h.action === "allocate_semi_finished" ? "warning" : "ok"
                              }`}
                            >
                              {ACTION_LABELS[h.action] || h.action}
                            </span>
                          </td>
                          <td>{h.scope === "sku" ? "SKU" : "ماده اولیه"}</td>
                          <td className="ltr-cell">{h.part_code}</td>
                          <td>
                            {h.part_name || "—"}
                            {h.source_sku && (
                              <small className="muted" style={{ display: "block" }}>
                                از SKU: {h.source_sku}
                              </small>
                            )}
                          </td>
                          <td className="num">
                            {h.old_price != null ? faDigits(nf0.format(h.old_price)) : "—"}
                          </td>
                          <td className="num">
                            {h.new_price != null ? (
                              <b>
                                {faDigits(nf0.format(h.new_price))}
                                <small className="muted" style={{ display: "block", fontWeight: "normal" }}>
                                  ({faDigits(nf0.format(h.new_price / 10))} ت)
                                </small>
                              </b>
                            ) : (
                              "—"
                            )}
                          </td>
                          <td className="num">
                            {h.system_price != null ? faDigits(nf0.format(h.system_price)) : "—"}
                          </td>
                          <td>{h.user_display}</td>
                          <td>{h.note || "—"}</td>
                        </tr>
                      ))}
                      {historyItems.length === 0 && (
                        <tr>
                          <td colSpan={10} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
                            هنوز هیچ تغییر قیمتی در تاریخچه ثبت نشده است.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
            <footer className="pnl-modal-foot">
              <button type="button" className="pnl-refresh" onClick={() => setHistoryOpen(false)}>
                بستن
              </button>
            </footer>
          </div>
        </div>
      )}
    </div>
  );
}
