# lldb22-lazy-pdbindex.patch — 32GB fit 달성 패치 (2026-07-21)

lldb 22.1.8 (llvmorg-22.1.8) 대상. 원본 rnd: docserver `rnd-infra-lldb-lazy-symbolfile` / 선행 `rnd-infra-ade-32gb-fit`.
로컬 실험 레포: `D:\llvm-rnd` (shallow clone, 브랜치 `rnd-infra/lldb-lazy-symbolfile`).

## 내용 (2단 패치, NativePDB 한정)
1. **CalculateAbilities 경량화** (`SymbolFileNativePDB.{cpp,h}`): abilities 판별에서 `PdbIndex::create` 제거
   → PDB 매칭(GUID)+DBI 스트림 헤더만 읽는 `IsDbiStripped`. 인덱스는 `GetOrCreateIndex()` 로 지연
   (InitializeObject / AddSymbols / CalculateNumCompileUnits 진입점).
2. **TPI/IPI lazy** (`PdbIndex.{cpp,h}`): `create()` 에서 타입 스트림(TPI/IPI = 대형 PDB 의 최대 스트림)
   로드+해시맵 제거 → `tpi()`/`ipi()` 첫 접근 시 재료화. 실패 시 `report_fatal_error`
   (기존 create 전체 실패와 등가 불변).

## 근본 원인 (실측 사슬)
InstrumentationRuntime 플러그인(ASan/TSan/UBSan/BoundsSafety/MainThreadChecker)이 **모듈 로드마다**
sanitizer 심볼(`__asan_*` 등, `__bounds_safety_soft_trap` 508회 실측)을 검색 → `Module::GetSymtab`
→ NativePDB `AddSymbols`(publics 만 필요) → 그런데 PdbIndex 가 타입 스트림까지 eager 파싱
→ UE 5.8 엔진 심볼(1134 PDB / 12.9GB)에서 lldb RSS ~20GB anonymous heap.

## 실측 (UE 5.8 + 엔진 심볼 설치 머신, 64GB 측정대)
| 구성 | launch RSS | 비고 |
|---|---|---|
| 비패치 (모든 설정 조합) | 20.33GB+ | 32GB 머신 = 스래싱/OOM |
| **패치 + load-on-demand ON** | **4.03GB (no-bp) / 6.34GB (bp 1개)** | **32GB fit ✓** 타입렌더·bp verified ✓ |
| 패치 + LOD OFF | 34GB | InitializeObject→BuildParentMap 이 타입 전량 재료화 — **패치는 LOD ON 전제** |

## codex 리뷰 반영 (854799544)
- GetDebugInfoSize: pre-index 도달 가능(`statistics dump`) → m_pdb_file 직접 사용 (null 크래시 제거)
- CalculateAbilities: DBI/TPI/IPI 스트림 부재 PDB 를 선제 거부 — eager create() 와 플러그인 선택 등가 복원
- tpi()/ipi(): `llvm::call_once` (심볼 파싱 멀티스레드 경쟁 방어)
- 잔여 수용 리스크(문서화): 존재-확인된 스트림의 *손상* 은 lazy 시점 fatal (기존 = 플러그인 거부).
  완전 복구성은 tpi() 참조 반환 인터페이스 개편 필요 — 업스트림 PR 논의 사항

## 잔여 게이트 (후속 rnd)
- **LOD ON × UE launch 부팅 극저속**: bp verified 후에도 tick 도달 900s+ (비패치 h2c=LOD OFF 317s).
  LOD ON×bp×UE 는 비패치에서도 미검증 조합 — 패치 귀책 미확정. 프로파일 필요.
- attach 경로 RSS/기능 실측 (launch 만 실측됨)
- 잔여 ~4GB (publics/globals/symrecords) 추가 지연 여지
- 업스트림 기여: 이슈 미보고 상태 (2026-07-21 검색) — 보고+PR 가치 있음

## 적용법
```
git clone --depth 1 --branch llvmorg-22.1.8 https://github.com/llvm/llvm-project.git
git apply lldb22-lazy-pdbindex.patch
# CP949 로케일: -DCMAKE_C_FLAGS=/utf-8 -DCMAKE_CXX_FLAGS=/utf-8 필수
cmake -G Ninja -S llvm -B build -DCMAKE_BUILD_TYPE=Release -DLLVM_ENABLE_PROJECTS=clang;lldb -DLLVM_TARGETS_TO_BUILD=X86 ...
ninja -C build lldb-dap lldb
```
