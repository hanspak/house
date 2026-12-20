"""KB 시세·R-ONE 가격지수·국토부 실거래를 주간·월간으로 한 화면에서 비교하는 compare.html을 만든다.

사용법: python3 scripts/market_compare.py

입력(모두 없어도 화면은 만든다. 없는 자료는 화면에 '자료 없음'으로 표시):
  dashboard/overview-input/weekly.json   KB 주간 (kb_dashboard.py가 저장)
  dashboard/overview-input/monthly.json  KB 월간 (kb_monthly_dashboard.py가 저장)
  dashboard/overview-input/trades.json   국토부 실거래 주간·월간 집계 compare_trades (kb_trades_dashboard.py가 저장)
  cache/published/rone_prices.json       R-ONE 주간·월간 가격지수 (rone_prices.py가 저장)
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from compare_data import START_MONTH, kb_key, monday  # noqa: E402
from rone_prices import load as load_rone, valid_period  # noqa: E402
from trade_regions import PROVINCES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def read_input(kind, root=ROOT):
    path = Path(root) / 'dashboard/overview-input' / (kind + '.json')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        print(f'비교 화면: {kind} 입력이 없어 건너뜁니다', flush=True)
        return None


def trim(dates, series, start, digits=2):
    """시작 시점 이후만 남기고 반올림한다. 값이 하나도 없는 지역은 뺀다."""
    keep = [i for i, d in enumerate(dates) if d >= start]
    out = {}
    for key, values in series.items():
        picked = [None if i >= len(values) or values[i] is None else round(values[i], digits) for i in keep]
        if any(v is not None for v in picked):
            out[key] = picked
    return [dates[i] for i in keep], out


def remap(series, mapper):
    out = {}
    for name, values in series.items():
        key = mapper(name)
        if key and key not in out:
            out[key] = values
    return out


def kb_weekly(weekly):
    if not weekly:
        return None
    # KB 주간 기준일은 월요일이지만, 혹시 다른 요일이어도 그 주의 월요일로 맞춘다.
    dates = [monday(dt.date.fromisoformat(d)).isoformat() for d in weekly['dates']]
    start = monday(dt.date.fromisoformat(START_MONTH + '-01')).isoformat()
    out = {'asof': weekly.get('asof'), 'source': 'KB부동산 주간 아파트 매매·전세가격지수 (' + str(weekly.get('base', '')) + ')'}
    for measure in ('sale', 'jeonse'):
        out['dates'], out[measure] = trim(dates, remap(weekly.get(measure, {}), kb_key), start)
    return out


def kb_monthly(monthly):
    if not monthly:
        return None
    out = {'asof': monthly.get('asof'), 'source': 'KB부동산 월간 아파트 매매·전세가격지수'}
    for measure, key in (('sale', 'sale_apt'), ('jeonse', 'jeonse_apt')):
        series = monthly.get('index', {}).get(key)
        if not series:
            return None
        out['dates'], out[measure] = trim(series['dates'], remap(series['values'], kb_key), START_MONTH)
    return out


def rone(kind, feed):
    if not valid_period(kind, feed):
        return None
    start = monday(dt.date.fromisoformat(START_MONTH + '-01')).isoformat() if kind == 'weekly' else START_MONTH
    out = {'asof': feed['dates'][-1], 'collected': feed.get('collected'), 'source': feed.get('source')}
    for measure in ('sale', 'jeonse'):
        out['dates'], out[measure] = trim(feed['dates'], feed[measure], start)
    return out


def molit(kind, trades):
    series = (trades or {}).get('compare_trades')
    if not series or kind not in series:
        return None
    part = series[kind]
    out = {'collected': series.get('collected'), 'unit': series.get('unit'), 'min_sample': series.get('min_sample'),
           'partial_from': series['partial_week'] if kind == 'weekly' else series['partial_from'],
           'source': '국토부 아파트 매매 실거래가 (신고 자료, 계약일 기준 중위 ㎡당 가격)'}
    out['dates'], out['ppa'] = trim(part['dates'], part['ppa'], '0000', 1)
    _, out['n'] = trim(part['dates'], part['n'], '0000', 0)
    out['asof'] = out['dates'][-1] if out['dates'] else None
    return out


def regions(*sources):
    """공통 지역 목록: 전국·수도권·시·도 순서, 하위 지역은 시·도별 가나다순."""
    keys = set()
    for source in sources:
        if source:
            for measure in ('sale', 'jeonse', 'ppa'):
                keys.update(source.get(measure, {}))
    tops = [k for k in ('전국', '수도권') if k in keys] + [p for p in PROVINCES if p in keys]
    children = {p: sorted(k.split('|', 1)[1] for k in keys if k.startswith(p + '|')) for p in PROVINCES}
    return {'top': tops, 'children': {p: c for p, c in children.items() if c}}


def build(root=ROOT):
    weekly, monthly, trades = read_input('weekly', root), read_input('monthly', root), read_input('trades', root)
    prices = load_rone(Path(root) / 'cache/published/rone_prices.json')
    data = {
        'weekly': {'kb': kb_weekly(weekly), 'rone': rone('weekly', prices.get('weekly')), 'molit': molit('weekly', trades)},
        'monthly': {'kb': kb_monthly(monthly), 'rone': rone('monthly', prices.get('monthly')), 'molit': molit('monthly', trades)},
        'start': START_MONTH,
        'generated': dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M KST'),
    }
    data['regions'] = regions(*data['weekly'].values(), *data['monthly'].values())
    root = Path(root)
    template = (root / 'scripts/compare_template.html').read_text(encoding='utf-8')
    analysis = (root / 'scripts/compare_analysis.js').read_text(encoding='utf-8')
    run_status = (root / 'scripts/run_status.js').read_text(encoding='utf-8')
    payload = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    html = (template.replace('/*ANALYSIS*/', analysis).replace('/*RUN_STATUS*/', run_status)
            .replace('/*DATA*/', payload).replace('/*BUILD_SHA*/', os.environ.get('GITHUB_SHA', 'local')))
    out = root / 'dashboard/compare.html'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding='utf-8')
    have = {f'{kind}.{src}': bool(v) for kind in ('weekly', 'monthly') for src, v in data[kind].items()}
    print(f'비교 화면 생성: {out} ({len(html.encode()) / 1e6:.1f}MB) 자료 {have}', flush=True)
    return out


if __name__ == '__main__':
    build()
