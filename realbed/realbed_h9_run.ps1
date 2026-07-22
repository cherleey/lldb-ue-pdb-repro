# realbed_h9_run.ps1 — H9: launch wedge 귀책분리 (자기-패치 lazy-hydration vs lldb ProcessWindows vs 타깃측)
# 사이클4 워커 ade4. realbed_h3_probe.py(dap+LOD ON)로 wedge 재현 + wedge 창 3계측:
#  ① cdb -pv non-invasive attach → lldb-dap 전스레드 스택(~*kn) + !runaway (디버그루프 스레드 위치)
#  ② 에디터 스레드 WaitReason 분해 (DebugSuspended=lldb정지 vs self-Wait=타깃측)
#  ③ lldb 'windows' 로그 채널 (event/exception — judge 지적 누락채널) + 기존 lldb 채널
# 샘플 t≈58/100/160s = lldb 활성기(RSS 성장) + 유휴기(평탄) 양 국면. n≥2 재현은 RUN 파라미터로 2회 호출.
param([string]$RUN = "run1")
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$CDB = "C:\Users\user\ade-poc\debuggers\Windows Kits\10\Debuggers\x64\cdb.exe"
$CMDF = "$ADE\realbed_h9_cdb_cmds.txt"
$env:_NT_SYMBOL_PATH = ""   # export-only 심볼 (kernel32/ntdll wait 프레임 해상, 네트워크 심볼서버 deferral 회피; liblldb PDB 부재는 별개)
$TAG = "realbed_h9_$RUN"
$SNAPS = @(58, 100, 160)   # cdb 스냅샷 시각(초)

$env:ADE_LLDB_DAP = "D:\llvm-rnd\build\bin\lldb-dap.exe"
$env:ADE_M_TAG = "${TAG}_probe"
$env:ADE_M_BP = "dap"
$env:ADE_M_BP_TIMEOUT = "360"     # wedge 창 넉넉히 (마지막 샘플 t160 후 여유)
$env:ADE_M_GUARD_GB = "2.0"       # 판정선 정렬
$lldblogFwd = "C:/Users/user/ade-poc/${TAG}_lldb.txt"
$winlogFwd  = "C:/Users/user/ade-poc/${TAG}_windows.txt"
$env:ADE_M_SETTINGS = '["settings set symbols.load-on-demand true","log enable -T -f ' + $lldblogFwd + ' lldb process state thread event","log enable -T -f ' + $winlogFwd + ' windows event exception process thread break"]'

$py = (Get-Command py -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python).Source }

$csv = "$ADE\${TAG}_cputhread.csv"
$wrcsv = "$ADE\${TAG}_waitreason.csv"
"t_s,ue_cpu_pct,ue_threads,ue_wait,ue_run,ue_rss_gb,lldb_rss_gb,lldb_pid" | Out-File -FilePath $csv -Encoding utf8
"t_s,thread_state,wait_reason,count" | Out-File -FilePath $wrcsv -Encoding utf8
Write-Output "H9 $RUN 시작 $(Get-Date -Format o). py=$py cdb=$CDB snaps=$($SNAPS -join ',')"

$p = Start-Process -PassThru -NoNewWindow -FilePath $py -ArgumentList "$ADE\realbed_h3_probe.py" `
  -RedirectStandardOutput "$ADE\${TAG}_stdout.txt" -RedirectStandardError "$ADE\${TAG}_pyerr.txt"
$t0 = Get-Date; $prevCpu = $null; $prevT = $t0; $ncpu = (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors
$snapIdx = 0

while (-not $p.HasExited) {
  Start-Sleep -Seconds 3
  $now = Get-Date; $el = [math]::Round(($now - $t0).TotalSeconds, 0)
  $ue = Get-Process -Name UnrealEditor-Cmd -ErrorAction SilentlyContinue | Select-Object -First 1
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
    # WaitReason 분해 (long format, 매 루프)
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

  # ── cdb 스냅샷 트리거 ──
  if ($ld -and $snapIdx -lt $SNAPS.Count -and $el -ge $SNAPS[$snapIdx]) {
    $sN = $snapIdx + 1
    $snapFile = "$ADE\${TAG}_cdb_s${sN}_t${el}.txt"
    $wrFile   = "$ADE\${TAG}_uewait_s${sN}_t${el}.txt"
    Write-Output "  [snap $sN] t=${el}s lldb_pid=$($ld.Id) lldb_rss=${ldrss}GB → cdb non-invasive + UE WaitReason"
    # (2a) 에디터 WaitReason 상세 (cdb 직전 순간)
    $ue2 = Get-Process -Name UnrealEditor-Cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    "=== t=${el}s UE-Cmd WaitReason (snap $sN) ===" | Out-File -FilePath $wrFile -Encoding utf8
    if ($ue2) {
      "총 스레드=$($ue2.Threads.Count)" | Add-Content $wrFile
      "--- ThreadState=Wait: WaitReason 분해 ---" | Add-Content $wrFile
      ($ue2.Threads | Where-Object { $_.ThreadState -eq 'Wait' } | Group-Object { $_.WaitReason } | Select-Object Name, Count | Sort-Object Count -Descending | Format-Table -AutoSize | Out-String) | Add-Content $wrFile
      "--- ThreadState != Wait ---" | Add-Content $wrFile
      ($ue2.Threads | Where-Object { $_.ThreadState -ne 'Wait' } | Group-Object { $_.ThreadState } | Select-Object Name, Count | Format-Table -AutoSize | Out-String) | Add-Content $wrFile
    } else { "UE-Cmd 프로세스 없음" | Add-Content $wrFile }
    # (1) cdb non-invasive attach → lldb-dap 전스레드 스택
    $cp = Start-Process -FilePath $CDB -ArgumentList @('-pv','-p',"$($ld.Id)",'-cf',$CMDF) -NoNewWindow -PassThru `
            -RedirectStandardOutput $snapFile -RedirectStandardError "${snapFile}.err"
    if (-not $cp.WaitForExit(90000)) { try { $cp.Kill() } catch {}; "CDB_TIMEOUT_KILLED" | Add-Content $snapFile }
    Write-Output "  [snap $sN] cdb exit=$($cp.ExitCode) → $snapFile"
    $snapIdx++
  }
}
Write-Output "H9 $RUN 완료 $(Get-Date -Format o). probe exit=$($p.ExitCode) snaps_taken=$snapIdx"
Get-Content "$ADE\${TAG}_stdout.txt" -ErrorAction SilentlyContinue
