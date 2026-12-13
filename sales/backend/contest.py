"""مسابقه‌های فروش: هر مسابقه بازه تاریخ، فهرست کالا (کد کالا)، دسته شعب (A / B) و تارگت ویزیتورها دارد.
تعریف‌ها در data/contests.json ذخیره می‌شوند و پس از پایان مسابقه حذف می‌شوند.
تعداد، مبلغ و ورود به مسابقه از فاکتورهای کارآمد (دارای درخواست و فاکتور در همان بازه، منهای برگشتی)
با استثنای ویزیتور کد ۷۰۷ هیبرید مرکزی (درخواست‌های از شروع مسابقه تا پیش از بازه که در بازه فاکتور شده‌اند) حساب می‌شود."""
from __future__ import annotations

import io
import json
import re
import threading
import time
import uuid
from pathlib import Path

import pandas as pd

FILE = Path(__file__).resolve().parent.parent / "data" / "contests.json"
_lock = threading.Lock()
DATE_RE = re.compile(r"^\d{4}/\d{2}/\d{2}$")


# ---------------------------------------------------------------- ذخیره
def load() -> list[dict]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _write(items: list[dict]):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def get(cid: str) -> dict | None:
    return next((c for c in load() if c["id"] == cid), None)


def display_period(contest: dict, today: str) -> dict:
    """Resolve an ongoing contest's end without writing today's date to disk."""
    return {**contest, "date_to": contest.get("date_to") or max(contest["date_from"], today)}


def save(body: dict) -> dict:
    """ساخت یا ویرایش؛ فیلدهای نیامده در ویرایش دست نمی‌خورند."""
    with _lock:
        items = load()
        cur = next((c for c in items if c["id"] == body.get("id")), None) if body.get("id") else None
        c = dict(cur or {"id": uuid.uuid4().hex[:10], "created": time.strftime("%Y-%m-%d %H:%M"),
                         "targets": [], "tiers": {}, "target_unit": "qty"})
        for k in ("name", "date_from", "date_to", "default_from", "products", "target_unit", "targets", "tiers",
                  "tier_targets", "note"):
            if k in body and (body[k] is not None or k == "date_to"):
                c[k] = body[k]
        c["name"] = str(c.get("name") or "").strip()
        if not c["name"]:
            raise ValueError("نام مسابقه خالی است.")
        for k in ("date_from", "date_to"):
            if k == "date_to" and c.get(k) is None:
                continue
            if not DATE_RE.match(str(c.get(k) or "")):
                raise ValueError("تاریخ شروع و پایان را به شکل ۱۴۰۵/۰۸/۰۱ وارد کنید.")
        if c.get("date_to") and c["date_from"] > c["date_to"]:
            raise ValueError("تاریخ شروع بعد از تاریخ پایان است.")
        c["products"] = [str(p) for p in c.get("products") or []]
        if not c["products"]:
            raise ValueError("حداقل یک کالا انتخاب کنید.")
        if c.get("target_unit") not in ("qty", "net"):
            c["target_unit"] = "qty"
        c["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        items = [x for x in items if x["id"] != c["id"]] + [c]
        _write(items)
        return c


def delete(cid: str) -> bool:
    with _lock:
        items = load()
        rest = [c for c in items if c["id"] != cid]
        if len(rest) == len(items):
            return False
        _write(rest)
        return True


# ---------------------------------------------------------------- فایل تارگت
def _norm(s) -> str:
    """نام شعبه/فرد برای تطبیق: ی/ک عربی، فاصله‌های اضافه، «هیبریدی» ← «هیبرید»."""
    s = str(s or "").replace("ي", "ی").replace("ك", "ک").replace("\xa0", " ").replace("‌", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s.replace("هیبریدی ", "هیبرید ")


def _clean_name(s) -> str:
    """نام فروشنده در فایل تارگت شماره تلفن هم دارد: «اسمعیل الطافی / 09338705861» ← «اسمعیل الطافی»."""
    s = _norm(s)
    s = re.sub(r"[/\-–]?\s*[\d۰-۹]{7,}.*$", "", s).strip(" /-–")
    return re.sub(r"^آقای\s+|^خانم\s+", "", s).strip()


def _code(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    s = s[:-2] if s.endswith(".0") else s
    return s.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))


def parse_targets(data: bytes) -> dict:
    """فایل اکسل تارگت: ستون‌های گروه (A/B)، هیبرید، کد فروشنده، نام فروشنده، تارگت (هر برگه‌ای که این سرستون‌ها را دارد)."""
    xl = pd.ExcelFile(io.BytesIO(data))
    need = {"هیبرید": "branch", "کد فروشنده": "code", "نام فروشنده": "name", "تارگت": "target", "گروه": "tier"}
    for sh in xl.sheet_names:
        raw = xl.parse(sh, header=None, dtype=object)
        for i in range(min(len(raw), 15)):
            heads = {_norm(v): j for j, v in enumerate(raw.iloc[i]) if isinstance(v, str)}
            cols = {k: next((j for h, j in heads.items() if h == name or h.startswith(name)), None) for name, k in need.items()}
            if cols["branch"] is None or cols["target"] is None or cols["name"] is None:
                continue
            targets, tiers = [], {}
            for _, r in raw.iloc[i + 1:].iterrows():
                br = _norm(r.iloc[cols["branch"]])
                tg = pd.to_numeric(r.iloc[cols["target"]], errors="coerce")
                if not br or "total" in br.lower() or pd.isna(tg):
                    continue
                tier = _norm(r.iloc[cols["tier"]]).upper() if cols["tier"] is not None else ""
                if tier in ("A", "B"):
                    tiers[br] = tier
                targets.append({"branch": br, "code": _code(r.iloc[cols["code"]]) if cols["code"] is not None else "",
                                "name": _clean_name(r.iloc[cols["name"]]), "target": float(tg)})
            if targets:
                return {"targets": targets, "tiers": tiers}
    raise ValueError("سرستون‌های «هیبرید»، «نام فروشنده» و «تارگت» در فایل پیدا نشد.")


# ---------------------------------------------------------------- محاسبه
def _name_fits(target_name: str, seller: str) -> bool:
    """همه بخش‌های نام فایل تارگت در نام کارآمد باشد (بدون فاصله، تا «صحبتلو» با «صحبت لو» یکی شود)."""
    s = _norm(seller).replace(" ", "")
    parts = [p for p in _norm(target_name).split(" ") if len(p) > 1]
    return bool(parts) and all(p in s for p in parts)


def _match_targets(c: dict, roster: pd.DataFrame) -> tuple[dict, list[dict]]:
    """تارگت هر seller_key از فهرست فروشندگان شعب (roster): کد فروشنده در همان شعبه اگر نامش هم بخواند؛
    وگرنه نام یکتا در همان شعبه؛ وگرنه همان کد. خروجی: {seller_key: (target, نام فایل، تطبیق با کد بدون نام؟)}، تارگت‌های پیدانشده."""
    roster = roster.assign(_b=roster["branch"].map(_norm), _c=roster["seller_code"].map(_code))
    out, missing = {}, []
    for t in c.get("targets") or []:
        br = _norm(t["branch"])
        inb = roster[roster["_b"] == br]
        by_code = inb[inb["_c"] == t["code"]] if t.get("code") else inb.iloc[0:0]
        by_name = inb[inb["seller"].map(lambda s: _name_fits(t.get("name") or "", s))]
        key, loose = None, False
        if len(by_code) and (not t.get("name") or _name_fits(t["name"], by_code["seller"].iat[0])):
            key = by_code["seller_key"].iat[0]
        elif len(by_name) == 1:
            key = by_name["seller_key"].iat[0]
        elif len(by_code):
            key, loose = by_code["seller_key"].iat[0], True
        if key is None or key in out:
            missing.append(t)
        else:
            out[key] = (t["target"], t.get("name") or "", loose)
    return out, missing


def compute(c: dict, sales: pd.DataFrame, tier_of, vat: bool,
            period: tuple[str, str] | None = None, supervisors: list[tuple[str, str]] | None = None,
            visitor_sups: dict[tuple[str, str], str] | None = None,
            qualified: dict | None = None) -> dict:
    """ردیف‌های فروشنده × کالا از فاکتورهای فروش (برای فیلتر و تجمیع در صفحه) و تارگت فروشندگان.
    period: بخشی از بازه مسابقه؛ فهرست فروشندگان (تطبیق تارگت) همیشه از کل بازه مسابقه است.
    supervisors: (شعبه، نام) سرپرستان لیست ماه؛ در فهرست خودکار تارگت پیش‌فرض نمی‌آیند.
    qualified: فیلتر کارآمد ({sales, returns, exception} با شناسه‌های نرمال‌شده): فقط فاکتورهایی که درخواست و فاکتور
    آن‌ها در بازه است (به‌علاوه استثنای هیبرید مرکزی کد ۷۰۷)، و برگشتی‌های متناظر."""
    lo, hi = period or (c["date_from"], c["date_to"])
    tiers = {_norm(k): v for k, v in (c.get("tiers") or {}).items()}
    hyb = sales[sales["branch"].astype(str).str.contains("هیبرید") & (sales["date"] <= c["date_to"])]
    # فهرست فروشندگان شعب: سه ماه پیش از شروع تا پایان مسابقه، تا ویزیتور تارگت‌دار بی‌فروش هم با نام کارآمدش بیاید
    y, m = int(c["date_from"][:4]), int(c["date_from"][5:7]) - 3
    since = f"{y - (m < 1)}/{(m - 1) % 12 + 1:02d}/01"
    roster = hyb[hyb["date"] >= since].sort_values("date").drop_duplicates("seller_key", keep="last")[
        ["branch", "seller_key", "seller", "seller_code", "supervisor"]]
    s = hyb[(hyb["date"] >= lo) & (hyb["date"] <= hi) & hyb["product_code"].isin(c["products"])]
    if "is_sample" in s:
        s = s[~s["is_sample"]]
    is_ret = s["is_return"] if "is_return" in s else (s["qty"] < 0)
    exc_m = pd.Series(False, index=s.index)
    if qualified is not None and "inv_id" in s:
        ids = s["inv_id"].map(_code)
        q_sales = qualified.get("sales") or set()
        q_returns = qualified.get("returns") or set()
        q_exc = qualified.get("exception") or set()
        keep = (~is_ret & ids.isin(q_sales)) | (is_ret & ids.isin(q_returns))
        s = s[keep]
        is_ret = is_ret.reindex(s.index)
        exc_m = (~is_ret) & ids.reindex(s.index).isin(q_exc)
    if vat:
        s = s.assign(net=s["payable"])
    s = s.assign(sale_qty=s["qty"].where(~is_ret, 0), ret_qty=-s["qty"].where(is_ret, 0))
    g = s.groupby(["branch", "seller_key", "product_code"], observed=True).agg(
        seller=("seller", "first"), seller_code=("seller_code", "first"), supervisor=("supervisor", "first"),
        product=("product", "first"), category=("category", "first"), brand=("brand", "first"),
        qty=("qty", "sum"), sale_qty=("sale_qty", "sum"), ret_qty=("ret_qty", "sum"), net=("net", "sum"),
        customers=("customer_code", "nunique"), invoices=("inv_no", "nunique")).reset_index()
    tmap, missing = _match_targets(c, roster)
    tier = lambda b: tiers.get(_norm(b)) or tier_of(b)
    info = roster.set_index("seller_key")
    bnames = {_norm(b): b for b in roster["branch"].unique()}
    nm = lambda s: _clean_name(s) or str(s)  # نام بدون شماره تلفن
    rows = [{"branch": r.branch, "tier": tier(r.branch), "seller_key": r.seller_key, "seller": nm(r.seller),
             "seller_code": str(r.seller_code), "supervisor": r.supervisor, "product_code": r.product_code,
             "product": r.product, "category": r.category, "brand": r.brand, "qty": float(r.qty),
             "sale_qty": float(r.sale_qty), "ret_qty": float(r.ret_qty), "net": float(r.net),
             "customers": int(r.customers), "invoices": int(r.invoices)} for r in g.itertuples()]
    # همه ویزیتورهای تارگت‌دار (حتی بی‌فروش) با مشخصاتشان؛ تارگت‌هایی که در کارآمد پیدا نشدند جدا علامت می‌خورند
    people = []
    for k, (tg, fname, loose) in tmap.items():
        r = info.loc[k]
        people.append({"seller_key": k, "target": tg, "branch": r["branch"], "tier": tier(r["branch"]),
                       "seller": nm(r["seller"]), "seller_code": str(r["seller_code"]), "supervisor": r["supervisor"],
                       "file_name": fname, "loose": loose})
    for i, t in enumerate(missing):
        br = bnames.get(_norm(t["branch"]), t["branch"])
        people.append({"seller_key": f"t:{i}", "target": t["target"], "branch": br, "seller": t["name"],
                       "seller_code": t.get("code") or "", "tier": tier(br), "unmatched": True})
    # ویزیتورهایی که در فایل تارگت نیستند ولی در ماه جاری مسابقه در کارآمد فاکتور فروش داشته‌اند (برگشتی به‌تنهایی
    # کافی نیست): تارگت پیش‌فرض دسته شعبه (tier_targets، مثلاً A=2000، B=1000). سرپرست‌ها (نامشان نام سرپرست شعبه
    # را دارد، مثل «آذربایجان غربی- فرزاد خمویی») و حساب‌های «دفتر» ویزیتور نیستند.
    tt = {str(k).upper(): float(v) for k, v in (c.get("tier_targets") or {}).items()}
    if tt and len(hyb):
        sl = hyb[(hyb["date"] >= c["date_from"]) & (hyb["qty"] > 0)]
        cur_m = sl["date"].max()[:7] if len(sl) else ""
        act = sl[sl["date"] >= f"{cur_m}/01"]["seller_key"].unique() if cur_m else []
        # سرپرستان همین ماه در کارآمد و در «لیست ویزیتور و سرپرست» (کسی که قبلاً سرپرست بوده و حالا ویزیتور است،
        # مثل محمدرضا سلطانی کرمان، ویزیتور است). نام سرپرست با همه کلمه‌هایش در نام فروشنده: «مهدی سرشار» ← «مهدی آقا سرشار»
        sup_names = {}
        now = hyb[hyb["date"] >= f"{cur_m}/01"] if cur_m else hyb.iloc[0:0]
        pairs = list(now[["branch", "supervisor"]].dropna().drop_duplicates().itertuples(index=False)) + list(supervisors or [])
        for b, sv in pairs:
            n = re.sub(r"\s*-\s*تهران\s+(شرق|غرب)$", "", _clean_name(sv))
            if len(n.replace(" ", "")) >= 4:
                sup_names.setdefault(_norm(b), set()).add(n)
        is_sup = lambda b, s: any(_name_fits(n, s) for n in sup_names.get(_norm(b), ()))  # noqa: E731
        for k in act:
            if k in tmap or k not in info.index:
                continue
            r = info.loc[k]
            tg = tt.get(tier(r["branch"]))
            if tg is None or "دفتر" in _norm(r["seller"]) or is_sup(r["branch"], r["seller"]):
                continue
            people.append({"seller_key": k, "target": tg, "branch": r["branch"], "tier": tier(r["branch"]),
                           "seller": nm(r["seller"]), "seller_code": str(r["seller_code"]), "supervisor": r["supervisor"],
                           "file_name": "", "loose": False, "auto": True})
    # فقط شرکت‌کنندگان (تارگت فایل یا تارگت پیش‌فرض) در مسابقه می‌آیند؛ فروش سرپرست‌ها و حساب‌های دفتر حساب نمی‌شود
    # سرپرست هر ویزیتور از «لیست ویزیتور و سرپرست» (صفحه پورسانت)، نه از کارآمد: شعبه تک‌سرپرست ← همان سرپرست؛
    # شعبه چندسرپرست (تهران، اصفهان) ← سرپرست همان ویزیتور در لیست، وگرنه سرپرست کارآمدش اگر یکی از سرپرستان لیست است؛
    # شعبه‌ای که در لیست سرپرست ندارد (مثل البرز، یزد، قم) ← «بدون سرپرست»
    if supervisors:
        listed: dict[str, list[str]] = {}
        for b, n in supervisors:
            if n:
                listed.setdefault(_norm(b), []).append(n)
        vs = {(_norm(b), _code(cd)): n for (b, cd), n in (visitor_sups or {}).items()}
        core = lambda n: re.sub(r"\s*-\s*تهران\s+(شرق|غرب)$", "", _clean_name(n))  # noqa: E731
        same = lambda a, b: bool(a and b) and (_name_fits(core(a), b) or _name_fits(core(b), a))  # noqa: E731

        def sup_of(branch, code, ksup):
            opts = listed.get(_norm(branch)) or []
            if not opts:
                return "بدون سرپرست"
            if len(opts) == 1:
                return opts[0]
            for cand in (vs.get((_norm(branch), _code(code))), ksup):
                hit = [o for o in opts if same(o, cand)]
                if hit:
                    return hit[0]
            return ksup or ""
        for x in rows + people:
            x["supervisor"] = sup_of(x["branch"], x.get("seller_code"), x.get("supervisor"))
    # (مسابقه بدون tier_targets مثل قبل همه فروش‌ها را نشان می‌دهد)
    exc_s = s[exc_m]
    if tt:
        keys = {p["seller_key"] for p in people}
        rows = [r for r in rows if r["seller_key"] in keys]
        exc_s = exc_s[exc_s["seller_key"].isin(keys)]
    days = sorted(s["date"].unique())
    return {
        "rows": rows,
        "people": people,
        "last_date": days[-1] if days else None,
        "rule": {
            "on": qualified is not None,
            "exc_qty": float(exc_s["qty"].sum()),
            "exc_invoices": int(exc_s["inv_id"].nunique()) if len(exc_s) and "inv_id" in exc_s else 0,
        },
    }


def seller_totals(rows: list[dict]) -> dict:
    """جمع تعداد و مبلغ خالص هر ویزیتور روی همه کالاهای مسابقه: {seller_key: {qty, net}}."""
    out: dict[str, dict] = {}
    for r in rows:
        t = out.setdefault(r["seller_key"], {"qty": 0.0, "net": 0.0})
        t["qty"] += r["qty"]
        t["net"] += r["net"]
    return out
