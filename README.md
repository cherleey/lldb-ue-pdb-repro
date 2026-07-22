# lldb-ue-pdb-repro

Reproduction assets and measurements for three LLVM/lldb-on-Windows reports, produced while
getting lldb to debug an Unreal Engine 5.8 editor (with full engine debug symbols, 1134 PDBs)
inside a 32 GB machine.

| report | draft | key assets |
|---|---|---|
| **[PR] lazy PDB/SymbolFile creation** — `load-on-demand` does not bound memory on Windows: every module's PDB is read into private heap at SymbolFile *creation*, ~20 GB for a UE target; patch defers creation until on-demand hydration (launch RSS 20.3 → 4.0 GB) | `upstream/draft-pr-lazy-pdbindex.md` | `lldb22-lazy-pdbindex.patch`, `PATCH-lldb22-lazy-pdbindex.md`, `SUMMARY-32gbfit.md` (derivation), `realbed/` (32 GB validation) |
| **[issue] UE editor launch wedge** — launching the editor under lldb-dap deadlocks the target during init (all threads self-Wait, no game tick); attach path unaffected | `upstream/draft-issue-launch-wedge.md` | `realbed/realbed_h9_*` (cdb stacks, WaitReason, exception log), `realbed/realbed_h8_*`, `vsdbg/` (VS 2022 early-attach contrast) |
| **[issue] intermittent liblldb AV on disconnect** — 0xC0000005 inside liblldb during `disconnect(terminateDebuggee=false)`, 1/8 detaches; orphaned `int3` then kills the debuggee | `upstream/draft-issue-detach-av.md` | `realbed/h10_run1_crash_excerpt.txt` (backtrace), `realbed/realbed_h10*`, `realbed/realbed_h15_*` (exact-condition clean repros) |

## Layout
- `upstream/` — the three report drafts (the PR/issue bodies).
- `lldb22-lazy-pdbindex.patch` — against llvmorg-22.1.8 (`ca7933e47`); `PATCH-*.md` = patch notes.
- `SUMMARY-32gbfit.md` — full experiment chain: root-cause diagnosis (64 GB bench) + 32 GB
  target validation (fit boundaries, wedge attribution, detach soaks, usability timing).
- `realbed/` — probe harnesses (`*_probe.py`, `*_run.ps1`) + curated evidence (result JSONs,
  RSS timelines, cdb stack snapshots, thread WaitReason/exception channel logs).
  `README-realbed.md` maps experiments to files.
- `vsdbg/` — Visual Studio 2022 (devenv/DTE, Concord) attach measurements on the same target:
  memory/attach-time baseline + early-attach no-wedge contrast. `README-vsdbg.md`.
- `ade_dap.py` — shared DAP-over-stdio client the python probes import.

## Environment
Windows 11 x86_64 · UE 5.8 editor + engine debug symbols · lldb/lldb-dap 22.1.8
(`ca7933e47d3a3451d81e72ac174dcb5aa28b59d1`), patched build unless stated · beds: one 64 GB
machine (diagnosis) and one 32 GB machine (target validation). Paths in probes are absolute
(the original workdirs, user profile anonymized to `user`) — adjust when re-running.

Some narrative documents are partially in Korean; all measurements, tables, harness code and
the three drafts are in English.
