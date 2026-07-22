# realbed_h10_run.ps1 — H10: attach 소크 + detach 반복 ×3 (n=1→폐합 승격 조건)
# 풀 GUI 에디터 1회 launch → 동일 pid attach/soak/detach ×3. 판정선: detach 3/3·크리프<10%·avail>2GB·bp 전수정상.
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$env:ADE_LLDB_DAP   = "D:\llvm-rnd\build\bin\lldb-dap.exe"
$env:ADE_M_CYCLES   = "3"
$env:ADE_M_BP_HITS  = "5"
$env:ADE_M_SOAK_S_C1    = "1500"   # cycle1 = 25분 소크 (크리프 측정)
$env:ADE_M_SOAK_S_OTHER = "120"    # cycle2·3 = 2분
$env:ADE_M_GUARD_GB = "2.0"        # 판정선 정렬
$env:ADE_M_ATTACH_TIMEOUT = "450"
$env:ADE_M_TICK_DEADLINE  = "480"
$py = (Get-Command py -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python).Source }
Write-Output "H10 시작 $(Get-Date -Format o). py=$py"
& $py "$ADE\realbed_h10_probe.py"
Write-Output "H10 완료 $(Get-Date -Format o). exit=$LASTEXITCODE"
