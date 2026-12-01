# KianGate Windows Client One-Line Installer
$ErrorActionPreference = "Stop"

$InstallDir = Join-Path $env:USERPROFILE "KianGateClient"
$BinDir = Join-Path $InstallDir "bin"
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null

Write-Host "[1/4] Downloading Xray-core for Windows x64..." -ForegroundColor Cyan
$XrayZip = Join-Path $env:TEMP "xray-win64.zip"
Invoke-WebRequest -Uri "https://github.com/XTLS/Xray-core/releases/latest/download/Xray-windows-64.zip" -OutFile $XrayZip
Expand-Archive -Path $XrayZip -DestinationPath $BinDir -Force
Remove-Item $XrayZip -Force

Write-Host "[2/4] Downloading GeoIP & Geosite databases..." -ForegroundColor Cyan
Invoke-WebRequest -Uri "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat" -OutFile (Join-Path $BinDir "geoip.dat")
Invoke-WebRequest -Uri "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat" -OutFile (Join-Path $BinDir "geosite.dat")

Write-Host "[3/4] Downloading KianGate Client..." -ForegroundColor Cyan
$RepoDir = Join-Path $InstallDir "repo"
if (Test-Path $RepoDir) { Remove-Item -Recurse -Force $RepoDir }
git clone --depth 1 https://github.com/Black-Moon-Grp/KianGate.git $RepoDir

$VenvDir = Join-Path $InstallDir "venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    python -m venv $VenvDir
}
$env:NO_PROXY = "*"
& $VenvPython -m pip install --no-cache-dir fastapi uvicorn "httpx[socks]" pydantic
if ($LASTEXITCODE -ne 0) { throw "Failed to install Python dependencies" }

Write-Host "[4/4] Creating start and stop scripts..." -ForegroundColor Cyan
$StartBat = @"
@echo off
cd /d "%USERPROFILE%\KianGateClient\repo"
set XRAY_BIN=%USERPROFILE%\KianGateClient\bin\xray.exe
set XRAY_ASSETS_DIR=%USERPROFILE%\KianGateClient\bin
start "" /b cmd /c "timeout /t 2 >nul && start http://127.0.0.1:9090"
"%USERPROFILE%\KianGateClient\venv\Scripts\python.exe" -m client.kiangate_client
if errorlevel 1 pause
"@
Set-Content -Path (Join-Path $InstallDir "start-kiangate.bat") -Value $StartBat -Encoding ASCII

$StopBat = @"
@echo off
curl -s -X POST http://127.0.0.1:9090/api/stop-service >nul 2>&1
taskkill /F /IM xray.exe >nul 2>&1
echo KianGate Client stopped.
"@
Set-Content -Path (Join-Path $InstallDir "stop-kiangate.bat") -Value $StopBat -Encoding ASCII

Write-Host "==========================================================" -ForegroundColor Green
Write-Host " KianGate Windows Client Installed!" -ForegroundColor Green
Write-Host " Start: $InstallDir\start-kiangate.bat"
Write-Host " Stop:  $InstallDir\stop-kiangate.bat"
Write-Host "==========================================================" -ForegroundColor Green
