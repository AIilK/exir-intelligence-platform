"""Run the isolated forecast process and serve its last published snapshots."""
import json
import logging
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from zoneinfo import ZoneInfo

from app.core.config import BACKEND_DIR, settings

PROJECT = BACKEND_DIR.parent
LOG = logging.getLogger(__name__)
LOCKS = {"refresh": Lock(), "market": Lock()}
_CACHE = {}
_EFFECTIVE_CACHE = {}
_CACHE_LOCK = Lock()
_USD_CACHE = {"fetched_at": 0.0, "data": None}
_USD_LOCK = Lock()
_ECON_CACHE = {"fetched_at": 0.0, "data": None}
_ECON_LOCK = Lock()
ECON_CACHE_TTL = 600.0
PROMO_PRICE_MAX_RIAL = 100.0
COGS_STALE_DAYS = 90
TEHRAN = ZoneInfo("Asia/Tehran")
TGJU_LIVE_URL = "https://call.tgju.org/ajax.json"
DEFAULT_DATA = BACKEND_DIR / "data" / "production_forecast"


def data_root():
    return Path(settings.forecast_data_dir).resolve() if settings.forecast_data_dir else DEFAULT_DATA


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def _read(path, timestamp):
    with _CACHE_LOCK:
        cached = _CACHE.get(path)
        if cached and cached[0] == timestamp:
            return cached[1]
    loaded = json.loads(path.read_text(encoding="utf-8"))
    with _CACHE_LOCK:
        _CACHE[path] = (timestamp, loaded)
    return loaded


def write_snapshot(name: str, payload: dict):
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{name}.json"
    tmp_name = None
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as stream:
        tmp_name = stream.name
        json.dump(payload, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    try:
        os.replace(tmp_name, path)
    finally:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)


def get_overrides() -> dict:
    return snapshot("distributor_overrides", {"overrides": {}})


def set_override(key: str, distributor: str, brand: str, months_map: dict[str, float], note: str = "", user: str = "") -> dict:
    data = get_overrides()
    overrides = dict(data.get("overrides", {}))
    clean_months = {str(m): max(0.0, float(v)) for m, v in months_map.items()}
    entry = {
        "key": key,
        "distributor": distributor,
        "brand": brand,
        "months": clean_months,
        "note": note.strip(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": user,
    }
    overrides[key] = entry
    write_snapshot("distributor_overrides", {"overrides": overrides})
    return entry


def delete_override(key: str) -> bool:
    data = get_overrides()
    overrides = dict(data.get("overrides", {}))
    if key not in overrides:
        return False
    overrides.pop(key)
    write_snapshot("distributor_overrides", {"overrides": overrides})
    return True


def get_events() -> dict:
    data = snapshot("planned_events", {"events": []})
    events = sorted(data.get("events", []), key=lambda item: (item.get("month") or "", item.get("created_at") or ""))
    return {"events": events}


def add_event(event: dict) -> dict:
    data = get_events()
    events = list(data.get("events", []))
    events.append(event)
    events.sort(key=lambda item: (item.get("month") or "", item.get("created_at") or ""))
    write_snapshot("planned_events", {"events": events})
    return event


def delete_event(event_id: str) -> bool:
    data = get_events()
    events = list(data.get("events", []))
    kept = [item for item in events if item.get("id") != event_id]
    if len(kept) == len(events):
        return False
    write_snapshot("planned_events", {"events": kept})
    return True


def get_batch_sizes() -> dict:
    return snapshot("batch_sizes", {"items": {}})


def apply_batch_rounding(raw_need: float, batch_size: float | None) -> tuple[int, float]:
    """Round positive production need up to multiples of 1/4 mixer batch size."""
    val = float(raw_need or 0.0)
    if val <= 0:
        return 0, 0.0
    if batch_size is None or float(batch_size) <= 0:
        return int(round(val)), 0.0
    step = float(batch_size) / 4.0
    rounded = int(round(math.ceil((val - 1e-9) / step) * step))
    return rounded, round(step, 2)


def set_batch_size(code: str, batch_size: float, note: str = "", user: str = "") -> dict:
    data = get_batch_sizes()
    items = dict(data.get("items", {}))
    clean_code = str(code).strip()
    entry = {
        "code": clean_code,
        "batch_size": round(float(batch_size), 2),
        "min_batch_qty": round(float(batch_size) / 4.0, 2),
        "note": str(note or "").strip(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": user,
    }
    items[clean_code] = entry
    write_snapshot("batch_sizes", {"updated_at": entry["updated_at"], "updated_by": user, "items": items})
    return entry


def bulk_set_batch_sizes(entries: list[dict], user: str = "", replace: bool = False) -> dict:
    data = get_batch_sizes()
    items = {} if replace else dict(data.get("items", {}))
    now_iso = datetime.now(timezone.utc).isoformat()
    count = 0
    for it in entries:
        c = str(it.get("code") or "").strip()
        bs = float(it.get("batch_size") or 0.0)
        if not c or bs <= 0:
            continue
        items[c] = {
            "code": c,
            "batch_size": round(bs, 2),
            "min_batch_qty": round(bs / 4.0, 2),
            "note": str(it.get("note") or "").strip(),
            "updated_at": now_iso,
            "updated_by": user,
        }
        count += 1
    write_snapshot("batch_sizes", {"updated_at": now_iso, "updated_by": user, "items": items})
    return {"saved": count, "total": len(items), "items": items}


def delete_batch_size(code: str) -> bool:
    data = get_batch_sizes()
    items = dict(data.get("items", {}))
    clean_code = str(code).strip()
    if clean_code not in items:
        return False
    items.pop(clean_code)
    write_snapshot("batch_sizes", {"updated_at": datetime.now(timezone.utc).isoformat(), "items": items})
    return True


def effective_plan(plan: dict) -> dict:
    """Apply active BI distributor overrides and planned events cleanly onto a copy of plan."""
    root = data_root()
    months = sorted(plan["overview"]["months"])
    cache_key = (
        str(root),
        _mtime(root / "plan.json"),
        _mtime(root / "distributors.json"),
        _mtime(root / "distributor_overrides.json"),
        _mtime(root / "planned_events.json"),
        _mtime(root / "batch_sizes.json"),
    )
    with _CACHE_LOCK:
        cached = _EFFECTIVE_CACHE.get(cache_key)
        if cached is not None:
            return cached

    overrides = get_overrides().get("overrides", {})
    events = get_events().get("events", [])
    batch_sizes = get_batch_sizes().get("items", {})
    active_events = [
        ev for ev in events
        if ev.get("apply_to_forecast") and float(ev.get("expected_lift_pct") or 0.0) != 0.0 and ev.get("month") in months
    ]
    if not overrides and not active_events and not batch_sizes:
        return plan

    dist_doc = snapshot("distributors", {"rows": []})
    dist_by_key = {row["key"]: row for row in dist_doc.get("rows", [])}
    sku_b2b_delta = {}
    override_delta_units = 0.0
    matched_overrides = 0
    for key, ov in overrides.items():
        dist_row = dist_by_key.get(key)
        if not dist_row or not dist_row.get("sku_basket"):
            continue
        basket = dist_row["sku_basket"]
        base_fc = dist_row.get("forecast", {})
        row_has_delta = False
        for m, target_val in ov.get("months", {}).items():
            if m not in months:
                continue
            delta = float(target_val) - float(base_fc.get(m, 0.0) or 0.0)
            if abs(delta) > 1e-6:
                row_has_delta = True
            override_delta_units += delta
            for item in basket:
                code = item["code"]
                sku_b2b_delta[(code, m)] = sku_b2b_delta.get((code, m), 0.0) + delta * float(item["share"])
        if row_has_delta:
            matched_overrides += 1

    new_products = []
    tot_h = 0.0
    tot_b = 0.0
    tot_e = 0.0
    tot_need = 0.0
    prod_skus = 0
    rev_skus = 0
    monthly_h = {m: 0.0 for m in months}
    monthly_b = {m: 0.0 for m in months}
    monthly_e = {m: 0.0 for m in months}

    for product in plan["products"]:
        row = dict(product)
        if row.get("has_forecast"):
            brand = str(row.get("brand") or "").strip().lower()
            category = str(row.get("category") or "").strip().lower()
            code = row["code"]
            h_sum = 0.0
            b_sum = 0.0
            e_sum = 0.0
            for m in months:
                hv = float(row.get(f"hybrid_{m}", 0.0) or 0.0)
                bv = max(0.0, float(row.get(f"b2b_{m}", 0.0) or 0.0) + sku_b2b_delta.get((code, m), 0.0))
                ev_qty = float(row.get(f"export_{m}", 0.0) or 0.0)
                for ev in active_events:
                    if ev["month"] != m:
                        continue
                    scope = str(ev.get("scope") or "").strip().lower()
                    if scope not in ("", "همه", "all", "*") and scope not in (brand, category):
                        continue
                    mult = max(0.0, 1.0 + float(ev["expected_lift_pct"]) / 100.0)
                    ch = ev.get("channel", "all")
                    if ch in ("all", "hybrid"):
                        hv *= mult
                    if ch in ("all", "b2b"):
                        bv *= mult
                row[f"hybrid_{m}"] = hv
                row[f"b2b_{m}"] = bv
                h_sum += hv
                b_sum += bv
                e_sum += ev_qty
                monthly_h[m] += hv
                monthly_b[m] += bv
                monthly_e[m] += ev_qty
            row["hybrid_3m"] = h_sum
            row["b2b_3m"] = b_sum
            row["export_3m"] = e_sum
            row["demand_3m"] = h_sum + b_sum + e_sum
            inv_tot = float(row.get("factory_stock_1_4") or 0.0) + float(row.get("branch_stock") or 0.0)
            raw_need = 0.0 if row.get("inactive") else float(round(max(0.0, row["demand_3m"] + float(row.get("safety") or 0.0) - inv_tot)))
            bs_entry = batch_sizes.get(code)
            need, min_batch = apply_batch_rounding(raw_need, bs_entry.get("batch_size") if bs_entry else None)
            row["raw_production_need"] = raw_need
            row["production_need"] = float(need)
            if bs_entry:
                row["batch_size"] = float(bs_entry.get("batch_size") or 0.0)
                row["min_batch_qty"] = float(min_batch)
        elif batch_sizes.get(str(row.get("code") or "")):
            bs_entry = batch_sizes[str(row["code"])]
            raw_need = float(row.get("production_need") or 0.0)
            need, min_batch = apply_batch_rounding(raw_need, bs_entry.get("batch_size"))
            row["raw_production_need"] = raw_need
            row["production_need"] = float(need)
            row["batch_size"] = float(bs_entry.get("batch_size") or 0.0)
            row["min_batch_qty"] = float(min_batch)
        tot_h += float(row.get("hybrid_3m") or 0.0)
        tot_b += float(row.get("b2b_3m") or 0.0)
        tot_e += float(row.get("export_3m") or 0.0)
        tot_need += float(row.get("production_need") or 0.0)
        if (row.get("production_need") or 0.0) > 0:
            prod_skus += 1
            if row.get("review"):
                rev_skus += 1
        new_products.append(row)

    new_overview = {
        **plan["overview"],
        "totals": {
            **plan["overview"]["totals"],
            "hybrid_3m": tot_h,
            "b2b_3m": tot_b,
            "export_3m": tot_e,
            "demand_3m": tot_h + tot_b + tot_e,
            "production_need": tot_need,
        },
        "production_skus": prod_skus,
        "review_skus": rev_skus,
        "monthly": [{"month": m, "hybrid": monthly_h[m], "b2b": monthly_b[m], "export": monthly_e[m]} for m in months],
        "adjustments": {
            "override_count": len(overrides),
            "matched_overrides": matched_overrides,
            "override_delta_units": round(override_delta_units, 1),
            "applied_events_count": len(active_events),
        },
    }
    adjusted = {**plan, "overview": new_overview, "products": new_products}
    with _CACHE_LOCK:
        _EFFECTIVE_CACHE.clear()
        _EFFECTIVE_CACHE[cache_key] = adjusted
    return adjusted


def snapshot(name, default=None):
    path = data_root() / f"{name}.json"
    try:
        return _read(path, path.stat().st_mtime_ns)
    except FileNotFoundError:
        return default


def _parse_usd_number(value) -> float | None:
    if value is None:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", str(value))
    if not cleaned:
        return None
    try:
        num = float(cleaned)
    except ValueError:
        return None
    return num if num == num else None


def live_usd(force: bool = False, ttl: float = 60.0) -> dict | None:
    """Fetch the real-time free-market USD rate from TGJU with a short TTL cache."""
    now_mono = time.monotonic()
    with _USD_LOCK:
        cached_data = _USD_CACHE["data"]
        cached_at = _USD_CACHE["fetched_at"]
    if not force and cached_data is not None and (now_mono - cached_at) < ttl:
        return cached_data

    try:
        req = urllib.request.Request(
            TGJU_LIVE_URL,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        item = (payload.get("current") or {}).get("price_dollar_rl") or {}
        rial = _parse_usd_number(item.get("p"))
        if not rial or rial <= 0:
            raise ValueError("Missing or non-positive USD quote")
        high_rial = _parse_usd_number(item.get("h"))
        low_rial = _parse_usd_number(item.get("l"))
        raw_diff = _parse_usd_number(item.get("d")) or 0.0
        raw_pct = _parse_usd_number(item.get("dp")) or 0.0
        dt = str(item.get("dt") or "").strip().lower()
        sign = -1.0 if dt == "low" else 1.0
        ts = str(item.get("ts") or "").strip()
        if ts:
            updated_at = ts.replace(" ", "T") + "+03:30"
            date_str = ts[:10]
        else:
            now_ir = datetime.now(TEHRAN)
            updated_at = now_ir.isoformat(timespec="seconds")
            date_str = now_ir.date().isoformat()
        quote = {
            "rial": rial,
            "high_rial": high_rial,
            "low_rial": low_rial,
            "change_rial": sign * abs(raw_diff),
            "change_pct": round(sign * abs(raw_pct), 2),
            "direction": dt or "flat",
            "date": date_str,
            "updated_at": updated_at,
            "time_fa": str(item.get("t") or ""),
            "live": True,
            "source": "https://www.tgju.org/profile/price_dollar_rl",
        }
        with _USD_LOCK:
            _USD_CACHE["data"] = quote
            _USD_CACHE["fetched_at"] = time.monotonic()
        return quote
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        LOG.warning("Live USD fetch failed: %s: %s", type(error).__name__, error)
        if cached_data is not None:
            is_fresh = (time.monotonic() - cached_at) < 600.0
            return {**cached_data, "live": is_fresh}
        return None


def external_with_live_usd(force: bool = False) -> dict:
    """Merge the cached 12-month external snapshot with the live intraday TGJU USD rate."""
    base = snapshot("external", {}) or {}
    saved_usd = base.get("usd") if isinstance(base.get("usd"), dict) else {}
    quote = live_usd(force=force)
    if quote is None:
        return base
    merged_usd = {
        **saved_usd,
        **quote,
        "trend": saved_usd.get("trend", []),
    }
    return {**base, "usd": merged_usd}


def stamp(mode, state, message=None):
    path = data_root() / f"{mode}_status.json"
    record = {"state": state, "at": datetime.now(timezone.utc).isoformat()}
    if message:
        record["message"] = message
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        json.dump(record, stream, ensure_ascii=False)
    try:
        os.replace(stream.name, path)
    finally:
        Path(stream.name).unlink(missing_ok=True)


def _decode_output(data):
    if not data:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def _format_process_error(header, stdout, stderr):
    err = _decode_output(stderr).strip()
    out = _decode_output(stdout).strip()
    detail = f"{header}\n--- stderr ---\n{err[-6000:]}\n--- stdout ---\n{out[-2000:]}"
    excerpt = (err or out)[-500:].replace("\n", " | ")
    return detail, excerpt


def _write_error_log(root, mode, detail):
    path = root / f"{mode}_last_error.log"
    stamp_utc = datetime.now(timezone.utc).isoformat()
    tmp_name = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            tmp_name = stream.name
            stream.write(f"[{stamp_utc}] {detail.strip()}\n")
        os.replace(tmp_name, path)
    except OSError:
        LOG.exception("Could not write production forecast error log")
    finally:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)


def _stamp_failed(mode):
    try:
        stamp(mode, "failed", "به‌روزرسانی کامل نشد. آخرین دادهٔ معتبر نمایش داده می‌شود.")
    except OSError:
        LOG.exception("Could not publish production forecast status")


def execute(mode):
    root = data_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        stamp(mode, "running")
        package = PROJECT / "forecast"
        venv = PROJECT / ".venv-runtime" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        python = settings.forecast_python or (str(venv) if venv.is_file() else sys.executable)
        runner = package / "scripts" / "refresh_production_dashboard.py"
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "2"}
        result = subprocess.run(
            [python, "-X", "utf8", "-B", str(runner), mode, "--data-root", str(root)],
            cwd=PROJECT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=1800 if mode == "market" else 900,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            detail, excerpt = _format_process_error(f"returncode={result.returncode}", result.stdout, result.stderr)
            _write_error_log(root, mode, detail)
            LOG.warning("Production forecast %s failed (rc=%s): %s", mode, result.returncode, excerpt)
            _stamp_failed(mode)
            return
        stamp(mode, "ok")
    except subprocess.TimeoutExpired as error:
        detail, excerpt = _format_process_error(f"timeout={error.timeout}s", error.stdout, error.stderr)
        _write_error_log(root, mode, detail)
        LOG.warning("Production forecast %s timed out after %ss: %s", mode, error.timeout, excerpt)
        _stamp_failed(mode)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        _write_error_log(root, mode, f"{type(error).__name__}: {error}")
        LOG.warning("Production forecast %s failed: %s: %s", mode, type(error).__name__, error)
        _stamp_failed(mode)
    finally:
        LOCKS[mode].release()


def launch(mode, *, background):
    if not LOCKS[mode].acquire(blocking=False):
        return False
    if background:
        Thread(target=execute, args=(mode,), name=f"forecast-{mode}", daemon=True).start()
    else:
        execute(mode)
    return True


def run_scheduled_plan():
    launch("refresh", background=False)


def run_scheduled_market():
    launch("market", background=False)


def status(mode):
    if LOCKS[mode].locked():
        return {"state": "running"}
    saved = snapshot(f"{mode}_status", {"state": "waiting"})
    if saved.get("state") == "running":
        return {**saved, "state": "failed", "message": "اجرای قبلی متوقف شده است. به‌روزرسانی را دوباره اجرا کنید."}
    return saved


HORIZONS = (1, 2, 3, 4, 6, 12)


def _safety_cap_pct(product: dict) -> float:
    classes = (str(product.get("hybrid_class") or ""), str(product.get("b2b_class") or ""))
    if "A" in classes:
        return 0.30
    if "B" in classes:
        return 0.25
    return 0.15


def _monthly_schedule(product, months):
    """Allocate a single SKU's production across published months."""
    inventory = product["factory_stock_1_4"] + product["branch_stock"]
    inactive = bool(product.get("inactive")) or not product.get("has_forecast")
    cap_pct = _safety_cap_pct(product)
    cumulative = 0.0
    produced = 0
    rows = []
    for index, month in enumerate(months, start=1):
        hybrid = float(product.get(f"hybrid_{month}", 0) or 0)
        b2b = float(product.get(f"b2b_{month}", 0) or 0)
        export = float(product.get(f"export_{month}", 0) or 0)
        monthly = hybrid + b2b + export
        cumulative += monthly
        raw_safety = float(product.get("safety_3") or 0.0) * (index / 3) ** 0.5 if product.get("has_forecast") else 0.0
        safety = min(raw_safety, cap_pct * max(0.0, cumulative))
        target = 0 if inactive else round(max(0.0, cumulative + safety - inventory))
        addition = max(0, target - produced)
        produced += addition
        rows.append({
            "month": month, "hybrid": hybrid, "b2b": b2b, "export": export, "total": monthly,
            "cumulative_demand": cumulative, "safety": safety,
            "cumulative_need": produced, "monthly_need": addition,
        })
    return rows


def product_horizons(product, months, seasonality=None, batch_sizes=None):
    """Compute demand, safety stock, and production need for 1, 2, 3, 4, 6, and 12 months."""
    schedule = _monthly_schedule(product, months)
    inventory = product["factory_stock_1_4"] + product["branch_stock"]
    inactive = bool(product.get("inactive")) or not product.get("has_forecast")
    cap_pct = _safety_cap_pct(product)
    bs_map = batch_sizes if batch_sizes is not None else get_batch_sizes().get("items", {})
    bs_entry = bs_map.get(str(product.get("code") or ""))
    batch_size = float(bs_entry.get("batch_size") or 0.0) if bs_entry else 0.0
    published_months = len(months)
    published_demand = schedule[-1]["cumulative_demand"] if schedule else 0.0
    hyb_s = (seasonality or {}).get("hybrid") or [1.0] * 12
    b2b_s = (seasonality or {}).get("b2b") or [1.0] * 12
    pub_idx = [int(m.split("/")[1]) - 1 for m in months] if months else []
    h_pub = sum(float(product.get(f"hybrid_{m}", 0) or 0) for m in months)
    b_pub = sum(float(product.get(f"b2b_{m}", 0) or 0) for m in months)
    e_pub = sum(float(product.get(f"export_{m}", 0) or 0) for m in months)
    h_smean = (sum(hyb_s[i] for i in pub_idx) / len(pub_idx)) if pub_idx else 1.0
    b_smean = (sum(b2b_s[i] for i in pub_idx) / len(pub_idx)) if pub_idx else 1.0
    h_mo = (h_pub / published_months) / max(h_smean, 1e-9) if published_months else 0.0
    b_mo = (b_pub / published_months) / max(b_smean, 1e-9) if published_months else 0.0
    e_mo = (e_pub / published_months) if published_months else 0.0
    raw_dom_annual = (h_mo + b_mo) * 12.0
    annual_base = float(product.get("annual_base") or 0.0)
    dom_annual_base = max(0.0, annual_base - float(product.get("export_12m_actual") or 0.0))
    scale = (1.25 * dom_annual_base / raw_dom_annual) if (dom_annual_base >= 500.0 and raw_dom_annual > 1.25 * dom_annual_base) else 1.0

    out = {
        "monthly_breakdown": schedule,
        "batch_size": batch_size,
        "min_batch_qty": round(batch_size / 4.0, 2) if batch_size > 0 else 0.0,
    }
    for h in HORIZONS:
        if not product.get("has_forecast"):
            demand = 0.0
            safety = 0.0
        elif h <= published_months:
            demand = schedule[h - 1]["cumulative_demand"]
            safety = schedule[h - 1]["safety"]
        else:
            if h == 12:
                demand = raw_dom_annual * scale + e_mo * 12.0
            else:
                ext_idx = [(pub_idx[-1] + k) % 12 for k in range(1, h - published_months + 1)]
                dom_demand = h_pub + b_pub + h_mo * sum(hyb_s[i] for i in ext_idx) + b_mo * sum(b2b_s[i] for i in ext_idx)
                demand = dom_demand * scale + e_pub + e_mo * (h - published_months)
            safety = min(float(product.get("safety_3") or 0.0), cap_pct * max(0.0, demand))
        raw_need = 0 if inactive else round(max(0.0, demand + safety - inventory))
        need, _ = apply_batch_rounding(raw_need, batch_size)
        out[f"demand_{h}"] = demand
        out[f"safety_{h}"] = safety
        out[f"raw_production_need_{h}"] = raw_need
        out[f"production_need_{h}"] = need
    return out


def overview_horizons(plan):
    """Aggregate demand, safety stock, and production need across 1, 2, 3, 4, 6, and 12 months."""
    months = sorted(plan["overview"]["months"])
    seasonality = plan["overview"].get("seasonality")
    by_h = {
        str(h): {"horizon": h, "need": 0, "skus": 0, "demand": 0.0, "safety": 0.0, "estimated": h > len(months)}
        for h in HORIZONS
    }
    for product in plan["products"]:
        hz = product_horizons(product, months, seasonality=seasonality)
        for h in HORIZONS:
            bucket = by_h[str(h)]
            need = hz[f"production_need_{h}"]
            bucket["need"] += need
            bucket["skus"] += int(need > 0)
            bucket["demand"] += hz[f"demand_{h}"]
            bucket["safety"] += hz[f"safety_{h}"]
    return {
        "horizons": list(HORIZONS),
        "production_by_horizon": by_h,
        "safety_totals": {f"safety_{h}": by_h[str(h)]["safety"] for h in HORIZONS},
    }


def category_production(plan, period, selected):
    """Allocate each SKU's production over published months, then aggregate categories."""
    months = sorted(plan["overview"]["months"])

    def bucket(month):
        year, number = month.split("/")
        if period == "monthly":
            return month
        if period == "quarterly":
            return f"{year}-Q{(int(number) - 1) // 3 + 1}"
        return year

    periods = list(dict.fromkeys(bucket(month) for month in months))
    selected = selected or periods[0]
    if selected not in periods:
        raise ValueError("Unknown production period")
    covered = set(month for month in months if bucket(month) == selected)
    categories = {}
    for product in plan["products"]:
        if not product.get("has_forecast"):
            continue
        name = product.get("category") or "دسته‌بندی نشده"
        row = categories.setdefault(name, {"category": name, "products": 0, "production_skus": 0,
                                          "production_need": 0, "demand": 0.0})
        needed = 0
        demand = 0.0
        for item in _monthly_schedule(product, months):
            if item["month"] in covered:
                needed += item["monthly_need"]
                demand += item["total"]
        row["products"] += 1
        row["production_skus"] += int(needed > 0)
        row["production_need"] += needed
        row["demand"] += demand
    rows = sorted(categories.values(), key=lambda row: row["production_need"], reverse=True)
    expected = {"monthly": 1, "quarterly": 3, "annual": 12}[period]
    return {"period": period, "selected": selected, "periods": periods, "months": [m for m in months if m in covered],
            "covered_months": len(covered), "expected_months": expected,
            "complete": len(covered) == expected, "rows": rows,
            "total_production": sum(row["production_need"] for row in rows)}


_MRP_CACHE = {}


def mrp_available_stores(mrp_doc: dict) -> list[dict]:
    """Return every Rahkaran store holding MRP ingredients with its name and default healthy flag."""
    default_set = set(str(s) for s in mrp_doc.get("active_stores", []))
    stores = {}
    for ing in mrp_doc.get("ingredients", {}).values():
        for st in ing.get("stores", []):
            code = str(st.get("store") or "")
            if not code:
                continue
            entry = stores.setdefault(
                code,
                {
                    "store": code,
                    "store_name": str(st.get("store_name") or code),
                    "active_default": code in default_set,
                    "part_count": 0,
                },
            )
            entry["part_count"] += 1
    return sorted(stores.values(), key=lambda x: (not x["active_default"], -x["part_count"], x["store"]))


def apply_production_scope(plan: dict, scope: str = "18m") -> dict:
    """Filter forecast demand & production recommendations to recently produced SKUs (12m or 18m)."""
    if scope not in ("12m", "18m"):
        return plan
    flag = f"produced_{scope}"
    months = sorted(plan["overview"]["months"])
    new_products = []
    tot_h = tot_b = tot_e = tot_need = 0.0
    safety_totals = {f"safety_{h}": 0.0 for h in HORIZONS}
    monthly_h = {m: 0.0 for m in months}
    monthly_b = {m: 0.0 for m in months}
    monthly_e = {m: 0.0 for m in months}
    sku_count = prod_skus = rev_skus = excluded_skus = 0

    for prod in plan["products"]:
        row = dict(prod)
        active_in_scope = bool(row.get(flag, True))
        if not active_in_scope:
            if row.get("has_forecast"):
                excluded_skus += 1
            row["scope_excluded"] = True
            row["has_forecast"] = False
            row["production_need"] = 0.0
            row["hybrid_3m"] = 0.0
            row["b2b_3m"] = 0.0
            row["export_3m"] = 0.0
            row["demand_3m"] = 0.0
            row["safety"] = 0.0
            for m in months:
                row[f"hybrid_{m}"] = 0.0
                row[f"b2b_{m}"] = 0.0
                row[f"export_{m}"] = 0.0
            for h in HORIZONS:
                row[f"safety_{h}"] = 0.0
        else:
            row["scope_excluded"] = False
            if row.get("has_forecast"):
                sku_count += 1
                for m in months:
                    monthly_h[m] += float(row.get(f"hybrid_{m}") or 0.0)
                    monthly_b[m] += float(row.get(f"b2b_{m}") or 0.0)
                    monthly_e[m] += float(row.get(f"export_{m}") or 0.0)
            tot_h += float(row.get("hybrid_3m") or 0.0)
            tot_b += float(row.get("b2b_3m") or 0.0)
            tot_e += float(row.get("export_3m") or 0.0)
            need = float(row.get("production_need") or 0.0)
            tot_need += need
            for h in HORIZONS:
                safety_totals[f"safety_{h}"] += float(row.get(f"safety_{h}") or 0.0)
            if need > 0:
                prod_skus += 1
                if row.get("review"):
                    rev_skus += 1
        new_products.append(row)

    new_overview = {
        **plan["overview"],
        "scope": scope,
        "excluded_old_skus": excluded_skus,
        "sku_count": sku_count,
        "production_skus": prod_skus,
        "review_skus": rev_skus,
        "totals": {
            **plan["overview"]["totals"],
            "hybrid_3m": tot_h,
            "b2b_3m": tot_b,
            "export_3m": tot_e,
            "demand_3m": tot_h + tot_b + tot_e,
            "production_need": tot_need,
            **safety_totals,
        },
        "monthly": [{"month": m, "hybrid": monthly_h[m], "b2b": monthly_b[m], "export": monthly_e[m]} for m in months],
    }
    return {**plan, "overview": new_overview, "products": new_products}


def _non_bom_horizon_demand(ing: dict, horizon: int, months: list[str], seasonality: dict | None) -> float:
    """Forecast demand + ABC-capped safety stock for a non-BOM item using deseasonalized monthly outflow."""
    nb = ing.get("non_bom_forecast") or {}
    base = float(nb.get("monthly_base") or 0.0)
    if base <= 0:
        return 0.0
    sd = float(nb.get("monthly_sd") or 0.0)
    abc = str(nb.get("abc_class") or "C")
    hyb_s = (seasonality or {}).get("hybrid") or [1.0] * 12
    b2b_s = (seasonality or {}).get("b2b") or [1.0] * 12
    season_12 = [(float(h) + float(b)) / 2.0 for h, b in zip(hyb_s, b2b_s)]
    pub_idx = [int(m.split("/")[1]) - 1 for m in months] if months else []
    if not pub_idx:
        demand = base * horizon
    else:
        idxs = list(pub_idx[:horizon])
        if horizon > len(idxs):
            last_i = idxs[-1]
            for k in range(1, horizon - len(idxs) + 1):
                idxs.append((last_i + k) % 12)
        demand = sum(base * (season_12[i] if 0 <= i < len(season_12) and season_12[i] > 0 else 1.0) for i in idxs)
    cap_pct = 0.30 if abc == "A" else (0.25 if abc == "B" else 0.15)
    safety = min(sd * (horizon ** 0.5), cap_pct * max(0.0, demand))
    return round(max(0.0, demand + safety), 2)


def compute_mrp(
    plan: dict,
    mrp_doc: dict,
    horizon: int,
    *,
    selected_stores: list[str] | None = None,
    manual_items: list[dict] | None = None,
    scope: str = "18m",
    include_all_scope_for_excel: bool = False,
) -> dict:
    """Explode forecast or manual production needs through main BOMs (IsMajor=1) against selected stores."""
    if horizon not in HORIZONS:
        raise ValueError("Invalid MRP horizon")
    default_stores = [str(s) for s in mrp_doc.get("active_stores", [])]
    selected_list = default_stores if selected_stores is None else [str(s).strip() for s in selected_stores if str(s).strip()]
    selected_set = set(selected_list)
    is_manual = manual_items is not None

    root = data_root()
    cache_key = None
    if not is_manual and not include_all_scope_for_excel:
        cache_key = (
            str(root),
            _mtime(root / "plan.json"),
            _mtime(root / "mrp_data.json"),
            _mtime(root / "distributor_overrides.json"),
            _mtime(root / "planned_events.json"),
            _mtime(root / "batch_sizes.json"),
            int(horizon),
            tuple(sorted(selected_set)),
            str(scope),
        )
        with _CACHE_LOCK:
            cached = _MRP_CACHE.get(cache_key)
            if cached is not None:
                return cached

    eff_full = effective_plan(plan)
    eff = apply_production_scope(eff_full, scope)
    months = sorted(eff["overview"]["months"])
    seasonality = eff["overview"].get("seasonality")
    batch_sizes = get_batch_sizes().get("items", {})
    sku_bom = mrp_doc.get("sku_bom", {})
    ingredients = mrp_doc.get("ingredients", {})
    raw_plan_by_code = {str(p["code"]): p for p in eff_full["products"]}
    plan_by_code = {str(p["code"]): p for p in eff["products"]}

    req_by_ing = {code: 0.0 for code in ingredients}
    demand_source = {code: "bom" for code in ingredients}
    drivers_by_ing = {code: [] for code in ingredients}
    skus_with_need = 0
    skus_with_bom = 0
    skus_missing_bom = 0
    missing_bom_units = 0.0
    total_planned_units = 0.0

    sku_meta_hz: dict[str, dict] = {}
    if is_manual:
        merged_manual = {}
        for item in manual_items:
            c = str(item.get("code") or "").strip()
            q = float(item.get("qty") or 0.0)
            if c and q > 0:
                merged_manual[c] = merged_manual.get(c, 0.0) + q
        sku_targets = list(merged_manual.items())
    else:
        sku_targets = []
        for prod in eff["products"]:
            if not prod.get("has_forecast"):
                continue
            hz = product_horizons(prod, months, seasonality=seasonality, batch_sizes=batch_sizes)
            need = float(hz.get(f"production_need_{horizon}") or 0.0)
            if need > 0:
                c_str = str(prod["code"])
                sku_targets.append((c_str, need))
                sku_meta_hz[c_str] = {
                    "raw_qty": float(hz.get(f"raw_production_need_{horizon}") or need),
                    "batch_size": float(hz.get("batch_size") or 0.0),
                    "min_batch_qty": float(hz.get("min_batch_qty") or 0.0),
                }

    plan_rows = []
    bom_rows = []
    seen_excel_skus = set()
    for sku_code, sku_need in sku_targets:
        if sku_need <= 0:
            continue
        skus_with_need += 1
        total_planned_units += sku_need
        bom = sku_bom.get(sku_code)
        p_meta = plan_by_code.get(sku_code) or {}
        hz_meta = sku_meta_hz.get(sku_code, {})
        sku_name = str(p_meta.get("name") or (bom.get("bom_title") if bom else "") or sku_code)
        seen_excel_skus.add(sku_code)
        plan_rows.append({
            "code": sku_code,
            "name": sku_name,
            "brand": str(p_meta.get("brand") or ""),
            "qty": round(sku_need, 1),
            "raw_qty": round(float(hz_meta.get("raw_qty", sku_need)), 1),
            "batch_size": float(hz_meta.get("batch_size") or 0.0),
            "min_batch_qty": float(hz_meta.get("min_batch_qty") or 0.0),
            "has_bom": bool(bom),
        })
        if not bom:
            skus_missing_bom += 1
            missing_bom_units += sku_need
            continue
        skus_with_bom += 1
        for ing_code, qty_per_unit in bom.get("items", []):
            if ing_code not in req_by_ing:
                continue
            amt = sku_need * float(qty_per_unit)
            if amt <= 0:
                continue
            req_by_ing[ing_code] += amt
            drivers_by_ing[ing_code].append({
                "code": sku_code,
                "name": sku_name,
                "sku_need": round(sku_need, 1),
                "raw_sku_need": round(float(hz_meta.get("raw_qty", sku_need)), 1),
                "batch_size": float(hz_meta.get("batch_size") or 0.0),
                "qty_per_unit": float(qty_per_unit),
                "req_qty": round(amt, 2),
            })
            ing_m = ingredients.get(ing_code) or {}
            bom_rows.append({
                "sku_code": sku_code,
                "sku_name": sku_name,
                "sku_qty": round(sku_need, 1),
                "ing_code": ing_code,
                "ing_name": str(ing_m.get("name") or ""),
                "unit": str(ing_m.get("unit") or "عدد"),
                "qty_per_unit": float(qty_per_unit),
                "req_qty": round(amt, 2),
            })

    # For Excel live-formula workbook: also include all active-scope BOM-backed products (qty=0)
    # so the planner can manually type quantities for ANY active product in Sheet 2 (Plan)!
    if include_all_scope_for_excel:
        for prod in eff["products"]:
            if not prod.get("has_forecast"):
                continue
            sku_code = str(prod["code"])
            if sku_code in seen_excel_skus:
                continue
            bom = sku_bom.get(sku_code)
            if not bom:
                continue
            sku_name = str(prod.get("name") or bom.get("bom_title") or sku_code)
            plan_rows.append({
                "code": sku_code,
                "name": sku_name,
                "brand": str(prod.get("brand") or ""),
                "qty": 0.0,
                "has_bom": True,
            })
            for ing_code, qty_per_unit in bom.get("items", []):
                if ing_code not in req_by_ing:
                    continue
                ing_m = ingredients.get(ing_code) or {}
                bom_rows.append({
                    "sku_code": sku_code,
                    "sku_name": sku_name,
                    "sku_qty": 0.0,
                    "ing_code": ing_code,
                    "ing_name": str(ing_m.get("name") or ""),
                    "unit": str(ing_m.get("unit") or "عدد"),
                    "qty_per_unit": float(qty_per_unit),
                    "req_qty": 0.0,
                })

    # Forecast demand for non-BOM items (using forecast plan if present, else deseasonalized outflow forecast)
    if not is_manual:
        for code, ing in ingredients.items():
            if not ing.get("is_non_bom"):
                continue
            if req_by_ing.get(code, 0.0) > 0:
                continue
            p_raw = raw_plan_by_code.get(code)
            if p_raw and p_raw.get("has_forecast"):
                hz = product_horizons(p_raw, months, seasonality=seasonality, batch_sizes=batch_sizes)
                req_by_ing[code] = round(
                    float(hz.get(f"demand_{horizon}") or 0.0) + float(hz.get(f"safety_{horizon}") or 0.0), 2
                )
                demand_source[code] = "forecast_plan"
            else:
                req_by_ing[code] = _non_bom_horizon_demand(ing, horizon, months, seasonality)
                demand_source[code] = "outflow_forecast"

    rows = []
    by_kind = {
        "raw": {"to_buy": 0, "total": 0},
        "packaging": {"to_buy": 0, "total": 0},
        "non_bom": {"to_buy": 0, "total": 0},
        "other": {"to_buy": 0, "total": 0},
    }
    by_group: dict[str, dict] = {}
    by_supplier: dict[str, dict] = {}
    to_buy_count = 0
    covered_count = 0
    open_pr_covered_count = 0

    for code, ing in ingredients.items():
        is_nb = bool(ing.get("is_non_bom"))
        req = round(float(req_by_ing.get(code, 0.0)), 2)
        ing_stores = ing.get("stores", [])
        eff_stores = (selected_set | {"4"}) if (is_nb and selected_stores is None) else selected_set
        cur = max(0.0, sum(float(s.get("qty") or 0.0) for s in ing_stores if str(s.get("store")) in eff_stores))
        excl = sum(float(s.get("qty") or 0.0) for s in ing_stores if str(s.get("store")) not in eff_stores)
        weighing = round(float(ing.get("weighing_stock") or 0.0), 2)
        gross_shortage = round(max(0.0, req - cur), 2)
        open_pr = round(float(ing.get("open_pr_qty") or 0.0), 2)
        net_buy = round(max(0.0, gross_shortage - open_pr), 2)
        cov_pct = round(min(100.0, 100.0 * (cur + open_pr) / req), 1) if req > 0 else 100.0
        status = "buy" if net_buy > 0 else ("covered" if req > 0 else "unused")
        kind = ing.get("kind") or "other"
        item_group = str(ing.get("item_group") or "سایر اقلام")
        bucket = by_kind.setdefault(kind, {"to_buy": 0, "total": 0})
        bucket["total"] += 1
        if is_nb:
            by_kind["non_bom"]["total"] += 1
        gb = by_group.setdefault(item_group, {"group": item_group, "kind": kind, "to_buy": 0, "total": 0})
        gb["total"] += 1
        if status == "buy":
            to_buy_count += 1
            bucket["to_buy"] += 1
            if is_nb:
                by_kind["non_bom"]["to_buy"] += 1
            gb["to_buy"] += 1
        elif status == "covered":
            covered_count += 1
            if gross_shortage > 0 and open_pr >= gross_shortage:
                open_pr_covered_count += 1

        ing_suppliers = [str(s) for s in (ing.get("suppliers") or []) if str(s).strip()]
        for sup_name in ing_suppliers:
            sb = by_supplier.setdefault(sup_name, {"supplier": sup_name, "total": 0, "to_buy": 0, "in_transit": 0})
            sb["total"] += 1
            if status == "buy":
                sb["to_buy"] += 1
            if open_pr > 0:
                sb["in_transit"] += 1

        drv = sorted(drivers_by_ing.get(code, []), key=lambda d: d["req_qty"], reverse=True)
        # Derive dominant finished-good brand & category for this ingredient from its top driver(s)
        top_brand = ""
        top_cat = ""
        for d in drv:
            pm = plan_by_code.get(d["code"]) or {}
            if not top_brand and pm.get("brand"):
                top_brand = str(pm["brand"]).strip()
            if not top_cat and pm.get("category"):
                top_cat = str(pm["category"]).strip()
            if top_brand and top_cat:
                break
        rows.append({
            "code": code,
            "name": ing.get("name", ""),
            "unit": ing.get("unit", "عدد"),
            "kind": kind,
            "is_non_bom": is_nb,
            "demand_source": demand_source.get(code, "bom"),
            "con": ing.get("con") or code[:3],
            "item_group": item_group,
            "code_line": str(ing.get("code_line") or ""),
            "part_category": ing.get("part_category") or "",
            "source_type": ing.get("source_type") or "",
            "suppliers": ing_suppliers,
            "last_supplier": str(ing.get("last_supplier") or ""),
            "last_invoice_pd": str(ing.get("last_invoice_pd") or ""),
            "last_unit_price": float(ing.get("last_unit_price") or 0.0),
            "last_net_unit_price": float(ing.get("last_net_unit_price") or 0.0),
            "typical_order_qty": float(ing.get("typical_order_qty") or 0.0),
            "brand": top_brand or "-",
            "category": top_cat or "-",
            "required_qty": req,
            "current_stock": round(cur, 2),
            "weighing_stock": weighing,
            "excluded_stock": round(excl, 2),
            "dormant_stock": round(float(ing.get("dormant_stock") or 0.0), 2),
            "temp_stock": round(float(ing.get("temp_stock") or 0.0), 2),
            "gross_shortage": gross_shortage,
            "open_pr_qty": open_pr,
            "open_pr_count": len(ing.get("open_prs") or []),
            "open_prs": ing.get("open_prs") or [],
            "net_buy_qty": net_buy,
            "coverage_pct": cov_pct,
            "status": status,
            "driver_count": len(drv),
            "bought_1402": float(ing.get("bought_1402") or 0.0),
            "used_1402": float(ing.get("used_1402") or 0.0),
            "bought_1403": float(ing.get("bought_1403") or 0.0),
            "used_1403": float(ing.get("used_1403") or 0.0),
            "bought_1404": float(ing.get("bought_1404") or 0.0),
            "used_1404": float(ing.get("used_1404") or 0.0),
            "bought_1405": float(ing.get("bought_1405") or 0.0),
            "used_1405": float(ing.get("used_1405") or 0.0),
            "bought_12m": float(ing.get("bought_12m") or 0.0),
            "used_12m": float(ing.get("used_12m") or 0.0),
            "bought_24m": float(ing.get("bought_24m") or 0.0),
            "used_24m": float(ing.get("used_24m") or 0.0),
            "last_purchase_date": ing.get("last_purchase_date"),
            "last_purchase_pd": ing.get("last_purchase_pd"),
            "last_purchase_qty": float(ing.get("last_purchase_qty") or 0.0),
            "last_usage_date": ing.get("last_usage_date"),
            "last_usage_pd": ing.get("last_usage_pd"),
            "last_usage_qty": float(ing.get("last_usage_qty") or 0.0),
            "_drivers": drv,
        })

    rows.sort(key=lambda r: (r["net_buy_qty"], r["gross_shortage"], r["required_qty"], r["used_1405"]), reverse=True)
    plan_rows.sort(key=lambda r: r["qty"], reverse=True)
    available_groups = sorted(by_group.values(), key=lambda x: (x["to_buy"], x["total"]), reverse=True)
    available_suppliers = sorted(by_supplier.values(), key=lambda x: (x["to_buy"], x["total"]), reverse=True)
    result = {
        "summary": {
            "mode": "manual" if is_manual else "forecast",
            "scope": scope,
            "horizon": horizon,
            "closed_month": eff["overview"]["closed_month"],
            "months": months,
            "generated_at": mrp_doc.get("generated_at"),
            "formula_rule": mrp_doc.get("formula_rule"),
            "voucher_rule": mrp_doc.get("voucher_rule") or "iv.State = 2 (فقط اسناد دائم)",
            "active_stores": default_stores,
            "non_bom_default_stores": [str(s) for s in mrp_doc.get("non_bom_default_stores", ["4", "5", "6", "7"])],
            "non_bom_count": int(mrp_doc.get("non_bom_count") or by_kind["non_bom"]["total"]),
            "weighing_stores": [str(s) for s in mrp_doc.get("weighing_stores", ["31", "32", "33"])],
            "selected_stores": sorted(selected_set),
            "available_stores": mrp_available_stores(mrp_doc),
            "available_groups": available_groups,
            "available_suppliers": available_suppliers,
            "total_planned_units": round(total_planned_units, 1),
            "total_ingredients": len(rows),
            "ingredients_to_buy": to_buy_count,
            "covered_ingredients": covered_count,
            "open_pr_covered_count": open_pr_covered_count,
            "skus_with_need": skus_with_need,
            "skus_with_bom": skus_with_bom,
            "skus_missing_bom": skus_missing_bom,
            "missing_bom_units": round(missing_bom_units, 1),
            "by_kind": by_kind,
        },
        "rows": rows,
        "plan_rows": plan_rows,
        "bom_rows": bom_rows,
    }
    if cache_key is not None:
        with _CACHE_LOCK:
            if len(_MRP_CACHE) > 12:
                _MRP_CACHE.clear()
            _MRP_CACHE[cache_key] = result
    return result


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def sku_unit_economics(sku_codes=None, force: bool = False) -> dict[str, dict]:
    """Build cached per-SKU unit COGS (COGS tab method) and active channel selling prices (Rials)."""
    now = time.monotonic()
    with _ECON_LOCK:
        cached = _ECON_CACHE["data"]
        fetched_at = _ECON_CACHE["fetched_at"]
    if not force and cached is not None and (now - fetched_at) < ECON_CACHE_TTL:
        if sku_codes is None:
            return cached
        missing = [str(c) for c in sku_codes if str(c) not in cached]
        if not missing:
            return cached

    from app.services import channel_prices_service as cp
    from app.services import pnl_live_service as pls
    from app.services import pnl_stale_cogs_service as sc
    from app.utils.jalali import format_jalali_date

    boms = {}
    purchase_info = {}
    fallback = {}
    cp_by_code = {}

    try:
        boms = pls._bom_tree()
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Failed to load BOM tree for forecast economics: %s", exc)

    try:
        purchase_info = sc._load_purchase_info()
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Failed to load latest purchase prices for forecast economics: %s", exc)

    try:
        fallback = (pls.master() or {}).get("unit_cost") or {}
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Failed to load fallback unit costs for forecast economics: %s", exc)

    try:
        cp_snap = cp._get_snapshot(refresh=force)
        cp_by_code = {str(r["code"]): r for r in cp_snap.get("matrix", []) if r.get("code")}
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Failed to load channel prices for forecast economics: %s", exc)

    all_codes = set(str(c) for c in (sku_codes or ())) | set(boms) | set(fallback) | set(cp_by_code)
    as_of = date.today()
    econ_map: dict[str, dict] = {}

    for code in all_codes:
        leaves = sc._expand_leaves(code, boms) if code in boms else {code: 1.0}
        mat_cost = 0.0
        stale_components = 0
        oldest_date = None
        max_age = None

        for lp, mult in leaves.items():
            info = purchase_info.get(lp)
            unit_price = float(info["unit_price"]) if info and info.get("unit_price") else 0.0
            mat_cost += mult * unit_price
            inv_date = _as_date(info.get("inv_date")) if info else None
            if inv_date is not None:
                age_days = (as_of - inv_date).days
                if max_age is None or age_days > max_age:
                    max_age = age_days
                    oldest_date = inv_date
                if age_days >= COGS_STALE_DAYS:
                    stale_components += 1

        if mat_cost > 0:
            cogs_unit_rial = mat_cost * pls.METHOD2_MARKUP
            cogs_source = "bom"
        elif fallback.get(code):
            cogs_unit_rial = float(fallback[code])
            cogs_source = "excel"
        else:
            cogs_unit_rial = None
            cogs_source = None

        cpr = cp_by_code.get(code) or {}
        raw_b2b = cpr.get("b2b_rial")
        raw_hyb = cpr.get("hybrid_karamad_rial") or cpr.get("hybrid_rahkaran_rial")
        is_promo = any(v is not None and 0.0 < float(v) <= PROMO_PRICE_MAX_RIAL for v in (raw_b2b, raw_hyb))
        b2b_price_rial = float(raw_b2b) if (raw_b2b is not None and float(raw_b2b) > PROMO_PRICE_MAX_RIAL) else None
        hybrid_price_rial = float(raw_hyb) if (raw_hyb is not None and float(raw_hyb) > PROMO_PRICE_MAX_RIAL) else None

        econ_map[code] = {
            "cogs_unit_rial": cogs_unit_rial,
            "cogs_source": cogs_source,
            "cogs_is_stale": stale_components > 0,
            "cogs_stale_components": stale_components,
            "cogs_total_components": len(leaves),
            "cogs_oldest_invoice_jalali": format_jalali_date(oldest_date) or "",
            "cogs_max_age_days": max_age,
            "b2b_price_rial": b2b_price_rial,
            "hybrid_price_rial": hybrid_price_rial,
            "is_promotional_price": is_promo,
        }

    with _ECON_LOCK:
        _ECON_CACHE["data"] = econ_map
        _ECON_CACHE["fetched_at"] = time.monotonic()
    return econ_map


def enrich_product_economics(row: dict, econ: dict | None) -> dict:
    """Compute Toman COGS, active selling price, margin %, and negative-margin alarm flags for a SKU."""
    econ = econ or {}
    cogs_rial = econ.get("cogs_unit_rial")
    b2b_rial = econ.get("b2b_price_rial")
    hybrid_rial = econ.get("hybrid_price_rial")
    is_promo = bool(econ.get("is_promotional_price"))

    h_qty = max(0.0, float(row.get("hybrid_3m") or 0.0))
    b_qty = max(0.0, float(row.get("b2b_3m") or 0.0))

    if hybrid_rial and b2b_rial:
        sell_rial = (hybrid_rial * h_qty + b2b_rial * b_qty) / (h_qty + b_qty) if (h_qty + b_qty) > 0 else (hybrid_rial + b2b_rial) / 2.0
        sell_source = "weighted"
    elif b2b_rial:
        sell_rial = b2b_rial
        sell_source = "b2b"
    elif hybrid_rial:
        sell_rial = hybrid_rial
        sell_source = "hybrid"
    elif not is_promo and float(row.get("unit_price_toman") or 0.0) > 10.0:
        sell_rial = float(row["unit_price_toman"]) * 10.0
        sell_source = "realized"
    else:
        sell_rial = None
        sell_source = None

    cogs_toman = round(cogs_rial / 10.0) if (cogs_rial is not None and cogs_rial > 0) else None
    sell_toman = round(sell_rial / 10.0) if (sell_rial is not None and sell_rial > 0) else None
    b2b_toman = round(b2b_rial / 10.0) if (b2b_rial is not None and b2b_rial > 0) else None
    hybrid_toman = round(hybrid_rial / 10.0) if (hybrid_rial is not None and hybrid_rial > 0) else None
    unit_profit_toman = round((sell_rial - cogs_rial) / 10.0) if (sell_rial and cogs_rial) else None

    margin_pct = round(((sell_rial - cogs_rial) / sell_rial) * 100.0, 1) if (sell_rial and cogs_rial and sell_rial > 0) else None
    b2b_margin_pct = round(((b2b_rial - cogs_rial) / b2b_rial) * 100.0, 1) if (b2b_rial and cogs_rial and b2b_rial > 0) else None
    hybrid_margin_pct = round(((hybrid_rial - cogs_rial) / hybrid_rial) * 100.0, 1) if (hybrid_rial and cogs_rial and hybrid_rial > 0) else None

    negative_margin = bool(margin_pct is not None and margin_pct < 0)
    channel_negative = bool((b2b_margin_pct is not None and b2b_margin_pct < 0) or (hybrid_margin_pct is not None and hybrid_margin_pct < 0))
    if negative_margin:
        margin_alarm = "negative"
    elif channel_negative:
        margin_alarm = "channel_negative"
    elif margin_pct is not None and margin_pct < 15.0:
        margin_alarm = "low"
    elif margin_pct is not None:
        margin_alarm = "ok"
    else:
        margin_alarm = "unknown"

    return {
        "cogs_unit_toman": cogs_toman,
        "cogs_source": econ.get("cogs_source"),
        "cogs_is_stale": bool(econ.get("cogs_is_stale")),
        "cogs_stale_components": int(econ.get("cogs_stale_components") or 0),
        "cogs_total_components": int(econ.get("cogs_total_components") or 0),
        "cogs_oldest_invoice_jalali": econ.get("cogs_oldest_invoice_jalali") or "",
        "cogs_max_age_days": econ.get("cogs_max_age_days"),
        "sell_price_toman": sell_toman,
        "sell_price_source": sell_source,
        "b2b_price_toman": b2b_toman,
        "hybrid_price_toman": hybrid_toman,
        "unit_profit_toman": unit_profit_toman,
        "margin_pct": margin_pct,
        "b2b_margin_pct": b2b_margin_pct,
        "hybrid_margin_pct": hybrid_margin_pct,
        "negative_margin": negative_margin,
        "channel_negative": channel_negative,
        "margin_alarm": margin_alarm,
        "is_promotional_price": is_promo,
    }


def summarize_margin_alerts(products: list[dict], econ_map: dict[str, dict]) -> dict:
    """Summarize negative/low-margin SKUs across active forecast products."""
    negative_count = 0
    channel_negative_count = 0
    low_margin_count = 0
    priced_count = 0
    rev_total = 0.0
    cogs_total = 0.0
    worst = []

    for prod in products:
        if prod.get("scope_excluded") or not prod.get("has_forecast"):
            continue
        info = enrich_product_economics(prod, econ_map.get(str(prod.get("code") or "")))
        alarm = info["margin_alarm"]
        if alarm == "negative":
            negative_count += 1
        elif alarm == "channel_negative":
            channel_negative_count += 1
        elif alarm == "low":
            low_margin_count += 1

        if info["margin_pct"] is not None:
            priced_count += 1
            demand = max(0.0, float(prod.get("demand_3m") or 0.0))
            if demand > 0 and info["sell_price_toman"] and info["cogs_unit_toman"]:
                rev_total += demand * info["sell_price_toman"]
                cogs_total += demand * info["cogs_unit_toman"]

        if alarm in ("negative", "channel_negative"):
            worst.append({
                "code": str(prod.get("code") or ""),
                "name": str(prod.get("name") or ""),
                "brand": str(prod.get("brand") or ""),
                "cogs_unit_toman": info["cogs_unit_toman"],
                "sell_price_toman": info["sell_price_toman"],
                "margin_pct": info["margin_pct"],
                "margin_alarm": alarm,
            })

    worst.sort(key=lambda x: (x["margin_pct"] if x["margin_pct"] is not None else 9999.0))
    avg_margin_pct = round(((rev_total - cogs_total) / rev_total) * 100.0, 1) if rev_total > 0 else None
    return {
        "negative_count": negative_count,
        "channel_negative_count": channel_negative_count,
        "low_margin_count": low_margin_count,
        "priced_count": priced_count,
        "avg_margin_pct": avg_margin_pct,
        "worst_skus": worst[:10],
    }
