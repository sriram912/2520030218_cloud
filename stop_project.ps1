$ErrorActionPreference = "SilentlyContinue"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PidFile = Join-Path $ProjectDir ".flask_server.pid"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " AcademicCloud - Stopping Local Flask Server" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

$StoppedAny = $false

# 1. Stop process tracked in .flask_server.pid (and any child reloader process)
if (Test-Path $PidFile) {
    $TrackedPid = [int](Get-Content $PidFile -Raw).Trim()
    if ($TrackedPid -gt 0) {
        $Children = Get-CimInstance Win32_Process | Where-Object { $_.ParentProcessId -eq $TrackedPid }
        foreach ($Child in $Children) {
            Stop-Process -Id $Child.ProcessId -Force
            Write-Host "[STOPPED] Child worker process (PID: $($Child.ProcessId))" -ForegroundColor Yellow
            $StoppedAny = $true
        }
        if (Get-Process -Id $TrackedPid -ErrorAction SilentlyContinue) {
            Stop-Process -Id $TrackedPid -Force
            Write-Host "[STOPPED] Tracked Flask process (PID: $TrackedPid)" -ForegroundColor Green
            $StoppedAny = $true
        }
    }
    Remove-Item $PidFile -Force
}

# 2. Ensure nothing remains listening on port 5000
$Conns = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
foreach ($Conn in $Conns) {
    $OwnerId = $Conn.OwningProcess
    $OwnerProc = Get-Process -Id $OwnerId -ErrorAction SilentlyContinue
    if ($OwnerProc -and $OwnerProc.ProcessName -like "python*") {
        Stop-Process -Id $OwnerId -Force
        Write-Host "[STOPPED] Listener on port 5000 (PID: $OwnerId)" -ForegroundColor Green
        $StoppedAny = $true
    }
}

if (-not $StoppedAny) {
    Write-Host "[INFO] No running local Flask server found on port 5000." -ForegroundColor Gray
} else {
    Write-Host "[OK] Local server stopped safely. MySQL database and files preserved." -ForegroundColor Green
}
