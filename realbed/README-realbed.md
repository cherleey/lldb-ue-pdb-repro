# realbed — 32GB 실검증 (lazy-pdbindex 패치, cycles 1~4)

the 64GB diagnosis machine(64GB) 측정대에서 도출한 `lldb22-lazy-pdbindex.patch` 를 **실제 32GB 타깃 머신**
(the-32gb-machine, UE 5.8 엔진 디버그심볼 1134 PDB / 16GB 설치)에서 검증한 산출물.
카드 `ade-32gb-realbed-validate`, worklog `ade-32gb-realbed-validate-rnd`.

## 큐레이션 정책 (2026-07-22)
판정 근거 + 재현 하네스만 커밋. **대용량 raw 로그(~26MB)는 제외** — 판정은 result.json /
cdb 스택 / 타임라인 CSV / windows(exception) 로그에 담겨 있고, raw 로그(lldb process/state/thread/event
채널, DAP 트래픽, 심볼로그)는 포렌식용 원본으로 `C:\Users\user\ade-poc\realbed_*` 에 로컬 유지.

**포함**: `*_probe.py`·`*_run.ps1`·`*_cmds.txt`(하네스) / `*_result.json`(판정) /
`realbed_h9_run{1,2}_cdb_s{1,2,3}.txt`(wedge 귀책 스택증거) / `*_uewait_*`·`*_waitreason.csv`·
`*_cputhread.csv`·`*_timeseries.csv`(타임라인) / `realbed_h9_run1_windows.txt`(mechanism = judge 지목 예외채널).
**제외(로컬)**: `*_lldb.txt`·`*_proclog*.txt`·`*_log.txt`(DAP)·중복 `run2_windows.txt`·빈 stderr/stdout.

## 실험 그룹 (cycle → H#)
| 그룹 | 내용 | 핵심 결과 |
|---|---|---|
| h1 | 패치 lldb22 32GB 빌드 + 스모크 | 빌드 성공(`D:\llvm-rnd\build\bin\`), 스모크 5/5(std::vector native) |
| h2 | 실엔진 메모리 예산 | 풀GUI 에디터 3.55GB, lldb 몫 ~15.8GB |
| h3 | 헤드리스 launch 총합-fit | lldb RSS 6.34GB·min_avail 7.17GB / tick 미도달(wedge) |
| h4 | tick 저속 귀책분리 | 544s 실행 stall(심볼 무관) |
| h5 | 풀GUI attach 총합-fit | min_avail 3.36GB·attach 82.5s·스모크 PASS·detach 생존 |
| h6 | 모듈-스코프 bp 레버 | 시간 19.7→2.35s·RSS 6.34→3.67GB |
| h7 | cdb launch 대조 | cdb tick 15.1s (lldb-구성 특이) |
| h8 | wedge 기전 | 타깃 전스레드 정지(데드락), attach 회피 |
| **h9** | **launch wedge 귀책분리 (n=2)** | **(b) 타깃측 wedge / 자기-패치 hydration REFUTED / 패치 면책.** 디버그루프 WaitForDebugEvent 파킹·CPU 0·예외 전부 ExceptionPred=2(정상 continue) |
| **h10** | **attach 소크+detach+귀책** | **소크 크리프 0%(25분)·detach 3/3 생존·bp 32/32.** run1 detach FAIL=probe 아티팩트(H10c/d: disconnect 0.1s·int3 원복). h10b=수정 detach 3/3, h10c=uncleared 짧은, h10d=uncleared run1재현 |

상세 서사·판정선·귀책논거는 worklog `ade-32gb-realbed-validate-rnd` 및 루트 `SUMMARY-32gbfit.md`
"32GB REALBED VALIDATION" 절 참조.
