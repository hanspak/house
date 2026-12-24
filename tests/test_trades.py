"""전국 실거래 집계·누락·코드 개편·기존 캐시 회귀 검사. 외부 API를 호출하지 않는다."""
import copy
import gzip
import http.client
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import kb_trades_dashboard as dashboard
import molit_trades as collector
from trade_regions import PROVINCES, REGIONS, districts, normalize_trades, normalize_rone


def row(amount, month='2026-08', name='주택'):
    return [month + '-01', '동', name, 50, 2, amount, 2000, '', '1']


class AggregationTests(unittest.TestCase):
    def setUp(self):
        self.scope = {'서울': ['서울|종로구'], '부산': ['부산|중구']}
        self.data = {'months': ['2026-08', '2026-09'], 'trades': {
            k: {'서울|종로구': [row(10000), row(30000)],
                '부산|중구': [row(90000)]} for k in collector.TYPES}}

    def aggregate(self):
        with patch.object(dashboard, 'districts', return_value=self.scope):
            return dashboard.aggregate(self.data)

    def test_national_medians_use_transactions_not_province_medians(self):
        a = self.aggregate()['apt']
        self.assertEqual(a['서울']['price'], [20000, None])
        self.assertEqual(a['부산']['price'], [90000, None])
        self.assertEqual(a['전국']['price'], [30000, None])
        self.assertEqual(a['전국']['ppa'], [600, None])
        self.assertEqual(a['전국']['n'], [3, 0])

    def test_missing_district_is_not_zero(self):
        del self.data['trades']['apt']['부산|중구']
        a = self.aggregate()['apt']
        self.assertEqual(a['부산']['n'], [None, None])
        self.assertEqual(a['전국']['n'], [None, None])
        self.assertEqual(a['서울']['n'], [2, 0])

    def test_failed_month_invalidates_only_affected_aggregates(self):
        self.data['missing'] = {'apt': {'부산|중구': ['2026-08']}}
        a = self.aggregate()
        self.assertEqual(a['apt']['부산']['price'], [None, None])
        self.assertEqual(a['apt']['전국']['n'], [None, 0])
        self.assertEqual(a['rh']['전국']['n'], [3, 0])

    def test_legacy_seoul_cache(self):
        tr = {'trades': {k: {'종로구': [row(10000)]} for k in collector.TYPES}}
        tr = normalize_trades(tr)
        self.assertIn('서울|종로구', tr['trades']['apt'])
        self.assertEqual(tr['districts'], {'서울': ['서울|종로구']})
        self.assertEqual(normalize_trades(copy.deepcopy(tr)), tr)

    def test_low_price_list_retains_region_and_filters_month_and_type(self):
        self.data['trades']['rh']['부산|중구'] = [row(10000), row(5000, '2026-07')]
        low = dashboard.low_price_list(self.data)
        self.assertEqual(len(low), 3)
        self.assertIn(['rh', '부산|중구'] + row(10000)[:8], low)
        self.assertTrue(all(r[0] != 'apt' and r[7] <= 20000 for r in low))

    def test_region_manifest_covers_all_statistical_provinces(self):
        self.assertEqual(set(r['province'] for r in REGIONS.values()), set(PROVINCES))
        self.assertEqual(len(districts()['서울']), 25)
        self.assertEqual(len(districts()['전남']), 22)
        self.assertEqual(len(districts()['광주']), 5)
        self.assertIn('41111', REGIONS)  # 수원 장안구
        self.assertNotIn('41110', REGIONS)  # 상위 시는 중복 수집하지 않음
        self.assertIn('36110', REGIONS)


class CollectionTests(unittest.TestCase):
    REGIONS = {'11110': {'province': '서울', 'district': '종로구'},
               '11111': {'province': '서울', 'district': '종로구'},
               '26110': {'province': '부산', 'district': '중구'}}
    SCOPE = {'서울': ['서울|종로구'], '부산': ['부산|중구']}

    def run_collect(self, fetch, tmp, **kwargs):
        with patch.object(collector, 'ROOT', tmp), \
             patch.object(collector, 'CACHE', str(Path(tmp) / 'cache/molit')), \
             patch.object(collector, 'REGIONS', self.REGIONS), \
             patch('trade_regions.REGIONS', self.REGIONS), \
             patch.object(collector, 'districts', return_value=self.SCOPE), \
             patch.object(collector, 'api_key', return_value='test'), \
             patch.object(collector, 'months_back', return_value=['202608', '202609']), \
             patch.object(collector, 'REFRESH_MONTHS', 1), \
             patch.object(collector, 'RETRY_PAUSE', 0), \
             patch.object(collector, 'fetch', side_effect=fetch) as api:
            path = Path(collector.CACHE) / 'apt/11110_202608.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps([row(10000)] * 2))
            # 이전 형식 캐시 다시 받기는 test_trade_signals에서 확인
            return collector.collect(2, upgrade_limit=0, **kwargs), api.call_count

    def test_cache_reuse_failure_metadata_and_alias_duplicate_counts(self):
        def fetch(key, kind, lawd, ym):
            if kind == 'apt' and lawd == '26110' and ym == '202609':
                raise RuntimeError('mock failure')
            return [row(10000, ym[:4] + '-' + ym[4:])] * 2
        with tempfile.TemporaryDirectory() as tmp:
            result, calls = self.run_collect(fetch, tmp)
            self.assertEqual(calls, 19)  # 17건 + 계속 실패하는 1건의 재수집 2차례
            self.assertEqual(len(result['trades']['apt']['서울|종로구']), 4)
            self.assertEqual(result['missing']['apt']['부산|중구'], ['2026-09'])
            self.assertEqual(result['failed'], 1)
            self.assertTrue((Path(tmp) / 'cache/trades.json').exists())

    def test_transient_failure_is_recovered_by_retry_pass(self):
        seen = set()
        def fetch(key, kind, lawd, ym):
            if (kind, lawd, ym) == ('rh', '26110', '202609') and 'first' not in seen:
                seen.add('first')
                raise ConnectionError('RemoteDisconnected')
            return [row(10000, ym[:4] + '-' + ym[4:])] * 2
        with tempfile.TemporaryDirectory() as tmp:
            result, calls = self.run_collect(fetch, tmp)
            self.assertEqual(calls, 18)
            self.assertEqual(result['failed'], 0)
            self.assertEqual(result['missing'], {k: {} for k in collector.TYPES})
            self.assertEqual(len(result['trades']['rh']['부산|중구']), 4)

    def test_time_budget_stops_new_requests_but_keeps_cache(self):
        def fetch(key, kind, lawd, ym):
            raise AssertionError('시간 예산을 넘기면 API를 부르지 않아야 한다')
        with tempfile.TemporaryDirectory() as tmp:
            result, calls = self.run_collect(fetch, tmp, time_budget=-1)
            self.assertEqual(calls, 0)
            self.assertEqual(result['failed'], 17)
            self.assertEqual(len(result['trades']['apt']['서울|종로구']), 2)  # 캐시는 그대로 사용

    def test_connection_failures_stop_new_requests_early(self):
        def fetch(key, kind, lawd, ym):
            raise urllib.error.URLError('connection refused')
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, 'CONNECT_FAIL_LIMIT', 3):
            result, calls = self.run_collect(fetch, tmp, workers=1)
            self.assertEqual(calls, 3)  # 3건 연달아 실패한 뒤 남은 요청과 재수집은 하지 않는다
            self.assertEqual(result['failed'], 17)
            self.assertEqual(len(result['trades']['apt']['서울|종로구']), 2)  # 캐시는 그대로 사용

    def test_second_retry_round_recovers_what_the_first_missed(self):
        tries = []

        def fetch(key, kind, lawd, ym):
            if (kind, lawd, ym) == ('rh', '26110', '202609'):
                tries.append(1)
                if len(tries) < 3:  # 본 수집·1차 재수집 실패, 2차에서 성공
                    raise ConnectionError('RemoteDisconnected')
            return [row(10000, ym[:4] + '-' + ym[4:])] * 2
        with tempfile.TemporaryDirectory() as tmp:
            result, calls = self.run_collect(fetch, tmp)
            self.assertEqual(calls, 19)
            self.assertEqual(result['failed'], 0)

    def test_cached_jobs_between_failures_do_not_reset_breaker(self):
        # 2026-12-20 실행: 캐시 작업이 섞여 있어 연결 실패 횟수가 매번 0으로 돌아가 50분을 헛돌았다.
        def fetch(key, kind, lawd, ym):
            raise urllib.error.URLError('timed out')
        # 작업 순서는 지역 → 월 → 유형이라 지역마다 캐시 3건(202608) 뒤에 API 3건(202609)이 온다.
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, 'CONNECT_FAIL_LIMIT', 4):
            cache = Path(tmp) / 'cache/molit'
            for kind in collector.TYPES:
                for lawd in self.REGIONS:
                    path = cache / kind / f'{lawd}_202608.json'
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps([row(10000)]))
            result, calls = self.run_collect(fetch, tmp, workers=1)
            self.assertEqual(calls, 4)  # 첫 지역 3건 + 둘째 지역 1건에서 멈춘다
            self.assertEqual(result['failed'], len(self.REGIONS) * len(collector.TYPES))  # 202609 전부

    def test_dropped_connections_and_http_errors_do_not_trip_breaker(self):
        breaker = collector.ConnectBreaker(limit=2)
        for error in (http.client.RemoteDisconnected('x'), ConnectionResetError(),
                      urllib.error.HTTPError('u', 500, 'x', None, None), RuntimeError('x')):
            breaker.failure(error)
            breaker.failure(error)
        self.assertFalse(breaker.tripped)
        breaker.failure(urllib.error.URLError('x'))
        breaker.success()
        breaker.failure(TimeoutError())
        self.assertFalse(breaker.tripped)
        breaker.failure(urllib.error.URLError('x'))
        self.assertTrue(breaker.tripped)

    def test_backoff_grows_and_waits_longer_for_rate_limit(self):
        with patch.object(collector.random, 'uniform', return_value=0):
            self.assertEqual([collector.backoff(ConnectionError(), a) for a in range(5)], [3, 6, 12, 24, 30])
            self.assertEqual(collector.backoff(Exception('HTTP Error 429'), 0), 10)


class RoneTests(unittest.TestCase):
    def test_merged_province_series_preserve_history_and_fill_complete_children(self):
        data = {'months': ['2026-06', '2026-07'], 'values': {
            '전남광주>(구)광주': [100, None],
            '전남광주>(구)전남': [200, None],
            '전남광주>동구': [10, 20], '전남광주>서구': [30, 40],
            '전남광주>목포시': [50, None], '인천>(구)중구': [1, None]}}
        scope = {'광주': ['광주|동구', '광주|서구'], '전남': ['전남|목포시']}
        with patch('trade_regions.districts', return_value=scope):
            result = normalize_rone(data)
        self.assertEqual(result['values']['광주'], [100, 60])
        self.assertEqual(result['values']['전남'], [200, None])
        self.assertEqual(result['values']['광주>동구'], [10, 20])
        self.assertEqual(result['values']['인천>중구'], [1, None])


class SnapshotTests(unittest.TestCase):
    def data(self, collected='2026-10-06 01:46 KST'):
        return {'analysis_version': dashboard.ANALYSIS_VERSION,
                'months': ['2026-09'], 'collected': collected, 'failed': 0,
                'provinces': PROVINCES, 'districts': districts(),
                'agg': {k: {p: {'n': [1], 'price': [10000], 'ppa': [200]}
                            for p in ['전국'] + PROVINCES} for k in collector.TYPES},
                'low': [], 'extra': {}, 'kb': None, 'partial_from': '2026-09',
                'type_names': dashboard.TYPE_NAMES}

    def test_snapshot_chooses_latest_complete_data_and_preserves_collection_date(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(dashboard, 'ROOT', tmp), \
             patch.object(dashboard, 'update_status') as status:
            tpl = Path(tmp) / 'scripts/trades_template.html'
            tpl.parent.mkdir()
            tpl.write_text('const D = /*DATA*/;')
            dashboard.save_snapshot(self.data(), str(Path(tmp) / 'data/trades.json.gz'))
            cached = self.data('2026-10-07 08:00 KST')
            cache_path = str(Path(tmp) / 'cache/published/trades.json.gz')
            dashboard.save_snapshot(cached, cache_path)
            page = Path(dashboard.build_snapshot()).read_text()
            self.assertIn('2026-10-07 08:00 KST', page)
            status.assert_called_with(trades='2026-10-07')
            cached['agg']['apt']['전국']['n'] = [None]
            with self.assertRaises(ValueError):
                dashboard.save_snapshot(cached, cache_path)
            Path(cache_path).write_bytes(gzip.compress(json.dumps(cached).encode()))
            page = Path(dashboard.build_snapshot()).read_text()
            self.assertIn('2026-10-06 01:46 KST', page)
            status.assert_called_with(trades='2026-10-06')

    def test_incomplete_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self.data()
            data['failed'] = 1
            path = str(Path(tmp) / 'trades.json.gz')
            with self.assertRaises(ValueError):
                dashboard.save_snapshot(data, path)
            Path(path).write_bytes(gzip.compress(json.dumps(data).encode()))
            with self.assertRaises(SystemExit):
                dashboard.build_snapshot(path)

    def test_old_analysis_schema_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self.data()
            del data['analysis_version']
            path = str(Path(tmp) / 'trades.json.gz')
            dashboard.save_snapshot(data, path)
            with self.assertRaises(SystemExit):
                dashboard.build_snapshot(path)

    def test_render_separates_profile_assets_and_links_by_content_hash(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(dashboard, 'ROOT', tmp), \
             patch.object(dashboard, 'update_status'):
            tpl = Path(tmp) / 'scripts/trades_template.html'
            tpl.parent.mkdir()
            tpl.write_text('const D = /*DATA*/;')
            data = self.data()
            data['profiles'] = {'small-new': data['agg']}
            data['revision_history'] = {'events': []}
            page = Path(dashboard.render(data)).read_text()
            assets = list((Path(tmp) / 'dashboard/trades-data').glob('small-new.*.json'))
            self.assertEqual(len(assets), 1)
            self.assertEqual(json.loads(assets[0].read_text()), data['agg'])
            self.assertIn('trades-data/' + assets[0].name, page)
            self.assertNotIn('"profiles":', page)
            self.assertNotIn('"revision_history":', page)
            exported = json.loads((Path(tmp) / 'dashboard/overview-input/trades.json').read_text())
            self.assertEqual(exported['revision_history'], {'events': []})


if __name__ == '__main__':
    unittest.main()
