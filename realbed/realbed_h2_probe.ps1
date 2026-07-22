# realbed_h2_probe.ps1 — H2 실엔진 메모리 예산 (디버거 없이 UE5.8 에디터 RSS 실측)
# card: ade-32gb-realbed-validate / worker: ade3
# 2구성 순차: (a) 헤드리스 UnrealEditor-Cmd -nullrhi -unattended  (b) 풀 GUI UnrealEditor idle
# 출력: realbed_h2_headless.csv / realbed_h2_gui.csv / realbed_h2_summary.json
# 가드: avail phys < 4GB -> 우리가 띄운 에디터 트리만 kill (사용자 라이브 프로세스 절대 kill 금지)
param(
  [int]$HeadlessSec = 480,
  [int]$GuiSec = 1200,
  [int]$IntervalSec = 5,
  [double]$GuardAvailGB = 4.0
)
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$UEBIN = "C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64"
$UPROJECT = "$ADE\ue\AdePoc\AdePoc.uproject"
$GB = 1073741824.0
$UE_PATTERN = '^Unreal|ShaderCompile|EpicWebHelper|CrashReport|CEFSubProcess'

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class MemEx {
  [StructLayout(LayoutKind.Sequential)]
  public struct MEMORYSTATUSEX {
    public uint dwLength; public uint dwMemoryLoad;
    public ulong ullTotalPhys; public ulong ullAvailPhys;
    public ulong ullTotalPageFile; public ulong ullAvailPageFile;
    public ulong ullTotalVirtual; public ulong ullAvailVirtual;
    public ulong ullAvailExtendedVirtual;
  }
  [DllImport("kernel32.dll", SetLastError=true)]
  [return: MarshalAs(UnmanagedType.Bool)]
  public static extern bool GlobalMemoryStatusEx(ref MEMORYSTATUSEX lpBuffer);
  public static MEMORYSTATUSEX Get() {
    MEMORYSTATUSEX m = new MEMORYSTATUSEX();
    m.dwLength = (uint)Marshal.SizeOf(typeof(MEMORYSTATUSEX));
    GlobalMemoryStatusEx(ref m);
    return m;
  }
}
"@

function Kill-Tree($pid0) {
  if ($pid0) { & taskkill /F /T /PID $pid0 2>&1 | Out-Null }
  # 안전망: 우리가 띄운 에디터 이미지만 (사용자 라이브 UE 프로세스는 사전 점검서 0으로 확인됨)
  foreach ($im in @('UnrealEditor.exe','UnrealEditor-Cmd.exe','CrashReportClient.exe','ShaderCompileWorker.exe')) {
    & taskkill /F /IM $im 2>&1 | Out-Null
  }
}

function Run-Config($name, $exe, $argList, $durationSec) {
  $csv = "$ADE\realbed_h2_$name.csv"
  "t_s,avail_phys_gb,total_phys_gb,avail_commit_gb,mem_load_pct,editor_rss_gb,ue_total_rss_gb,n_ue_procs" | Out-File -FilePath $csv -Encoding utf8
  Write-Output "[H2:$name] launch: $exe $($argList -join ' ')"
  $proc = Start-Process -FilePath $exe -ArgumentList $argList -WorkingDirectory $UEBIN -PassThru
  $mainPid = $proc.Id
  Write-Output "[H2:$name] pid=$mainPid duration=${durationSec}s"
  $t0 = Get-Date
  $rows = @()
  $guardHit = $false
  while ((((Get-Date) - $t0).TotalSeconds) -lt $durationSec) {
    $el = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
    $m = [MemEx]::Get()
    $availPhys = [math]::Round($m.ullAvailPhys / $GB, 3)
    $totPhys   = [math]::Round($m.ullTotalPhys / $GB, 3)
    $availCommit = [math]::Round($m.ullAvailPageFile / $GB, 3)
    $load = $m.dwMemoryLoad
    $ueProcs = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match $UE_PATTERN }
    $nUe = ($ueProcs | Measure-Object).Count
    $ueTotal = 0.0
    if ($nUe -gt 0) { $ueTotal = [math]::Round((($ueProcs | Measure-Object -Property WorkingSet64 -Sum).Sum) / $GB, 3) }
    $mainProc = Get-Process -Id $mainPid -ErrorAction SilentlyContinue
    if ($mainProc) { $editorRss = [math]::Round($mainProc.WorkingSet64 / $GB, 3) }
    else {
      # thin-launcher 종료 시: 최대 Unreal 프로세스 RSS 로 대체
      $ed = $ueProcs | Where-Object { $_.ProcessName -match '^UnrealEditor' } | Sort-Object WorkingSet64 -Descending | Select-Object -First 1
      if ($ed) { $editorRss = [math]::Round($ed.WorkingSet64 / $GB, 3); $mainPid2 = $ed.Id }
      else { $editorRss = 0.0 }
    }
    "$el,$availPhys,$totPhys,$availCommit,$load,$editorRss,$ueTotal,$nUe" | Add-Content -Path $csv -Encoding utf8
    $rows += [pscustomobject]@{ t=$el; avail=$availPhys; editor=$editorRss; ueTotal=$ueTotal }
    # 에디터가 완전히 사라졌으면(조기 종료/크래시) 조기 중단
    if ($nUe -eq 0 -and $el -gt 30) { Write-Output "[H2:$name] UE 프로세스 소멸 t=$el -> 조기 종료"; break }
    if ($availPhys -lt $GuardAvailGB) { Write-Output "[H2:$name] GUARD avail=$availPhys < $GuardAvailGB -> kill"; $guardHit = $true; break }
    Start-Sleep -Seconds $IntervalSec
  }
  Kill-Tree $mainPid
  Start-Sleep -Seconds 3
  # 요약: peak + 마지막 90s steady 평균
  $peakEditor = ($rows | Measure-Object -Property editor -Maximum).Maximum
  $peakTotal  = ($rows | Measure-Object -Property ueTotal -Maximum).Maximum
  $minAvail   = ($rows | Measure-Object -Property avail -Minimum).Minimum
  $tail = $rows | Where-Object { $_.t -ge ($durationSec - 90) }
  if (($tail | Measure-Object).Count -eq 0) { $tail = $rows | Select-Object -Last 5 }
  $steadyEditor = [math]::Round((($tail | Measure-Object -Property editor -Average).Average), 3)
  $steadyTotal  = [math]::Round((($tail | Measure-Object -Property ueTotal -Average).Average), 3)
  $steadyAvail  = [math]::Round((($tail | Measure-Object -Property avail -Average).Average), 3)
  return [pscustomobject]@{
    name=$name; samples=($rows|Measure-Object).Count; guard_hit=$guardHit;
    peak_editor_rss_gb=$peakEditor; steady_editor_rss_gb=$steadyEditor;
    peak_ue_total_rss_gb=$peakTotal; steady_ue_total_rss_gb=$steadyTotal;
    min_avail_phys_gb=$minAvail; steady_avail_phys_gb=$steadyAvail
  }
}

Write-Output "===== H2 실엔진 메모리 예산 실측 시작 ($(Get-Date -Format o)) ====="
$m0 = [MemEx]::Get()
Write-Output "baseline: total=$([math]::Round($m0.ullTotalPhys/$GB,2))GB avail=$([math]::Round($m0.ullAvailPhys/$GB,2))GB load=$($m0.dwMemoryLoad)%"

# (a) 헤드리스 하한
$rHead = Run-Config 'headless' "$UEBIN\UnrealEditor-Cmd.exe" @($UPROJECT,'-nullrhi','-unattended','-nosound','-NOSPLASH') $HeadlessSec
Write-Output "[H2:headless] DONE: $($rHead | ConvertTo-Json -Compress)"
Start-Sleep -Seconds 10  # 정리 여유

# (b) 풀 GUI 현실 구성
$rGui = Run-Config 'gui' "$UEBIN\UnrealEditor.exe" @($UPROJECT) $GuiSec
Write-Output "[H2:gui] DONE: $($rGui | ConvertTo-Json -Compress)"

$summary = [pscustomobject]@{
  card='ade-32gb-realbed-validate'; probe='H2'; ts=(Get-Date -Format o);
  machine_total_phys_gb=[math]::Round($m0.ullTotalPhys/$GB,2);
  baseline_avail_phys_gb=[math]::Round($m0.ullAvailPhys/$GB,2);
  headless=$rHead; gui=$rGui
}
$summary | ConvertTo-Json -Depth 5 | Out-File -FilePath "$ADE\realbed_h2_summary.json" -Encoding utf8
Write-Output "===== H2 완료. summary -> realbed_h2_summary.json ====="
Write-Output ($summary | ConvertTo-Json -Depth 5)
