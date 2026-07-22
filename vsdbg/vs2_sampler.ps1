# vs2 sampler: per-2s CSV of devenv-tree WS/private, UE WS, system avail phys, top-5 tree members.
# Tree-based so the user's live devenv (different root pid) never pollutes the numbers.
# T0Ticks (optional) = probe start time as .NET ticks so sampler t aligns with probe step times.
param([int]$UePid, [int]$DevenvPid, [string]$Csv, [long]$T0Ticks = 0)
"t,devenv_tree_ws_gb,devenv_tree_priv_gb,ue_ws_gb,avail_phys_gb,tree_n,top5" | Out-File -Encoding utf8 $Csv
$t0 = if ($T0Ticks -gt 0) { [datetime]::new($T0Ticks) } else { Get-Date }
while ($true) {
    $all = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Select-Object ProcessId, ParentProcessId, Name, WorkingSetSize
    $byParent = @{}
    foreach ($p in $all) {
        if (-not $byParent.ContainsKey([int]$p.ParentProcessId)) { $byParent[[int]$p.ParentProcessId] = @() }
        $byParent[[int]$p.ParentProcessId] += ,$p
    }
    $tree = @(); $queue = New-Object System.Collections.Queue
    $root = $all | Where-Object { $_.ProcessId -eq $DevenvPid }
    if ($root) { $queue.Enqueue($root) }
    while ($queue.Count -gt 0) {
        $cur = $queue.Dequeue(); $tree += ,$cur
        if ($byParent.ContainsKey([int]$cur.ProcessId)) {
            foreach ($c in $byParent[[int]$cur.ProcessId]) { $queue.Enqueue($c) }
        }
    }
    $ws = 0; $priv = 0
    foreach ($p in $tree) {
        $ws += [int64]$p.WorkingSetSize
        try { $gp = Get-Process -Id $p.ProcessId -ErrorAction Stop; $priv += $gp.PrivateMemorySize64 } catch {}
    }
    $top5 = ($tree | Sort-Object WorkingSetSize -Descending | Select-Object -First 5 |
        ForEach-Object { "$($_.Name):$($_.ProcessId):$([math]::Round($_.WorkingSetSize/1GB,2))" }) -join ';'
    # UE by pid, image-name fallback (UnrealEditor-Cmd.exe) if pid lookup fails
    $ue = 0
    $uerow = $all | Where-Object { $_.ProcessId -eq $UePid }
    if ($uerow) { $ue = [int64]$uerow.WorkingSetSize }
    else {
        $cand = $all | Where-Object { $_.Name -eq 'UnrealEditor-Cmd.exe' } | Sort-Object WorkingSetSize -Descending | Select-Object -First 1
        if ($cand) { $ue = [int64]$cand.WorkingSetSize }
    }
    $os = Get-CimInstance Win32_OperatingSystem
    $availGb = [math]::Round($os.FreePhysicalMemory / 1MB, 3)   # FreePhysicalMemory is KB
    $t = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
    $g = { param($x) [math]::Round($x / 1GB, 3) }
    "$t,$(& $g $ws),$(& $g $priv),$(& $g $ue),$availGb,$($tree.Count),`"$top5`"" | Add-Content -Encoding utf8 $Csv
    if (-not $root) { break }   # devenv gone -> stop
    Start-Sleep -Seconds 2
}
