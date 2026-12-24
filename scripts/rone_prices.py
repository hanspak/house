"""한국부동산원 R-ONE 아파트 매매·전세 가격지수(주간·월간)를 받아 cache/published/rone_prices.json에 저장한다.

사용법: python3 scripts/rone_prices.py [--time-budget 초]

통계표(전국주택가격동향조사, 2026-12 R-ONE 통계표 목록으로 확인):
  주간 T244183132827305 (주) 매매가격지수, T247713133046872 (주) 전세가격지수  — 아파트
  월간 A_2024_00045 (월) 매매가격지수_아파트, A_2024_00050 (월) 전세가격지수_아파트
매번 최근 구간만 다시 받고(과거 값 정정 반영), 시간이 남으면 저장된 가장 이른 시점보다 앞선 구간을
조금씩 더 받아 compare_data.START_MONTH까지 채운다. GitHub Actions(해외)에서 R-ONE 응답이 느려
한 번에 전체 기간을 받지 않는다.
키: 환경변수 RONE_KEY 또는 secrets/api_keys.json 의 rone
"""
import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from collection_runs import write  # noqa: E402
from compare_data import START_MONTH, monday, rone_key  # noqa: E402
from market_extra import keys, rone_rows  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'cache/published/rone_prices.json'
TABLES = {
    'weekly': {'sale': 'T244183132827305', 'jeonse': 'T247713133046872'},
    'monthly': {'sale': 'A_2024_00045', 'jeonse': 'A_2024_00050'},
}
CYCLE = {'weekly': 'WK', 'monthly': 'MM'}
SOURCE = {
    'weekly': '한국부동산원 R-ONE 전국주택가격동향조사 (주) 아파트 매매·전세가격지수',
    'monthly': '한국부동산원 R-ONE 전국주택가격동향조사 (월) 매매·전세가격지수_아파트',
}
REFRESH = {'weekly': 8, 'monthly': 6}    # 매번 다시 받는 최근 주·월 수
FIRST = {'weekly': 52, 'monthly': 36}    # 처음 받을 때 최근 구간 길이
CHUNK = {'weekly': 26, 'monthly': 36}    # 과거 채우기 한 번의 길이
REQUIRED = ('전국', '서울')              # 이 지역 값이 없으면 저장하지 않는다


def start_date(kind):
    first = dt.date.fromisoformat(START_MONTH + '-01')
    return monday(first) if kind == 'weekly' else first


def step(kind, day, n):
    """day에서 n 주기 이동(음수면 과거)."""
    if kind == 'weekly':
        return day + dt.timedelta(weeks=n)
    serial = day.year * 12 + day.month - 1 + n
    return dt.date(serial // 12, serial % 12 + 1, 1)


def period_id(kind, day):
    if kind == 'weekly':
        year, week, _ = day.isocalendar()
        return f'{year}{week:02d}'
    return day.strftime('%Y%m')


def label(kind, day):
    return day.isoformat() if kind == 'weekly' else day.strftime('%Y-%m')


def parse_day(kind, row):
    ident = str(row.get('WRTTIME_IDTFR_ID') or '')
    if kind == 'monthly':
        return dt.date(int(ident[:4]), int(ident[4:6]), 1) if re.fullmatch(r'\d{6}', ident) else None
    desc = str(row.get('WRTTIME_DESC') or '')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', desc):
        return monday(dt.date.fromisoformat(desc))
    if re.fullmatch(r'\d{6}', ident):
        try:
            return dt.date.fromisocalendar(int(ident[:4]), int(ident[4:]), 1)
        except ValueError:
            return None
    return None


def parse_rows(kind, rows):
    """R-ONE 행 → {공통 키: {시점: 값}}. '(구)' 이름은 같은 지역의 다른 행이 비운 시점만 채운다."""
    out, fallback = {}, {}
    for r in rows:
        if r.get('ITM_NM') not in (None, '지수'):
            continue
        key = rone_key(r.get('CLS_FULLNM') or r.get('CLS_NM'))
        day = parse_day(kind, r)
        value = r.get('DTA_VAL')
        if not key or not day or not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            continue
        target = fallback if '(구)' in (r.get('CLS_FULLNM') or '') else out
        target.setdefault(key, {})[label(kind, day)] = round(float(value), 4)
    for key, series in fallback.items():
        for when, value in series.items():
            out.setdefault(key, {}).setdefault(when, value)
    return out


def fetch(key, kind, measure, begin, end):
    rows = rone_rows(key, STATBL_ID=TABLES[kind][measure], DTACYCLE_CD=CYCLE[kind],
                     START_WRTTIME=period_id(kind, begin), END_WRTTIME=period_id(kind, end))
    return parse_rows(kind, rows)


def to_maps(feed):
    """저장 형식 {'dates', 'sale': {키: [...]}, ...} → {measure: {키: {시점: 값}}}."""
    if not feed:
        return {m: {} for m in ('sale', 'jeonse')}
    dates = feed['dates']
    return {m: {k: {d: v for d, v in zip(dates, a) if v is not None} for k, a in feed.get(m, {}).items()}
            for m in ('sale', 'jeonse')}


def to_feed(kind, maps):
    dates = sorted({d for series in maps.values() for s in series.values() for d in s})
    return {'dates': dates, 'source': SOURCE[kind],
            **{m: {k: [s.get(d) for d in dates] for k, s in sorted(series.items())} for m, series in maps.items()}}


def valid_period(kind, feed):
    if not isinstance(feed, dict) or not feed.get('dates'):
        return False
    dates = feed['dates']
    pattern = r'\d{4}-\d{2}-\d{2}' if kind == 'weekly' else r'\d{4}-(0[1-9]|1[0-2])'
    if dates != sorted(set(dates)) or not all(isinstance(d, str) and re.fullmatch(pattern, d) for d in dates):
        return False
    for measure in ('sale', 'jeonse'):
        series = feed.get(measure)
        if not isinstance(series, dict) or not all(k in series for k in REQUIRED):
            return False
        if not all(isinstance(a, list) and len(a) == len(dates) and
                   all(v is None or isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in a)
                   for a in series.values()):
            return False
        if not all(any(v is not None for v in series[k][-8:]) for k in REQUIRED):
            return False
    return True


def load(path=None):
    try:
        data = json.loads(Path(path or OUT).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get('schema_version') == 1 else {}


def collect_kind(key, kind, previous, today, deadline):
    maps = to_maps(previous if valid_period(kind, previous) else None)
    have = sorted({d for s in maps['sale'].values() for d in s})
    floor = start_date(kind)
    end = monday(today) if kind == 'weekly' else today.replace(day=1)
    if have:
        last = dt.date.fromisoformat(have[-1] if kind == 'weekly' else have[-1] + '-01')
        begin = max(floor, step(kind, last, -REFRESH[kind]))
    else:
        begin = max(floor, step(kind, end, -FIRST[kind]))
    windows = [(begin, end)]
    earliest = dt.date.fromisoformat(have[0] if kind == 'weekly' else have[0] + '-01') if have else begin
    fetched = 0
    while windows:
        lo, hi = windows.pop(0)
        try:
            got = {measure: fetch(key, kind, measure, lo, hi) for measure in ('sale', 'jeonse')}
        except Exception as error:
            if not fetched:
                raise  # 최근 구간을 못 받으면 이번 수집은 실패(이전 자료 유지)
            # 과거 채우기 구간은 그때까지 받은 자료를 지키고 다음 실행에서 이어 받는다.
            print(f'R-ONE {kind}: 과거 구간 {label(kind, lo)}~{label(kind, hi)} 받기 실패({type(error).__name__}), 다음 실행에서 이어 받음', flush=True)
            break
        for measure, rows in got.items():
            for k, series in rows.items():
                maps[measure].setdefault(k, {}).update(series)
        fetched += 1
        earliest = min(earliest, lo)
        # 과거 채우기: 시간이 남고 아직 시작 시점에 못 미쳤으면 그 앞 구간을 더 받는다.
        if earliest > floor and time.monotonic() < deadline:
            hi2 = step(kind, earliest, -1)
            windows.append((max(floor, step(kind, earliest, -CHUNK[kind])), hi2))
    feed = to_feed(kind, maps)
    print(f'R-ONE {kind}: {feed["dates"][0] if feed["dates"] else "-"} ~ {feed["dates"][-1] if feed["dates"] else "-"}'
          f', 지역 {len(feed["sale"])}개, 요청 구간 {fetched}개'
          + ('' if earliest <= floor else f' (과거 자료는 {label(kind, earliest)}까지, 다음 실행에서 이어 받음)'), flush=True)
    return feed


def main(time_budget=240, today=None):
    rone, _ = keys()
    if not rone:
        print('rone_prices: failed (missing_key); previous data retained', flush=True)
        return 1
    today = today or dt.date.today()
    deadline = time.monotonic() + time_budget
    previous = load()
    out = {'schema_version': 1}
    failures = 0
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M KST')
    for kind in ('weekly', 'monthly'):
        # 주간·월간이 시간을 나눠 쓰도록 주간은 예산의 절반까지만 과거를 채운다.
        limit = deadline - time_budget / 2 if kind == 'weekly' else deadline
        try:
            feed = collect_kind(rone, kind, previous.get(kind), today, limit)
            if not valid_period(kind, feed):
                raise ValueError('invalid_series')
            out[kind] = {**feed, 'collected': now}
        except Exception as error:
            failures += 1
            reason = f': {error.reason}' if isinstance(error, urllib.error.URLError) and not isinstance(error, urllib.error.HTTPError) else ''
            print(f'rone_prices {kind}: failed ({type(error).__name__}{reason}); previous data retained', flush=True)
            if valid_period(kind, previous.get(kind)):
                out[kind] = previous[kind]
    if any(k in out for k in ('weekly', 'monthly')):
        out['collected'] = max(out[k].get('collected') or '' for k in ('weekly', 'monthly') if k in out)
        write(OUT, out)
    return 1 if failures else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--time-budget', type=int, default=240)
    args = parser.parse_args()
    sys.exit(main(args.time_budget))
