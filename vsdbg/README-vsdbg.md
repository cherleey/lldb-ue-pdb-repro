# vsdbg — VS(cppvsdbg/Concord) UE 디버깅 실측 대조 (2026-07-22, 64GB 베드)

카드 `custom-ade-feasibility` 재개순서 #1 잔존부 폐합: **cdb≠cppvsdbg** 라 x12 로 안 닫혔던
"VS 실제 디버거" 축 실측. 하위카드 `vs-cppvsdbg-ue-baseline`, spec `rnd-infra-vs-cppvsdbg-ue-baseline`.
베드: 64GB, UE 5.8 + 엔진 디버그심볼(PDB 1134), 대상 = AdePoc(minimal, tick bp `AdePoc.cpp:55`).

## 결과 요약

| 축 | VS 실물 (devenv/Embedding + DTE, Concord) | 패치 lldb22 (채택 구성) | cdb (x12) |
|---|---|---|---|
| attach 리턴 | **0.5~1.7s** (lazy — IDE 즉시 사용가능) | 82~124s (블로킹) | — |
| attach→tick bp hit | 8.3~17s | (attach 완료 후 즉시) | — |
| 디버거측 peak RSS | **9.6~10.0GB** (devenv 5.5~6.2 + **msvsmon 2.9~3.0**, n=5) | 6.34~6.5GB | 0.16GB |
| detach | 0.1~0.8s 클린, 반환 ~6.5GB 즉시 | 0.1s (AV 1/8 별건) | — |
| launch(부팅 관찰) | **earlyattach: 첫 tick(Counter=1) hit, spawn→hit ~17s, wedge 없음 (n=2)** — 단 attach=spawn+0.7s(완전 launch 아님)·예외 disposition=VS 프로필 상속 | wedge 재현 4회 (tick 900s+ 미도달) | 15.1s (3변수 미통제) |
| locals | Counter/S.Y 정합 · FString={...}(natvis 미로드) | FString 요약 복원(H14) | — |

## 판정 (판도 변화 2건)

1. **"MS 스택 = 가볍다(0.16GB)" 는 cdb 한정** — VS 실물 attach 는 **패치 lldb22 보다 무겁다**
   (9.6~9.9 vs 6.3~6.5GB). 32GB 논거 역전 재료: 채택 구성(패치 lldb)이 VS 실사용보다 메모리 유리.
   단 VS 는 lazy attach 라 UX(응답성) 축은 VS 우위 — bp bind/심볼 로드가 백그라운드.
2. **launch wedge = lldb-구성-특이 판정 보강** (등가 주장 아님 — codex 리뷰 반영): VS 는 소스 bp
   1개를 정렬한 조건에서 부팅 초기(spawn+0.7s)부터 attach 하여 관찰해도 첫 tick 에 hit. 단 ①attach
   가 spawn+0.7~1.2s 라 최초 로더 구간은 디버거 밖 ②예외 disposition = 이 머신 VS 사용자 프로필
   상속(명시 통제 아님) → **lldb launch 와 완전 등가 아니며 cdb 의 "3변수 미통제" 중 bp 축만 해소**.
   확정 가능한 것: "이 VS 프로필에서 조기 attach 시 wedge 미발생 (n=2)". 참고 대조로서 업스트림
   launch-wedge 이슈에 인용 가치(표현 주의).

부수 확정: **cppvsdbg 헤드리스 재사용 = 불가** — vsdbg.exe 는 attach 직후 역방향 `handshake`
암호 챌린지를 보내고(서명자 = VS Code/VS 만) 미응답 시 전 명령 `0x89720009` 거부(vs1_dap_log.txt).
서명 리버싱 = 라이선스 우회라 불수행. → Tier B ADE 디버거 선택지에서 cppvsdbg 최종 제외,
lldb 경로 정당성 보강.

## 캐비앳 (정직 고지)
- devenv 는 **/Embedding**(UI 미로드) — 풀 IDE 는 idle/총량 +α. RSS = **프로세스 트리 합산**
  (ServiceHub 무리 포함 — 단 top5 breakdown 으로 디버거 주체 = devenv+msvsmon 확인).
- **결과-하네스 계보 (codex 리뷰 반영)**: 커밋된 하네스 = 리뷰 반영 경화판. `postboot_run1/2`
  결과는 **UE-선행 순서**의 초기 하네스 산출(run1 CSV 엔 top5 컬럼도 없음) — earlyattach 지원을
  위해 이후 devenv-선행 순서로 재구성됨. 스폰 순서는 idle 기준점 노이즈에만 영향, attach delta
  측정엔 무영향 판단. `earlyattach_run1/2` = teardown 경화 직전/직후 판이나 측정 로직 동일.
  frame_vars PASS 판정 강화(IsValidValue 기반)는 결과 4건 생성 이후 — 4건 모두 valid=True 라 소급 무영향.
- peak 은 **break 정지 20s settle 창 끝**에서 관측 — 관측창 내 증가 미포화 가능(≥ 표기 수치).
  lldb 수치도 attach+bp 프로파일이라 대응 조건.
- AdePoc = minimal floor. 실게임 에디터에선 양쪽 다 재실측 필요.
- earlyattach 의 attach 시점 = spawn+0.7s (모듈 로드 폭풍 전) — lldb launch(프로세스 생성부터)와
  완전 동일 아님. "init 전과정 관찰" 게이트로서는 등가.

## 파일
- `vs1_probe.py` + `vs1_dap_log.txt` — cppvsdbg 헤드리스 시도 + handshake 차단 증거
- `vs2_devenv_probe.ps1`(-Mode postboot|earlyattach) + `vs2_sampler.ps1` — devenv DTE 하네스
  (ROT pid-매칭 DTE·트리 RSS 샘플러·top5 breakdown — 사용자 라이브 devenv 와 격리)
- `vs2_postboot_run{1,2,3}_*` — attach 실측 n=3 (run2 = 1차 경화 후 클린런, **run3 = 커밋된 최종
  경화판 하네스의 산출** = 계보 완결 검증런; RPC-사망 오염런은 제외)
- `vs2_earlyattach_run{1,2}_*` — launch-wedge 등가 게이트 n=2

## 하네스 함정 (재현자 주의)
- DTE COM 반환 객체를 파이프라인에 흘리지 말 것 — format-default 의 속성 열거가 busy IDE 에서
  `RPC_E_CALL_REJECTED` 로 터짐 (`$null =` 로 버려라). Retry 래퍼 필수.
- PS5.1 + `$ErrorActionPreference='Stop'` 에서 native taskkill 의 stderr 리다이렉트 = 종료 에러로
  승격 → teardown 미완주(UE 잔존). `cmd /c "taskkill ... >nul 2>&1"` + EAP 완화로 우회.
- `Process2.Attach2('Native')` 는 PS late-binding 불가 — `Attach()` 자동 엔진 선택 사용.
- UE 부팅 감지 = `Saved/Logs/AdePoc.log` tick (stdout 은 UBT trace 만). 스폰 전 로그 삭제,
  삭제 실패 = 잔존 UE 신호로 abort.
