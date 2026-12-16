import json
import unittest
from unittest.mock import patch

import pandas as pd
from b2b_workspace import report, quality_snapshot


def snapshot():
    customers = pd.DataFrame([
        dict(code='1', short='same person', name='same person A', brand='A', province='East', city='e'),
        dict(code='2', short='same person', name='same person B', brand='B', province='West', city='w'),
        dict(code='3', short='inactive', name='inactive', brand='A', province='East', city='e'),
    ])
    values = [
        ('S', '1', '1405/08/02', 'p1', 10, 1000, 950, 20, 30, 100),
        ('S', '1', '1405/08/02', 'p2', 5, 500, 450, 10, 20, 50),
        ('S', '2', '1405/08/03', 'p1', 4, 400, 360, 0, 0, 0),
        ('R', '1', '1405/08/04', 'p1', 2, 200, 180, 0, 0, 0),
        ('Q', '1', '1405/08/01', 'p1', 20, 2000, 1900, 0, 0, 0),
        ('S', '1', '1404/08/02', 'p1', 6, 600, 560, 0, 0, 0),
    ]
    lines = pd.DataFrame(values, columns=['kind', 'code', 'date', 'product_code', 'qty', 'gross', 'net', 'cash', 'mgmt', 'tax'])
    lines['month'] = lines.date.str[:7]
    lines['product'] = lines.product_code
    lines['cat2'] = lines.product_code.map({'p1': 'رنگ مو', 'p2': 'اکسیدان'})
    lines['inv'] = '1'
    lines = lines.merge(customers, on='code')
    return dict(lines=lines, customers=customers, today='1405/08/20')


class B2BWorkspaceTest(unittest.TestCase):
    def test_date_range_filters_sales_requests_and_returns(self):
        data = report(snapshot(), 'R:1405/08/01:1405/08/02')
        self.assertEqual(data['kpis']['net'], 1400)
        self.assertEqual(data['kpis']['returns'], 0)
        self.assertEqual(data['kpis']['req_gross'], 2000)
        self.assertEqual(sum(r['net'] for r in data['monthly']), 1400)

    def test_quality_excludes_noncommercial_groups_from_totals_and_all_dimensions(self):
        for category in ['استند', 'استند رومیزی', 'استند/تبلیغاتی', 'تستر کرم پودر', 'تستر رژ لب', 'تستر پنکک', 'تبلیغاتی', 'سایر', 'نامشخص']:
            with self.subTest(category=category):
                snap = snapshot()
                snap['lines'].loc[snap['lines'].product_code.eq('p1'), 'cat2'] = category
                filtered = quality_snapshot(snap)
                data = report(filtered, '1405/08')
                self.assertEqual(data['kpis']['net'], 450)
                self.assertEqual(data['kpis']['cash'], 10)
                self.assertEqual(data['kpis']['mgmt'], 20)
                self.assertEqual(data['kpis']['other_disc'], 70)
                self.assertEqual([r['key'] for r in data['categories']], ['اکسیدان'])
                for dim in ('brands', 'customers', 'provinces'):
                    self.assertEqual(sum(r['net'] for r in data[dim]), 450)
                self.assertEqual(report(snap, '1405/08')['kpis']['net'], 1760)

    def test_quality_uses_real_dashboard_category_when_old_category_is_unknown(self):
        snap = snapshot()
        snap['lines']['cat1'] = 'سایر'
        self.assertEqual(len(quality_snapshot(snap)['lines']), len(snap['lines']))

    def test_totals_and_tax_adjusted_discount(self):
        data = report(snapshot(), '1405/08')
        self.assertEqual(data['kpis']['net'], 1760)
        self.assertEqual(data['kpis']['returns'], 180)
        self.assertEqual(data['kpis']['req_gross'], 2000)
        self.assertEqual(data['kpis']['qty'], 19)
        self.assertEqual(data['kpis']['other_disc'], 210)
        self.assertEqual(data['kpis']['discount'], 290)
        self.assertAlmostEqual(data['kpis']['disc_rate'], 290 / 1900)
        self.assertAlmostEqual(data['kpis']['cash_rate'], 30 / 1900)
        self.assertAlmostEqual(data['kpis']['mgmt_rate'], 50 / 1900)
        self.assertAlmostEqual(data['kpis']['other_rate'], 210 / 1900)
        self.assertEqual(data['goods']['total']['net'], 1760)
        for key in ('provinces', 'customers', 'brands', 'categories'):
            self.assertEqual(sum(row['discount'] for row in data[key]), 290)
            for row in data[key]:
                if row['gross'] > 0:
                    self.assertAlmostEqual(row['disc_rate'], row['cash_rate'] + row['mgmt_rate'] + row['other_rate'])
            self.assertEqual(sum(row['net'] for row in data[key]), 1760)
            self.assertEqual(sum(row['returns'] for row in data[key]), 180)
            self.assertEqual(sum(row['req_gross'] for row in data[key]), 2000)
        # JSON contains no NaN, even for customers with no activity.
        json.dumps(data, allow_nan=False)

    def test_customer_codes_preserved_and_effective_invoice_count(self):
        data = report(snapshot(), '1405/08')
        customers = {row['key']: row for row in data['customers']}
        self.assertEqual(set(customers), {'1', '2', '3'})
        self.assertEqual(customers['1']['invoices'], 1)
        self.assertEqual(customers['1']['net_cash'], 1430)
        self.assertEqual(customers['3']['net'], 0)
        self.assertAlmostEqual(customers['1']['growth'], 1400/560-1)

    def test_filters_apply_to_every_report(self):
        data = report(snapshot(), '1405/08', province='West', customer='2')
        self.assertEqual(data['kpis']['net'], 360)
        self.assertEqual(data['kpis']['req_gross'], 0)
        self.assertEqual([r['key'] for r in data['customers']], ['2'])
        self.assertEqual([r['key'] for r in data['brands']], ['B'])
        self.assertTrue(all(r['province'] == 'West' for r in data['heat']))
        self.assertEqual(data['goods']['total']['qty'], 4)
        month = next(m for m in data['monthly'] if m['month'] == '1405/08')
        self.assertEqual(month['qty'], 4)
        self.assertEqual(month['ly_qty'], 0)

    def test_monthly_quantities_include_same_month_last_year(self):
        data = report(snapshot(), '1405/08')
        month = next(m for m in data['monthly'] if m['month'] == '1405/08')
        self.assertEqual(month['qty'], 19)
        self.assertEqual(month['ly_qty'], 6)

    def test_map_brand_breakdown_preserves_amounts_and_quantities(self):
        snap = snapshot()
        snap['lines']['province'] = 'East'
        snap['customers']['province'] = 'East'
        data = report(snap, '1405/08')
        province = data['provinces'][0]
        brands = {r['brand']: r for r in province['brands']}
        self.assertEqual(brands['A']['net'], 1400)
        self.assertEqual(brands['A']['qty'], 15)
        self.assertEqual(brands['B']['net'], 360)
        self.assertEqual(brands['B']['qty'], 4)
        self.assertEqual(sum(r['net'] for r in brands.values()), province['net'])
        self.assertEqual(sum(r['qty'] for r in brands.values()), province['qty'])

    def test_no_activity_and_request_only_periods(self):
        for period in ('1405/07', '1405/08/01'):
            with self.subTest(period=period):
                data = report(snapshot(), period)
                self.assertEqual(data['kpis']['net'], 0)
                self.assertIsNone(data['kpis']['disc_rate'])
                self.assertIsNone(data['kpis']['cash_rate'])
                json.dumps(data, allow_nan=False)
                self.assertEqual(data['kpis']['req_gross'], 2000 if period == '1405/08/01' else 0)

    def test_product_filter_snapshot_and_selected_day(self):
        snap = snapshot()
        snap['lines'] = snap['lines'][snap['lines'].product_code.eq('p2')]
        data = report(snap, '1405/08/02')
        self.assertEqual(data['kpis']['net'], 450)
        self.assertEqual(data['goods']['total']['qty'], 5)
        self.assertEqual(sum(r['net'] for r in data['daily']), 450)

    def test_api_payload_includes_metadata_and_product_filters(self):
        from fastapi.testclient import TestClient
        import app as api
        snap = {**snapshot(), 'fetched': 1, 'since': '1404/01/01'}
        # No lifespan: tests must not launch live SQL workers or write caches.
        client = TestClient(api.app)
        with patch.object(api, '_rk_sales', return_value=snap), patch.object(api.RK_SALES, 'is_live', return_value=False), \
             patch.object(api.exir_auth, 'internal_key', return_value='workspace-test-key'):
            response = client.get('/api/rk_sales/workspace?period=1405/08&product=p2&quality_only=1',
                                  headers={'X-Exir-Internal-Key': 'workspace-test-key'})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['kpis']['net'], 450)
        self.assertEqual(data['kpis']['discount'], 100)
        self.assertAlmostEqual(data['kpis']['disc_rate'], .2)
        self.assertAlmostEqual(data['categories'][0]['disc_rate'], .2)
        self.assertEqual(data['goods']['total']['qty'], 5)
        self.assertEqual(data['options']['brands'], ['A', 'B'])
        self.assertEqual(data['today'], '1405/08/20')
        self.assertFalse(data['live'])

    def test_customer_brand_monthly_groups_by_person_and_brand_across_months(self):
        snap = snapshot()
        # Add another sale for code '1' in month 1405/07 to test multi-month breakdown, plus a NaN city/province edge case
        extra = pd.DataFrame([{
            'kind': 'S', 'code': '1', 'date': '1405/07/10', 'month': '1405/07',
            'product_code': 'p1', 'product': 'p1', 'cat2': 'رنگ مو', 'inv': '2',
            'qty': 3, 'gross': 300, 'net': 270, 'cash': 15, 'mgmt': 0, 'tax': 0,
            'short': 'same person', 'name': 'same person A', 'brand': 'A', 'province': 'East', 'city': 'e',
        }])
        snap['lines'] = pd.concat([snap['lines'], extra], ignore_index=True)
        snap['customers'].loc[snap['customers']['code'].eq('3'), 'city'] = float('nan')

        data = report(snap, 'YTD')
        cbm = data['customer_brand_monthly']
        self.assertEqual(cbm['months'], [f'1405/{m:02d}' for m in range(1, 9)])
        rows = {r['code']: r for r in cbm['rows']}
        # Separate codes for 'same person' in brands A ('1') and B ('2') remain separate, plus inactive '3'
        self.assertEqual(set(rows), {'1', '2', '3'})
        self.assertEqual(rows['1']['brand'], 'A')
        self.assertEqual(rows['2']['brand'], 'B')
        self.assertEqual(rows['1']['net']['1405/07'], 270)
        self.assertEqual(rows['1']['net']['1405/08'], 1400)
        self.assertEqual(rows['1']['net_cash']['1405/07'], 285)
        self.assertEqual(rows['1']['net_cash']['1405/08'], 1430)
        self.assertEqual(rows['1']['qty']['1405/07'], 3)
        self.assertEqual(rows['1']['qty']['1405/08'], 15)
        self.assertEqual(rows['1']['total_net'], 1670)
        self.assertEqual(rows['1']['total_net_cash'], 1715)
        self.assertEqual(rows['1']['total_qty'], 18)
        self.assertEqual(rows['2']['net']['1405/08'], 360)
        self.assertEqual(rows['3']['total_net'], 0)
        self.assertEqual(rows['3']['city'], '')
        json.dumps(data, allow_nan=False)

        # Brand filter scopes both rows and values
        filtered_brand = report(snap, 'YTD', brand='B')['customer_brand_monthly']
        self.assertEqual([r['code'] for r in filtered_brand['rows']], ['2'])
        self.assertEqual(filtered_brand['rows'][0]['total_net'], 360)

        # Date range R:from:to scopes months to the range
        ranged = report(snap, 'R:1405/08/01:1405/08/02')['customer_brand_monthly']
        self.assertEqual(ranged['months'], ['1405/08'])
        r_rows = {r['code']: r for r in ranged['rows']}
        self.assertEqual(r_rows['1']['total_net'], 1400)
        self.assertEqual(r_rows['2']['total_net'], 0)

    def test_customer_brand_main_cats_counts_five_main_cat1_groups_and_respects_date_range(self):
        snap = snapshot()
        snap['lines']['cat1'] = snap['lines']['product_code'].map({'p1': 'رنگ مو', 'p2': 'اکسیدان'})
        extra = pd.DataFrame([
            # Outside custom date range (should be excluded when filtering R:1405/08/01:1405/08/03)
            {
                'kind': 'S', 'code': '1', 'date': '1405/08/05', 'month': '1405/08',
                'product_code': 'p3', 'product': 'p3', 'cat1': 'پودر دکلره', 'cat2': 'پودر دکلره', 'inv': '2',
                'qty': 7, 'gross': 700, 'net': 650, 'cash': 0, 'mgmt': 0, 'tax': 0,
                'short': 'same person', 'name': 'same person A', 'brand': 'A', 'province': 'East', 'city': 'e',
            },
            # Inside range, non-main cat1 group (must not be counted in main_cats or total_qty)
            {
                'kind': 'S', 'code': '1', 'date': '1405/08/02', 'month': '1405/08',
                'product_code': 'p4', 'product': 'p4', 'cat1': 'لاک ناخن', 'cat2': 'لاک ناخن', 'inv': '3',
                'qty': 9, 'gross': 900, 'net': 800, 'cash': 0, 'mgmt': 0, 'tax': 0,
                'short': 'same person', 'name': 'same person A', 'brand': 'A', 'province': 'East', 'city': 'e',
            },
            # Inside range, main cat1 group (فلزی + پت) for code '2' (same person, brand B)
            {
                'kind': 'S', 'code': '2', 'date': '1405/08/03', 'month': '1405/08',
                'product_code': 'p5', 'product': 'p5', 'cat1': 'اسپری چسب مو فلزی', 'cat2': 'چسب مو', 'inv': '4',
                'qty': 6, 'gross': 600, 'net': 540, 'cash': 0, 'mgmt': 0, 'tax': 0,
                'short': 'same person', 'name': 'same person B', 'brand': 'B', 'province': 'West', 'city': 'w',
            },
            {
                'kind': 'S', 'code': '2', 'date': '1405/08/03', 'month': '1405/08',
                'product_code': 'p6', 'product': 'p6', 'cat1': 'اسپری چسب مو پت', 'cat2': 'چسب مو', 'inv': '5',
                'qty': 3, 'gross': 300, 'net': 270, 'cash': 0, 'mgmt': 0, 'tax': 0,
                'short': 'same person', 'name': 'same person B', 'brand': 'B', 'province': 'West', 'city': 'w',
            },
        ])
        snap['lines'] = pd.concat([snap['lines'], extra], ignore_index=True)

        data = report(snap, 'R:1405/08/01:1405/08/03')
        main = data['customer_brand_main_cats']
        self.assertEqual(main['cats'], ['رنگ مو', 'اکسیدان', 'پودر دکلره', 'اسپری مو', 'چسب مو', 'مولهنس'])
        rows = {r['code']: r for r in main['rows']}
        self.assertEqual(set(rows), {'1', '2', '3'})
        self.assertEqual(rows['1']['customer_brand'], 'same person — A')
        self.assertEqual(rows['2']['customer_brand'], 'same person — B')
        # For code '1' in range: p1 (رنگ مو)=10, p2 (اکسیدان)=5; p3 outside range, p4 non-main, R & Q ignored
        self.assertEqual(rows['1']['qty']['رنگ مو'], 10)
        self.assertEqual(rows['1']['qty']['اکسیدان'], 5)
        self.assertEqual(rows['1']['qty']['پودر دکلره'], 0)
        self.assertEqual(rows['1']['total_qty'], 15)
        # For code '2' in range: p1 (رنگ مو)=4, p5 (اسپری چسب مو فلزی)=6 + p6 (اسپری چسب مو پت)=3
        self.assertEqual(rows['2']['qty']['رنگ مو'], 4)
        self.assertEqual(rows['2']['qty']['چسب مو'], 9)
        self.assertEqual(rows['2']['total_qty'], 13)
        self.assertEqual(rows['3']['total_qty'], 0)
        json.dumps(data, allow_nan=False)

    def test_customer_brand_main_cats_includes_mulhens_column(self):
        snap = snapshot()
        snap['lines']['cat1'] = snap['lines']['product_code'].map({'p1': 'رنگ مو', 'p2': 'اکسیدان'})
        mulhens_cust = pd.DataFrame([
            dict(code='790001', short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
        ])
        snap['customers'] = pd.concat([snap['customers'], mulhens_cust], ignore_index=True)
        extra = pd.DataFrame([
            # Included Mühlhens items: deodorant, body splash, 27ml & 35ml perfume, roll-on
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601101001',
                 product='دئودورانت 200 میل MULHENS', cat1='اسپری مولهنس', cat2='اسپری مولهنس', inv='10',
                 qty=12, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601103001',
                 product='بادی اسپلش 240میل مولهنس', cat1='بادی اسپلش', cat2='بادی اسپلش', inv='10',
                 qty=8, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601104001',
                 product='عطر 27 میل دئودورانت MULHENS', cat1='عطر مولهنس', cat2='عطر مولهنس', inv='10',
                 qty=20, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601106001',
                 product='عطر 35میل مردانه MULHENS', cat1='عطر مولهنس', cat2='عطر مولهنس', inv='10',
                 qty=10, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601102001',
                 product='مام 60 میل MULHENS', cat1='رولان 60', cat2='مام', inv='10',
                 qty=5, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            # Excluded Mühlhens items: shaving foam, lotion, sticker/POSM, 30ml perfume
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1607101001',
                 product='اسپری کف ریش مولهنس', cat1='اسپری کف ریش', cat2='اسپری کف ریش', inv='10',
                 qty=100, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1606501001',
                 product='لوسیون مرطوب کننده MULHENS', cat1='لوسیون', cat2='لوسیون', inv='10',
                 qty=100, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1609930001',
                 product='استیکر بادی اسپلش MULHENS', cat1='بادی اسپلش', cat2='بادی اسپلش', inv='10',
                 qty=50, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601107001',
                 product='عطر 30 میل MULHENS', cat1='عطر مولهنس', cat2='عطر مولهنس', inv='10',
                 qty=30, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            # Non-Mühlhens customer buying body splash must NOT count into مولهنس
            dict(kind='S', code='1', date='1405/08/02', month='1405/08', product_code='990001',
                 product='بادی اسپلش برند دیگر', cat1='بادی اسپلش', cat2='بادی اسپلش', inv='11',
                 qty=77, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='same person', name='same person A', brand='A', province='East', city='e'),
        ])
        snap['lines'] = pd.concat([snap['lines'], extra], ignore_index=True)

        data = report(snap, '1405/08')
        rows = {r['code']: r for r in data['customer_brand_main_cats']['rows']}
        self.assertEqual(rows['790001']['qty']['مولهنس'], 55)  # 12 + 8 + 20 + 10 + 5
        self.assertEqual(rows['790001']['total_qty'], 55)
        self.assertEqual(rows['1']['qty']['مولهنس'], 0)
        json.dumps(data, allow_nan=False)

    def test_customer_brand_main_cats_details_break_down_each_main_group(self):
        snap = snapshot()
        snap['lines']['cat1'] = snap['lines']['product_code'].map({'p1': 'رنگ مو', 'p2': 'اکسیدان'})
        snap['lines'].loc[snap['lines']['product_code'].eq('p1'), 'product'] = 'رنگ مو 100 میل'
        snap['lines'].loc[snap['lines']['product_code'].eq('p2'), 'product'] = 'اکسیدان 180 میل'
        mulhens_cust = pd.DataFrame([
            dict(code='790001', short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
        ])
        snap['customers'] = pd.concat([snap['customers'], mulhens_cust], ignore_index=True)
        extra = pd.DataFrame([
            dict(kind='S', code='1', date='1405/08/02', month='1405/08', product_code='p1b',
                 product='رنگ مو 125 میل', cat1='رنگ مو', cat2='رنگ مو', inv='10',
                 qty=6, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='same person', name='same person A', brand='A', province='East', city='e'),
            dict(kind='S', code='2', date='1405/08/03', month='1405/08', product_code='1100304002',
                 product='اسپری چسب مو 250 میل فلزی', cat1='اسپری چسب مو فلزی', cat2='چسب مو', inv='12',
                 qty=9, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='same person', name='same person B', brand='B', province='West', city='w'),
            dict(kind='S', code='2', date='1405/08/03', month='1405/08', product_code='1100304001',
                 product='اسپری چسب مو 250 میل پمپی مگا', cat1='اسپری چسب مو پت', cat2='چسب مو', inv='13',
                 qty=3, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='same person', name='same person B', brand='B', province='West', city='w'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601101001',
                 product='دئودورانت 200 میل MULHENS', cat1='اسپری مولهنس', cat2='اسپری مولهنس', inv='10',
                 qty=12, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601103001',
                 product='بادی اسپلش 240میل مولهنس', cat1='بادی اسپلش', cat2='بادی اسپلش', inv='10',
                 qty=8, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601104001',
                 product='عطر 27 میل دئودورانت MULHENS', cat1='عطر مولهنس', cat2='عطر مولهنس', inv='10',
                 qty=20, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601106001',
                 product='عطر 35میل مردانه MULHENS', cat1='عطر مولهنس', cat2='عطر مولهنس', inv='10',
                 qty=10, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
            dict(kind='S', code='790001', date='1405/08/02', month='1405/08', product_code='1601102001',
                 product='مام 60 میل MULHENS', cat1='رولان 60', cat2='مام', inv='10',
                 qty=5, gross=100, net=90, cash=0, mgmt=0, tax=0,
                 short='ali', name='ali mulhens', brand='مولهنس', province='Tehran', city='Tehran'),
        ])
        snap['lines'] = pd.concat([snap['lines'], extra], ignore_index=True)

        main = report(snap, '1405/08')['customer_brand_main_cats']
        rows = {r['code']: r for r in main['rows']}
        details = main['details']

        # Mühlhens breakdown sums to row['qty']['مولهنس']
        self.assertEqual(details['مولهنس']['cats'], ['عطر ۲۷ میل', 'دئودورانت', 'عطر ۳۵ میل', 'بادی اسپلش', 'مام'])
        m_sub = details['مولهنس']['by_code']['790001']
        self.assertEqual(sum(m_sub.values()), rows['790001']['qty']['مولهنس'])
        self.assertEqual(m_sub['عطر ۲۷ میل'], 20)
        self.assertEqual(m_sub['دئودورانت'], 12)

        # چسب مو splits into فلزی and پت and sums to row['qty']['چسب مو']
        self.assertEqual(details['چسب مو']['cats'], ['اسپری چسب مو فلزی', 'اسپری چسب مو پت'])
        g_sub = details['چسب مو']['by_code']['2']
        self.assertEqual(g_sub['اسپری چسب مو فلزی'], 9)
        self.assertEqual(g_sub['اسپری چسب مو پت'], 3)
        self.assertEqual(sum(g_sub.values()), rows['2']['qty']['چسب مو'])

        # رنگ مو splits by volume
        self.assertEqual(details['رنگ مو']['cats'], ['100 میل', '125 میل'])
        self.assertEqual(details['رنگ مو']['by_code']['1'], {'100 میل': 10.0, '125 میل': 6.0})
        json.dumps(main, allow_nan=False)


if __name__ == '__main__':
    unittest.main()
