$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " AcademicCloud - MySQL Database Backup Utility" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Locate mysqldump.exe
$MysqlDump = (Get-Command mysqldump -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)
if (-not $MysqlDump) {
    $Candidate = Get-ChildItem -Path "C:\Program Files\MySQL" -Filter "mysqldump.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
    if ($Candidate) {
        $MysqlDump = $Candidate
    }
}
if (-not $MysqlDump -or -not (Test-Path $MysqlDump)) {
    Write-Host "[ERROR] mysqldump.exe not found. Ensure MySQL Server 8.0 client tools are installed." -ForegroundColor Red
    exit 1
}

# 2. Load DB parameters from .env without printing secrets
$EnvPath = Join-Path $ProjectDir ".env"
if (-not (Test-Path $EnvPath)) {
    Write-Host "[ERROR] .env file not found in $ProjectDir." -ForegroundColor Red
    exit 1
}

$DbConfig = @{
    DB_HOST = "localhost"
    DB_PORT = "3306"
    DB_NAME = "student_academic_management"
    DB_USER = "root"
    DB_PASSWORD = ""
}
Get-Content $EnvPath | ForEach-Object {
    $Line = $_.Trim()
    if ($Line -and -not $Line.StartsWith("#") -and $Line.Contains("=")) {
        $Parts = $Line.Split("=", 2)
        $Key = $Parts[0].Trim()
        $Val = $Parts[1].Trim().Trim('"').Trim("'")
        if ($DbConfig.ContainsKey($Key)) {
            $DbConfig[$Key] = $Val
        }
    }
}

# 3. Prepare backup destination
$BackupDir = Join-Path $ProjectDir "backups"
if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir | Out-Null
}
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$BackupFile = Join-Path $BackupDir "$($DbConfig['DB_NAME'])_backup_$Timestamp.sql"

# 4. Write temporary MySQL options file (avoids passing password on CLI / terminal)
$TempCnf = Join-Path $env:TEMP ("ac_mycnf_" + [System.Guid]::NewGuid().ToString("N") + ".cnf")
try {
    $CnfContent = @(
        "[client]"
        "user=$($DbConfig['DB_USER'])"
        "password=$($DbConfig['DB_PASSWORD'])"
        "host=$($DbConfig['DB_HOST'])"
        "port=$($DbConfig['DB_PORT'])"
    ) -join "`r`n"
    [System.IO.File]::WriteAllText($TempCnf, $CnfContent, (New-Object System.Text.UTF8Encoding($false)))

    Write-Host "[1/3] Exporting database '$($DbConfig['DB_NAME'])' from $($DbConfig['DB_HOST']):$($DbConfig['DB_PORT'])..." -ForegroundColor Cyan
    & $MysqlDump "--defaults-extra-file=$TempCnf" --single-transaction --routines --triggers --databases $DbConfig['DB_NAME'] "--result-file=$BackupFile" 2>$null
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $BackupFile)) {
        Write-Host "[ERROR] Database backup failed with exit code $LASTEXITCODE." -ForegroundColor Red
        exit 1
    }

    $FileInfo = Get-Item $BackupFile
    if ($FileInfo.Length -lt 500) {
        Write-Host "[ERROR] Backup file appears incomplete ($($FileInfo.Length) bytes)." -ForegroundColor Red
        exit 1
    }
    Write-Host "[2/3] SQL backup created: backups\$($FileInfo.Name) ($($FileInfo.Length) bytes)" -ForegroundColor Green

    # 5. Compute SHA256 Checksum & save .sha256 sidecar
    $HashObj = Get-FileHash -Path $BackupFile -Algorithm SHA256
    $ShaFile = "$BackupFile.sha256"
    "$($HashObj.Hash)  $($FileInfo.Name)" | Out-File -FilePath $ShaFile -Encoding ascii

    Write-Host "[3/3] SHA256 Checksum: $($HashObj.Hash)" -ForegroundColor Green
    Write-Host "      Checksum saved: backups\$($FileInfo.Name).sha256" -ForegroundColor Gray
    Write-Host ""
    Write-Host "To restore manually (if ever needed):" -ForegroundColor Yellow
    Write-Host "  mysql -u <user> -p < backups\$($FileInfo.Name)" -ForegroundColor White
    Write-Host "To back up uploaded assignment/profile files:" -ForegroundColor Yellow
    Write-Host "  Compress-Archive -Path uploads\* -DestinationPath backups\uploads_backup_$Timestamp.zip" -ForegroundColor White
    Write-Host "============================================================" -ForegroundColor Cyan
} finally {
    if (Test-Path $TempCnf) {
        Remove-Item $TempCnf -Force -ErrorAction SilentlyContinue
    }
}
