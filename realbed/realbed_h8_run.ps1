# realbed_h8_run.ps1 — H8: lldb suspend/wedge 기전 특정
# realbed_h3_probe.py 를 dap+LOD ON 으로 실행하되 lldb process/state/thread/event 로그 동봉 → suspend 직전 이벤트 특정.
# 동시에 에디터 CPU%/스레드 샘플로 suspend 발생 시각 마킹 (H7-aux 상관).
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$env:ADE_LLDB_DAP = "D:\llvm-rnd\build\bin\lldb-dap.exe"
$env:ADE_M_TAG = "realbed_h8_proclog"
$env:ADE_M_BP = "dap"
$env:ADE_M_BP_TIMEOUT = "250"
$env:ADE_M_GUARD_GB = "2.0"
$env:ADE_M_SETTINGS = '["settings set symbols.load-on-demand true","log enable -T -f C:/Users/user/ade-poc/realbed_h8_proclog.txt lldb process state thread event"]'
$py = (Get-Command py -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python).Source }
$ncpu = (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors
$csv = "$ADE\realbed_h8_cputhread.csv"
"t_s,ue_cpu_pct,ue_threads,ue_wait,ue_run,ue_rss_gb,lldb_rss_gb" | Out-File -FilePath $csv -Encoding utf8
Write-Output "H8 시작 $(Get-Date -Format o). py=$py ncpu=$ncpu"

$p = Start-Process -PassThru -NoNewWindow -FilePath $py -ArgumentList "$ADE\realbed_h3_probe.py" `
  -RedirectStandardOutput "$ADE\realbed_h8_stdout.txt" -RedirectStandardError "$ADE\realbed_h8_pyerr.txt"
$t0 = Get-Date; $prevCpu = $null; $prevT = $t0
while (-not $p.HasExited) {
  Start-Sleep -Seconds 3
  $now = Get-Date; $el = [math]::Round(($now - $t0).TotalSeconds, 0)
  $ue = Get-Process -Name UnrealEditor-Cmd -ErrorAction SilentlyContinue | Select-Object -First 1
  $ld = Get-Process -Name lldb-dap -ErrorAction SilentlyContinue | Select-Object -First 1
  $cpupct = -1; $nT = 0; $nWait = 0; $nRun = 0; $rss = 0
  if ($ue) {
    $cpuNow = $ue.CPU
    $dt = ($now - $prevT).TotalSeconds
    if ($null -ne $prevCpu -and $dt -gt 0) { $cpupct = [math]::Round((($cpuNow - $prevCpu) / $dt / $ncpu) * 100, 1) }
    $prevCpu = $cpuNow; $prevT = $now
    $th = $ue.Threads
    $nT = $th.Count
    $nWait = ($th | Where-Object { $_.ThreadState -eq 'Wait' }).Count
    $nRun = ($th | Where-Object { $_.ThreadState -eq 'Running' }).Count
    $rss = [math]::Round($ue.WorkingSet64 / 1GB, 2)
  }
  $ldrss = 0; if ($ld) { $ldrss = [math]::Round($ld.WorkingSet64 / 1GB, 2) }
  "$el,$cpupct,$nT,$nWait,$nRun,$rss,$ldrss" | Add-Content -Path $csv
}
Write-Output "H8 완료 $(Get-Date -Format o). probe exit=$($p.ExitCode)"
Get-Content "$ADE\realbed_h8_stdout.txt" -ErrorAction SilentlyContinue
