"""KB·R-ONE·국토부 실거래를 같은 지역 키와 같은 주·월 시점으로 맞춘다.

공통 지역 키: '전국', '수도권', 시·도 짧은 이름('서울'), 하위 지역 '서울|강남구'.
도(道) 아래는 시·군 단위('경기|수원시')로 맞춘다. KB가 시 아래 구를 따로 두지 않기 때문이다.
주간 시점은 그 주의 월요일(YYYY-MM-DD), 월간 시점은 YYYY-MM.
"""
import datetime as dt
import re
import statistics

from trade_regions import PROVINCES, KB_NAMES

METRO = {'서울', '부산', '대구', '인천', '광주', '대전', '울산'}
GWANGJU_GU = {'동구', '서구', '남구', '북구', '광산구'}
KB_SHORT = {full: short for short, full in KB_NAMES.items()}
TOP_LEVEL = {'전국', '수도권'}
MIN_SAMPLE = 10  # 중위 가격을 보여 줄 최소 거래 수(표시 정책). trade_analysis.MIN_PRICE_SAMPLE과 같다.
START_MONTH = '2019-01'  # 비교 화면의 시작 시점(주간·월간 공통)
DISTRICT_TAIL = re.compile(r'(시|군|구)$')


def monday(day):
    return day - dt.timedelta(days=day.weekday())


def kb_key(name):
    """KB 추출 키('서울특별시|강남구', '전국') → 공통 키. 6개광역시 등 다른 집계는 None."""
    if name in TOP_LEVEL:
        return name
    province, _, district = name.partition('|')
    short = KB_SHORT.get(province)
    if not short:
        return None
    if not district:
        return short
    return None if short == '세종' else f'{short}|{district}'


def molit_key(province, district):
    """국토부 수집 지역('경기', '수원시 장안구') → 공통 하위 지역 키."""
    if province == '세종':
        return None
    if province in METRO:
        return f'{province}|{district}'
    return f'{province}|{district.split()[0]}'


def rone_key(fullname):
    """R-ONE CLS_FULLNM('서울>강북지역>도심권>종로구', '경기>경부1권>수원시') → 공통 키.

    권역(강북지역·도심권·경부1권 등)만 있는 행과 시 아래 구, 기타 집계(지방·6대광역시)는 None.
    2026년 통합된 '전남광주' 아래 지역은 광주·전남으로 나눈다. '(구)'는 떼어 같은 지역으로 본다.
    """
    parts = [p.replace('(구)', '').strip() for p in (fullname or '').split('>') if p.strip()]
    if not parts:
        return None
    top = parts[0]
    if top == '전남광주':
        if len(parts) == 1:
            return None
        if parts[1] in ('광주', '전남'):
            top, parts = parts[1], [parts[1]] + parts[2:]
        else:
            top = '광주' if parts[1] in GWANGJU_GU else '전남'
            parts = [top] + parts[1:]
    if len(parts) == 1:
        return top if top in TOP_LEVEL or top in PROVINCES else None
    if top not in PROVINCES or top == '세종':
        return None
    rest = [p for p in parts[1:] if DISTRICT_TAIL.search(p)]
    if len(rest) != 1:
        return None  # 권역 행(rest 없음) 또는 시 아래 구(rest 2개)
    name = rest[0]
    if top not in METRO and not name.endswith(('시', '군')):
        return None
    return f'{top}|{name}'


def _median(values):
    return round(statistics.median(values), 1) if len(values) >= MIN_SAMPLE else None


def molit_series(tr, scope, partial_from):
    """아파트 매매 실거래 → 공통 지역별 주간·월간 거래 수와 중위 ㎡당 가격(만원).

    수집 누락 월이 걸친 주·월은 비운다(0건으로 보지 않음). 표본이 MIN_SAMPLE 미만이면 가격을 비운다.
    partial_from(YYYY-MM) 이후는 신고 기한(계약 후 30일) 때문에 아직 늘어나는 중이다.
    """
    months = tr['months']
    month_index = {m: i for i, m in enumerate(months)}
    first = dt.date.fromisoformat(months[0] + '-01')
    start = first + dt.timedelta(days=(7 - first.weekday()) % 7)  # 첫 달 안의 첫 월요일
    collected = dt.date.fromisoformat(tr['collected'][:10])
    weeks = []
    day = start
    while day <= collected:
        weeks.append(day.isoformat())
        day += dt.timedelta(days=7)
    week_index = {w: i for i, w in enumerate(weeks)}

    groups = {'전국': []}
    for province, ids in scope.items():
        groups.setdefault(province, [])
        for gid in ids:
            district = gid.split('|', 1)[1]
            targets = ['전국', province]
            key = molit_key(province, district)
            if key:
                groups.setdefault(key, [])
                targets.append(key)
            for t in targets:
                groups[t].append(gid)
    owners = {}
    for key, ids in groups.items():
        for gid in ids:
            owners.setdefault(gid, []).append(key)

    week_rows = {k: [[] for _ in weeks] for k in groups}
    week_n = {k: [0] * len(weeks) for k in groups}
    month_rows = {k: [[] for _ in months] for k in groups}
    month_n = {k: [0] * len(months) for k in groups}
    trades = tr['trades'].get('apt', {})
    for gid, rows in trades.items():
        keys = owners.get(gid)
        if not keys:
            continue
        for r in rows:
            mi = month_index.get(r[0][:7])
            if mi is None:
                continue
            try:
                wi = week_index.get(monday(dt.date.fromisoformat(r[0][:10])).isoformat())
            except ValueError:
                wi = None
            ppa = r[5] / r[3] if r[5] > 0 and r[3] > 0 else None
            for k in keys:
                month_n[k][mi] += 1
                if ppa is not None:
                    month_rows[k][mi].append(ppa)
                if wi is not None:
                    week_n[k][wi] += 1
                    if ppa is not None:
                        week_rows[k][wi].append(ppa)

    missing = tr.get('missing', {}).get('apt', {})

    def absent_months(key):
        ids = groups[key]
        out = {m for gid in ids for m in missing.get(gid, [])}
        if any(gid not in trades for gid in ids):
            out = set(months)
        return out

    def week_months(w):
        d = dt.date.fromisoformat(w)
        return {d.strftime('%Y-%m'), (d + dt.timedelta(days=6)).strftime('%Y-%m')}

    weekly = {'dates': weeks, 'n': {}, 'ppa': {}}
    monthly = {'dates': months, 'n': {}, 'ppa': {}}
    for key in groups:
        gone = absent_months(key)
        monthly['n'][key] = [None if m in gone else month_n[key][i] for i, m in enumerate(months)]
        monthly['ppa'][key] = [None if m in gone else _median(month_rows[key][i]) for i, m in enumerate(months)]
        weekly['n'][key] = [None if week_months(w) & gone else week_n[key][i] for i, w in enumerate(weeks)]
        weekly['ppa'][key] = [None if week_months(w) & gone else _median(week_rows[key][i]) for i, w in enumerate(weeks)]
    return {'weekly': weekly, 'monthly': monthly, 'partial_from': partial_from,
            'partial_week': monday(dt.date.fromisoformat(f'{partial_from}-01')).isoformat(), 'min_sample': MIN_SAMPLE, 'unit': '만원/㎡',
            'collected': tr['collected']}
