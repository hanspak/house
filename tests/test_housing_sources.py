from pathlib import Path
import io
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import xml.etree.ElementTree as ET

import openpyxl
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import housing_supply
import molit_rents
from trade_regions import PROVINCES


def rent_row(month):
    return [month[:4] + '-' + month[4:] + '-01', 20000, 0, 59.0, '신규', 'A1', '아파트', '1', '3', '동', '2000']


class RentCollectionTests(unittest.TestCase):
    REGIONS = {'11110': {'province': '서울', 'district': '종로구'},
               '26110': {'province': '부산', 'district': '중구'}}
    SCOPE = {'서울': ['서울|종로구'], '부산': ['부산|중구']}

    def run_collect(self, fetch, tmp, **kwargs):
        with patch.object(molit_rents, 'ROOT', Path(tmp)), \
             patch.object(molit_rents, 'REGIONS', self.REGIONS), \
             patch('trade_regions.REGIONS', self.REGIONS), \
             patch.object(molit_rents, 'districts', return_value=self.SCOPE), \
             patch.object(molit_rents, 'api_key', return_value='test'), \
             patch.object(molit_rents, 'months_back', return_value=['202608', '202609']), \
             patch.object(molit_rents, 'RETRY_PAUSE', 0), \
             patch.object(molit_rents, 'fetch', side_effect=fetch) as api:
            kwargs.setdefault('workers', 2)
            return molit_rents.collect(2, **kwargs), api.call_count

    def test_transient_failure_is_recovered_and_published(self):
        seen = set()
        def fetch(key, code, month):
            if (code, month) == ('26110', '202609') and not seen:
                seen.add(1)
                raise ConnectionError('RemoteDisconnected')
            return [rent_row(month)]
        with tempfile.TemporaryDirectory() as tmp:
            data, calls = self.run_collect(fetch, tmp)
            self.assertEqual(calls, 5)
            self.assertEqual(data['failed'], 0)
            self.assertEqual(data['values']['부산']['n'], [1, 1])
            self.assertTrue((Path(tmp) / 'cache/published/housing/rents.json.gz').exists())

    def test_persistent_failure_keeps_missing_and_is_not_published(self):
        def fetch(key, code, month):
            if (code, month) == ('26110', '202609'):
                raise RuntimeError('mock failure')
            return [rent_row(month)]
        with tempfile.TemporaryDirectory() as tmp:
            data, calls = self.run_collect(fetch, tmp)
            self.assertEqual(calls, 5)  # 4건 + 계속 실패하는 1건의 재수집
            self.assertEqual(data['failed'], 1)
            self.assertEqual(data['values']['부산']['n'], [1, None])
            self.assertFalse((Path(tmp) / 'cache/published/housing/rents.json.gz').exists())

    def test_connection_failures_stop_new_requests_early(self):
        def fetch(key, code, month):
            raise urllib.error.URLError('connection refused')
        with tempfile.TemporaryDirectory() as tmp, patch('molit_trades.CONNECT_FAIL_LIMIT', 2):
            data, calls = self.run_collect(fetch, tmp, workers=1)
            self.assertEqual(calls, 2)
            self.assertEqual(data['failed'], 4)

    def test_time_budget_stops_new_requests(self):
        def fetch(key, code, month):
            raise AssertionError('시간 예산을 넘기면 API를 부르지 않아야 한다')
        with tempfile.TemporaryDirectory() as tmp:
            data, calls = self.run_collect(fetch, tmp, time_budget=-1)
            self.assertEqual(calls, 0)
            self.assertEqual(data['failed'], 4)


class RentTests(unittest.TestCase):
    def test_xml_preserves_contract_type_and_omits_invalid_amount(self):
        xml = ET.fromstring('''<response><items>
          <item><dealYear>2026</dealYear><dealMonth>8</dealMonth><dealDay>1</dealDay>
          <deposit>20,000</deposit><monthlyRent>0</monthlyRent><excluUseAr>59</excluUseAr><contractType>갱신</contractType></item>
          <item><deposit>미확인</deposit><monthlyRent>0</monthlyRent></item>
          </items></response>''')
        rows = molit_rents.parse_items(xml)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:5], ['2026-08-01',20000,0,59,'갱신'])

    def test_jeonse_monthly_samples_and_missing_region_are_separate(self):
        rows = [['2026-08-01', 20000, 0, 59, '신규']] * 10 + [['2026-08-01', 1000, 70, 59, '']] * 9
        scope = {'서울': ['서울|종로구'], '부산': ['부산|중구']}
        with patch.object(molit_rents, 'districts', return_value=scope):
            data = molit_rents.aggregate(['2026-08'], {'서울|종로구': rows}, {})
        self.assertEqual(data['서울']['deposit'], [20000])
        self.assertEqual(data['서울']['monthly_n'], [9])
        self.assertEqual(data['서울']['rent'], [None])
        self.assertEqual(data['서울']['unknown_n'], [9])
        self.assertEqual(data['전국']['n'], [None])


class SupplyTests(unittest.TestCase):
    def workbook(self, path, missing=False, total=340):
        book = openpyxl.Workbook()
        sheet = book.active;sheet.title = '시군구별★'
        for row in [['제목'],[None],['구분','시군구','26.8']]:sheet.append(row)
        for province in PROVINCES:
            if not missing or province != '제주':sheet.append([province,'계',100])
        sheet = book.create_sheet('공사완료후★')
        for row in [['제목'],[None],['구분','시군구','계'],[None],['전국','합계',total]]:sheet.append(row)
        for province in PROVINCES:sheet.append([province,'계',20])
        book.save(path);book.close()

    def test_totals_and_completed_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'supply.xlsx';self.workbook(path)
            result = housing_supply.parse_workbook(path,'2026-08')
            self.assertEqual(result['total']['전국'],1700)
            self.assertEqual(result['completed']['전국'],340)
            with self.assertRaises(ValueError):housing_supply.parse_workbook(path,'2026-07')
            self.workbook(path,missing=True)
            with self.assertRaises(ValueError):housing_supply.parse_workbook(path,'2026-08')
            self.workbook(path,total=341)
            with self.assertRaises(ValueError):housing_supply.parse_workbook(path,'2026-08')

    def test_collection_rereads_existing_month_for_official_revisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cached = root / 'cache/supply/202608.xlsx'
            cached.parent.mkdir(parents=True)
            self.workbook(cached)
            fresh = root / 'fresh.xlsx'
            self.workbook(fresh, total=357)
            book = openpyxl.load_workbook(fresh)
            for row in book['공사완료후★'].iter_rows(min_row=6):
                row[2].value = 21
            book.save(fresh);book.close()
            html = "downFile('미분양주택현황(2026년8월).xlsx','revised.xlsx','/stat_file/'"
            replies = [io.BytesIO(html.encode()), io.BytesIO(fresh.read_bytes())]
            with patch.object(housing_supply, 'ROOT', root), patch.object(housing_supply.urllib.request, 'urlopen', side_effect=replies) as request:
                data = housing_supply.collect(limit=1)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(data['values']['전국']['completed'], [357])
            self.assertEqual(housing_supply.parse_workbook(cached, '2026-08')['completed']['전국'], 357)

    def test_merged_region_maps_districts_without_duplicate_total(self):
        self.assertEqual(housing_supply.region_key('전남광주','동 구'),'광주|동구')
        self.assertEqual(housing_supply.region_key('전남광주','목포시'),'전남|목포시')
        self.assertIsNone(housing_supply.region_key('전남광주','계'))


if __name__ == '__main__':
    unittest.main()
