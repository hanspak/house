# Claude 인수인계

- 초기 설정일: 2026-10-08 (KST)
- 작업 위치: `.worktrees/claude`, 브랜치: `work/claude`

## 2026-12-15 Claude·Codex·Copilot 병렬 작업 환경
- 목표: 프로젝트를 Claude, Codex, GitHub Copilot이 각자 작업할 수 있게 준비.
- 변경: `.github/copilot-instructions.md`·`docs/handoff/copilot.md` 추가, `setup_parallel_work.py`에 `copilot` 역할 추가, `.gitignore`·`CLAUDE.md`·`AGENTS.md`·`docs/parallel-work.md` 등 3개 도구 기준으로 갱신. `.worktrees/claude|codex|copilot` worktree 생성.
- 검증: `python3 -m unittest discover -s tests` 95건 중 1건 오류(`openpyxl` 미설치, main에서도 동일 — 환경 문제).
- 커밋: fce86b4, 885456c. main push 완료.
- 배포: 로컬에 `kbdata/*.xlsx`·`secrets/`가 없어 `publish_dashboard.py`는 사전 생성 단계에서 중단됨. main을 직접 push했으나 워크플로가 `disabled_inactivity` 상태라 실행되지 않아, 워크플로를 다시 활성화하고 수동 실행(run 49341690595)함. build·deploy 성공, 공개 화면이 885456c를 표시함(2026-12-15 01:59 KST).
- 로컬 환경: 시스템 Python은 PEP 668로 pip 설치가 막혀 있어 `.worktrees/claude/.venv`에 pandas·openpyxl·xlrd를 설치함(google-auth의 cryptography는 소스 빌드가 오래 걸려 보류). `.venv/`는 `.git/info/exclude`로 제외. 배포 스크립트는 `PATH="$PWD/.venv/bin:$PATH"`로 실행.
- 남은 작업: KB 주간(2026-10-12)·월간(2026-09) 자료가 오래되어 freshness 검사가 실패함. 드라이브에 최신 KB 엑셀 업로드 필요. 이 PC에는 `gh`가 없음.

## 2026-12-17 실거래 수집 실패 수정
- 원인: 국토부 API가 요청 중 연결을 자주 끊어(`RemoteDisconnected`) 매일 1~448건이 실패했고, 1건만 실패해도 게시용 저장을 건너뛰어 실거래 기준일이 2026-12-10에 멈춤. 재시도가 2회·2초뿐이었고 실패분 재수집 단계가 없었음.
- 변경: `molit_trades.py` 재시도 대기를 3·6·12…초(최대 30초, 지터 포함, 429는 10초부터)로 늘림. 본 수집 뒤 실패분만 60초 쉬고 동시 2개로 다시 받는 단계 추가. `--time-budget`이 지나면 새 API 요청을 멈추고 캐시만 사용. 워크플로는 동시 12→8, 시도 2→4, 예산 1800초.
- 검증: Python 102건·Node 44건 통과. 재수집 회복·시간 예산·대기 시간 테스트 추가.
- 1차 확인(run 50078297541): 재시도로 16,000건까지 실패 18건으로 줄었으나, 동시 8개로 느려져 30분 예산에 걸려 남은 약 470건을 건너뜀(실패 488건, 저장 안 됨).
- 2차 변경: 동시 12개로 복원, 수집 제한 45분·예산 40분, refresh 작업 제한 65→80분.
- 2차 확인(run 50087938394): 본 수집 30분, 실패 42건 → 재수집 42건 모두 성공, 게시용 집계 저장 성공. 재게시(run 50095685807) 성공, 공개 실거래 기준일 2026-12-18, 신선도 검사 통과.
- 남은 작업: 없음. 정기 수집 소요 시간이 40분에 가까워지면 동시 작업 수나 예산을 다시 조정.

## 2026-12-18 전월세 수집 실패 수정
- 원인: 실거래와 같음. `molit_rents.py`가 요청당 2회·3초 재시도뿐이고 재수집이 없어, 1~44건 실패로 2026-12-07 이후 게시용 저장이 안 됨(두 번은 20분 제한 초과).
- 변경: 실거래의 `backoff`를 공유해 요청당 최대 4회(`MOLIT_API_ATTEMPTS`) 재시도, 끝에 실패분만 60초 뒤 동시 2개로 재수집, `--time-budget` 추가. 워크플로는 전월세 제한 20→25분(예산 21분), `housing` 작업 제한 40→50분.
- 검증: 전월세 수집 테스트 3건 추가(재수집 회복·영구 실패 시 미게시·시간 예산).
- 확인(run 50246924072): 전월세 1,716건 9분 만에 실패 0건으로 수집, 게시용 집계 저장 성공(2026-12-07 이후 처음).
