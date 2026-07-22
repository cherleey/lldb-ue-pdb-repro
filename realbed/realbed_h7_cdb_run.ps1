# realbed_h7_cdb_run.ps1 — H7-main: cdb 로 UnrealEditor-Cmd launch, 실행 지속(sxi*;g), tick 도달 시각·RSS 실측
# lldb(>624s tick 미도달)와 대조. cdb 빠름=lldb-특이(고칠수있음) / cdb 느림=디버거-일반.
param([int]$TimeoutSec = 600, [int]$IntervalSec = 5)
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$UEBIN = "C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64"
$UECMD = "$UEBIN\UnrealEditor-Cmd.exe"
$UPROJECT = "$ADE\ue\AdePoc\AdePoc.uproject"
$LOG = "$ADE\ue\AdePoc\Saved\Logs\AdePoc.log"
$cmds = "$ADE\realbed_h7_cdb_cmds.txt"
$csv = "$ADE\realbed_h7_cdb_timeseries.csv"
$GB = 1073741824.0

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class MemH7 {
  [StructLayout(LayoutKind.Sequential)]
  public struct S { public uint a; public uint b; public ulong tp; public ulong ap;
    public ulong tpf; public ulong apf; public ulong tv; public ulong av; public ulong ev; }
  [DllImport("kernel32.dll")]
  [return: MarshalAs(UnmanagedType.Bool)]
  public static extern bool GlobalMemoryStatusEx(ref S s);
  public static S Get(){ S s=new S(); s.a=(uint)Marshal.SizeOf(typeof(S)); GlobalMemoryStatusEx(ref s); return s; }
}
"@

$cdbItem = Get-ChildItem "$ADE\debuggers" -Filter 'cdb.exe' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $cdbItem) { Write-Output "CDB_NOT_FOUND under $ADE\debuggers"; return }
$cdb = $cdbItem.FullName
Write-Output "cdb=$cdb"
Remove-Item $LOG -Force -ErrorAction SilentlyContinue
"t_s,avail_phys_gb,ue_rss_gb,cdb_rss_gb,ticking" | Out-File -FilePath $csv -Encoding utf8

$cdbArgs = @("-g","-G","-cf",$cmds,$UECMD,$UPROJECT,"-nullrhi","-unattended","-nosound","-NOSPLASH")
$p = Start-Process -PassThru -NoNewWindow -FilePath $cdb -ArgumentList $cdbArgs `
  -RedirectStandardOutput "$ADE\realbed_h7_cdb_out.txt" -RedirectStandardError "$ADE\realbed_h7_cdb_err.txt"
Write-Output "cdb pid=$($p.Id) launched editor under debugger $(Get-Date -Format o)"
$t0 = Get-Date; $tickAt = $null; $initAt = $null
while ((((Get-Date) - $t0).TotalSeconds) -lt $TimeoutSec) {
  Start-Sleep -Seconds $IntervalSec
  $el = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
  $m = [MemH7]::Get(); $avail = [math]::Round($m.ap / $GB, 2)
  $ue = Get-Process -Name UnrealEditor-Cmd -ErrorAction SilentlyContinue | Select-Object -First 1
  $ck = Get-Process -Name cdb -ErrorAction SilentlyContinue | Select-Object -First 1
  $uer = 0; if ($ue) { $uer = [math]::Round($ue.WorkingSet64 / $GB, 2); if (-not $initAt) { $initAt = $el } }
  $cdbr = 0; if ($ck) { $cdbr = [math]::Round($ck.WorkingSet64 / $GB, 2) }
  $ticking = 0
  if (Test-Path $LOG) {
    $txt = Get-Content $LOG -Raw -ErrorAction SilentlyContinue
    if ($txt -match 'AdePoc tick:') { $ticking = 1; if (-not $tickAt) { $tickAt = $el; Write-Output "TICK_REACHED at ${el}s" } }
  }
  "$el,$avail,$uer,$cdbr,$ticking" | Add-Content -Path $csv
  if ($tickAt -and ($el - $tickAt) -ge 15) { Write-Output "tick+15s done at ${el}s"; break }
  if ($p.HasExited -and -not $ue) { Write-Output "cdb/editor exited at ${el}s"; break }
  if ($avail -lt 2.0) { Write-Output "GUARD avail<2 at ${el}s"; break }
}
if (-not $p.HasExited) { & taskkill /F /T /PID $p.Id 2>&1 | Out-Null }
foreach ($im in @('UnrealEditor-Cmd.exe','cdb.exe','CrashReportClient.exe')) { & taskkill /F /IM $im 2>&1 | Out-Null }

$c = Import-Csv $csv
$peakUe = ($c | Measure-Object -Property ue_rss_gb -Maximum).Maximum
$minAvail = ($c | Measure-Object -Property avail_phys_gb -Minimum).Minimum
$res = [pscustomobject]@{ probe='H7-cdb-launch'; tick_reached_s=$tickAt; editor_first_seen_s=$initAt;
  peak_ue_rss_gb=$peakUe; min_avail_gb=$minAvail; samples=$c.Count; timeout_s=$TimeoutSec }
$res | ConvertTo-Json | Out-File -FilePath "$ADE\realbed_h7_cdb_result.json" -Encoding utf8
Write-Output "===== H7-cdb RESULT ====="
Write-Output ($res | ConvertTo-Json)
