# vs2: real Visual Studio 2022 (devenv /Embedding, licensed) attach baseline via DTE COM.
# Mirrors the lldb H5/H18 shape: spawn UE (nullrhi) -> boot detect (tick log) -> DTE attach
# (Native engine) -> tick-bp -> hit -> locals via GetExpression -> 2nd hit -> settle ->
# clear bps -> DetachAll -> UE survival. Sampler (vs2_sampler.ps1) tracks the devenv TREE
# so the user's live devenv instance is never touched or counted.
# MUST run under: powershell -STA -NoProfile -File vs2_devenv_probe.ps1 [-Mode postboot|earlyattach]
# earlyattach = attach while UE is still booting (debugger observes full init = the lldb
# launch-wedge-equivalent gate, sln-free) — boot success judged by the tick bp hitting.
param([string]$Mode = 'postboot')
$ErrorActionPreference = 'Stop'
$ADE = 'D:\ade-poc'
$OUT = Join-Path $ADE "vs2_${Mode}_result.json"
$CSV = Join-Path $ADE "vs2_${Mode}_timeseries.csv"
$UE_EXE = 'C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe'
$UPROJ = 'D:\ade-poc\ue\AdePoc\AdePoc.uproject'
$SRC = 'D:\ade-poc\ue\AdePoc\Source\AdePoc\AdePoc.cpp'
$LOG = 'D:\ade-poc\ue\AdePoc\Saved\Logs\AdePoc.log'
$DEVENV = 'C:\Program Files\Microsoft Visual Studio\2022\Professional\Common7\IDE\devenv.exe'

$T0 = Get-Date
$steps = New-Object System.Collections.ArrayList
# teardown targets filled in as processes spawn; trap guarantees cleanup on any uncaught throw
$script:cleanupPids = @()
trap {
    Write-Host "TRAP: $($_.Exception.Message)"
    # PS5.1: with EAP=Stop, redirecting a native command's stderr re-throws inside the trap and
    # aborts the remaining kills (observed: run1 leftovers) — relax EAP for the cleanup sweep
    $ErrorActionPreference = 'Continue'
    foreach ($cpid in $script:cleanupPids) { cmd /c "taskkill /F /T /PID $cpid >nul 2>&1" }
    Finish 'DIED_TRAP'
    break
}
function Step([string]$name, [bool]$ok, [hashtable]$kw) {
    $t = [math]::Round(((Get-Date) - $T0).TotalSeconds, 1)
    $d = @{ name = $name; ok = $ok; t = $t }
    if ($kw) { foreach ($k in $kw.Keys) { $d[$k] = $kw[$k] } }
    [void]$steps.Add($d)
    $extra = if ($kw) { ($kw.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ' ' } else { '' }
    Write-Host ("[{0,7:N1}] {1} {2} {3}" -f $t, $(if ($ok) { 'OK  ' } else { 'FAIL' }), $name, $extra)
}
function Finish([string]$outcome) {
    @{ probe = 'vs2_devenv_dte_attach'; outcome = $outcome; steps = $steps } |
        ConvertTo-Json -Depth 5 | Out-File -Encoding utf8 $OUT
    Write-Host "OUTCOME: $outcome"
}
function Cleanup {
    # shared teardown for ALL exit paths (explicit fails included — leaving devenv/sampler
    # alive poisons the next run's memory baseline). cmd-wrapped taskkill: see trap note.
    $ErrorActionPreference = 'Continue'
    foreach ($cpid in $script:cleanupPids) { cmd /c "taskkill /F /T /PID $cpid >nul 2>&1" }
    if ($script:samp) { try { Stop-Process -Id $script:samp.Id -Force -ErrorAction SilentlyContinue } catch {} }
}
# COM calls into a busy IDE throw RPC_E_CALL_REJECTED intermittently -> retry wrapper
function Retry([scriptblock]$sb, [int]$tries = 20, [double]$delay = 0.5) {
    for ($i = 1; $i -le $tries; $i++) {
        try { return & $sb } catch {
            if ($i -eq $tries) { throw }
            Start-Sleep -Milliseconds ([int]($delay * 1000))
        }
    }
}
function TickCount {
    try { ([regex]::Matches((Get-Content $LOG -Raw -ErrorAction Stop), 'AdePoc tick:')).Count } catch { 0 }
}

# ---- ROT enumeration: find the DTE object belonging to OUR devenv pid ----
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
public static class RotFinder {
    [DllImport("ole32.dll")] static extern int GetRunningObjectTable(int r, out IRunningObjectTable t);
    [DllImport("ole32.dll")] static extern int CreateBindCtx(int r, out IBindCtx c);
    public static object GetDte(int pid) {
        IRunningObjectTable rot; GetRunningObjectTable(0, out rot);
        IEnumMoniker em; rot.EnumRunning(out em); em.Reset();
        IMoniker[] mk = new IMoniker[1]; IntPtr fetched = IntPtr.Zero;
        string want = "!VisualStudio.DTE.17.0:" + pid;
        while (em.Next(1, mk, fetched) == 0) {
            IBindCtx ctx; CreateBindCtx(0, out ctx);
            string name; mk[0].GetDisplayName(ctx, null, out name);
            if (name == want) { object o; rot.GetObject(mk[0], out o); return o; }
        }
        return null;
    }
}
'@

# ---------- 1. spawn devenv /Embedding + DTE via ROT (BEFORE UE — earlyattach needs the
# IDE ready the moment UE spawns; harmless for postboot and keeps UE boot noise out of idle) ----------
$dv = Start-Process -PassThru -FilePath $DEVENV -ArgumentList '/Embedding'
$script:cleanupPids += $dv.Id
Step 'devenv_spawn' $true @{ pid = $dv.Id }
$dte = $null; $dl = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $dl) {
    $dte = [RotFinder]::GetDte($dv.Id)
    if ($dte) { break }
    Start-Sleep -Seconds 2
}
Step 'dte_acquired' ($null -ne $dte) @{}
if (-not $dte) { Finish 'DTE_FAIL'; Cleanup; exit 1 }
Start-Sleep -Seconds 10   # let devenv settle
$idleWs = [math]::Round((Get-Process -Id $dv.Id).WorkingSet64 / 1GB, 3)
Step 'devenv_idle_rss' $true @{ idle_ws_gb = $idleWs }
$dbg = Retry { $dte.Debugger }

# ---------- 2. spawn UE ----------
Remove-Item $LOG -ErrorAction SilentlyContinue
if (Test-Path $LOG) {
    # a leftover UE from a prior run still owns the log -> boot detection would fire on stale
    # ticks and we'd attach to a still-booting process (run2 incident). Abort loudly instead.
    Write-Host 'ABORT: AdePoc.log undeletable — leftover UE instance still running. Kill it first.'
    Finish 'STALE_UE_ABORT'; Cleanup; exit 1
}
$ue = Start-Process -PassThru -WindowStyle Hidden -FilePath $UE_EXE `
    -ArgumentList "`"$UPROJ`"", '-nullrhi', '-unattended', '-nosound', '-NOSPLASH'
$script:cleanupPids += $ue.Id
Step 'ue_spawn' $true @{ pid = $ue.Id }

# sampler (tracks devenv TREE + UE + avail)
$samp = Start-Process -PassThru -WindowStyle Hidden -FilePath 'powershell.exe' `
    -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $ADE 'vs2_sampler.ps1'), $ue.Id, $dv.Id, $CSV, $T0.Ticks

if ($Mode -eq 'postboot') {
    $bootOk = $false; $dl = (Get-Date).AddSeconds(300)
    while ((Get-Date) -lt $dl) {
        if ($ue.HasExited) { break }
        if ((TickCount) -ge 5) { $bootOk = $true; break }
        Start-Sleep -Seconds 1
    }
    Step 'boot_tick_detected' $bootOk @{ t_boot_s = [math]::Round(((Get-Date) - $T0).TotalSeconds, 1) }
    if (-not $bootOk) { Finish 'BOOT_FAIL'; Cleanup; exit 1 }
} else {
    Step 'earlyattach_mode' $true @{ note = 'attach during boot; tick bp hit judges init survival' }
}

# ---------- 3. attach (Native engine) ----------
$tA0 = Get-Date
$target = $null
# earlyattach: the freshly spawned pid may take a moment to show up in LocalProcesses
$dl = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $dl -and -not $target) {
    $procs = Retry { $dbg.LocalProcesses }
    foreach ($p in $procs) { if ($p.ProcessID -eq $ue.Id) { $target = $p; break } }
    if (-not $target) { Start-Sleep -Milliseconds 500 }
}
Step 'target_found' ($null -ne $target) @{ t_since_spawn_s = [math]::Round(((Get-Date) - $tA0).TotalSeconds, 1) }
if (-not $target) { Finish 'NO_TARGET'; try { $dte.Quit() } catch {}; Cleanup; exit 1 }
# Attach2('Native') lives on EnvDTE80.Process2 which PS late-binding can't reach through the
# default Process dispinterface; plain Attach() auto-selects the engine (pure-native target -> Native).
$tAt = Get-Date
Retry { $target.Attach() } 40 1.0
$tAttach = [math]::Round(((Get-Date) - $tAt).TotalSeconds, 1)
Step 'attach_native_auto' $true @{ attach_s = $tAttach }

# ---------- 4. breakpoint + first hit ----------
# marker line: find ">>>TICKBP<<<"
$line = (Select-String -Path $SRC -Pattern '>>>TICKBP<<<').LineNumber
# discard the returned Breakpoint COM object — letting it hit the pipeline makes
# format-default enumerate its properties outside Retry, and a busy IDE then throws
# RPC_E_CALL_REJECTED straight into ErrorActionPreference=Stop (run2 death)
Retry { $null = $dbg.Breakpoints.Add('', $SRC, $line) } 40 1.0
Step 'bp_add' $true @{ line = $line }
$hit = $false; $dl = (Get-Date).AddSeconds(300)
while ((Get-Date) -lt $dl) {
    $mode = Retry { $dbg.CurrentMode }
    if ($mode -eq 2) { $hit = $true; break }   # dbgBreakMode
    Start-Sleep -Milliseconds 500
}
$tHit = [math]::Round(((Get-Date) - $tA0).TotalSeconds, 1)
Step 'bp_hit_1' $hit @{ attach_to_hit_s = $tHit }

$vars = @{}
if ($hit) {
    # ok only if every expression evaluates AND reports IsValidValue (an ERR/invalid entry
    # previously still counted toward $vars.Count and faked a PASS — codex review finding)
    $varsOk = $true
    foreach ($ex in 'Counter', 'Doubled', 'Note', 'S.Y') {
        try {
            $e = Retry { $dbg.GetExpression($ex, $false, 3000) }
            $vars[$ex] = "$($e.Value)|valid=$($e.IsValidValue)"
            if (-not $e.IsValidValue) { $varsOk = $false }
        } catch { $vars[$ex] = "ERR:$($_.Exception.Message)"; $varsOk = $false }
    }
    Step 'frame_vars' $varsOk $vars
}

# ---------- 5. continue -> 2nd hit -> settle ----------
if ($hit) {
    Retry { $dbg.Go($false) }
    $hit2 = $false; $dl = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $dl) {
        $mode = Retry { $dbg.CurrentMode }
        if ($mode -eq 2) { $hit2 = $true; break }
        Start-Sleep -Milliseconds 500
    }
    Step 'bp_hit_2' $hit2 @{}
    if ($hit2) { Start-Sleep -Seconds 20 }   # RSS plateau window while stopped
    # detach hygiene: clear all bps, then run
    Retry { foreach ($bp in @($dbg.Breakpoints)) { $bp.Delete() } }
    Step 'bp_clear' $true @{ remaining = (Retry { $dbg.Breakpoints.Count }) }
    Retry { $dbg.Go($false) }
}

# ---------- 6. detach + teardown ----------
$tD0 = Get-Date
$detachOk = $true
try { Retry { $dbg.DetachAll() } 40 1.0 } catch { $detachOk = $false }
Step 'detach_all' $detachOk @{ detach_s = [math]::Round(((Get-Date) - $tD0).TotalSeconds, 1) }
$peakWs = [math]::Round((Get-Process -Id $dv.Id).WorkingSet64 / 1GB, 3)
Step 'devenv_rss_after' $true @{ ws_gb = $peakWs; delta_vs_idle_gb = [math]::Round($peakWs - $idleWs, 3) }

$tc0 = TickCount; Start-Sleep -Seconds 8
$alive = -not $ue.HasExited; $tc1 = TickCount
Step 'ue_survives_detach' ($alive -and ($tc1 -gt $tc0)) @{ ticks_before = $tc0; ticks_after = $tc1 }

$allOk = $true; foreach ($s in $steps) { if (-not $s.ok) { $allOk = $false } }
Finish $(if ($allOk) { 'PASS' } else { 'PARTIAL' })
# teardown: EAP=Continue + cmd-wrapped taskkill inside Cleanup — under EAP=Stop a dead pid's
# stderr becomes a terminating ErrorRecord (PS5.1) and the remaining kills never run
try { $dte.Quit() } catch {}
Start-Sleep -Seconds 3
Cleanup
exit 0
