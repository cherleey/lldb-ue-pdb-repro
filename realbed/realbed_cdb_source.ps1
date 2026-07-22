# realbed_cdb_source.ps1 v2 — (b) 포터블 cdb 추출 진단판 (실패 시 layout 보존)
$ErrorActionPreference = 'Continue'
$dl = "D:\_winsdksetup.exe"
$layout = "D:\_sdk_layout"
$target = "C:\Users\user\ade-poc\debuggers"
$mlog = "D:\_msiexec_a.log"

Write-Output "===== cdb portable source v2 start $(Get-Date -Format o) ====="

# layout 재사용: MSI 가 이미 있으면 다운로드 스킵
$instDir = Join-Path $layout "Installers"
$dbgMsi = @()
if (Test-Path $instDir) { $dbgMsi = @(Get-ChildItem $instDir -Filter '*.msi' -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'X64 Debuggers' }) }
if ($dbgMsi.Count -eq 0) {
  Write-Output "1) download winsdksetup.exe"
  curl.exe -L -s -o $dl "https://go.microsoft.com/fwlink/?linkid=2370315"
  $sz = 0; if (Test-Path $dl) { $sz = (Get-Item $dl).Length }
  Write-Output "   size: $sz"
  if ($sz -lt 100000) { Write-Output "DOWNLOAD_FAILED"; return }
  Write-Output "2) /layout"
  Start-Process -Wait -FilePath $dl -ArgumentList @("/features","OptionId.WindowsDesktopDebuggers","/layout",$layout,"/quiet","/norestart")
  $dbgMsi = @(Get-ChildItem $instDir -Filter '*.msi' -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'X64 Debuggers' })
}
if ($dbgMsi.Count -eq 0) { Write-Output "NO_X64_DEBUGGERS_MSI"; return }
$msi = $dbgMsi[0].FullName
Write-Output "MSI: $msi"

Write-Output "3) msiexec /a extract -> $target (verbose log)"
if (Test-Path $target) { Remove-Item $target -Recurse -Force -ErrorAction SilentlyContinue }
New-Item -ItemType Directory -Force -Path $target | Out-Null
$proc = Start-Process -Wait -PassThru -FilePath "msiexec.exe" -ArgumentList @("/a", "`"$msi`"", "/qn", "TARGETDIR=`"$target`"", "/l*v", "`"$mlog`"")
Write-Output "   msiexec exitcode: $($proc.ExitCode)"

Write-Output "4) target tree (dirs, depth<=3) + cdb 탐색"
Get-ChildItem $target -Recurse -Directory -ErrorAction SilentlyContinue | Select-Object -First 25 | ForEach-Object { Write-Output "   DIR: $($_.FullName.Substring($target.Length))" }
$cdb = Get-ChildItem $target -Filter 'cdb.exe' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if ($cdb) {
  Write-Output "CDB_PATH=$($cdb.FullName)"
  & $cdb.FullName -version 2>&1 | Select-Object -First 1
  Write-Output "5) success — cleanup layout+setup"
  Remove-Item $dl -Force -ErrorAction SilentlyContinue
  Remove-Item $layout -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item $mlog -Force -ErrorAction SilentlyContinue
} else {
  Write-Output "CDB_EXTRACT_FAILED — layout 보존, msiexec 로그 tail:"
  Get-Content $mlog -Tail 15 -ErrorAction SilentlyContinue
  Write-Output "   target 내 exe 전체:"
  Get-ChildItem $target -Filter '*.exe' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 20 -ExpandProperty Name
}
Write-Output "===== done $(Get-Date -Format o) ====="
