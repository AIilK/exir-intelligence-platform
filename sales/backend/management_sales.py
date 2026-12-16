"""Comparable monthly sales metrics from the dashboard's existing channel sources."""

import re

import pandas as pd

from rahkaran_sales import BRAND_FIX, OTHER, norm


PROVINCES = frozenset("""آذربایجان شرقی|آذربایجان غربی|اردبیل|اصفهان|البرز|ایلام|بوشهر|تهران|چهارمحال و بختیاری|خراسان جنوبی|خراسان رضوی|خراسان شمالی|خوزستان|زنجان|سمنان|سیستان و بلوچستان|فارس|قزوین|قم|کردستان|کرمان|کرمانشاه|کهگیلویه و بویراحمد|گلستان|گیلان|لرستان|مازندران|مرکزی|هرمزگان|همدان|یزد""".split("|"))
PROVINCE_ALIASES = {
    "خراسان": "خراسان رضوی", "چهارمحال بختیاری": "چهارمحال و بختیاری",
    "سی و سه پل": "اصفهان", "زنده رود": "اصفهان",
    "تهران شرق": "تهران", "تهران غرب": "تهران",
}


def province_key(value: str) -> str:
    name = re.sub(r"^هیبریدی?\s+", "", norm(value))
    name = norm(re.sub(r"[-–—]", " ", name))
    province = PROVINCE_ALIASES.get(name, name)
    return province if province in PROVINCES else ""


def channel_report(lines: pd.DataFrame, month: str | None, channel: str,
                   date_from: str | None = None, date_to: str | None = None) -> dict | None:
    first_date = lines["date"].min()
    if date_from and date_to:
        if isinstance(first_date, str) and date_to < first_date:
            return None
        period = lines.loc[lines["date"].ge(date_from) & lines["date"].le(date_to)]
    else:
        if isinstance(first_date, str) and month and month < first_date[:7]:
            return None
        period = lines.loc[lines["date"].str.startswith((month or "") + "/")]
    returns_available = channel != "export"

    if channel == "hybrid":
        sales = period.loc[~period["is_return"]]
        returns = period.loc[period["is_return"]]
        discount = float(sales["disc"].sum())
        returned = float(-returns["payable"].sum())
        gross = float(sales["gross"].sum())
        cash = float(period["cash_disc"].sum())
        detail = period.assign(net=period["payable"], group=period["category"])
    else:
        sales = period.loc[period["kind"].eq("S")]
        returns = period.loc[period["kind"].eq("R")]
        if channel == "export":
            amount_columns = ["gross", "net", "cash", "tax"]
            if (sales["rial_rate"].isna() & sales[amount_columns].ne(0).any(axis=1)).any():
                return None
            sales = sales.assign(**{key: sales[key] * sales["rial_rate"] for key in amount_columns})
        gross = float(sales["gross"].sum())
        discount = float((sales["gross"] + sales["tax"] - sales["net"]).sum())
        returned = float(returns["net"].abs().sum()) if returns_available else None
        cash = float(sales["cash"].sum())
        detail = (
            pd.concat([sales, returns.assign(net=-returns["net"].abs(), qty=-returns["qty"].abs())])
            if returns_available else sales
        )
        detail = detail.assign(group=detail["cat2"])

    def breakdown(column: str) -> list[dict]:
        keys = detail[column].fillna("").map(norm).replace("", OTHER)
        if column == "brand":
            keys = keys.replace(BRAND_FIX)
        totals = detail.groupby(keys)[["net", "qty"]].sum().sort_values("net", ascending=False)
        return [{"key": key, "net": float(row.net), "qty": float(row.qty)} for key, row in totals.iterrows()]

    provinces = []
    if channel in ("hybrid", "b2b"):
        column = "branch" if channel == "hybrid" else "province"
        keys = detail[column].fillna("").map(province_key)
        totals = detail.loc[keys.ne("")].groupby(keys)["net"].sum()
        provinces = [{"key": key, "net": float(value)} for key, value in totals.items()]

    leaders = []
    if channel == "b2b":
        accounts = detail.assign(label=detail["short"].fillna("").map(norm), region=detail["province"].fillna("").map(province_key))
        totals = accounts.groupby("code", dropna=True).agg(net=("net", "sum"), label=("label", "first"), province=("region", "first"))
        leaders = [
            {"key": str(code), "label": row.label or str(code), "province": row.province, "net": float(row.net)}
            for code, row in totals.loc[totals["net"].gt(0)].sort_values("net", ascending=False, kind="stable").head(8).iterrows()
        ]

    net = float(detail["net"].sum())
    return {
        "gross": gross, "net": net, "net_cash": net + cash, "discount": discount,
        "returns": returned, "qty": float(detail["qty"].sum()),
        "groups": breakdown("group"), "brands": breakdown("brand"),
        "provinces": provinces, "leaders": leaders,
    }
