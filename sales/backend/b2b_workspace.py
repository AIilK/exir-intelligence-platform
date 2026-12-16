"""گزارش‌های پنج صفحه جدید B2B؛ همه محاسبات از snapshot فقط‌خواندنی راهکاران."""
from __future__ import annotations

from functools import lru_cache
import re

import pandas as pd
import analytics as A
import loader
import rahkaran_sales as RS

MAIN_CAT_GROUPS = [
    ('رنگ مو', {'رنگ مو'}),
    ('اکسیدان', {'اکسیدان'}),
    ('پودر دکلره', {'پودر دکلره'}),
    ('اسپری مو', {'اسپری مو'}),
    ('چسب مو', {'اسپری چسب مو فلزی', 'اسپری چسب مو پت', 'چسب مو'}),
]
MULHENS_COL = 'مولهنس'
MULHENS_CAT2 = {'اسپری مولهنس', 'بادی اسپلش', 'عطر مولهنس', 'مام'}
MULHENS_CAT1 = {'اسپری مولهنس', 'بادی اسپلش', 'عطر مولهنس', 'رولان 60', 'رولان 50', 'رولان 75', 'مام'}
MULHENS_EXCLUDE_RE = r'استیکر|استند|پوستر|کاتالوگ|دفترچه|تستر|30\s*میل|۳۰\s*میل'


def quality_snapshot(snap: dict) -> dict:
    """تحلیل تخفیف فقط برای کالای تجاری؛ snapshot اصلی و گزارش‌های فروش دست‌نخورده‌اند."""
    lines = snap['lines']
    excluded = pd.Series(False, index=lines.index)
    for column in ('cat1', 'cat2'):
        if column not in lines:
            continue
        category = lines[column].map(RS.norm).str.lower()
        excluded |= category.str.contains('استند|تستر|تبلیغاتی|نمونه|tester|stand', regex=True)
        if column == 'cat2':
            excluded |= category.isin(['', 'سایر', 'نامشخص', 'بدون گروه', 'بدون دسته بندی'])
    return {**snap, 'lines': lines[~excluded]}


def _customer_brand_monthly(snap: dict, cust: pd.DataFrame, cm_sales: pd.DataFrame, cm_months: list[str]) -> dict:
    """فروش ماهانه هر کد مشتری (هر فرد در برند) برای جدول عملکرد نمایندگان."""
    info = snap['customers'].drop_duplicates('code').set_index('code')
    codes = list(dict.fromkeys([
        *(str(c) for c in cust['code'].dropna().tolist()),
        *(str(c) for c in cm_sales['code'].dropna().tolist()),
    ]))
    if len(cm_sales) and cm_months:
        agg = cm_sales.groupby(['code', 'month'])[['net', 'cash', 'qty']].sum()
        agg['net_cash'] = agg['net'] + agg['cash']
    else:
        agg = pd.DataFrame(columns=['net', 'cash', 'qty', 'net_cash'])

    def meta(code: str, col: str) -> str:
        if code not in info.index or col not in info.columns:
            return ''
        val = info.loc[code, col]
        return '' if pd.isna(val) else str(val)

    cm_rows = []
    for code in codes:
        short = meta(code, 'short')
        row = {
            'key': code,
            'code': code,
            'label': short or code,
            'name': meta(code, 'name'),
            'brand': meta(code, 'brand'),
            'province': meta(code, 'province'),
            'city': meta(code, 'city'),
        }
        for metric in ('net', 'net_cash', 'qty'):
            series = {}
            total = 0.0
            for month in cm_months:
                val = float(agg.at[(code, month), metric]) if (code, month) in agg.index else 0.0
                if pd.isna(val):
                    val = 0.0
                series[month] = val
                total += val
            row[metric] = series
            row[f'total_{metric}'] = total
        cm_rows.append(row)

    cm_rows.sort(key=lambda r: (-r['total_net'], r['label'], r['brand'], r['code']))
    return {'months': cm_months, 'rows': cm_rows}


@lru_cache(maxsize=1)
def _draft_cat2_map() -> dict[str, str]:
    """نگاشت کد کالا به زیرگروه شیت draft (`products.csv`) برای تفکیک دقیق‌تر اکسیدان، پودر و چسب مو."""
    if not RS.PRODUCTS_FILE.exists():
        return {}
    p = pd.read_csv(RS.PRODUCTS_FILE, dtype=str, usecols=['code', 'cat2'], encoding='utf-8-sig').fillna('')
    p['code'] = p['code'].map(loader._clean_code)
    p['cat2'] = p['cat2'].map(RS.norm)
    p = p[p['code'].ne('') & p['cat2'].ne('')].drop_duplicates('code')
    return dict(zip(p['code'], p['cat2']))


def _extract_ml(products: pd.Series) -> pd.Series:
    """استخراج حجم (میل) از نام کالا به‌صورت `<عدد> میل` و در غیر این صورت `سایر`."""
    trans = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
    normed = products.map(lambda x: RS.norm(x).translate(trans))
    nums = normed.str.extract(r'(\d+)\s*(?:میل|ml)', flags=re.I)[0]
    return nums.where(nums.notna(), '').map(lambda n: f'{n} میل' if n else 'سایر')


def _sub_label(group: str, df: pd.DataFrame, draft_cat2: dict[str, str]) -> pd.Series:
    """تعیین برچسب زیرگروه برای سطرهای یک گروه اصلی تا جمع زیرگروه‌ها دقیقاً برابر جمع همان گروه شود."""
    products = df['product'] if 'product' in df.columns else pd.Series('', index=df.index)
    prod_norm = products.map(RS.norm)
    codes = df['product_code'].astype(str) if 'product_code' in df.columns else pd.Series('', index=df.index)
    mapped = codes.map(draft_cat2).fillna('')

    if group in ('رنگ مو', 'اسپری مو'):
        return _extract_ml(products)

    if group == 'اکسیدان':
        out = mapped.where(mapped.ne(''), '')
        fb = pd.Series('سایر', index=df.index)
        fb = fb.where(~prod_norm.str.contains(r'(?:4|۴)\s*لیتر', regex=True), 'اکسیدان 4/5')
        fb = fb.where(~prod_norm.str.contains(r'(?:1|۱)\s*لیتر|1000|۱۰۰۰', regex=True), 'اکسیدان متوسط')
        fb = fb.where(~prod_norm.str.contains(r'150|180|200|۱۵۰|۱۸۰|۲۰۰', regex=True), 'اکسیدان ریز')
        return out.where(out.ne(''), fb)

    if group == 'پودر دکلره':
        out = mapped.where(mapped.ne(''), '')
        fb = pd.Series('پودر -سایر', index=df.index)
        fb = fb.where(~prod_norm.str.contains(r'(?:2|۲)\s*کیلو', regex=True), 'پودر 2')
        fb = fb.where(~prod_norm.str.contains(r'(?:1|۱)\s*کیلو|1200|۱۲۰۰', regex=True), 'پودر 1')
        return out.where(out.ne(''), fb)

    if group == 'چسب مو':
        c1 = df['cat1'].map(RS.norm) if 'cat1' in df.columns else pd.Series('', index=df.index)
        valid_c1 = c1.isin({'اسپری چسب مو فلزی', 'اسپری چسب مو پت'})
        out = c1.where(valid_c1, mapped)
        fb = pd.Series('اسپری چسب مو فلزی', index=df.index)
        fb = fb.where(~prod_norm.str.contains(r'پمپی|پت', regex=True), 'اسپری چسب مو پت')
        return out.where(out.ne(''), fb)

    if group == MULHENS_COL:
        c2 = df['cat2'].map(RS.norm) if 'cat2' in df.columns else pd.Series('', index=df.index)
        c1 = df['cat1'].map(RS.norm) if 'cat1' in df.columns else pd.Series('', index=df.index)
        out = pd.Series('سایر مولهنس', index=df.index)
        is_deo = c2.eq('اسپری مولهنس') | c1.eq('اسپری مولهنس')
        is_splash = c2.eq('بادی اسپلش') | c1.eq('بادی اسپلش')
        is_mam = c2.eq('مام') | c1.isin({'رولان 60', 'رولان 50', 'رولان 75', 'مام'})
        is_perfume = c2.eq('عطر مولهنس') | c1.eq('عطر مولهنس')
        out = out.where(~is_deo, 'دئودورانت')
        out = out.where(~is_splash, 'بادی اسپلش')
        out = out.where(~is_mam, 'مام')
        perf_label = pd.Series('عطر مولهنس', index=df.index)
        perf_label = perf_label.where(~prod_norm.str.contains(r'27\s*میل|۲۷\s*میل', regex=True), 'عطر ۲۷ میل')
        perf_label = perf_label.where(~prod_norm.str.contains(r'35\s*میل|۳۵\s*میل', regex=True), 'عطر ۳۵ میل')
        return out.where(~is_perfume, perf_label)

    return pd.Series('سایر', index=df.index)


def _customer_brand_main_cats(snap: dict, cust: pd.DataFrame, s: pd.DataFrame) -> dict:
    """فروش تعدادی گروه‌های کالای اصلی و ریز زیرگروه‌های هر گروه به تفکیک مشتری - برند در بازه انتخاب‌شده."""
    cats = [name for name, _ in MAIN_CAT_GROUPS] + [MULHENS_COL]
    cat_col = 'cat1' if 'cat1' in s.columns else 'cat2'
    info = snap['customers'].drop_duplicates('code').set_index('code')
    codes = list(dict.fromkeys([
        *(str(c) for c in cust['code'].dropna().tolist()),
        *(str(c) for c in s['code'].dropna().tolist()),
    ]))

    def meta(code: str, col: str) -> str:
        if code not in info.index or col not in info.columns:
            return ''
        val = info.loc[code, col]
        return '' if pd.isna(val) else str(val)

    group_masks: dict[str, pd.Series] = {}
    if len(s):
        cat_series = s[cat_col].map(RS.norm)
        for name, sources in MAIN_CAT_GROUPS:
            group_masks[name] = cat_series.isin(sources)
        is_brand = s['brand'].map(RS.norm).eq(MULHENS_COL) if 'brand' in s.columns else pd.Series(False, index=s.index)
        cat_match = pd.Series(False, index=s.index)
        if 'cat2' in s.columns:
            cat_match |= s['cat2'].map(RS.norm).isin(MULHENS_CAT2)
        if 'cat1' in s.columns:
            cat_match |= s['cat1'].map(RS.norm).isin(MULHENS_CAT1)
        not_excluded = pd.Series(True, index=s.index)
        if 'product' in s.columns:
            not_excluded &= ~s['product'].map(RS.norm).str.contains(MULHENS_EXCLUDE_RE, regex=True, case=False)
        if 'product_code' in s.columns:
            not_excluded &= ~s['product_code'].astype(str).str.startswith('16099')
        group_masks[MULHENS_COL] = is_brand & cat_match & not_excluded
        cat_aggs = {name: s[group_masks[name]].groupby('code')['qty'].sum() for name in cats}
    else:
        cat_aggs = {name: pd.Series(dtype=float) for name in cats}

    rows = []
    for code in codes:
        short = meta(code, 'short')
        row_brand = meta(code, 'brand')
        label = short or code
        qty_map = {}
        total_qty = 0.0
        for name in cats:
            series = cat_aggs[name]
            val = float(series.at[code]) if code in series.index else 0.0
            if pd.isna(val):
                val = 0.0
            qty_map[name] = val
            total_qty += val
        rows.append({
            'key': code,
            'code': code,
            'label': label,
            'name': meta(code, 'name'),
            'brand': row_brand,
            'customer_brand': f'{label} — {row_brand}' if row_brand else label,
            'province': meta(code, 'province'),
            'city': meta(code, 'city'),
            'qty': qty_map,
            'total_qty': total_qty,
        })
    rows.sort(key=lambda r: (-r['total_qty'], r['label'], r['brand'], r['code']))

    draft_cat2 = _draft_cat2_map() if len(s) else {}
    details: dict[str, dict] = {}
    for group in cats:
        if not len(s):
            details[group] = {'cats': [], 'by_code': {}}
            continue
        sub_df = s[group_masks[group]]
        if not len(sub_df):
            details[group] = {'cats': [], 'by_code': {}}
            continue
        labels = _sub_label(group, sub_df, draft_cat2)
        agg = sub_df.assign(_sub=labels).groupby(['code', '_sub'])['qty'].sum()
        totals = agg.groupby(level=1).sum()
        sub_cats = sorted((c for c, v in totals.items() if v > 0), key=lambda c: (-float(totals[c]), c))
        by_code: dict[str, dict[str, float]] = {}
        for (code, sc), val in agg.items():
            if sc not in sub_cats or pd.isna(val) or val == 0:
                continue
            by_code.setdefault(str(code), {})[sc] = float(val)
        details[group] = {'cats': sub_cats, 'by_code': by_code}

    return {'cats': cats, 'rows': rows, 'details': details}


def report(snap: dict, period: str, brand: str | None = None,
           province: str | None = None, customer: str | None = None) -> dict:
    s, r, ly, keep, period = RS._scope(snap, period, brand, province, customer)
    current, _, _ = RS.window(snap, period)
    requests = snap['lines'][current & keep & snap['lines']['kind'].eq('Q')]
    cust = snap['customers']
    for col, selected in [('brand', brand), ('province', province), ('code', customer)]:
        if selected:
            cust = cust[cust[col].map(RS.norm).eq(RS.norm(selected))]

    def aggregate(dim: str, include_roster: bool = False) -> list[dict]:
        def sums(df, fields):
            return df.groupby(dim)[list(fields)].sum().rename(columns=fields)
        g = sums(s, {'net': 'net', 'gross': 'gross', 'qty': 'qty', 'cash': 'cash', 'mgmt': 'mgmt', 'tax': 'tax'})
        g = g.join(sums(ly, {'net': 'ly_net'}), how='outer')
        g = g.join(sums(r, {'net': 'returns', 'qty': 'ret_qty'}), how='outer')
        g = g.join(sums(requests, {'gross': 'req_gross', 'qty': 'req_qty'}), how='outer')
        g = g.join(s.drop_duplicates(['code', 'date']).groupby(dim).size().rename('invoices'), how='outer')
        g = g.join(s.groupby(dim)['code'].nunique().rename('customers'), how='outer')
        if include_roster:
            g = g.reindex(g.index.union(cust['code']))
        g = g.fillna(0)
        g['net_cash'] = g.net + g.cash
        g['discount'] = g.gross + g.tax - g.net
        g['other_disc'] = g.discount - g.cash - g.mgmt
        gross = g.gross.where(g.gross > 0)
        for rate, amount in [('disc_rate', 'discount'), ('cash_rate', 'cash'),
                             ('mgmt_rate', 'mgmt'), ('other_rate', 'other_disc')]:
            g[rate] = g[amount] / gross
        g['return_rate'] = g.returns / g.net.where(g.net > 0)
        g['growth'] = g.net / g.ly_net.where(g.ly_net > 0) - 1
        g['share'] = g.net / float(s.net.sum()) if s.net.sum() else None
        g['avg_invoice'] = g.net / g.invoices.where(g.invoices > 0)
        g = g.reset_index().rename(columns={dim: 'key'})
        g['label'] = g['key']
        if dim == 'code':
            info = snap['customers'].drop_duplicates('code').set_index('code')
            for col in ['short', 'name', 'province', 'brand', 'city']:
                g[col] = g['key'].map(info[col])
            g['label'] = g['short'].fillna(g['key'])
            g['last_date'] = g['key'].map(snap['lines'][snap['lines']['kind'].eq('S')].groupby('code')['date'].max())
        return A.records(g.sort_values('net', ascending=False))

    def heat(df: pd.DataFrame, metric: str) -> list[dict]:
        return A.records(df.groupby(['province', 'date']).agg(net=(metric, 'sum'), qty=('qty', 'sum')).reset_index())

    daily = s.groupby('date').agg(net=('net', 'sum'), qty=('qty', 'sum'))
    daily = daily.join(requests.groupby('date')['gross'].sum().rename('req_gross'), how='outer')
    daily = daily.join(r.groupby('date')['net'].sum().rename('returns'), how='outer').fillna(0)
    kpis = RS._kpis(s, r, ly, cust['code'], RS._ytd(snap, keep), requests)
    kpis.update(mgmt=float(s.mgmt.sum()), tax=float(s.tax.sum()),
                other_disc=float((s.gross + s.tax - s.net - s.cash - s.mgmt).sum()))
    # NetPrice راهکاران شامل مالیات است؛ نرخ قدیمی _kpis (۱ − خالص/ناخالص)
    # برای تحلیل تخفیف معتبر نیست. همه کارت‌ها و نمودارها از همین مبنا استفاده می‌کنند.
    kpis['discount'] = kpis['gross'] + kpis['tax'] - kpis['net']
    for rate, amount in [('disc_rate', 'discount'), ('cash_rate', 'cash'),
                         ('mgmt_rate', 'mgmt'), ('other_rate', 'other_disc')]:
        kpis[rate] = kpis[amount] / kpis['gross'] if kpis['gross'] > 0 else None
    monthly_keep = keep
    if period.startswith('R:'):
        _, comparison, _ = RS.window(snap, period)
        monthly_keep = keep & (current | comparison)
    monthly = RS._monthly(snap['lines'], monthly_keep, snap['today'])
    sales = snap['lines'][monthly_keep & snap['lines']['kind'].eq('S')]
    qty_by_month = sales.groupby('month')['qty'].sum()
    for row in monthly:
        month = row['month']
        row['qty'] = float(qty_by_month.get(month, 0))
        row['ly_qty'] = float(qty_by_month.get(f"{int(month[:4])-1}{month[4:]}", 0))
    provinces = aggregate('province')
    brand_mix = s.groupby(['province', 'brand'])[['net', 'qty']].sum()
    for row in provinces:
        row['brands'] = ([{'brand': brand_name, 'net': float(values.net), 'qty': float(values.qty)}
                          for brand_name, values in brand_mix.loc[row['key']].iterrows()]
                         if row['key'] in brand_mix.index.get_level_values('province') else [])
    if period.startswith('R:'):
        cm_sales = s
        cm_months = sorted(cm_sales['month'].dropna().unique().tolist())
    else:
        cm_months = [row['month'] for row in monthly]
        cm_sales = snap['lines'][keep & snap['lines']['kind'].eq('S') & snap['lines']['month'].isin(cm_months)]
    customer_brand_monthly = _customer_brand_monthly(snap, cust, cm_sales, cm_months)
    customer_brand_main_cats = _customer_brand_main_cats(snap, cust, s)
    return {'period': period, 'kpis': kpis, 'provinces': provinces,
            'customers': aggregate('code', True), 'brands': aggregate('brand'), 'categories': aggregate('cat2'),
            'daily': A.records(daily.reset_index()), 'heat': heat(s, 'net'), 'heat_req': heat(requests, 'gross'),
            'monthly': monthly,
            'customer_brand_monthly': customer_brand_monthly,
            'customer_brand_main_cats': customer_brand_main_cats,
            'goods': RS.build_tree(s, ly, r)}
