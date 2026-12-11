$ErrorActionPreference = "SilentlyContinue"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " AcademicCloud - Local Environment Health Check" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Python Status
$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    $PyVer = & $VenvPython --version 2>&1
    Write-Host "[Python]   OK -> $PyVer (.venv active)" -ForegroundColor Green
} else {
    $PyVer = python --version 2>&1
    Write-Host "[Python]   WARNING -> .venv missing; system Python: $PyVer" -ForegroundColor Yellow
    $VenvPython = "python"
}

# 2. MySQL Service Status
$MysqlSvc = Get-Service -Name "MySQL80" -ErrorAction SilentlyContinue
if ($null -eq $MysqlSvc) {
    $MysqlSvc = Get-Service -Name "*mysql*" -ErrorAction SilentlyContinue | Select-Object -First 1
}
if ($null -ne $MysqlSvc) {
    $Color = if ($MysqlSvc.Status -eq "Running") { "Green" } else { "Red" }
    Write-Host "[MySQL]    $($MysqlSvc.Status) -> Service: $($MysqlSvc.Name)" -ForegroundColor $Color
} else {
    Write-Host "[MySQL]    UNKNOWN -> Windows MySQL service not found" -ForegroundColor Yellow
}

# 3. Database Connectivity
$env:FLASK_APP = "app.py"
$env:FLASK_ENV = "development"
$DbOut = & $VenvPython -m flask check-connection 2>&1
if ($LASTEXITCODE -eq 0) {
    Write-Host "[Database] OK -> $DbOut" -ForegroundColor Green
} else {
    Write-Host "[Database] FAILED -> $DbOut" -ForegroundColor Red
}

# 4. Flask Portal Status on Port 5000
$PortConn = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
if ($PortConn) {
    try {
        $Health = Invoke-RestMethod -Uri "http://127.0.0.1:5000/api/health" -TimeoutSec 3
        Write-Host "[Flask]    RUNNING (PID: $($PortConn[0].OwningProcess)) -> http://127.0.0.1:5000 (DB: $($Health.database_connection))" -ForegroundColor Green
    } catch {
        Write-Host "[Flask]    LISTENING (PID: $($PortConn[0].OwningProcess)) -> Health check timed out" -ForegroundColor Yellow
    }
} else {
    Write-Host "[Flask]    STOPPED -> Run .\start_project.ps1 to start http://127.0.0.1:5000" -ForegroundColor Yellow
}
Write-Host "============================================================" -ForegroundColor Cyan
