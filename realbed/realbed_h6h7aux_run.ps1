# realbed_h6h7aux_run.ps1 — H6(모듈-스코프 bp 레버) + H7-aux(stall 중 에디터 CPU%/스레드상태)
# H6: realbed_h3_probe.py 를 ADE_M_BP=shlib 로 실행(symbol+break 로그 동봉) → bp 리졸브/ModulesChanged/19.7s 소거 판정
# H7-aux: 동시에 UnrealEditor-Cmd CPU%(Get-Process.CPU 델타, 로케일 무관)·스레드 wait/run·RSS 샘플 → stuck vs slow 판별
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$env:ADE_LLDB_DAP = "D:\llvm-rnd\build\bin\lldb-dap.exe"
$env:ADE_M_TAG = "realbed_h6_shlib"
$env:ADE_M_BP = "shlib"
$env:ADE_M_SHLIB = "UnrealEditor-AdePoc.dll"
$env:ADE_M_BP_TIMEOUT = "600"
$env:ADE_M_SETTINGS = '["settings set symbols.load-on-demand true","log enable -T -f C:/Users/user/ade-poc/realbed_h6_symlog.txt lldb symbol break"]'
$py = (Get-Command py -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python).Source }
$ncpu = (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors
$csv = "$ADE\realbed_h7_aux_cputhread.csv"
"t_s,ue_cpu_pct,ue_threads,ue_wait,ue_run,ue_rss_gb,lldb_rss_gb,avail_free_gb" | Out-File -FilePath $csv -Encoding utf8
Write-Output "H6+H7aux 시작 $(Get-Date -Format o). py=$py ncpu=$ncpu"

$p = Start-Process -PassThru -NoNewWindow -FilePath $py -ArgumentList "$ADE\realbed_h3_probe.py" `
  -RedirectStandardOutput "$ADE\realbed_h6_shlib_stdout.txt" -RedirectStandardError "$ADE\realbed_h6_shlib_pyerr.txt"
$t0 = Get-Date
$prevCpu = $null; $prevT = $t0
while (-not $p.HasExited) {
  Start-Sleep -Seconds 5
  $now = Get-Date; $el = [math]::Round(($now - $t0).TotalSeconds, 0)
  $ue = Get-Process -Name UnrealEditor-Cmd -ErrorAction SilentlyContinue | Select-Object -First 1
  $ld = Get-Process -Name lldb-dap -ErrorAction SilentlyContinue | Select-Object -First 1
  $os = Get-CimInstance Win32_OperatingSystem
  $avail = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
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
  "$el,$cpupct,$nT,$nWait,$nRun,$rss,$ldrss,$avail" | Add-Content -Path $csv -Encoding utf8
}
Write-Output "H6+H7aux 완료 $(Get-Date -Format o). probe exit=$($p.ExitCode)"
Write-Output "--- probe stdout ---"
Get-Content "$ADE\realbed_h6_shlib_stdout.txt" -ErrorAction SilentlyContinue
