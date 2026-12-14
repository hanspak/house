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
