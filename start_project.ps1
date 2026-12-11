param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " AcademicCloud - Local University Portal Startup" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Verify Python & Local Virtual Environment
$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[1/5] Local .venv not found. Creating virtual environment..." -ForegroundColor Yellow
    python -m venv (Join-Path $ProjectDir ".venv")
    & $VenvPython -m pip install --upgrade pip
    & (Join-Path $ProjectDir ".venv\Scripts\pip.exe") install -r (Join-Path $ProjectDir "requirements.txt")
}
$PyVer = & $VenvPython --version 2>&1
Write-Host "[1/5] Python ready: $PyVer (.venv)" -ForegroundColor Green

# 2. Verify Local MySQL Service
$MysqlSvc = Get-Service -Name "MySQL80" -ErrorAction SilentlyContinue
if ($null -eq $MysqlSvc) {
    $MysqlSvc = Get-Service -Name "*mysql*" -ErrorAction SilentlyContinue | Select-Object -First 1
}
if ($null -ne $MysqlSvc) {
    if ($MysqlSvc.Status -ne "Running") {
        Write-Host "[2/5] Starting MySQL service ($($MysqlSvc.Name))..." -ForegroundColor Yellow
        Start-Service -Name $MysqlSvc.Name
    }
    Write-Host "[2/5] MySQL Service ($($MysqlSvc.Name)): $($MysqlSvc.Status)" -ForegroundColor Green
} else {
    Write-Host "[2/5] Warning: No Windows MySQL service detected; assuming external local MySQL on port 3306." -ForegroundColor Yellow
}

# 3. Verify Database Connectivity
$env:FLASK_APP = "app.py"
$env:FLASK_ENV = "development"
$DbOut = & $VenvPython -m flask check-connection 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "[3/5] ERROR: Database connection failed:" -ForegroundColor Red
    Write-Host $DbOut -ForegroundColor Red
    exit 1
}
Write-Host "[3/5] $DbOut" -ForegroundColor Green

# 4. Start Flask Application if not already running on port 5000
$PidFile = Join-Path $ProjectDir ".flask_server.pid"
$LogDir = Join-Path $ProjectDir "logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir | Out-Null
}

$PortInUse = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
if ($PortInUse) {
    Write-Host "[4/5] Flask portal is already running on http://127.0.0.1:5000 (PID: $($PortInUse[0].OwningProcess))." -ForegroundColor Yellow
} else {
    Write-Host "[4/5] Starting Flask development server on http://127.0.0.1:5000 ..." -ForegroundColor Cyan
    $StdOut = Join-Path $LogDir "local_flask_out.log"
    $StdErr = Join-Path $LogDir "local_flask_err.log"
    $Proc = Start-Process -FilePath $VenvPython `
        -ArgumentList "`"$ProjectDir\app.py`"" `
        -WorkingDirectory $ProjectDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $StdOut `
        -RedirectStandardError $StdErr `
        -PassThru

    $Proc.Id | Out-File -FilePath $PidFile -Encoding ascii

    $Ready = $false
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $Health = Invoke-RestMethod -Uri "http://127.0.0.1:5000/api/health" -TimeoutSec 2
            if ($Health.status -eq "healthy") {
                $Ready = $true
                break
            }
        } catch {
            # Wait for Flask startup
        }
    }

    if ($Ready) {
        Write-Host "[4/5] Flask portal live (PID: $($Proc.Id))!" -ForegroundColor Green
    } else {
        Write-Host "[4/5] ERROR: Flask did not respond on port 5000. Check logs\local_flask_err.log." -ForegroundColor Red
        exit 1
    }
}

# 5. Launch Default Browser
Write-Host "[5/5] Portal URL: http://127.0.0.1:5000" -ForegroundColor Green
if (-not $NoBrowser) {
    Start-Process "http://127.0.0.1:5000"
}
Write-Host "Run .\stop_project.ps1 anytime to stop the server safely." -ForegroundColor Cyan
