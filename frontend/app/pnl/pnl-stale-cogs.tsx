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

type PriceHistoryItem = {
  id: number;
  scope: "material" | "sku";
  part_code: string;
  part_name: string;
  action: "set" | "allocate_semi_finished" | "reset";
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

type EditModalState = {
  scope: "material" | "sku";
  code: string;
  name: string;
  currentPriceRial: number;
  systemPriceRial: number;
  isManual: boolean;
  existingNote: string;
  sourceSku?: string;
} | null;

type AllocateModalState = StaleSku | null;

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
  reset: "بازگشت به راهکاران",
};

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
  const [reloadTrigger, setReloadTrigger] = useState<number>(0);
  const prevRefreshKeyRef = useRef<number>(refreshKey);

  // Edit Single Price Modal
  const [editModal, setEditModal] = useState<EditModalState>(null);
  const [editInput, setEditInput] = useState<string>("");
  const [editInputUnit, setEditInputUnit] = useState<InputUnit>("toman");
  const [editNote, setEditNote] = useState<string>("");
  const [editSaving, setEditSaving] = useState<boolean>(false);
  const [editError, setEditError] = useState<string>("");

  // Allocate Semi-Finished Modal
  const [allocateModal, setAllocateModal] = useState<AllocateModalState>(null);
  const [allocInput, setAllocInput] = useState<string>("");
  const [allocInputUnit, setAllocInputUnit] = useState<InputUnit>("toman");
  const [allocNote, setAllocNote] = useState<string>("");
  const [allocSaving, setAllocSaving] = useState<boolean>(false);
  const [allocError, setAllocError] = useState<string>("");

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
    const params = new URLSearchParams({ days: String(days) });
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

  const openEditModal = (cfg: NonNullable<EditModalState>) => {
    setEditModal(cfg);
    setEditInputUnit("toman");
    const initialToman = cfg.currentPriceRial > 0 ? Math.round((cfg.currentPriceRial / 10) * 100) / 100 : 0;
    setEditInput(initialToman > 0 ? String(initialToman) : "");
    setEditNote(cfg.existingNote || "");
    setEditError("");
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
      const res = await fetch("/api/v1/finance/cogs/overrides", {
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
        }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      setEditModal(null);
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
      const params = new URLSearchParams();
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

  const openAllocateModal = (sku: StaleSku) => {
    setAllocateModal(sku);
    setAllocInputUnit("toman");
    const initToman =
      sku.semi_finished_cost_unit > 0 ? Math.round((sku.semi_finished_cost_unit / 10) * 100) / 100 : 0;
    setAllocInput(initToman > 0 ? String(initToman) : "");
    setAllocNote("");
    setAllocError("");
  };

  const handleAllocUnitSwitch = (nextUnit: InputUnit) => {
    if (nextUnit === allocInputUnit) return;
    const val = parseNumericInput(allocInput);
    if (isFinite(val) && val > 0) {
      const converted = nextUnit === "rial" ? val * 10 : val / 10;
      setAllocInput(String(Math.round(converted * 100) / 100));
    }
    setAllocInputUnit(nextUnit);
  };

  const allocTargetRial = useMemo(() => {
    const val = parseNumericInput(allocInput);
    if (!isFinite(val) || val <= 0) return 0;
    return allocInputUnit === "toman" ? val * 10 : val;
  }, [allocInput, allocInputUnit]);

  const allocPreview = useMemo(() => {
    if (!allocateModal) return [];
    const semiComps = allocateModal.components.filter(
      (c) => c.category === "semi_finished" && c.qty_per_unit > 0
    );
    const currentTotal = semiComps.reduce((acc, c) => acc + c.qty_per_unit * c.unit_price, 0);
    const totalQty = semiComps.reduce((acc, c) => acc + c.qty_per_unit, 0);
    const ratio = currentTotal > 0 && allocTargetRial > 0 ? allocTargetRial / currentTotal : null;

    return semiComps.map((c) => {
      let newPrice = c.unit_price;
      if (allocTargetRial > 0) {
        if (ratio !== null) {
          newPrice = c.unit_price > 0 ? Math.round(c.unit_price * ratio * 100) / 100 : 0;
        } else if (totalQty > 0) {
          newPrice = Math.round((allocTargetRial / totalQty) * 100) / 100;
        }
      }
      const changePct =
        allocTargetRial > 0 && c.unit_price > 0 ? (newPrice - c.unit_price) / c.unit_price : null;
      return {
        ...c,
        newPrice,
        newCostPerUnit: Math.round(c.qty_per_unit * newPrice * 100) / 100,
        changePct,
      };
    });
  }, [allocateModal, allocTargetRial]);

  const saveAllocateModal = async () => {
    if (!allocateModal) return;
    if (allocTargetRial <= 0) {
      setAllocError("لطفاً جمع کل هدف را بزرگ‌تر از صفر وارد کنید.");
      return;
    }
    setAllocSaving(true);
    setAllocError("");
    try {
      const res = await fetch("/api/v1/finance/cogs/overrides/allocate-semi-finished", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sku_code: allocateModal.code,
          target_total_rial: allocTargetRial,
          period,
          note: allocNote,
        }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || `خطای ${res.status}`);
      setAllocateModal(null);
      setReloadTrigger((n) => n + 1);
    } catch (e) {
      setAllocError(e instanceof Error ? e.message : "خطا در تسهیم قیمت نیمه‌ساخته");
    } finally {
      setAllocSaving(false);
    }
  };

  const loadHistory = async (filterCode: string, actionFilter: string) => {
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const params = new URLSearchParams({ limit: "250" });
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
          "تعداد خالص",
          "مجموع پکیجینگ (ریال)",
          "مجموع نیمه‌ساخته (ریال)",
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
          r.price_source === "manual" ? "دستی (SKU)" : r.price_source === "manual_components" ? "اجزای دستی" : "راهکاران",
          r.code,
          r.name,
          r.group,
          r.brands.join("، "),
          r.channels.join("، "),
          String(r.qty),
          String(Math.round(r.packaging_cost_unit)),
          String(Math.round(r.semi_finished_cost_unit)),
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
          "دسته",
          "قیمت واحد (ریال)",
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
          m.category ? CATEGORY_LABELS[m.category] : "",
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
                    <th className="num">تعداد خالص</th>
                    <th className="num">مجموع پکیجینگ (ریال)</th>
                    <th className="num">مجموع نیمه‌ساخته (ریال)</th>
                    <th className="num">بهای واحد روش دوم (ریال)</th>
                    <th className="num">بهای تمام شده ({unitLabel(unit)})</th>
                    <th className="num">اقلام قدیمی</th>
                    <th className="num">سهم هزینه قدیمی</th>
                    <th>قدیمی‌ترین فاکتور</th>
                    <th className="num">سن (روز)</th>
                    <th>عملیات</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredSkus.slice(0, 300).map((r) => {
                    const isOpen = openCode === r.code;
                    const sysPriceHint =
                      r.price_source === "manual"
                        ? `قیمت اصلی راهکاران: ${faDigits(nf0.format(r.system_unit_cost_m2))} ریال${r.override_meta?.note ? ` · ${r.override_meta.note}` : ""}`
                        : "";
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
                        <td className="wrap-cell">
                          {r.name || "—"}
                          {r.price_source === "manual" && (
                            <span className="pnl-manual-tag" title={sysPriceHint}>
                              دستی
                            </span>
                          )}
                          {r.price_source === "manual_components" && (
                            <span className="pnl-manual-tag partial">اجزای دستی</span>
                          )}
                        </td>
                        <td>{r.group}</td>
                        <td>{r.brands.join("، ")}</td>
                        <td className="num">{faDigits(nf0.format(r.qty))}</td>
                        <td className="num" title={`${faDigits(nf0.format(r.packaging_cost_unit / 10))} تومان`}>
                          {faDigits(nf0.format(r.packaging_cost_unit))}
                        </td>
                        <td className="num" title={`${faDigits(nf0.format(r.semi_finished_cost_unit / 10))} تومان`}>
                          {faDigits(nf0.format(r.semi_finished_cost_unit))}
                        </td>
                        <td className="num" title={sysPriceHint || undefined}>
                          {faDigits(nf0.format(r.unit_cost_m2))}
                        </td>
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
                          <td colSpan={15}>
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
                                {r.semi_finished_components > 0 && (
                                  <button
                                    type="button"
                                    className="pnl-act-btn accent"
                                    onClick={() => openAllocateModal(r)}
                                  >
                                    ⚡ تنظیم کل قیمت نیمه‌ساخته
                                  </button>
                                )}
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
                                    <tr key={c.code}>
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
                                          <span className="pnl-manual-tag" title={compHint}>
                                            دستی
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
                      <td colSpan={16} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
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
                    <th>دسته</th>
                    <th className="num">قیمت واحد (ریال)</th>
                    <th>شماره فاکتور</th>
                    <th>تاریخ آخرین فاکتور</th>
                    <th className="num">سن (روز)</th>
                    <th className="num">تعداد SKU متأثر</th>
                    <th className="num">اثر روی بهای تمام شده ({unitLabel(unit)})</th>
                    <th>بیشترین SKUهای متأثر</th>
                    <th>عملیات</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredMaterials.slice(0, 300).map((m) => (
                    <tr key={m.code}>
                      <td className="ltr-cell">{m.code}</td>
                      <td className="wrap-cell">
                        {m.name || "—"}
                        {m.price_source === "manual" && <span className="pnl-manual-tag">دستی</span>}
                      </td>
                      <td>
                        {m.category && (
                          <span className={`pnl-cat-badge ${m.category}`}>{CATEGORY_LABELS[m.category]}</span>
                        )}
                      </td>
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
                      <td>
                        <span className="pnl-actions-cell">
                          <button
                            type="button"
                            className="pnl-act-btn"
                            title="ویرایش دستی قیمت ماده اولیه"
                            onClick={() =>
                              openEditModal({
                                scope: "material",
                                code: m.code,
                                name: m.name,
                                currentPriceRial: m.unit_price,
                                systemPriceRial: m.system_unit_price ?? m.unit_price,
                                isManual: m.price_source === "manual",
                                existingNote: "",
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
                  ))}
                  {filteredMaterials.length === 0 && (
                    <tr>
                      <td colSpan={11} style={{ textAlign: "center", padding: "24px", color: "#8ea4af" }}>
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

      {/* مودال ویرایش دستی قیمت تکی (SKU یا ماده اولیه) */}
      {editModal && (
        <div className="pnl-modal-backdrop" onClick={() => !editSaving && setEditModal(null)}>
          <div className="pnl-modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
            <header className="pnl-modal-head">
              <h4>
                ویرایش دستی قیمت ({editModal.scope === "sku" ? "واحد SKU" : "ماده اولیه / قلم خریدنی"})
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
                {editSaving ? "در حال ذخیره…" : "ذخیره قیمت دستی"}
              </button>
            </footer>
          </div>
        </div>
      )}

      {/* مودال تسهیم متناسب جمع کل مواد نیمه‌ساخته */}
      {allocateModal && (
        <div className="pnl-modal-backdrop" onClick={() => !allocSaving && setAllocateModal(null)}>
          <div className="pnl-modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
            <header className="pnl-modal-head">
              <h4>تنظیم کل قیمت مواد نیمه‌ساخته — {allocateModal.name || allocateModal.code}</h4>
              <button type="button" className="pnl-modal-close" onClick={() => setAllocateModal(null)}>
                ×
              </button>
            </header>
            <div className="pnl-modal-body">
              <div className="pnl-preview-box">
                <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center" }}>
                  <span>
                    مجموع فعلی نیمه‌ساخته:{" "}
                    <b>{faDigits(nf0.format(allocateModal.semi_finished_cost_unit / 10))} تومان</b> (
                    {faDigits(nf0.format(allocateModal.semi_finished_cost_unit))} ریال)
                  </span>
                  <span>
                    مجموع پکیجینگ:{" "}
                    <b>{faDigits(nf0.format(allocateModal.packaging_cost_unit / 10))} تومان</b>
                  </span>
                </div>
                <small className="muted">
                  مبلغ هدف واردشده به‌صورت متناسب (بر اساس سهم فعلی هر ماده در روش ساخت) بین متریال‌های نیمه‌ساخته این کالا تقسیم و با ثبت در تاریخچه ذخیره می‌شود.
                </small>
              </div>

              <div className="pnl-field">
                <label>جمع کل جدید مواد نیمه‌ساخته برای یک واحد محصول</label>
                <div className="pnl-price-row">
                  <input
                    type="text"
                    inputMode="decimal"
                    value={allocInput}
                    onChange={(e) => setAllocInput(e.target.value)}
                    placeholder={allocInputUnit === "toman" ? "مثلاً 180000" : "مثلاً 1800000"}
                    autoFocus
                  />
                  <div className="pnl-seg">
                    <button
                      type="button"
                      className={allocInputUnit === "toman" ? "on" : ""}
                      onClick={() => handleAllocUnitSwitch("toman")}
                    >
                      تومان
                    </button>
                    <button
                      type="button"
                      className={allocInputUnit === "rial" ? "on" : ""}
                      onClick={() => handleAllocUnitSwitch("rial")}
                    >
                      ریال
                    </button>
                  </div>
                </div>
                {allocTargetRial > 0 && (
                  <small className="muted">
                    معادل: {faDigits(nf0.format(allocTargetRial))} ریال ({faDigits(nf0.format(allocTargetRial / 10))} تومان)
                  </small>
                )}
              </div>

              <div className="pnl-field">
                <label>توضیح عملیات (اختیاری)</label>
                <input
                  type="text"
                  value={allocNote}
                  onChange={(e) => setAllocNote(e.target.value)}
                  placeholder="مثلاً به‌روزرسانی قیمت بالک فروردین"
                />
              </div>

              <div className="pnl-preview-box" style={{ maxHeight: 280, overflow: "auto" }}>
                <b>پیش‌نمایش توزیع متناسب روی متریال‌های نیمه‌ساخته ({faDigits(allocPreview.length)} قلم)</b>
                <table className="pnl-preview-table">
                  <thead>
                    <tr>
                      <th>کد ماده</th>
                      <th>نام ماده اولیه</th>
                      <th className="num">مقدار/وزن مصرفی</th>
                      <th className="num">قیمت فعلی (ریال)</th>
                      <th className="num">قیمت جدید (ریال)</th>
                      <th className="num">قیمت جدید (تومان)</th>
                      <th className="num">سهم جدید در واحد (ریال)</th>
                      <th className="num">تغییر</th>
                    </tr>
                  </thead>
                  <tbody>
                    {allocPreview.map((item) => (
                      <tr key={item.code}>
                        <td className="ltr-cell">{item.code}</td>
                        <td>{item.name || "—"}</td>
                        <td className="num">
                          {faDigits(item.qty_per_unit)}
                          {item.unit ? ` ${item.unit}` : ""}
                        </td>
                        <td className="num">{faDigits(nf0.format(item.unit_price))}</td>
                        <td className="num">
                          <b>{faDigits(nf0.format(item.newPrice))}</b>
                        </td>
                        <td className="num">{faDigits(nf0.format(item.newPrice / 10))}</td>
                        <td className="num">{faDigits(nf0.format(item.newCostPerUnit))}</td>
                        <td className="num">
                          {item.changePct != null ? (
                            <span className={item.changePct >= 0 ? "pnl-diff-up" : "pnl-diff-down"}>
                              {item.changePct >= 0 ? "+" : ""}
                              {faDigits(pct(item.changePct))}
                            </span>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {allocError && <div className="profile-warning">{allocError}</div>}
            </div>
            <footer className="pnl-modal-foot">
              <button type="button" className="pnl-refresh" disabled={allocSaving} onClick={() => setAllocateModal(null)}>
                انصراف
              </button>
              <button
                type="button"
                className="pnl-act-btn accent"
                style={{ height: 34, padding: "0 16px" }}
                disabled={allocSaving || allocPreview.length === 0}
                onClick={() => void saveAllocateModal()}
              >
                {allocSaving ? "در حال اعمال و ذخیره…" : "تایید و بروزرسانی همه متریال‌ها"}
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
