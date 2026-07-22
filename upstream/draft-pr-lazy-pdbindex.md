<!-- DRAFT — LLVM pull request. Verify against the live llvm-project PR template / developer policy
     (https://llvm.org/docs/GitHub.html, https://llvm.org/docs/Contributing.html) before submitting.
     LLVM squash-merges: the PR title below becomes the final commit title (<=72 chars), and this
     description becomes the final commit message. SUBMITTED 2026-07-22 as llvm/llvm-project#211178. -->

# [lldb][SymbolFile] Defer PDB/SymbolFile creation until on-demand hydration (Windows/NativePDB)

## Summary
On Windows, `symbols.load-on-demand` does not bound resident memory when adjacent PDBs are present:
every loaded module's PDB is read into private (anonymous) heap at **SymbolFile creation** time, which
happens *before* the on-demand wrapper can defer anything. For a target that loads a few hundred
modules with GB-scale engine PDBs, this balloons to ~20 GB of anonymous heap and makes the session
un-runnable on a 32 GB machine. This patch defers `SymbolFile` creation (including symbol-vendor
probing / `CalculateAbilities`) until a module is actually hydrated on demand.

Patch: `lldb22-lazy-pdbindex.patch` (against llvmorg-22.1.8, rev ca7933e47). Touch points:
`Module.cpp`, `SymbolVendor.cpp`, `SymbolFileOnDemand.*`, and the NativePDB plugin.

## Motivation / root cause
Repro target: Unreal Engine 5.8 editor built with **engine debug symbols installed** (1134 PDBs;
~12.9 GB on disk on the 64 GB diagnosis bed, ~16 GB on the 32 GB target), debugged with lldb on Windows.

Diagnosis (measurements in the linked assets):
- With `load-on-demand true`, memory still balloons to ~19–20 GB. Removing the breakpoint entirely
  (BP_MODE=none) produces the *identical* balloon → breakpoints are exonerated. Running the same
  workload from `lldb.exe` (no lldb-dap) balloons identically → the cost is in **liblldb core**, not
  the DAP layer.
- Enabling `log enable lldb symbol` shows `Loading <module>.pdb` **followed by**
  `SymbolFileOnDemand::InitializeObject is skipped` — i.e. the bytes are read into the heap *before*
  the on-demand wrapper skips indexing. load-on-demand only defers `InitializeObject` (type-stream
  indexing); the PDB is already resident.
- Private bytes ≈ working set (≈12.1 GB vs ≈12.1 GB in one sample) → the balloon is anonymous heap
  (not file-backed mmap), which is what exhausts a 32 GB machine's commit + physical memory.

Causal chain:
```
module load → SymbolVendor finds adjacent PDB → SymbolFile(NativePDB) CREATION reads the PDB into
private heap (~1.5x on-disk expansion) → load-on-demand only skips InitializeObject (indexing) —
bytes already resident → ~240 engine modules x GB-scale PDBs ≈ 20 GB anonymous heap
```

## Results (before / after)
Two beds: a 64 GB "clean" bed and the actual 32 GB target. Numbers are RSS of the lldb process.

| config | unpatched | patched (this PR) |
|---|---|---|
| launch, no breakpoint, LOD on | ~19.3 GB @115s (balloon; measured with a breakpoint set — removing the bp produced an identical balloon, but that run was terminated by a memory guard mid-settle, so no clean no-bp plateau figure exists) | **4.03 GB** |
| launch, breakpoint, LOD on | ~19.78 GB peak → thrash timeout | **6.34 GB** (64 GB and 32 GB beds match exactly) |
| attach (running editor) | 22–25 GB thrash + 1x OOM-kill | ramp 3.8 → **6.5 GB** peak |

On the 32 GB target, unpatched lldb cannot launch or attach this target at all (sustained thrash /
one OOM-kill); patched, the whole session (lldb 6.5 GB + full-GUI editor 3.42 GB + realistic
residents) fits with physical `avail` staying > 2 GB (commit-basis is tighter: available commit
touched ≈2.0 GB in the attach run and pagefile-availability dipped to 1.41/1.68 GB in two launch
runs). For reference, the MS stack (cdb/DbgHelp)
attaches the same target at ~0.16 GB, so there is still headroom above this PR (a queried module can
be hydrated alone; the project PDB is 61 MB) — a natural follow-up. For scale: Visual Studio 2022
itself attaching the same target peaks at ~9.6–10 GB debugger-side (devenv + msvsmon, n=5), so the
patched 6.5 GB is already below the platform-native IDE debugger.

## Test plan
- `ninja check-lldb` (author to run on the submission platform).
- Functional smoke on the patched build (5/5): breakpoint hit, stack frame names, `frame variable`
  locals, single-step, and **native `std::vector` rendering** (size=5, elements correct) — confirming
  the lazy `tpi()` type-materialization path still works.
- Memory: LOD-on UE launch + attach RSS timelines (the tables above).

## Build note / deviation
The validation binaries were initially built with `-DLLDB_ENABLE_PYTHON=OFF -DLLDB_ENABLE_LUA=OFF`
(SWIG was not available on the build host); lldb 22 renders MSVC STL natively, so data-formatter
results do not depend on embedded Python. The build was later reconfigured with
`LLDB_ENABLE_PYTHON=ON` (SWIG 4.3.1) and re-passed the same functional smoke (5/5); the attach-path
RSS difference was negligible (+0.03 GB, single-point cross-run comparison).

## Scope / disclosures (please read before crediting the memory numbers)
- Measurements are **n=1 per configuration**, physical-memory basis, and depend on concurrent
  background residents; the test project (a minimal C++ UE project) is a **floor** — a real game
  editor (8–12 GB) would need the budget re-measured, and fit is not claimed there.
- Separately, when this patched build launches the editor with LOD on, the **target deadlocks during
  init** (all target threads self-Wait, no game tick). That wedge is filed as a **separate issue**
  (llvm/llvm-project#211170) and is **not actively maintained by this patch's lazy hydration at
  wedge time** (the lldb debug loop is idle at wedge time; n=2, 4 independent measurements). Caveats
  carried from that issue: no unpatched-LOD-on control run exists on this bed (unpatched balloons
  before reaching that stage), so this is a *mechanism refutation*, not a counterfactual proof; the
  pre-wedge symbol-materialization I/O is a candidate contributor to the init slowdown; and hydration
  completion (~t92 s) overlaps the wedge onset in time, which this instrumentation did not exclude as
  a factor. The attach path does not hit this wedge and is the recommended workflow — conditionally:
  post-attach dynamic module loads, exception storms (PIE/ensure), and GUI interaction were not
  soak-tested, and an intermittent (1/8) liblldb AV on disconnect after an attached session is
  reported separately (llvm/llvm-project#211171).

Links: `SUMMARY-32gbfit.md` (derivation, 64 GB bed) + `realbed/` (32 GB validation) in the
companion repro repo: https://github.com/cherleey/lldb-ue-pdb-repro

## AI tool use disclosure
Assisted-by: Claude (Anthropic). The diagnosis harnesses, measurements, the patch itself and this
description were produced with substantial AI assistance; the contributor reviewed the code and
validated the measurements, and takes full responsibility for the contribution per the
[LLVM AI Tool Use Policy](https://llvm.org/docs/AIToolPolicy.html).
