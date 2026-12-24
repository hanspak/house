"""국토교통부 실거래가(매매) API로 전국 시·군·구의 아파트·연립다세대·오피스텔 거래를 모은다.

사용법:
  python3 scripts/molit_trades.py                 # 최근 24개월 수집 후 cache/trades.json 생성
  python3 scripts/molit_trades.py --months 36

키: 환경변수 DATA_GO_KR_KEY 또는 secrets/api_keys.json 의 data_go_kr (공공데이터포털 '일반 인증키(Decoding)')

- 월·시군구·유형별 응답을 cache/molit/<유형>/<시군구코드>_<YYYYMM>.json 에 저장한다.
  신고 기한(계약 후 30일)과 해제 신고를 반영하려고 최근 3개월은 매번 다시 받고, 그 이전 달은 캐시를 쓴다.
- 해제된 거래(cdealType = 'O')는 제외한다.
- 행 = [계약일, 법정동, 이름, 전용면적, 층, 금액, 건축연도, 주택유형, 지번, 거래방식, 매수자, 매도자, 단지번호].
  뒤의 4칸은 2026-10에 추가했다. 이전 형식(9칸) 캐시는 실행마다 --upgrade-limit개씩 최근 달부터 다시 받는다.
- 금액 단위는 만원, 면적은 전용 ㎡.
"""
import argparse
import datetime as dt
import json
import os
import random
import sys
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from trade_regions import REGIONS, districts, region_id
from data_archive import save_rows, save_cached_rows

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache", "molit")
TYPES = {
    "apt": ("RTMSDataSvcAptTradeDev", "getRTMSDataSvcAptTradeDev", "aptNm"),
    "rh": ("RTMSDataSvcRHTrade", "getRTMSDataSvcRHTrade", "mhouseNm"),
    "offi": ("RTMSDataSvcOffiTrade", "getRTMSDataSvcOffiTrade", "offiNm"),
}
REFRESH_MONTHS = 3
ROW_WIDTH = 13  # 현재 행 형식의 칸 수. 이보다 짧은 캐시는 이전 형식이다.
BASE_WIDTH = 9  # 이전 형식과 공통인 앞쪽 칸 (코드 간 중복 판정에 쓴다)
REQUEST_INTERVAL = 0.25  # 서비스별 초당 최대 4회. 여러 스레드의 순간 요청 집중을 피한다.
REQUEST_LOCK = threading.Lock()
NEXT_REQUEST = {}
RETRY_PAUSE = 60  # 본 수집 뒤 실패분을 다시 받기 전 쉬는 시간(초)
RETRY_WORKERS = 2  # 실패분 재수집은 연결을 적게 열어 서버의 연결 끊김을 줄인다
# 재수집 차수. 1차 재수집 뒤에도 1~2건이 남아 게시를 막는 날이 있어(2026-12-21·23) 남은 것만 쉬는 시간을 두 배로 한 번 더 받는다.
RETRY_ROUNDS = 2


def backoff(error, attempt):
    """재시도 전 대기 시간(초). 429는 길게, 연결 끊김·시간 초과·5xx는 점점 길게 쉬고 지터를 더한다."""
    base = 10 if "429" in str(error) else 3
    return min(30, base * 2 ** attempt) + random.uniform(0, 1)


CONNECT_FAIL_LIMIT = 24  # 연결 자체가 안 되는 실패가 이만큼 연달아 나면 새 요청을 멈춘다


def is_connect_error(error):
    """서버에 연결하지 못한 실패인가. HTTP 응답 오류와 연결 후 끊김(RemoteDisconnected)은 재시도할 만하므로 제외한다."""
    if isinstance(error, urllib.error.HTTPError):
        return False
    return isinstance(error, (urllib.error.URLError, TimeoutError))


class ConnectBreaker:
    """연결 실패가 연달아 이어지면 수집을 일찍 멈추게 한다. 성공 한 번이면 다시 센다."""

    def __init__(self, limit=None):
        self.limit = CONNECT_FAIL_LIMIT if limit is None else limit
        self.streak = 0
        self.tripped = False
        self.lock = threading.Lock()

    def success(self):
        with self.lock:
            self.streak = 0

    def failure(self, error):
        with self.lock:
            if not is_connect_error(error):
                self.streak = 0
                return
            self.streak += 1
            if self.streak >= self.limit and not self.tripped:
                self.tripped = True
                print(f"API 서버 연결 실패가 {self.streak}건 연달아 나 새 요청을 멈춥니다(남은 요청은 실패로 남김).", flush=True)


def pace(kind):
    with REQUEST_LOCK:
        now = time.monotonic()
        delay = max(0, NEXT_REQUEST.get(kind, now) - now)
        NEXT_REQUEST[kind] = now + delay + REQUEST_INTERVAL
    if delay:
        time.sleep(delay)


def api_key():
    k = os.environ.get("DATA_GO_KR_KEY")
    if not k:
        p = os.path.join(ROOT, "secrets", "api_keys.json")
        if os.path.exists(p):
            k = json.load(open(p, encoding="utf-8")).get("data_go_kr")
    if not k:
        sys.exit("공공데이터포털 키가 없습니다. DATA_GO_KR_KEY 환경변수나 secrets/api_keys.json의 data_go_kr을 설정하세요.")
    return k


def months_back(n, today=None):
    today = today or dt.date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def fetch(key, kind, lawd, ym):
    svc, op, name_tag = TYPES[kind]
    items, page = [], 1
    while True:
        q = urllib.parse.urlencode({"serviceKey": key, "LAWD_CD": lawd, "DEAL_YMD": ym, "pageNo": page, "numOfRows": 1000})
        url = f"https://apis.data.go.kr/1613000/{svc}/{op}?{q}"
        attempts = int(os.environ.get('MOLIT_API_ATTEMPTS', '6'))
        if not 1 <= attempts <= 6:
            raise ValueError('MOLIT_API_ATTEMPTS는 1~6이어야 합니다')
        for attempt in range(attempts):
            try:
                pace(kind)
                body = urllib.request.urlopen(url, timeout=40).read().decode("utf-8")
                root = ET.fromstring(body)
                break
            except Exception as e:
                if attempt == attempts - 1:
                    raise
                time.sleep(backoff(e, attempt))
        code = root.findtext(".//resultCode")
        if code not in ("000", "00"):
            raise RuntimeError(f"{kind} {lawd} {ym}: {code} {root.findtext('.//resultMsg')}")
        for it in root.iter("item"):
            f = {c.tag: (c.text or "").strip() for c in it}
            if f.get("cdealType") == "O":
                continue  # 해제된 거래
            try:
                amount = int(f["dealAmount"].replace(",", ""))
                area = float(f["excluUseAr"])
            except (KeyError, ValueError):
                continue
            items.append([
                f"{int(f['dealYear']):04d}-{int(f['dealMonth']):02d}-{int(f['dealDay']):02d}",
                f.get("umdNm", ""), f.get(name_tag, ""), round(area, 2),
                int(f["floor"]) if f.get("floor", "").lstrip("-").isdigit() else None,
                amount, int(f["buildYear"]) if f.get("buildYear", "").isdigit() else None,
                f.get("houseType", ""), f.get("jibun", ""),
                f.get("dealingGbn", ""), f.get("buyerGbn", ""), f.get("slerGbn", ""), f.get("aptSeq", ""),
            ])
        total = int(root.findtext(".//totalCount") or 0)
        if page * 1000 >= total:
            return items
        page += 1


def outdated(path):
    """이전 형식(거래방식·매수자·매도자·단지번호가 없는) 캐시인지. 거래가 없는 달은 형식과 무관하다."""
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    return bool(rows) and len(rows[0]) < ROW_WIDTH


def collect(months=24, workers=4, cached_only=False, upgrade_limit=1500, time_budget=None):
    if months < 1 or workers < 1 or upgrade_limit < 0:
        raise ValueError("months와 workers는 1 이상, upgrade_limit은 0 이상이어야 합니다")
    started = time.monotonic()
    key = None if cached_only else api_key()
    yms = months_back(months)
    refresh = set(yms[-REFRESH_MONTHS:])
    jobs = [(k, l, ym) for l in REGIONS for ym in yms for k in TYPES]
    stats = {"api": 0, "cache": 0}
    # 이전 형식 캐시를 최근 달부터 upgrade_limit개만 다시 받는다(API 일일 한도와 실행 시간 제한 때문).
    upgrade = set()
    if not cached_only and upgrade_limit:
        stale = sorted(((ym, k, l) for k, l, ym in jobs
                        if ym not in refresh and os.path.exists(os.path.join(CACHE, k, f"{l}_{ym}.json"))
                        and outdated(os.path.join(CACHE, k, f"{l}_{ym}.json"))), reverse=True)
        upgrade = {(k, l, ym) for ym, k, l in stale[:upgrade_limit]}
        if stale:
            print(f"이전 형식 캐시 {len(stale)}건 중 {len(upgrade)}건을 다시 받습니다.", flush=True)
    cached_times = []

    def one(job):
        kind, lawd, ym = job
        path = os.path.join(CACHE, kind, f"{lawd}_{ym}.json")
        if (cached_only or ym not in refresh) and job not in upgrade and os.path.exists(path):
            stats["cache"] += 1
            cached_times.append(os.path.getmtime(path))
            with open(path, encoding="utf-8") as f:
                rows = json.load(f)
            save_cached_rows(ROOT, 'trades', kind, lawd, ym, rows, path)
            return job, rows
        if cached_only:
            raise FileNotFoundError(path)
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                previous = json.load(f)
            save_cached_rows(ROOT, 'trades', kind, lawd, ym, previous, path)
        rows = fetch(key, kind, lawd, ym)
        breaker.success()  # 실제 API 응답만 연결 실패 횟수를 되돌린다(캐시 작업은 세지 않음).
        save_rows(ROOT, 'trades', kind, lawd, ym, rows)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.part', "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
        os.replace(path + '.part', path)
        stats["api"] += 1
        return job, rows

    out = {k: {region_id(l): [] for l in REGIONS} for k in TYPES}
    missing = {k: {} for k in TYPES}
    counts = {k: {} for k in TYPES}
    errors = {}
    breaker = ConnectBreaker()

    def over_budget():
        return time_budget is not None and time.monotonic() - started > time_budget

    def safe(job):
        # 시간 예산을 넘겼거나 연결 실패가 이어져 멈춘 뒤에는 새 API 요청을 시작하지 않는다(캐시만 쓰는 작업은 계속).
        # 건너뛴 작업은 실패로 남는다.
        stop = "TimeBudgetExceeded" if over_budget() else "ConnectionAborted" if breaker.tripped else None
        if stop and not cached_only:
            path = os.path.join(CACHE, job[0], f"{job[1]}_{job[2]}.json")
            if job[2] in refresh or job in upgrade or not os.path.exists(path):
                errors[job] = stop
                return job, None
        try:
            return one(job)
        except Exception as e:  # 한 달치가 실패해도 나머지는 계속 (끝에 한 번 더, 그래도 안 되면 다음 실행 때 다시 받음)
            errors[job] = type(e).__name__
            breaker.failure(e)
            return job, None

    def merge(job, rows):
        kind, lawd, ym = job
        rid = region_id(lawd)
        if rows is None:
            missing[kind].setdefault(rid, []).append(f"{ym[:4]}-{ym[4:]}")
            return
        # 개편 전·후 코드가 같은 과거 자료를 돌려줄 때만 중복을 제거한다.
        # 한 코드 안의 동일한 거래 여러 건은 유지한다 (행만으로 거래 ID를 알 수 없음).
        # 이전 형식과 새 형식 캐시가 섞여 있어도 같은 거래로 보도록 공통 앞쪽 칸으로 비교한다.
        seen = counts[kind].setdefault(rid, Counter())
        batch = Counter(tuple(r[:BASE_WIDTH]) for r in rows)
        full = {tuple(r[:BASE_WIDTH]): r for r in rows}
        for base, n in batch.items():
            out[kind][rid].extend([list(full[base]) for _ in range(max(0, n - seen[base]))])
            seen[base] = max(seen[base], n)

    results = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for i, (job, rows) in enumerate(ex.map(safe, jobs), 1):
            results[job] = rows
            if i % 500 == 0:
                print(f"실거래 수집 진행: {i}/{len(jobs)} (실패 {len(errors)}건)", flush=True)
    # 서버가 연결을 끊는 일시적 실패가 많아, 실패분만 잠시 쉬었다가 연결을 적게 열어 한 번 더 받는다.
    for round_no in range(1, RETRY_ROUNDS + 1):
        retry = [job for job in jobs if results[job] is None]
        if not retry or cached_only or over_budget() or breaker.tripped:
            break
        pause = RETRY_PAUSE * round_no
        print(f"실패 {len(retry)}건을 {pause}초 뒤 동시 {RETRY_WORKERS}개로 다시 받습니다({round_no}차).", flush=True)
        time.sleep(pause)
        for job in retry:
            errors.pop(job, None)
        with ThreadPoolExecutor(max_workers=min(workers, RETRY_WORKERS)) as ex:
            for job, rows in ex.map(safe, retry):
                results[job] = rows
        print(f"재수집 결과({round_no}차): {len(retry) - len(errors)}건 성공, {len(errors)}건 실패", flush=True)
    # 결과는 작업 순서대로 합쳐 재수집 여부와 관계없이 중복 제거 결과가 같게 한다.
    for job in jobs:
        merge(job, results[job])
    failed = [f"{k} {region_id(l)} {ym}: {errors[(k, l, ym)]}" for k, l, ym in jobs if (k, l, ym) in errors]
    if failed:
        print(f"경고: {len(failed)}건 수집 실패 (다음 실행 때 다시 시도)\n  " + "\n  ".join(failed[:5]))
    for kind in out:
        for gu in out[kind]:
            out[kind][gu].sort(key=lambda r: r[0])
    collected = (dt.datetime.fromtimestamp(max(cached_times), dt.timezone(dt.timedelta(hours=9)))
                 if cached_only and cached_times else dt.datetime.now(dt.timezone(dt.timedelta(hours=9))))
    data = {
        "fields": ["date", "dong", "name", "area", "floor", "amount", "build_year", "house_type", "jibun",
                   "dealing", "buyer", "seller", "complex"],
        "months": [f"{y[:4]}-{y[4:]}" for y in yms],
        "collected": collected.strftime("%Y-%m-%d %H:%M KST"),
        "trades": out,
        "districts": districts(),
        "missing": missing,
        "failed": len(failed),
    }
    path = os.path.join(ROOT, "cache", "trades.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    n = {k: sum(len(v) for v in out[k].values()) for k in out}
    print(f"실거래 수집: API {stats['api']}회, 캐시 {stats['cache']}건, 거래 {n} → {path}")
    return data


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--months", type=int, default=24)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--cached-only", action='store_true', help='월별 캐시만 모으고 미수집 월을 표시')
    ap.add_argument("--upgrade-limit", type=int, default=1500, help='이전 형식 캐시를 다시 받는 최대 건수(최근 달부터)')
    ap.add_argument("--time-budget", type=int, default=None,
                    help='이 초가 지나면 새 API 요청을 시작하지 않는다(실행 제한 시간 안에 결과 파일을 남기기 위해)')
    args = ap.parse_args()
    collect(args.months, args.workers, args.cached_only, args.upgrade_limit, args.time_budget)
