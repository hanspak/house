from pathlib import Path
import datetime as dt
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import compare_data as cd  # noqa: E402
import market_compare  # noqa: E402
import rone_prices  # noqa: E402


class RegionKeyTests(unittest.TestCase):
    def test_kb_keys(self):
        self.assertEqual(cd.kb_key('전국'), '전국')
        self.assertEqual(cd.kb_key('서울특별시'), '서울')
        self.assertEqual(cd.kb_key('서울특별시|강남구'), '서울|강남구')
        self.assertEqual(cd.kb_key('경기도|수원시'), '경기|수원시')
        self.assertIsNone(cd.kb_key('6개광역시'))
        self.assertIsNone(cd.kb_key('세종특별자치시|세종'))

    def test_molit_keys_use_city_level_in_provinces(self):
        self.assertEqual(cd.molit_key('경기', '수원시 장안구'), '경기|수원시')
        self.assertEqual(cd.molit_key('서울', '강남구'), '서울|강남구')
        self.assertEqual(cd.molit_key('부산', '기장군'), '부산|기장군')
        self.assertIsNone(cd.molit_key('세종', '세종특별자치시'))

    def test_rone_keys_drop_zones_and_wards_under_cities(self):
        self.assertEqual(cd.rone_key('전국'), '전국')
        self.assertEqual(cd.rone_key('서울'), '서울')
        self.assertEqual(cd.rone_key('서울>강북지역>도심권>종로구'), '서울|종로구')
        self.assertIsNone(cd.rone_key('서울>강북지역'))
        self.assertIsNone(cd.rone_key('서울>강북지역>도심권'))
        self.assertEqual(cd.rone_key('경기>경부1권>수원시'), '경기|수원시')
        self.assertIsNone(cd.rone_key('경기>경부1권>수원시>장안구'))
        self.assertIsNone(cd.rone_key('경기>경부1권'))
        self.assertEqual(cd.rone_key('충남>천안시'), '충남|천안시')
        self.assertIsNone(cd.rone_key('지방'))
        self.assertIsNone(cd.rone_key('세종>세종'))
        self.assertEqual(cd.rone_key('인천>(구)중구'), '인천|중구')

    def test_rone_keys_split_merged_gwangju_jeonnam(self):
        self.assertEqual(cd.rone_key('전남광주>(구)광주'), '광주')
        self.assertEqual(cd.rone_key('전남광주>(구)전남'), '전남')
        self.assertEqual(cd.rone_key('전남광주>광산구'), '광주|광산구')
        self.assertEqual(cd.rone_key('전남광주>(구)광주>광산구'), '광주|광산구')
        self.assertEqual(cd.rone_key('전남광주>목포시'), '전남|목포시')
        self.assertIsNone(cd.rone_key('전남광주'))


def row(date, area, amount):
    return [date, '동', '단지', area, 3, amount, 2010, '']


class MolitSeriesTests(unittest.TestCase):
    def setUp(self):
        self.scope = {'서울': ['서울|강남구'], '경기': ['경기|수원시 장안구', '경기|수원시 권선구']}
        rows = [row('2026-11-02', 100, 100000 + i) for i in range(10)]
        self.tr = {'months': ['2026-10', '2026-11'], 'collected': '2026-11-20 07:00 KST',
                   'trades': {'apt': {'서울|강남구': rows + [row('2026-10-05', 50, 10000)],
                                      '경기|수원시 장안구': [row('2026-11-03', 50, 25000)],
                                      '경기|수원시 권선구': [row('2026-11-04', 50, 30000)]}},
                   'missing': {'apt': {}}}

    def test_weekly_and_monthly_counts_and_medians(self):
        out = cd.molit_series(self.tr, self.scope, '2026-11')
        weekly, monthly = out['weekly'], out['monthly']
        self.assertEqual(weekly['dates'][0], '2026-10-05')  # 10월의 첫 월요일
        i = weekly['dates'].index('2026-11-02')
        self.assertEqual(weekly['n']['서울|강남구'][i], 10)
        self.assertEqual(weekly['ppa']['서울|강남구'][i], 1000.0)
        self.assertEqual(weekly['n']['경기|수원시'][i], 2)
        self.assertIsNone(weekly['ppa']['경기|수원시'][i])  # 표본 10건 미만
        self.assertEqual(weekly['n']['전국'][i], 12)
        self.assertEqual(monthly['n']['서울|강남구'], [1, 10])
        self.assertEqual(monthly['n']['서울'], [1, 10])
        self.assertEqual(out['partial_week'], '2026-10-26')

    def test_missing_month_blanks_periods_instead_of_zero(self):
        self.tr['missing']['apt'] = {'경기|수원시 권선구': ['2026-10']}
        out = cd.molit_series(self.tr, self.scope, '2026-11')
        self.assertEqual(out['monthly']['n']['경기|수원시'], [None, 2])
        self.assertIsNone(out['monthly']['n']['전국'][0])
        first = out['weekly']['dates'].index('2026-10-26')  # 10~11월에 걸친 주
        self.assertIsNone(out['weekly']['n']['경기'][first])
        self.assertEqual(out['monthly']['n']['서울'], [1, 10])


def rrow(full, ident, value, desc=None, item='지수'):
    return {'CLS_FULLNM': full, 'WRTTIME_IDTFR_ID': ident, 'WRTTIME_DESC': desc, 'DTA_VAL': value, 'ITM_NM': item}


class RonePricesTests(unittest.TestCase):
    def test_parse_weekly_rows_by_monday_and_prefer_current_names(self):
        rows = [rrow('서울>강북지역>도심권>종로구', '202650', 101.2, '2026-12-14'),
                rrow('서울>강북지역', '202650', 99.0, '2026-12-14'),
                rrow('인천>(구)중구', '202650', 90.0, '2026-12-14'),
                rrow('인천>중구', '202650', 95.0, '2026-12-14'),
                rrow('인천>(구)중구', '202649', 89.0, '2026-12-07'),
                rrow('서울', '202650', 1.0, '2026-12-14', item='변동률')]
        out = rone_prices.parse_rows('weekly', rows)
        self.assertEqual(out['서울|종로구'], {'2026-12-14': 101.2})
        self.assertEqual(out['인천|중구'], {'2026-12-14': 95.0, '2026-12-07': 89.0})
        self.assertNotIn('서울', out)

    def test_parse_monthly_and_iso_week_ids(self):
        self.assertEqual(rone_prices.parse_rows('monthly', [rrow('서울', '202611', 100.5)]), {'서울': {'2026-11': 100.5}})
        self.assertEqual(rone_prices.parse_rows('weekly', [rrow('서울', '202650', 1.5)]), {'서울': {'2026-12-07': 1.5}})
        self.assertEqual(rone_prices.period_id('weekly', dt.date(2012, 5, 7)), '201219')

    def feed_rows(self, kind, begin, end):
        """begin~end 매 주기에 전국·서울 값을 돌려주는 가짜 R-ONE."""
        out, day = {'전국': {}, '서울': {}}, begin
        while day <= end:
            for k in out:
                out[k][rone_prices.label(kind, day)] = 100.0
            day = rone_prices.step(kind, day, 1)
        return out

    def test_first_run_fetches_recent_window_then_backfills_while_time_remains(self):
        calls = []

        def fake(key, kind, measure, lo, hi):
            calls.append((kind, measure, lo, hi))
            return self.feed_rows(kind, lo, hi)
        today = dt.date(2026, 12, 16)
        with patch.object(rone_prices, 'fetch', side_effect=fake), patch.object(rone_prices, 'START_MONTH', '2025-01'):
            feed = rone_prices.collect_kind('k', 'monthly', None, today, deadline=float('inf'))
        self.assertTrue(rone_prices.valid_period('monthly', feed))
        self.assertEqual(feed['dates'][0], '2025-01')
        self.assertEqual(feed['dates'][-1], '2026-12')
        self.assertEqual(calls[0][2:], (dt.date(2025, 1, 1), dt.date(2026, 12, 1)))  # 36개월 전이 시작보다 앞서 한 번에 끝

    def test_backfill_stops_when_time_budget_is_spent(self):
        calls = []

        def fake(key, kind, measure, lo, hi):
            calls.append(lo)
            return self.feed_rows(kind, lo, hi)
        with patch.object(rone_prices, 'fetch', side_effect=fake):
            feed = rone_prices.collect_kind('k', 'weekly', None, dt.date(2026, 12, 16), deadline=0)
        self.assertEqual(len(calls), 2)  # 최근 구간 매매·전세만
        self.assertEqual(feed['dates'][-1], '2026-12-14')
        self.assertGreater(feed['dates'][0], '2025-12-01')

    def test_backfill_failure_keeps_recent_window(self):
        calls = []

        def fake(key, kind, measure, lo, hi):
            calls.append(lo)
            if len(calls) > 2:
                raise TimeoutError()
            return self.feed_rows(kind, lo, hi)
        with patch.object(rone_prices, 'fetch', side_effect=fake), patch('builtins.print'):
            feed = rone_prices.collect_kind('k', 'weekly', None, dt.date(2026, 12, 16), deadline=float('inf'))
        self.assertTrue(rone_prices.valid_period('weekly', feed))
        self.assertEqual(len(calls), 3)
        self.assertEqual(feed['dates'][-1], '2026-12-14')

    def test_recent_window_failure_raises(self):
        with patch.object(rone_prices, 'fetch', side_effect=TimeoutError()):
            with self.assertRaises(TimeoutError):
                rone_prices.collect_kind('k', 'weekly', None, dt.date(2026, 12, 16), deadline=float('inf'))

    def test_refresh_keeps_history_and_overwrites_recent_values(self):
        previous = {'dates': ['2026-10', '2026-11'], 'sale': {'전국': [1.0, 2.0], '서울': [1.0, 2.0]},
                    'jeonse': {'전국': [1.0, 2.0], '서울': [1.0, 2.0]}}

        def fake(key, kind, measure, lo, hi):
            return {'전국': {'2026-11': 9.0, '2026-12': 10.0}, '서울': {'2026-12': 5.0}}
        with patch.object(rone_prices, 'fetch', side_effect=fake), patch.object(rone_prices, 'START_MONTH', '2026-10'):
            feed = rone_prices.collect_kind('k', 'monthly', previous, dt.date(2026, 12, 16), deadline=0)
        self.assertEqual(feed['dates'], ['2026-10', '2026-11', '2026-12'])
        self.assertEqual(feed['sale']['전국'], [1.0, 9.0, 10.0])
        self.assertEqual(feed['sale']['서울'], [1.0, 2.0, 5.0])

    def test_failed_kind_keeps_previous_data(self):
        good = {'dates': ['2026-11'], 'sale': {'전국': [1.0], '서울': [1.0]}, 'jeonse': {'전국': [1.0], '서울': [1.0]}}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'rone.json'
            out.write_text(json.dumps({'schema_version': 1, 'monthly': {**good, 'collected': 'old'}}))

            def fake(key, kind, measure, lo, hi):
                if kind == 'monthly':
                    raise TimeoutError()
                return self.feed_rows(kind, lo, hi)
            with patch.object(rone_prices, 'OUT', out), patch.object(rone_prices, 'keys', return_value=('k', None)), \
                    patch.object(rone_prices, 'fetch', side_effect=fake), patch('builtins.print'):
                code = rone_prices.main(time_budget=0, today=dt.date(2026, 12, 16))
            data = json.loads(out.read_text())
        self.assertEqual(code, 1)
        self.assertEqual(data['monthly']['collected'], 'old')
        self.assertIn('weekly', data)


class MarketCompareTests(unittest.TestCase):
    def test_build_combines_sources_on_common_keys(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'scripts').mkdir()
            for name in ('compare_template.html', 'compare_analysis.js', 'run_status.js'):
                (tmp / 'scripts' / name).write_text((root / 'scripts' / name).read_text(encoding='utf-8'), encoding='utf-8')
            inputs = tmp / 'dashboard/overview-input'
            inputs.mkdir(parents=True)
            (inputs / 'weekly.json').write_text(json.dumps({
                'asof': '2026-12-14', 'base': '2026-01-12=100', 'dates': ['2018-12-24', '2026-12-07', '2026-12-14'],
                'sale': {'전국': [1, 2, 3], '서울특별시|강남구': [1, 2, 3], '6개광역시': [1, 1, 1]},
                'jeonse': {'전국': [1, 2, 3]}}), encoding='utf-8')
            (inputs / 'trades.json').write_text(json.dumps({'compare_trades': {
                'weekly': {'dates': ['2026-12-07'], 'n': {'전국': [5]}, 'ppa': {'전국': [None]}},
                'monthly': {'dates': ['2026-12'], 'n': {'전국': [5]}, 'ppa': {'전국': [None]}},
                'partial_from': '2026-11', 'partial_week': '2026-10-27', 'min_sample': 10, 'unit': '만원/㎡', 'collected': 'c'}}),
                encoding='utf-8')
            with patch('builtins.print'):
                out = market_compare.build(tmp)
            html = out.read_text(encoding='utf-8')
        data = json.loads(html.split('const D=', 1)[1].split(';\nconst A=', 1)[0])
        kb = data['weekly']['kb']
        self.assertEqual(kb['dates'], ['2026-12-07', '2026-12-14'])  # 2019년 이전 제외
        self.assertEqual(kb['sale']['서울|강남구'], [2, 3])
        self.assertNotIn('6개광역시', kb['sale'])
        self.assertIsNone(data['monthly']['kb'])
        self.assertIsNone(data['weekly']['rone'])
        self.assertEqual(data['weekly']['molit']['partial_from'], '2026-10-27')
        self.assertEqual(data['regions']['top'], ['전국'])
        self.assertEqual(data['regions']['children'], {'서울': ['강남구']})


if __name__ == '__main__':
    unittest.main()
