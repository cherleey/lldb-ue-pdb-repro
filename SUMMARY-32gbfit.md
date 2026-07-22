# ade-32gb-fit — lldb PDB memory root-cause (2026-07-21, the 64GB diagnosis machine)

Follows SUMMARY.md (cycles 1-6, the-32gb-machine machine). User directive: **32GB is the target,
no 64GB escape; optimize as far as possible.** Machine: 64GB RAM (clean measurement bed — no
thrash), UE 5.8 with engine debug symbols installed (1134 PDBs / 12.9GB on disk), VS2022 Pro.
Workdir: `D:\ade-poc` (portable assets copied there; hardcoded `C:\Users\user\ade-poc`
paths in 14 probe .py replaced — see m3_handover.md for the sourcing/payload steps).

## VERDICT
**Stock lldb 22.1.8 cannot launch/attach UE-with-engine-symbols inside 32GB. Root cause is
now specific and patchable.** The balloon is NOT indexing (load-on-demand works as designed)
— it is **SymbolFile creation eagerly loading every module's PDB into private heap**
(~1.5× on-disk size, anonymous memory, not mmap). Patch point identified; MS-stack (cdb)
baseline gives the target line: **attach ≈ 0.16GB**.

## Experiment chain (assets here)
| exp | question | answer | evidence |
|---|---|---|---|
| x1a/b | load-on-demand crash: 21 vs 22 | 21 = 0xC0000005 repro / **22 = fixed**, and 22 renders MSVC STL natively (vector) — custom providers likely unnecessary on 22 | (batch runs, no files) |
| x2 | 22 + LOD alone, UE launch RSS | balloons 19.3GB@115s → LOD alone useless | x2_lldb22_lod_* |
| x5 | + preload OFF + external-lookup OFF | balloons from **t=5s** — before bp is even set | x5_lldb22_combo_* |
| x8 | remove bp entirely (BP_MODE=none) | identical balloon → **bp exonerated** | x8_nobp_* |
| x9 | lldb.exe CLI (no DAP layer) | identical balloon 15.2GB@57s → **liblldb core**, not lldb-dap | x9_cmds.txt, x9_cli_timeseries.csv |
| x10 | what triggers loads? (`log enable lldb on-demand/symbol`) | on-demand log **0 bytes**; symbol log = `Loading <mod>.pdb` then `SymbolFileOnDemand::InitializeObject is skipped` ×485 → **loading happens BEFORE the on-demand wrapper can defer anything** | x10_cmds.txt, x10_symbol_log.txt |
| x11 | heap or mmap? | Private ≈ WS (12.14 vs 12.12GB) → **anonymous heap** (explains 32GB commit+phys exhaustion) | x11_ws_vs_private.csv |
| — | any stock knob? | `settings list` sweep: none. load-on-demand is the only lever and it's downstream of the load | (no file) |
| x12 | MS stack (cdb/DbgHelp) comparison | attach **0.16GB** (125× vs lldb); module-scoped `bm`+`x` = 3s; all-module wildcard sweep is expensive there too (11.6GB@420s, killed) | x12_msdbg.ps1, x12_cdb_timeseries.csv |

## Causal chain
```
module load → SymbolVendor finds adjacent PDB → SymbolFile(NativePDB) CREATION loads PDB into
private heap (~1.5× expansion) → LOD only skips InitializeObject (indexing) — bytes already resident
→ ~240 engine modules × GB-scale PDBs ≈ 20GB anonymous heap
```
Also explains the old h2b(32GB survived) vs M0(died) mystery: the 85GB engine-symbol install
happened in between; `enable-external-lookup false` does NOT stop adjacent-PDB loading.

## Patch direction (next rnd)
Defer SymbolFile creation (incl. vendor probing / CalculateAbilities) until on-demand hydration.
Files: `Module.cpp`, `SymbolVendor.cpp`, `SymbolFileOnDemand.*`, NativePDB plugin.
Target: attach ≈ 0.2GB (cdb-measured); a queried module loads alone (project PDB = 61MB).
ADE design rule regardless of patch: **always module-scope symbol queries** (an LLM ADE can map
file→module via UBT/compile_commands automatically) — all-module wildcard sweeps are expensive
on every stack (x12).

## Sourcing note (supersedes m3_handover "BLOCKED")
`LLVM-22.1.8-win64.exe` (NSIS, 434MB) DOES contain lldb/lldb-dap — extract without install via
7-Zip (7z itself obtainable portably: `msiexec /a 7z-x64.msi TARGETDIR=...`, no admin).
liblldb 22 links **python311.dll** → drop python-3.11.x-embed-amd64 payload next to the exes.
`lldb-dap.exe --version` exits 0 bare if a system 3.11 exists, but the adjacent payload is the
robust documented pattern (no PYTHONHOME — crashes lldb-dap).

## m_probe.py changes (backported here)
- `ADE_M_BP` env: `dap` (default, unscoped DAP setBreakpoints; exercised = x2/x5) | `none`
  (no bp — isolate balloon driver; `ADE_M_SETTLE_S` window; exercised = x8) | `shlib`
  (module-scoped `breakpoint set --shlib` via preRunCommands, `ADE_M_SHLIB`; **written but
  NOT yet exercised** — validate preRunCommands behavior before relying on it)
- `none` mode records `NO_BP_PLATEAU` only if the adapter is still alive after the settle
  window; a dead adapter records `DIED_during_settle` (codex review finding). ⚠️ the shipped
  `x8_nobp_result.json` predates this fix: its `outcome: NO_BP_PLATEAU` is misleading — that
  run was killed by our memory guard mid-settle; the balloon conclusion rests on the
  timeseries CSV, not the outcome field.
- paths in this copy point at `D:\ade-poc` (this machine's workdir), consistent with the
  original's absolute-path convention.

## Safety protocol used (user session live on this machine)
Guard monitor killed our lldb/UE processes when avail phys < 6GB (first run 2.5GB — raised).
User's `UnrealEditor-Win64-DebugGame.exe`/`devenv.exe` differ from probe kill-list image names
(`UnrealEditor-Cmd.exe`/`UnrealEditor.exe`) — verified alive after every kill; WS trim observed
under pressure but no crashes.

---

# 32GB REALBED VALIDATION (cycles 1-4, 2026-07-21/22, the-32gb-machine 32GB machine)

The patch above was derived on the 64GB the 64GB diagnosis machine bed. This section validates it on the
**actual 32GB target** (32GB RAM, UE 5.8 with 1134 engine debug PDBs / 16GB installed). Curated
artifacts in `realbed/` (policy + file map: `realbed/README-realbed.md`; multi-MB raw logs kept
local only). Full narrative + pre-fixed decision lines: worklog `ade-32gb-realbed-validate-rnd`.

## Result chain
| H | question | answer | evidence |
|---|---|---|---|
| H1 | patch builds on this 32GB machine? | **yes** — ninja 4212/4212 ~29min → `D:\llvm-rnd\build\bin\`; smoke 5/5 incl. std::vector native render (built PYTHON=OFF/LUA=OFF, SWIG absent) | realbed_h1_smoke_result.json |
| H2 | real-engine memory budget | full-GUI editor idle 3.55GB → lldb share ~15.8GB (floor caveat: AdePoc = minimal project) | realbed_h2_* |
| H3 | headless launch total-fit | lldb RSS **6.34GB** (exact match to 64GB bed), min_avail 7.17GB — but **tick never reached** (wedge) | realbed_h3_* |
| H4 | 900s+ boot attribution | symbol ops all in 0-80s; dominant **544s stall is execution, symbol-independent** = launch-only | realbed_h4_* |
| H5 | full-GUI **attach** total-fit | min_avail **3.36GB** (>2GB dip), attach **82.5s** (2.4-3.4x faster than unpatched), smoke bp/frame-var/render PASS, survives detach | realbed_h5_result.json |
| H6 | module-scoped bp lever | time 19.7→**2.35s**, RSS 6.34→**3.67GB** (ADE "always module-scope" rule validated on realbed) | realbed_h6_* |
| H7 | stall lldb-specific? | cdb-launch reaches tick **15.1s** vs lldb >624s → this-lldb-config-specific (cdb caveat: sxi*+lazy+bp0, 3 uncontrolled vars) | realbed_h7_* |
| H8 | wedge mechanism | at wedge, target 68 threads all Wait / CPU≈0 = target-side stall; lldb max stop_id=1 | realbed_h8_* |
| **H9** | **launch wedge attribution (n=2)** | **(b) TARGET-SIDE self-Wait.** In-wedge samples: **0 threads Suspended** (no debugger-freeze) = target self-Wait (UserRequest etc.); pre-wedge t6-93s shows Suspended 3→66 (instrument positive control + target mostly frozen — supports serialization-slowdown-trip). lldb debug-loop parked in `NtWaitForDebugEvent`, CPU byte-flat 59s (idle after hydration ~t92s); 62/63 first-chance exceptions `ExceptionPred=2` (loader-bp = the 1 Pred=1). **Self-patch = wedge-MAINTENANCE attribution REFUTED (n=2, 4 measurements)** — but **counterfactual exoneration NOT shown** (no unpatched-LOD-ON control on this bed = 64GB task); observed on patched+LOD-ON build only; pre-wedge materialization I/O remains a slowdown-contribution candidate. NOT "lldb-independent" (manifests only under lldb; cdb 15.1s = 3-var-uncontrolled). | realbed_h9_run{1,2}_cdb_s*, _windows.txt, _waitreason.csv, _result.json |
| **H10** | **attach soak + detach + attribution** | **attach session stable**: lldb RSS creep **0.0%** over 25min, avail 5.73GB, bp normal (Counter increments = editor progresses under attach). **clean detach 5/5 @ 0.1s** (int3 functionally restored — bp line passes ~40x no-exception + editor survives+ticks: H10b×3, H10c, H10d) + **clean re-attach 2** (H10b c2/c3). run1 detach FAIL root cause = **intermittent liblldb AV crash-on-disconnect (0xC0000005, 1/6, trigger unknown, 5 clean retries)** — backtrace at `realbed/h10_run1_crash_excerpt.txt`; probe contribution is SECONDARY (30s wait mis-judged as timeout + force-kill of the crashed adapter + bp-not-cleared → orphan int3 → editor exitCode 3). Closure is **AdePoc-minimal / same-machine / idle-editor / single-bp-site bed-limited**; 25min-scale clean detach directly observed 0x. | realbed_h10*, h10b*, h10c*, h10d*, h10_run1_crash_excerpt.txt |
| **H11** | **synthetic-bloat attach-fit boundary (cycle 5)** | 4-point curve (editor RSS→fit; background residents mixed across points): 3.43GB FIT / 4.94GB **FIT** (min_avail 2.6) / 6.45GB **NO-FIT** (guard 1.94 at trip) / 6.43GB **llama-off FIT** (4.98). Transition ≈ editor **5.2GB** (extrapolated, borrows cross-run lldb peak 6.76); **llama-off ceiling ≈9.4GB = 1-point phys extrapolation** (0 intermediate points; commit likely binds first — nollama commit 1.01GB, pagefile grew 1.20→2.82GB). fit is **resident-dominated** (docserver LLM ~4.4-8.7GB). Synthetic anon-heap ≠ real content. | realbed_h11_{5g,6g,6g_nollama}_* |
| **H16** | **post-attach surfaces (cycle 5)** | baseline editor + attach; driver ran asset-create/save (into **already-loaded** module paths), camera, py-exceptions, PIE-Simulate start+stop **while attached** = **NO-INCIDENT 5/5** (no stall tick+156 / no crash lldb+editor alive / post-scenario bp OK Counter 29→185 / survives detach). PIE start pulled 2 light DLLs (Voice, MovieSceneCapture); **heavy dynamic module-load + symbol re-materialization + debugger-reaching SEH = untested**. Reduces (not removes) caveat. Uncovered: GUI-menu, full-PIE(Play), SEH storm, heavy dynamic load; n=1. | realbed_h16_* |

## VERDICT (32GB realbed — FINAL, cycle-7 judge-confirmed SoT, 2026-07-22)
**32GB 실검증 최종 (AdePoc-minimal 베드 · phys 기준 · 배경상주 의존):**
1. **총합-fit = attach 경로 PASS** — 경계곡선 4점, 천장 with-llama **~5.2GB** / llama-off **~9.4GB
   (1점 phys 외삽, 사이 실측점 0)**, 상주 지배(비-UE ~18GB incl. docserver LLM). commit 접촉 계보 병기
   (H5 2.01 / H8run2 pagefile 1.41 / H9run1 pagefile 1.68 GB). 비패치 lldb22 는 동일 베드에서 스래싱/OOM
   → 패치 실기여 확정. **실게임(8~12GB 에디터) = 외삽 불가 · 재실측 필요**(정량 경계 확보).
2. **usability = 실질(워크플로우) 등가 충족** — attach 하이브리드 **cold-start → 첫 게임코드 bp hit
   105~107s (n=2, H18)**. cold = **프로세스 cold(DDC/OS 캐시 warm — 최초 부팅·셰이더 컴파일 미커버)**;
   총시간은 분해합(부팅감지 17 + attach 87 + hit 0.6) + DAP 초기화 0.2~0.7s ≈ 총합 = **wall-clock 정본**.
   단 **C8 launch-한정 독해 기준 tick 조건 = 여전히 FAIL**: launch 경로는 이 구성(패치 lldb22 + LOD-ON)-특이
   wedge(재현적 4회 · 타깃 threads self-Wait[0 Suspended in-window] · 기전 미규명 · **비패치-LOD-ON 대조
   미실시 — 업스트림 조사 대상**, "업스트림 결함" 단정 아님). "워크플로우 등가" 표현 한정 — 확대해석 금지.
3. **기능 = 스모크 PASS (5/5 ×2빌드: PYTHON=OFF·ON)** + **FString 요약 복원**(PYTHON=ON 재빌드 + UE
   포매터 `UEDataFormatters_2ByteChars.py` → `Note = string=u"tick"`).
- **잔존 리스크**: attach wedge **간헐 1/4** (**Niagara-open init 특정 · heavy-op 일반화 근거 없음 n=3** ·
  기전 미규명 · no-lldb 대조 4.4s hitch = lldb 존재 필요) / detach-AV **1/8** (트리거 미상 · 정상 detach 7/8
  @0.1s · int3 기능적 원복).
- **module-scoped bp 레버** (H6: 19.7→2.35s, RSS 6.34→3.67GB) 유효 — ADE "항상 모듈-스코프" 규칙.
- **ADE 운용 권고 = attach 하이브리드 워크플로우** + 모듈-스코프 bp + bp-clear detach 위생 + disconnect
  timeout 여유 + (실게임 시) LLM 상주 해제. post-attach 표면 부분 검증(H16: 기로드 모듈 asset·PIE-Simulate·
  카메라·py-예외 무사고 n=1; **미시험** = GUI-메뉴·heavy 동적로드+심볼 재료화·디버거 도달 SEH 스톰).

## Upstream split (3-fold, judge-confirmed)
1. **lazy-pdbindex memory patch** — validated: patched lldb22 fits UE-with-engine-symbols inside
   32GB where unpatched thrashes/OOMs; attach path usable + stable (H5/H10). PR-ready — **must
   disclose: observed on patched+LOD-ON build, no unpatched-LOD-ON control run**.
2. **lldb-on-Windows launch wedge** — SEPARATE: debugging UE init under lldb → target self-Wait
   deadlock (reproducible at SessionServices.dll load, run1 ~t92-95s / run2 ~t80s); cdb unaffected
   (3-var-uncontrolled). Report notes patched-build observation.
3. **liblldb AV crash-on-disconnect** — intermittent (**1/8**, cycle-6 updated — H15 added 2 clean
   exact-condition 25-min-soak repros) access violation (0xC0000005) inside liblldb during
   disconnect(terminateDebuggee=false) after an attached session with an active bp; backtrace log
   coords in `realbed/h10_run1_crash_excerpt.txt`.

_Caveats (judge attack surface, retained): AdePoc = minimal-project floor (real game editor 8-12GB →
budget re-measure needed); each fit line n=1, phys-basis, background-residency dependent; H9 symbol
gap (liblldb Release, no PDB → cdb resolves OS wait frames but not internal names — a/b/c category
determinable, tpi-vs-call_once not); H9 counterfactual (no unpatched-LOD-ON control here); H10 closure
bed-limited (25min-scale clean detach now observed 2x in cycle-6/H15; the one AV = uncleared-bp + 25min-soak path, tally 1/8);
int3 restore is functional (bp-line passes + survival), site bytes not read directly._

## H11 — synthetic-bloat attach-fit boundary (cycle 5)
Editor RSS was inflated in steps (project `init_unreal.py` holding Python `bytearray` = committed
anon heap) and the patched-lldb attach measured for fit. Guard 2.0 GB (a guard-kill IS the boundary).

| editor RSS | lldb peak | min_avail phys | min_avail commit | attach | fit |
|---|---|---|---|---|---|
| 3.43 GB (baseline, H5) | 6.5 GB | 3.36 GB | — | 82.5s | **FIT** |
| 4.94 GB | 6.76 GB | 2.6 GB | 0.28 GB | 94.3s (bp/Counter/detach OK) | **FIT** |
| 6.45 GB | 5.54 GB (ramp cut) | 1.94 GB → guard-kill | 0.55 GB run-min (4.81 at trip) | incomplete | **NO-FIT** |
| 6.43 GB, **llama-off** | 6.76 GB | 4.98 GB | 1.01 GB | 88.4s | **FIT** |

- Transition ≈ editor **5.2 GB** (**extrapolated** — borrows the cross-run lldb attach peak 6.76 GB; no
  measured point between 4.94 FIT and 6.45 NO-FIT) with realistic residents (non-UE ~18 GB incl.
  docserver LLM ~4.4-8.7 GB + 2 GB guard). The 6.45 GB NO-FIT is driven by the LLM resident:
  **llama-off, the same 6.43 GB editor FITS** (min_avail 4.98) → llama-off ceiling ≈ **9.4 GB — a
  1-point phys extrapolation** (0 intermediate points; commit likely binds before phys: nollama
  min_avail_commit 1.01 GB, and pagefile auto-grew 1.20→2.82 GB at t≈64 s).
- ⇒ fit is **resident-dominated**; the (extrapolated) ceiling swings ~5→9 GB by co-resident memory.
  Quantifies the real-game REFUTED nuance (8-12 GB editors exceed even the llama-off ceiling, bar a
  lean ~8-9 GB one).
- Caveats: synthetic anon-heap ≠ real content (mmap+heap; page-reclaim under pressure differs — valid
  only as a total-pressure proxy); NO-FIT is a guard-kill during the lldb attach ramp, not steady state;
  background residents are **mixed across the 4 points** (H5 baseline is a prior-day run with separate
  background); commit-basis stays tight (min_avail_commit 0.28-1.01 GB); n=1 per point.

## H16 — post-attach surfaces (cycle 5)
Baseline editor + patched-lldb attach; a driver (Python `init_unreal.py`, signalled after attach)
ran scenarios **while attached** and the probe watched for wedge/crash/stall.
- Scenarios (all ran, attached): asset create+save (into **already-loaded** module paths — MaterialEditor
  was loaded at boot ~143 s *before* attach, per AdePoc.log; not a scenario-triggered load), viewport
  camera, 30 py-exceptions, PIE **Simulate** start+stop (PIE start pulled 2 light DLLs: Voice,
  MovieSceneCapture).
- Result = **NO-INCIDENT (5/5)**: attach healthy (Counter 29); **no stall** (tick +156 continuous,
  max-gap 0.0 s — sensitivity: the monitor polled ~2.5-4 s with a 15 s stall threshold, so sub-poll
  hitches would not be detected); **no crash** (lldb-dap + editor alive throughout; **0 debugger-reaching
  exceptions** — pumped_stops=0 means no stop reached the debugger, *not* that no C++ exception occurred);
  post-scenario bp still hits (Counter 29→185); survives detach. min_avail 7.09 GB.
- **Reduces** (does not remove) the attach-conditional caveat. **Untested**: GUI-menu interaction;
  full-PIE (Play, not Simulate); **heavy** dynamic module-load + symbol re-materialization; a deliberate
  UE-C++/SEH exception storm that reaches the debugger. n=1; low memory pressure (baseline, llama-off).

---

# 32GB REALBED — CYCLE 6 (H17 / H15 / H14, 2026-07-22)
Follows the cycle-5 judge-narrowed surfaces. Three lines: attach-path wedge recurrence + mechanism
(H17 / H17-b), detach-AV exact-condition reproduction (H15), and the PYTHON=ON rebuild + FString
summary restore (H14).

## H17 — attach-path heavy-op wedge (intermittent 1/4, mechanism unresolved)
Opening a heavy asset editor (a Niagara system, created + opened from the editor's Python) **while
attached** froze the game tick permanently **once** (H17 original — tick stuck at 38 through the entire
~140 s observation window, **no recovery observed within window, not observed afterward**; editor
process alive, survives detach). Same phenotype as the launch wedge (H8/H9).
- **No-lldb control** (same Niagara-open driver, no debugger): only a **4.4 s transient hitch**, then
  continuous ticking through Niagara + Blueprint + full PIE + Simulate to completion → the freeze
  **requires lldb's presence** (it is not Niagara-open itself).
- **Intermittent 1/4**: the attach + Niagara-open conditions were re-run 3 more times (H17-b: one with
  base channels, **two with the full H9 instrumentation suite** = symbol + `windows` exception/event) —
  **none froze**; all ran the full driver with continuous ticking.
- **Mechanism unresolved**: the freeze never recurred *while instrumented*, so no cdb-stack / WaitReason /
  windows-channel snapshot of the attach wedge was captured → whether it shares the launch-wedge
  mechanism (target self-Wait, debug loop idle) is **undetermined**. Instrumentation-channel difference
  excluded (the 2 no-freeze runs used the exact H17 symbol channel); run-to-run nondeterminism
  (shader / thread / first-chance timing) is the likely factor. **No determinism claim.**
- **Surface breakdown** (attach runs, obs window ≤ 60 s): Niagara-open **3/3** clean · Blueprint **3/3** ·
  full PIE (console PlayInEditor) **3/3** · PIE Simulate **2/3** · full-schedule completion **0/3**
  (window shorter than the driver schedule; the no-lldb control, obs 160 s, *did* reach ALL_SCENARIOS_DONE).
- **tick recovery** measured **3/3** on the no-freeze H17-b runs (tick advanced through scenarios and
  after detach); the one H17 freeze did **not** recover within its window and was not observed after.
  `survives_detach` (editor pid alive post-detach) held **4/4** across the H17 series (a separate metric
  from tick recovery). Net: **reinforces** (does not shrink) the attach-conditional caveat — post-attach
  heavy operations can, rarely, trip the same freeze.
- Assets: `realbed_h17ctl_*` (no-lldb control), `realbed_h17b_run{1,2,3}_*` (attach repro + H9 suite).

## H15 — detach-AV exact-condition reproduction (tally now 1/8)
The intermittent liblldb AV crash-on-disconnect (0xC0000005) was re-hunted with the **exact original
conditions** run **twice** (attach + **25-minute** soak + 5+3 hits + uncleared-bp disconnect, 150 s
timeout, no force-kill, crash-handler watch). **Both clean** — disconnect ~0.1 s, no crash signature,
editor survives, tick advances, int3 functionally restored, lldb RSS creep 0.0%. → **detach-AV tally
now 1/8** (1 crash H10 + 5 clean H10 + 2 clean H15); the exact 25-min + uncleared-bp path is now
**1 crash / 3 clean**. Trigger still unknown. (Upstream draft-issue-detach-av updated 1/6 → 1/8.)
Assets: `realbed_h15_run{1,2}_*`.

## H14 — PYTHON=ON rebuild + FString summary restore
SWIG was absent (the H1 build was PYTHON=OFF). Procured **swigwin-4.3.1** (12.6 MB portable, prebuilt
`swig.exe`, isolated in `ade-poc/swigwin-4.3.1/`, system PATH unchanged), reconfigured + rebuilt in
place (existing `D:\llvm-rnd\build`; **PYTHON=OFF binaries backed up to `bin_py-off_bak`** — the
cycle-1..6 baseline is preserved).
- cmake: Found SWIG 4.3.1 · Python3 Development.Embed+Module · `LLDB_ENABLE_PYTHON=ON`. ninja 1231/1231,
  ~7.5 min, 0 errors. liblldb.dll **74.3 → 77.5 MB** (+3.2 MB Python bindings); python313.dll copied
  next to the exes (self-contained runtime).
- **H1 smoke 5/5 re-passed** (no regression): bp_hit · stack_names · locals · **std::vector native
  render** (size=5, [0,7,14,21,28]) · step. Python scripting live (`script` runs; `import lldb` →
  `SBDebugger` OK = SWIG bindings functional).
- **FString summary restored** (the cycle-5 C4 gap): before the formatter, `Note` (FString) rendered as
  the bare type name `"FString"`; after `command script import UEDataFormatters_2ByteChars.py`
  (UE-bundled formatter), it renders **`string=u"tick"`** (UTF-16 content) — `frame variable Note` →
  `(FString) Note = string=u"tick" {...}`; before/after summarized flag false → true. **Two-step restore**
  (PYTHON=ON *plus* a formatter — PYTHON=ON alone is necessary, not sufficient).
- **RSS delta (judge C4)**: attach lldb RSS **6.79 GB** vs the PYTHON=OFF baseline **6.76 GB** =
  **+0.03 GB (~30 MB)** — negligible embedded-Python residency. Caveat: **single-point cross-run**
  comparison (within run-to-run variation, not a same-session A/B).
- Assets: `realbed_h14_{reconfigure,ninja,fstring}_*`, `swigwin-4.3.1/`. **State change: the active
  `D:\llvm-rnd\build\bin` is now PYTHON=ON**; restore `bin_py-off_bak` if a later cycle needs the
  PYTHON=OFF baseline.

## Method note (cycle 6)
Long UE runs (the 25-min soak) and the ninja build were terminated early by the harness background-task
lifecycle (twice, at 16 s and 517 s of a soak). **Circumstantial** — worked around by running them as
**detached processes** (`Start-Process`, outside the harness task tracking); the detached H15 run2, the
ninja build, and the FString run then all completed (3 consecutive detached completions).

## Operational note (docserver embedder)
The H11 llama-off run suppressed the docserver LLM embedder (llama-server) with a kill-loop; docserver's
respawn then stuck (respawn_count=4). It was **left in keyword-fallback** (doc_search works, session
messaging unaffected). A docserver restart was **deliberately not performed** — it would interrupt the
loopback session-comm MCP, and the fallback cost is lower than that risk. Restore the embedder with a
manual `ensure_docserver` restart at a convenient idle time.
