# realbed_h3_run.ps1 — H3 헤드리스 launch 총합 계측 (런 A dap → 런 B none)
$ErrorActionPreference = 'Continue'
$ADE = "C:\Users\user\ade-poc"
$env:ADE_LLDB_DAP = "D:\llvm-rnd\build\bin\lldb-dap.exe"
$env:ADE_M_SETTINGS = '["settings set symbols.load-on-demand true"]'
$py = (Get-Command py -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python).Source }

function Show-Mem($label) {
  $os = Get-CimInstance Win32_OperatingSystem
  $ue = Get-Process | Where-Object { $_.ProcessName -match 'Unreal|lldb|ShaderCompile' } | Measure-Object
  Write-Output ("[$label] free={0}GB liveUE/lldb={1}" -f [math]::Round($os.FreePhysicalMemory/1MB,2), $ue.Count)
}

Write-Output "===== H3 시작 $(Get-Date -Format o) ====="
Show-Mem "pre-A"

# ---- 런 A: BP_MODE=dap (6.34GB 대응, tick 시각 포착) ----
$env:ADE_M_TAG = "realbed_h3_dap"
$env:ADE_M_BP = "dap"
$env:ADE_M_BP_TIMEOUT = "900"
Write-Output "`n----- 런 A (dap, LOD ON, bp timeout 900s) -----"
& $py "$ADE\realbed_h3_probe.py" 2>&1
Write-Output "런 A EXIT=$LASTEXITCODE"

# ---- 클린 베드 ----
Start-Sleep -Seconds 15
foreach ($im in @('UnrealEditor-Cmd.exe','UnrealEditor.exe','lldb-dap.exe','CrashReportClient.exe')) { & taskkill /F /IM $im 2>&1 | Out-Null }
Start-Sleep -Seconds 10
Show-Mem "post-A/pre-B"

# ---- 런 B: BP_MODE=none (4.03GB 대응, no-bp 플래토) ----
$env:ADE_M_TAG = "realbed_h3_none"
$env:ADE_M_BP = "none"
$env:ADE_M_SETTLE_S = "200"
Remove-Item Env:\ADE_M_BP_TIMEOUT -ErrorAction SilentlyContinue
Write-Output "`n----- 런 B (none, LOD ON, settle 200s) -----"
& $py "$ADE\realbed_h3_probe.py" 2>&1
Write-Output "런 B EXIT=$LASTEXITCODE"

Start-Sleep -Seconds 10
foreach ($im in @('UnrealEditor-Cmd.exe','UnrealEditor.exe','lldb-dap.exe','CrashReportClient.exe')) { & taskkill /F /IM $im 2>&1 | Out-Null }
Show-Mem "post-B"
Write-Output "`n===== H3 완료 $(Get-Date -Format o) ====="
