# realbed_h10b_run.ps1 — H10 재검(detach 시퀀스 수정 검증): attach/soak/detach ×3, 짧은 소크.
# run1(realbed_h10_*)에서 소크 크리프 0%(25분) 확정. run1 detach FAIL = probe 버그(disconnect 전 bp 미제거→orphaned int3).
# 수정: disconnect 전 bp clear + 자유실행 + timeout 90s. 이 run 은 detach 3/3 생존·재attach 재현이 목적. TAG=realbed_h10b (run1 보존).
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$env:ADE_LLDB_DAP   = "D:\llvm-rnd\build\bin\lldb-dap.exe"
$env:ADE_M_TAG      = "realbed_h10b"
$env:ADE_M_CYCLES   = "3"
$env:ADE_M_BP_HITS  = "5"
$env:ADE_M_SOAK_S_C1    = "180"    # 짧은 소크 (detach 검증 목적; 크리프는 run1 25분으로 확정)
$env:ADE_M_SOAK_S_OTHER = "180"
$env:ADE_M_GUARD_GB = "2.0"
$env:ADE_M_ATTACH_TIMEOUT = "450"
$env:ADE_M_TICK_DEADLINE  = "480"
$py = (Get-Command py -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python).Source }
Write-Output "H10b 시작 $(Get-Date -Format o). py=$py"
& $py "$ADE\realbed_h10_probe.py"
Write-Output "H10b 완료 $(Get-Date -Format o). exit=$LASTEXITCODE"
