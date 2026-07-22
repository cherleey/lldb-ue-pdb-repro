# realbed_h17b_run.ps1 -- H17-b orchestrator: Niagara-open attach wedge repro + H9 instrumentation suite.
# probe (realbed_h17b_probe.py) reproduces attach+Niagara wedge, writes wedge marker + holds; this orchestrator
# samples (continuous) UE CPU%/threads/WaitReason CSV + (on wedge detect) cdb -pv lldb-dap all-thread stacks x2
#   + editor WaitReason detail. For comparison vs H9 pattern (debug loop NtWaitForDebugEvent idle / Suspended0 / self-Wait).
# cycle6 worker ade4-h2. lead pane-29fvqb8-4. reuse realbed_h9_cdb_cmds.txt (.time / !runaway / ~*kn 80 / qd).
# ASCII-only (PS 5.1 reads BOM-less .ps1 as ANSI -- avoid multibyte parse break).
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$CDB = "C:\Users\user\ade-poc\debuggers\Windows Kits\10\Debuggers\x64\cdb.exe"
$CMDF = "$ADE\realbed_h9_cdb_cmds.txt"
$WEDGE = "$ADE\realbed_h17b_wedge.flag"
$TAG = "realbed_h17b"
$env:_NT_SYMBOL_PATH = ""
$env:ADE_LLDB_DAP = "D:\llvm-rnd\build\bin\lldb-dap.exe"

$py = (Get-Command py -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python).Source }

$csv = "$ADE\${TAG}_cputhread.csv"
$wrcsv = "$ADE\${TAG}_waitreason.csv"
"t_s,ue_cpu_pct,ue_threads,ue_wait,ue_run,ue_rss_gb,lldb_rss_gb,lldb_pid" | Out-File -FilePath $csv -Encoding utf8
"t_s,thread_state,wait_reason,count" | Out-File -FilePath $wrcsv -Encoding utf8
if (Test-Path $WEDGE) { Remove-Item $WEDGE -Force }
Write-Output "H17-b start $(Get-Date -Format o). py=$py cdb=$CDB"

$p = Start-Process -PassThru -NoNewWindow -FilePath $py -ArgumentList "$ADE\realbed_h17b_probe.py" `
  -RedirectStandardOutput "$ADE\${TAG}_stdout.txt" -RedirectStandardError "$ADE\${TAG}_pyerr.txt"
$t0 = Get-Date; $prevCpu = $null; $prevT = $t0; $ncpu = (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors
$snapDone = 0; $SNAP_TARGET = 2; $nextSnapAt = 0

function Take-Snapshot($sN, $el, $ld) {
  $snapFile = "$ADE\${TAG}_cdb_s${sN}_t${el}.txt"
  $wrFile = "$ADE\${TAG}_uewait_s${sN}_t${el}.txt"
  Write-Output "  [snap $sN] t=${el}s lldb_pid=$($ld.Id) -> cdb -pv non-invasive + UE WaitReason"
  $ue2 = Get-Process -Name UnrealEditor -ErrorAction SilentlyContinue | Select-Object -First 1
  "=== t=${el}s UnrealEditor WaitReason (snap $sN) ===" | Out-File -FilePath $wrFile -Encoding utf8
  if ($ue2) {
    "total_threads=$($ue2.Threads.Count)" | Add-Content $wrFile
    "cpu_total_s=$([math]::Round($ue2.CPU,2))" | Add-Content $wrFile
    "--- ThreadState=Wait WaitReason breakdown ---" | Add-Content $wrFile
    ($ue2.Threads | Where-Object { $_.ThreadState -eq 'Wait' } | Group-Object { $_.WaitReason } | Select-Object Name, Count | Sort-Object Count -Descending | Format-Table -AutoSize | Out-String) | Add-Content $wrFile
    "--- ThreadState not Wait ---" | Add-Content $wrFile
    ($ue2.Threads | Where-Object { $_.ThreadState -ne 'Wait' } | Group-Object { $_.ThreadState } | Select-Object Name, Count | Format-Table -AutoSize | Out-String) | Add-Content $wrFile
    "Suspended=$(($ue2.Threads | Where-Object { $_.WaitReason -eq 'Suspended' }).Count)" | Add-Content $wrFile
  } else { "UnrealEditor process not found" | Add-Content $wrFile }
  $cp = Start-Process -FilePath $CDB -ArgumentList @('-pv', '-p', "$($ld.Id)", '-cf', $CMDF) -NoNewWindow -PassThru `
          -RedirectStandardOutput $snapFile -RedirectStandardError "${snapFile}.err"
  if (-not $cp.WaitForExit(90000)) { try { $cp.Kill() } catch {}; "CDB_TIMEOUT_KILLED" | Add-Content $snapFile }
  Write-Output "  [snap $sN] cdb exit=$($cp.ExitCode) -> $snapFile"
}

while (-not $p.HasExited) {
  Start-Sleep -Seconds 3
  $now = Get-Date; $el = [math]::Round(($now - $t0).TotalSeconds, 0)
  $ue = Get-Process -Name UnrealEditor -ErrorAction SilentlyContinue | Select-Object -First 1
  $ld = Get-Process -Name lldb-dap -ErrorAction SilentlyContinue | Select-Object -First 1
  $cpupct = -1; $nT = 0; $nWait = 0; $nRun = 0; $rss = 0
  if ($ue) {
    $cpuNow = $ue.CPU; $dt = ($now - $prevT).TotalSeconds
    if ($null -ne $prevCpu -and $dt -gt 0) { $cpupct = [math]::Round((($cpuNow - $prevCpu) / $dt / $ncpu) * 100, 1) }
    $prevCpu = $cpuNow; $prevT = $now
    $th = $ue.Threads; $nT = $th.Count
    $nWait = ($th | Where-Object { $_.ThreadState -eq 'Wait' }).Count
    $nRun = ($th | Where-Object { $_.ThreadState -eq 'Running' }).Count
    $rss = [math]::Round($ue.WorkingSet64 / 1GB, 2)
    try {
      $th | Where-Object { $_.ThreadState -eq 'Wait' } | Group-Object { $_.WaitReason } | ForEach-Object {
        "$el,Wait,$($_.Name),$($_.Count)" | Add-Content -Path $wrcsv
      }
      $th | Where-Object { $_.ThreadState -ne 'Wait' } | Group-Object { $_.ThreadState } | ForEach-Object {
        "$el,$($_.Name),-,$($_.Count)" | Add-Content -Path $wrcsv
      }
    } catch {}
  }
  $ldrss = 0; $ldpid = 0; if ($ld) { $ldrss = [math]::Round($ld.WorkingSet64 / 1GB, 2); $ldpid = $ld.Id }
  "$el,$cpupct,$nT,$nWait,$nRun,$rss,$ldrss,$ldpid" | Add-Content -Path $csv

  if ((Test-Path $WEDGE) -and $ld -and $snapDone -lt $SNAP_TARGET) {
    if ($snapDone -eq 0) {
      Write-Output "  [WEDGE detected] t=${el}s -> snap 1 now + snap 2 ~25s later"
      Take-Snapshot 1 $el $ld
      $snapDone = 1; $nextSnapAt = $el + 25
    } elseif ($snapDone -eq 1 -and $el -ge $nextSnapAt) {
      Take-Snapshot 2 $el $ld
      $snapDone = 2
    }
  }
}
Write-Output "H17-b done $(Get-Date -Format o). probe exit=$($p.ExitCode) snaps_taken=$snapDone"
Get-Content "$ADE\${TAG}_stdout.txt" -ErrorAction SilentlyContinue
