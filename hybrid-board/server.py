"""تابلوی فرودگاهی تحقق تارگت هیبریدها — سرور جدا روی پورت خودش (پیش‌فرض 2000).

داده از API پورسانت داشبورد فروش (/api/commission روی SALES_API، پیش‌فرض http://127.0.0.1:8000) با کلید داخلی
«.exir_internal_key» ریشه مخزن خوانده می‌شود و فقط خلاصه لازم برای تابلو (بدون حقوق و پورسانت) بیرون داده می‌شود.

تنظیم با متغیر محیطی:
  BOARD_PORT  (پیش‌فرض 2000)
  BOARD_HOST  (پیش‌فرض 0.0.0.0 = از شبکه داخلی؛ صفحه ورود ندارد. فقط همین سیستم: 127.0.0.1)
  SALES_API   (پیش‌فرض http://127.0.0.1:8000)
  EXIR_INTERNAL_KEY یا EXIR_KEY_FILE (پیش‌فرض: .exir_internal_key در ریشه مخزن)
فقط کتابخانه استاندارد پایتون؛ اجرا: python -X utf8 hybrid-board/server.py
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent


def _find_repo() -> Path:
    env_repo = os.environ.get("EXIR_REPO", "").strip()
    if env_repo:
        return Path(env_repo)
    for cand in (
        HERE.parent,
        HERE.parent / "dashboard" / "manafzadeh max",
        Path(r"E:\downloads\dashboard\manafzadeh max"),
    ):
        if (cand / ".exir_internal_key").is_file() or (cand / "sales").is_dir():
            return cand
    return HERE.parent


REPO = _find_repo()  # ریشه مخزن داشبورد (جایی که پوشه sales و کلید داخلی هست)
SALES_API = os.environ.get("SALES_API", "http://127.0.0.1:8000").rstrip("/")
HOST = os.environ.get("BOARD_HOST", "0.0.0.0")  # از شبکه داخلی باز است (صفحه ورود ندارد)؛ فقط همین سیستم: 127.0.0.1
PORT = int(os.environ.get("BOARD_PORT", "2000"))
CACHE_SECONDS = 120
TOMAN_M = 1e7  # ریال ← میلیون تومان
UNIT_TARGETS_FILE = REPO / "sales" / "data" / "tv_unit_targets.json"
TV_TARGET_UNITS = ("hybrid", "b2b", "chain", "online", "export")

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def _read_unit_targets(month: str | None) -> dict[str, float]:
    m = str(month or "").strip().replace("-", "/")[:7]
    if not m or not UNIT_TARGETS_FILE.is_file():
        return {}
    try:
        raw = json.loads(UNIT_TARGETS_FILE.read_text(encoding="utf-8-sig"))
        node = (raw.get(m) or raw.get(m.replace("/", "-")) or {}) if isinstance(raw, dict) else {}
        out: dict[str, float] = {}
        if isinstance(node, dict):
            for k in TV_TARGET_UNITS:
                v = node.get(k)
                if v not in (None, "", 0):
                    fv = float(v)
                    if math.isfinite(fv) and fv > 0:
                        out[k] = round(fv, 1)
        return out
    except Exception:
        return {}


def _write_unit_targets(month: str, targets: dict) -> dict[str, float]:
    m = str(month or "").strip().replace("-", "/")[:7]
    if not re.fullmatch(r"\d{4}/\d{2}", m):
        raise ValueError("فرمت ماه نامعتبر است.")
    if not isinstance(targets, dict):
        raise ValueError("فرمت تارگت‌ها نامعتبر است.")
    with _lock:
        all_data = {}
        if UNIT_TARGETS_FILE.is_file():
            try:
                loaded = json.loads(UNIT_TARGETS_FILE.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    all_data = loaded
            except Exception:
                all_data = {}
        alt = m.replace("/", "-")
        raw_cur = all_data.get(m) or all_data.get(alt) or {}
        cur_map: dict[str, float] = {}
        if isinstance(raw_cur, dict):
            for k in TV_TARGET_UNITS:
                v = raw_cur.get(k)
                if v not in (None, "", 0):
                    try:
                        fv = float(v)
                        if math.isfinite(fv) and fv > 0:
                            cur_map[k] = round(fv, 1)
                    except (TypeError, ValueError):
                        pass
        for k in TV_TARGET_UNITS:
            if k not in targets:
                continue
            val = targets[k]
            if val is None or (isinstance(val, str) and not val.strip()):
                cur_map.pop(k, None)
                continue
            try:
                fv = float(val)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"مقدار تارگت واحد «{k}» نامعتبر است.") from exc
            if not math.isfinite(fv) or fv < 0:
                raise ValueError(f"مقدار تارگت واحد «{k}» باید مثبت باشد.")
            if fv == 0:
                cur_map.pop(k, None)
            else:
                cur_map[k] = round(fv, 1)
        all_data.pop(alt, None)
        if cur_map:
            all_data[m] = cur_map
        else:
            all_data.pop(m, None)
        UNIT_TARGETS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = UNIT_TARGETS_FILE.with_name(f"{UNIT_TARGETS_FILE.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(all_data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, UNIT_TARGETS_FILE)
        return dict(cur_map)


def _apply_unit_targets(data: dict) -> dict:
    """اعمال تارگت‌های ذخیره‌شده ۴ واحد روی خروجی تابلو (حتی پیش از ری‌استارت بک‌اند فروش)."""
    saved = _read_unit_targets(data.get("month"))
    data["unit_targets"] = saved
    wd_e, wd_t = data.get("wd_elapsed") or 0, data.get("wd_total") or 0
    day_share = (wd_e / wd_t) if wd_t else 1.0

    hs = data.get("hybrid_summary")
    if isinstance(hs, dict):
        hs.setdefault("branch_target_sum", hs.get("target"))
        hyb_t = saved.get("hybrid")
        if hyb_t and hyb_t > 0:
            gross = float(hs.get("gross") or 0.0)
            ach = gross / hyb_t
            pace = (gross / (hyb_t * day_share)) if day_share > 0 else None
            hs.update({"target": hyb_t, "ach": ach, "pace": pace, "status": _status(ach, pace)})

    for u in data.get("units_summary") or []:
        k = u.get("key")
        if k not in TV_TARGET_UNITS:
            continue
        t_val = saved.get(k)
        if t_val and t_val > 0:
            gross = float(u.get("gross") or 0.0)
            ach = gross / t_val
            pace = (gross / (t_val * day_share)) if day_share > 0 else None
            u.update({
                "progress_label": "تحقق تارگت ماه",
                "target": t_val,
                "progress_pct": ach,
                "pace_pct": pace,
                "status": _status(ach, pace),
            })
    return data


def _key() -> str:
    env = os.environ.get("EXIR_INTERNAL_KEY", "").strip()
    if env:
        return env
    if os.environ.get("EXIR_KEY_FILE"):
        return Path(os.environ["EXIR_KEY_FILE"]).read_text(encoding="utf-8").strip()
    for p in (REPO / ".exir_internal_key", HERE / ".exir_internal_key"):
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    return (REPO / ".exir_internal_key").read_text(encoding="utf-8").strip()


def _norm(s) -> str:
    s = str(s or "").replace("ي", "ی").replace("ك", "ک").replace("\xa0", " ").replace("‌", " ")
    return re.sub(r"^هیبریدی(?= )", "هیبرید", re.sub(r"\s+", " ", s).strip())


def _status(ach_month: float | None, pace: float | None) -> str:
    if ach_month is None:
        return "none"
    if ach_month >= 1:
        return "landed"
    if pace is not None and pace >= 1:
        return "ontrack"
    if pace is not None and pace >= 0.9:
        return "behind"
    return "late"


def build(month: str | None) -> dict:
    q = f"?month={month}" if month else ""
    try:
        req = Request(f"{SALES_API}/api/tv-board{q}", headers={"X-Exir-Internal-Key": _key()})
        with urlopen(req, timeout=180) as r:
            return _apply_unit_targets(json.loads(r.read().decode("utf-8")))
    except HTTPError as e:
        if e.code != 404:
            raise

    url = f"{SALES_API}/api/commission{q}"
    req = Request(url, headers={"X-Exir-Internal-Key": _key()})
    with urlopen(req, timeout=180) as r:
        d = json.loads(r.read().decode("utf-8"))

    visitors: dict[str, list[dict]] = {}
    for v in d.get("visitors", []):
        visitors.setdefault(_norm(v.get("branch")), []).append(v)
    sups: dict[str, list[str]] = {}
    for s in d.get("supervisors", []):
        if s.get("name"):
            sups.setdefault(_norm(s.get("branch")), []).append(re.sub(r"\s*-\s*.*$", "", s["name"]).strip())

    out = []
    for b in d.get("branches", []):
        name = _norm(b["branch"])
        t = b.get("target_rial")
        gross = float(b.get("gross") or 0)
        ach_m = gross / t if t else None
        pace = b.get("ach")
        vs = visitors.get(name, [])
        top = sorted((v for v in vs if (v.get("gross") or 0) > 0), key=lambda v: -v["gross"])[:3]
        groups = []
        for g in b.get("groups") or []:
            if not g.get("target"):
                continue
            q = max(0.0, float(g.get("qty") or 0))
            groups.append({"key": g["key"], "target": g["target"], "qty": q, "ach": q / g["target"]})
        out.append({
            "name": name, "short": name.replace("هیبرید ", "", 1),
            "visitors": len([v for v in vs if v.get("type") != "channel"]),
            "supervisors": sups.get(name, []),
            "target": t / TOMAN_M if t else None, "gross": gross / TOMAN_M,
            "target_day": (b.get("target_day") or 0) / TOMAN_M if b.get("target_day") else None,
            "ach": ach_m, "pace": pace, "status": _status(ach_m, pace),
            "customers": b.get("customers") or 0,
            "groups": groups,
            "top": [{"name": v["name"], "gross": v["gross"] / TOMAN_M,
                     "ach": (v["gross"] / v["target_rial"]) if v.get("target_rial") else None} for v in top],
        })
    out.sort(key=lambda x: (x["ach"] is None, -(x["ach"] or 0)))
    for i, x in enumerate(out):
        x["rank"] = i + 1
    t_sum = sum(x["target"] for x in out if x["target"])
    g_t_sum = sum(x["gross"] for x in out if x["target"])
    g_all = sum(x["gross"] for x in out)
    wd_e, wd_t = d.get("wd_elapsed") or 0, d.get("wd_total") or 0
    day_share = wd_e / wd_t if wd_t else 1.0
    counts = {"landed": 0, "ontrack": 0, "behind": 0, "late": 0, "none": 0}
    for x in out:
        counts[x["status"]] += 1
    ach_tot = g_t_sum / t_sum if t_sum else None
    pace_tot = g_t_sum / (t_sum * day_share) if (t_sum and day_share) else None
    return _apply_unit_targets({
        "month": d.get("month"), "today": d.get("today"), "current": d.get("current"),
        "wd_elapsed": wd_e, "wd_total": wd_t, "fetched_at": time.strftime("%H:%M"),
        "hybrid_summary": {
            "label": "هیبریدها", "branch_count": len(out), "target": t_sum or None,
            "ach": ach_tot, "pace": pace_tot, "status": _status(ach_tot, pace_tot),
            "counts": counts, "gross": g_all, "net": None,
        },
        "branches": out,
        "units_summary": [{
            "key": "hybrid", "label": "هیبریدها", "progress_label": "تحقق تارگت ماه",
            "progress_pct": ach_tot, "pace_pct": pace_tot, "status": _status(ach_tot, pace_tot),
            "gross": g_all, "net": None,
        }],
    })


def board_data(month: str | None) -> dict:
    k = month or ""
    with _lock:
        hit = _cache.get(k)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
        data = build(month)
        _cache[k] = (time.time(), data)
        return data


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self._send(200, (HERE / "board.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/api/board":
            month = (parse_qs(u.query).get("month") or [None])[0]
            if month and not re.fullmatch(r"\d{4}/\d{2}", month):
                return self._send(400, b'{"error":"bad month"}', "application/json")
            try:
                body = json.dumps(board_data(month), ensure_ascii=False).encode("utf-8")
                return self._send(200, body, "application/json; charset=utf-8")
            except (HTTPError, URLError, OSError, ValueError) as e:
                msg = {"error": f"داده از داشبورد فروش ({SALES_API}) خوانده نشد: {e}"}
                return self._send(502, json.dumps(msg, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
        self._send(404, b"not found", "text/plain")

    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path != "/api/targets":
            return self._send(404, b'{"error":"not found"}', "application/json; charset=utf-8")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 16384:
                return self._send(400, b'{"error":"bad length"}', "application/json; charset=utf-8")
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
            month = str(payload.get("month") or "").strip().replace("-", "/")[:7]
            targets = payload.get("targets")
            if not re.fullmatch(r"\d{4}/\d{2}", month) or not isinstance(targets, dict):
                return self._send(400, json.dumps({"error": "ماه یا ساختار تارگت‌ها نامعتبر است."}, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

            saved = None
            try:
                body = json.dumps({"month": month, "targets": targets}, ensure_ascii=False).encode("utf-8")
                req = Request(
                    f"{SALES_API}/api/tv-board/targets",
                    data=body,
                    method="PUT",
                    headers={"Content-Type": "application/json", "X-Exir-Internal-Key": _key()},
                )
                with urlopen(req, timeout=5) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                    saved = resp.get("targets")
            except (HTTPError, URLError, OSError):
                saved = None

            if saved is None:
                saved = _write_unit_targets(month, targets)

            with _lock:
                _cache.clear()
            out = {"ok": True, "month": month, "targets": saved}
            return self._send(200, json.dumps(out, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
        except ValueError as e:
            return self._send(400, json.dumps({"error": str(e)}, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
        except Exception as e:
            return self._send(500, json.dumps({"error": str(e)}, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    do_PUT = do_POST

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    import socket
    ips = sorted({a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"})
    shown = [f"http://{ip}:{PORT}" for ip in ips] if HOST == "0.0.0.0" else [f"http://{HOST}:{PORT}"]
    print("Hybrid board: " + "  ".join(shown) + f"  (data: {SALES_API})")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
