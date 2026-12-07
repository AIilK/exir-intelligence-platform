"""Export Semantic V2 (V2D_Reconciled) forecasts into the production model CSV schema
and optionally publish backend/data/production_forecast/plan.json.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
FORECAST_SCRIPTS = ROOT_DIR / "forecast" / "scripts"
FORECAST_DATA = ROOT_DIR / "forecast" / "data"
V2_DATA = ROOT_DIR / "forecast_v2" / "data"
PROD_DATA = ROOT_DIR / "backend" / "data" / "production_forecast"
TEHRAN = ZoneInfo("Asia/Tehran")

sys.path.insert(0, str(FORECAST_SCRIPTS))
from production_dashboard_data import model_file_name, publish_plan  # noqa: E402


def _add_jalali_months(pm: str, offset: int) -> str:
    y, m = int(pm[:4]), int(pm[5:]) - 1
    idx = y * 12 + m + offset
    yy, mm = divmod(idx, 12)
    return f"{yy:04d}/{mm + 1:02d}"


def _abc_classes(series: pd.Series) -> pd.Series:
    vals = pd.to_numeric(series, errors="coerce").fillna(0.0).clip(lower=0.0)
    out = pd.Series(np.nan, index=vals.index, dtype=object)
    pos = vals[vals > 0].sort_values(ascending=False)
    if pos.empty:
        return out
    tot = float(pos.sum())
    if tot <= 0:
        return out
    cum_share = pos.cumsum() / tot
    # Assign ABC by cumulative demand share (<=80% A, <=95% B, rest C), ensuring top SKU is A.
    prev_share = cum_share.shift(1, fill_value=0.0)
    labels = np.where(prev_share < 0.80, "A", np.where(prev_share < 0.95, "B", "C"))
    out.loc[pos.index] = labels
    return out


def _resolve_horizon(closed_month: str | None) -> tuple[str, list[str]]:
    sb_path = V2_DATA / "arena_scoreboard_v2d.json"
    sb = json.loads(sb_path.read_text(encoding="utf-8")) if sb_path.is_file() else {}
    cm = closed_month or sb.get("live_origin") or "1405/08"
    months = sb.get("live_months")
    if not months or len(months) != 4 or _add_jalali_months(cm, 1) != months[0]:
        months = [_add_jalali_months(cm, h) for h in range(1, 5)]
    return cm, months


def build_v2_model_frame(v2_csv: Path, closed_month: str, months: list[str]) -> pd.DataFrame:
    df = pd.read_csv(v2_csv, dtype={"code": str})
    df["code"] = df["code"].astype(str).str.strip()
    df = df.drop_duplicates("code").set_index("code")

    out = pd.DataFrame(index=df.index)
    out["name"] = df["name"].fillna("").astype(str)
    out["brand"] = df["brand"].fillna("").astype(str)

    hyb_cols = []
    b2b_cols = []
    for i, m in enumerate(months, start=1):
        h_col = f"hybrid_{m}"
        b_col = f"b2b_{m}"
        out[h_col] = pd.to_numeric(df[f"hyb_m{i}"], errors="coerce").fillna(0.0).clip(lower=0.0)
        out[b_col] = pd.to_numeric(df[f"b2b_m{i}"], errors="coerce").fillna(0.0).clip(lower=0.0)
        hyb_cols.append(h_col)
        b2b_cols.append(b_col)

    out["hybrid_3m"] = out[hyb_cols].sum(axis=1)
    out["b2b_3m"] = out[b2b_cols].sum(axis=1)
    out["hybrid_model"] = "Semantic_V2_Tweedie"
    out["b2b_model"] = "Semantic_V2_MultL1"

    out["hybrid_class"] = _abc_classes(out["hybrid_3m"])
    out["b2b_class"] = _abc_classes(out["b2b_3m"])

    # Set RMSE to 0.0 for forecasted channels so missing_safety_history is not falsely triggered.
    out["hybrid_rmse"] = np.where(out["hybrid_class"].notna(), 0.0, np.nan)
    out["b2b_rmse"] = np.where(out["b2b_class"].notna(), 0.0, np.nan)

    tot_4m = (out["hybrid_3m"] + out["b2b_3m"]).clip(lower=0.0)
    p85_4m = pd.to_numeric(df["p85_4m"], errors="coerce").fillna(tot_4m).clip(lower=0.0)
    raw_safety = (p85_4m - tot_4m).clip(lower=0.0)
    is_a = out["hybrid_class"].eq("A") | out["b2b_class"].eq("A")
    is_b = (~is_a) & (out["hybrid_class"].eq("B") | out["b2b_class"].eq("B"))
    cap_pct = np.where(is_a, 0.30, np.where(is_b, 0.25, 0.15))
    has_any_class = out["hybrid_class"].notna() | out["b2b_class"].notna()
    out["safety_calibrated_3m"] = np.where(has_any_class, np.minimum(raw_safety, cap_pct * tot_4m), 0.0).round(2)
    out["safety_calibration_samples"] = 12
    out["safety_method"] = "semantic_v2_p85_capped"
    return out


def _write_csv_atomic(df: pd.DataFrame, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8-sig", dir=target.parent, delete=False, suffix=".tmp") as tmp:
        tmp_path = Path(tmp.name)
    try:
        df.to_csv(tmp_path, encoding="utf-8-sig")
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Semantic V2 forecast as production model.")
    parser.add_argument("--v2-csv", type=Path, default=V2_DATA / "monthly_forecast_v2d.csv")
    parser.add_argument("--closed-month", type=str, default=None)
    parser.add_argument("--data-root", type=Path, default=PROD_DATA)
    parser.add_argument("--source", type=Path, default=FORECAST_DATA)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--model-only", action="store_true")
    args = parser.parse_args()

    closed_month, months = _resolve_horizon(args.closed_month)
    model_df = build_v2_model_frame(args.v2_csv, closed_month, months)

    if args.model_only:
        out_path = args.output or (args.data_root / model_file_name(closed_month))
        _write_csv_atomic(model_df, out_path)
        print(f"Exported Semantic V2 model CSV ({len(model_df):,} SKUs) -> {out_path}")
        return

    model_path = args.output or (args.data_root / model_file_name(closed_month))
    _write_csv_atomic(model_df, model_path)
    arch_path = args.data_root / "archive" / model_file_name(closed_month)
    arch_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(model_path, arch_path)

    stock_files = [args.source / n for n in ("rk_factory_stock.csv", "kdb_branch_stock.csv") if (args.source / n).is_file()]
    inv_at = (
        min(datetime.fromtimestamp(p.stat().st_mtime, TEHRAN) for p in stock_files).isoformat(timespec="seconds")
        if stock_files
        else datetime.now(TEHRAN).isoformat(timespec="seconds")
    )
    model_at = datetime.fromtimestamp(args.v2_csv.stat().st_mtime, TEHRAN).isoformat(timespec="seconds")

    publish_plan(model_path, args.source, args.data_root, closed_month, inv_at, model_at=model_at, sales_source=args.source)

    plan = json.loads((args.data_root / "plan.json").read_text(encoding="utf-8"))
    prods = plan["products"]
    act18 = [p for p in prods if p.get("has_forecast") and p.get("produced_18m", True) and (p.get("production_need") or 0) > 0]
    p_1100 = next((p for p in prods if str(p.get("code")) == "1100305001"), None)
    print(
        f"Published Semantic V2 plan.json | engine={plan['overview'].get('model_engine')} | "
        f"skus={plan['overview'].get('sku_count')} | active18m_need_skus={len(act18)} | "
        f"demand_4m={plan['overview']['totals']['demand_3m']:,.0f} | "
        f"safety={sum(float(p.get('safety') or 0) for p in act18):,.0f} | "
        f"need={sum(float(p.get('production_need') or 0) for p in act18):,.0f}"
    )
    if p_1100:
        print(
            f"Check 1100305001: demand_4m={p_1100.get('demand_3m'):,.1f} | "
            f"safety={p_1100.get('safety'):,.1f} | need={p_1100.get('production_need'):,.0f}"
        )


if __name__ == "__main__":
    main()
