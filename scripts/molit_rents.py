"""전국 아파트 전월세 월별 캐시와 게시용 집계. 원거래·인증키는 게시하지 않는다."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
import os
from pathlib import Path
import statistics
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from molit_trades import ConnectBreaker, api_key, backoff, months_back, pace
from data_revisions import save_published
from trade_regions import REGIONS, districts, region_id
from data_archive import save_rows, save_cached_rows

ROOT = Path(__file__).resolve().parents[1]
RETRY_PAUSE = 60  # 본 수집 뒤 실패분을 다시 받기 전 쉬는 시간(초)
RETRY_WORKERS = 2  # 실패분 재수집은 연결을 적게 열어 서버의 연결 끊김을 줄인다


def parse_items(root):
    rows = []
    for item in root.findall('.//item'):
        f = {child.tag: (child.text or '').strip() for child in item}
        if f.get('cdealType') == 'O':
            continue
        try:
            deposit = int(f['deposit'].replace(',', ''))
            rent = int(f['monthlyRent'].replace(',', ''))
            area = float(f['excluUseAr'])
            date = dt.date(int(f['dealYear']), int(f['dealMonth']), int(f['dealDay'])).isoformat()
        except (KeyError, ValueError):
            continue
        rows.append([date, deposit, rent, area, f.get('contractType', ''),
                     f.get('aptSeq', ''), f.get('aptNm', ''), f.get('jibun', ''),
                     f.get('floor', ''), f.get('umdNm', ''), f.get('buildYear', '')])
    return rows


def fetch(key, code, month):
    page, rows = 1, []
    while True:
        query = urllib.parse.urlencode({'serviceKey': key, 'LAWD_CD': code, 'DEAL_YMD': month,
                                        'pageNo': page, 'numOfRows': 1000})
        url = 'https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent?' + query
        attempts = int(os.environ.get('MOLIT_API_ATTEMPTS', '4'))
        if not 1 <= attempts <= 6:
            raise ValueError('MOLIT_API_ATTEMPTS는 1~6이어야 합니다')
        for attempt in range(attempts):
            try:
                pace('apt-rent')
                with urllib.request.urlopen(url, timeout=30) as response:
                    root = ET.fromstring(response.read())
                if root.findtext('.//resultCode') not in ('000', '00'):
                    raise RuntimeError('아파트 전월세 API 응답 실패')
                break
            except Exception as error:
                if attempt == attempts - 1:
                    raise
                time.sleep(backoff(error, attempt))
        rows.extend(parse_items(root))
        if page * 1000 >= int(root.findtext('.//totalCount') or 0):
            return rows
        page += 1


def aggregate(months, by_region, missing):
    scope = districts()
    groups = {g: [g] for ids in scope.values() for g in ids}
    groups.update(scope)
    groups['전국'] = [g for ids in scope.values() for g in ids]
    result = {}
    for region, ids in groups.items():
        rows = [row for g in ids for row in by_region.get(g, [])]
        absent = {m for g in ids for m in missing.get(g, [])}
        if any(g not in by_region for g in ids):
            absent.update(months)
        series = {key: [] for key in ('n', 'jeonse_n', 'monthly_n', 'deposit', 'rent', 'new_n', 'renewal_n', 'unknown_n')}
        for month in months:
            selected = [r for r in rows if r[0][:7] == month]
            jeonse = [r[1] for r in selected if r[2] == 0 and r[1] > 0]
            monthly = [r[2] for r in selected if r[2] > 0]
            median = lambda xs: round(statistics.median(xs), 1) if len(xs) >= 10 else None
            values = {'n': len(selected), 'jeonse_n': len(jeonse), 'monthly_n': len(monthly),
                      'deposit': median(jeonse), 'rent': median(monthly),
                      'new_n': sum(r[4] == '신규' for r in selected),
                      'renewal_n': sum(r[4] == '갱신' for r in selected),
                      'unknown_n': sum(r[4] not in ('신규', '갱신') for r in selected)}
            for key, value in values.items():
                series[key].append(None if month in absent else value)
        result[region] = series
    return result


def collect(months=6, workers=8, time_budget=None):
    started = time.monotonic()
    key = api_key()
    yms = months_back(months)
    jobs = [(code, month) for code in REGIONS for month in yms]
    by_region = {region_id(code): [] for code in REGIONS}
    missing, counters = {}, {}
    breaker = ConnectBreaker()

    def over_budget():
        return time_budget is not None and time.monotonic() - started > time_budget

    def one(job):
        code, month = job
        path = ROOT / 'cache/molit-rents' / f'{code}_{month}.json'
        try:
            if month not in yms[-3:] and path.exists():
                rows = json.loads(path.read_text())
                save_cached_rows(ROOT, 'rents', 'apt', code, month, rows, path)
                return job, rows
            # 시간 예산을 넘겼거나 연결 실패가 이어져 멈춘 뒤에는 새 API 요청을 시작하지 않는다. 건너뛴 작업은 실패로 남는다.
            if over_budget() or breaker.tripped:
                return job, None
            if path.exists():
                save_cached_rows(ROOT, 'rents', 'apt', code, month, json.loads(path.read_text()), path)
            try:
                rows = fetch(key, code, month)
            except Exception as error:
                breaker.failure(error)
                raise
            breaker.success()
            save_rows(ROOT, 'rents', 'apt', code, month, rows)
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix('.part')
            part.write_text(json.dumps(rows, ensure_ascii=False))
            part.replace(path)
            return job, rows
        except Exception:
            return job, None

    results = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for i, (job, rows) in enumerate(executor.map(one, jobs), 1):
            results[job] = rows
            if i % 100 == 0:
                print(f'전월세 수집 {i}/{len(jobs)} · 실패 {sum(r is None for r in results.values())}', flush=True)
    # 서버가 연결을 끊는 일시적 실패가 많아, 실패분만 잠시 쉬었다가 연결을 적게 열어 한 번 더 받는다.
    retry = [job for job in jobs if results[job] is None]
    if retry and not over_budget() and not breaker.tripped:
        print(f'전월세 실패 {len(retry)}건을 {RETRY_PAUSE}초 뒤 동시 {RETRY_WORKERS}개로 다시 받습니다.', flush=True)
        time.sleep(RETRY_PAUSE)
        with ThreadPoolExecutor(max_workers=min(workers, RETRY_WORKERS)) as executor:
            for job, rows in executor.map(one, retry):
                results[job] = rows
        left = sum(results[job] is None for job in retry)
        print(f'전월세 재수집 결과: {len(retry) - left}건 성공, {left}건 실패', flush=True)
    # 결과는 작업 순서대로 합쳐 재수집 여부와 관계없이 중복 제거 결과가 같게 한다.
    failures = 0
    for code, month in jobs:
        rows = results[(code, month)]
        region = region_id(code)
        if rows is None:
            failures += 1
            missing.setdefault(region, []).append(f'{month[:4]}-{month[4:]}')
        else:
            seen = counters.setdefault(region, Counter())
            batch = Counter(tuple(r) for r in rows)
            for row, n in batch.items():
                by_region[region].extend([list(row)] * max(0, n - seen[row]))
                seen[row] = max(seen[row], n)
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    ms = [f'{m[:4]}-{m[4:]}' for m in yms]
    data = {'schema_version': 1, 'months': ms, 'collected': now.strftime('%Y-%m-%d %H:%M KST'),
            'failed': failures, 'values': aggregate(ms, by_region, missing),
            'source': '국토교통부 아파트 전월세 실거래가 API', 'min_sample': 10}
    # 불완전한 집계도 별도 캐시에 남기되 마지막 완전한 게시 자료는 덮어쓰지 않는다.
    dest = ROOT / 'cache/rents.json'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')))
    if not failures:
        dest = ROOT / 'cache/published/housing/rents.json.gz'
        save_published('rents', data, dest, ROOT / 'data/rents.json.gz')
    print(f'전월세 집계 완료 · 실패 {failures} · 완전한 자료만 게시용으로 보존', flush=True)
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--months', type=int, default=6)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--time-budget', type=int, default=None,
                        help='이 초가 지나면 새 API 요청을 시작하지 않는다(실행 제한 시간 안에 결과 파일을 남기기 위해)')
    args = parser.parse_args()
    if args.months < 1 or args.workers < 1:
        parser.error('months와 workers는 1 이상이어야 합니다')
    collect(args.months, args.workers, args.time_budget)
