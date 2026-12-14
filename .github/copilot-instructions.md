# GitHub Copilot 작업 지침

- 공통 개발 규칙은 `docs/project-guide.md`, 동시 작업 절차는 `docs/parallel-work.md`를 따른다.
- 매물 검색·등록·출처·가격 단위 규칙은 루트 `CLAUDE.md`의 "부동산 매물 탐색 및 관리 규칙"을 공통으로 적용한다(호가와 실거래가 구분, 확인 안 된 값은 `미확인`, 가격은 만원 단위 정수, 면적은 ㎡, 날짜는 `YYYY-MM-DD`). 사용자가 명시적으로 등록을 요청한 매물만 `properties/`에 저장한다.
- 루트 `AGENTS.md`는 Codex 전용 지침이다. Copilot의 작업 폴더·브랜치·인수인계 규칙은 이 문서를 따른다.
- 수정 전에 `git status --short`와 `git branch --show-current`를 확인한다. Copilot의 기본 작업 위치는 `.worktrees/copilot`, 브랜치는 `work/copilot`다. 통합 폴더(`main`)에서 시작했다면 `.worktrees/copilot/copilot.code-workspace`를 별도 VS Code 창으로 열어 작업한다.
- Claude·Codex 폴더(`.worktrees/claude`, `.worktrees/codex`)와 다른 작업자의 미커밋 변경을 수정·되돌리거나 대신 커밋하지 않는다. 사용자 지시로 통합하는 경우에만 통합 폴더를 사용한다.
- 작업을 이어받을 때 `docs/handoff/copilot.md`를 확인하고, 주요 작업 종료 시 목표·변경·검증·커밋·남은 작업을 갱신한다. 다른 도구의 결과를 통합할 때 해당 커밋과 인수인계 파일을 확인한다.
- 테스트·생성 명령은 자신의 worktree에서 실행한다(`python3 -m unittest discover -s tests -v`, `node --test tests/*.test.cjs`; 상세는 `docs/project-guide.md`). 화면은 `scripts/*_template.html`과 생성기를 수정하며 `dashboard/` 생성물을 직접 고치지 않는다.
- 커밋 시 담당 파일만 명시적으로 스테이징한다(`git add -A` 금지). 로컬 커밋, main 통합, 원격 push, Pages 배포를 구분해 보고한다. 통합·배포는 `docs/parallel-work.md`의 절차(`python3 scripts/publish_dashboard.py`)를 따르고 다른 작업자의 변경이나 충돌을 임의로 덮어쓰지 않는다.
- 대규모 API 수집(`scripts/molit_trades.py` 등)은 요청 제한을 공유하므로 다른 도구와 동시에 실행하지 않는다.
- 인증 키·서비스 계정 JSON·API 응답 원본(`secrets/`, `cache/`)은 커밋하거나 출력하지 않는다.
- GitHub에서 이슈를 할당받아 동작하는 Copilot 코딩 에이전트는 `copilot/*` 원격 브랜치와 PR로 작업한다. 이 경우 로컬 worktree 규칙 대신 PR 설명에 목표·변경·검증·남은 작업을 기록하고, 통합은 사용자 검토 후 진행한다.
