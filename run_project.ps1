$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Venv = Join-Path $Backend ".venv"
$Python = Join-Path $Venv "Scripts\python.exe"
$Npm = (Get-Command npm -ErrorAction SilentlyContinue)
$Py = (Get-Command py -ErrorAction SilentlyContinue)
if (-not $Py) { throw "Python launcher 'py' not found. Install Python 3.10-3.15 and enable Add Python to PATH." }
$SupportedPythonVersions = @("3.15", "3.14", "3.13", "3.12", "3.11", "3.10")
if (Test-Path $Python) {
    $ExistingPythonVersion = & $Python --version 2>&1
    if ($ExistingPythonVersion -notmatch "Python (3\.\d+)") {
        throw "Could not determine the Python version in the existing backend virtual environment at $Venv."
    }
    $PythonVersion = $Matches[1]
    if ($PythonVersion -notin $SupportedPythonVersions) {
        throw "The existing backend virtual environment uses Python $PythonVersion. This project supports Python 3.10-3.15. Remove backend\.venv and rerun this script after installing one of those versions."
    }
} else {
    foreach ($Version in $SupportedPythonVersions) {
        $null = & $Py.Source "-$Version" --version 2>$null
        if ($LASTEXITCODE -eq 0) { $PythonVersion = $Version; break }
    }
    if (-not $PythonVersion) {
        throw "No supported Python runtime was found. Install Python 3.10, 3.11, 3.12, 3.13, 3.14, or 3.15."
    }
}
if (-not $Npm) { throw "npm not found. Install Node.js 20 LTS or newer, then reopen PowerShell." }
Write-Host "`n=== Enterprise Sales Intelligence ===" -ForegroundColor Cyan
if (-not (Test-Path $Python)) { Write-Host "[1/5] Creating Python $PythonVersion virtual environment..." -ForegroundColor Yellow; & $Py.Source "-$PythonVersion" -m venv $Venv }
if (-not (Test-Path $Python)) { throw "Could not create backend virtual environment at $Venv" }
Write-Host "[2/5] Installing/verifying backend dependencies..." -ForegroundColor Yellow
& $Python -m pip install --upgrade pip
& $Python -m pip install -r (Join-Path $Backend "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Backend dependency installation failed." }
if (-not (Test-Path (Join-Path $Backend ".env"))) { Copy-Item (Join-Path $Backend ".env.example") (Join-Path $Backend ".env") }
Write-Host "[3/5] Installing/verifying frontend dependencies..." -ForegroundColor Yellow
Push-Location $Frontend
if (-not (Test-Path (Join-Path $Frontend "node_modules"))) { & npm install }
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Frontend dependency installation failed." }
Pop-Location
Write-Host "[4/5] Starting FastAPI backend at http://127.0.0.1:8000 ..." -ForegroundColor Yellow
$BackendCmd = "Set-Location '$Backend'; & '$Python' -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
Start-Process powershell -ArgumentList @("-NoExit","-ExecutionPolicy","Bypass","-Command",$BackendCmd) -WindowStyle Normal
$Ready = $false
for ($i=0; $i -lt 300; $i++) { if ($i % 15 -eq 0) { Write-Host ("Waiting for dataset load/API startup... ({0}/300 sec)" -f $i) -ForegroundColor DarkYellow }; Start-Sleep -Seconds 1; try { $null = Invoke-RestMethod "http://127.0.0.1:8000/api/health" -TimeoutSec 2; $Ready=$true; break } catch {} }
if (-not $Ready) { throw "Backend did not become ready within 300 seconds. The first UCI workbook import can be slow; check the backend PowerShell window for errors." }
Write-Host "[5/5] Starting React frontend at http://127.0.0.1:5173 ..." -ForegroundColor Yellow
$FrontendCmd = "Set-Location '$Frontend'; npm run dev -- --host 127.0.0.1"
Start-Process powershell -ArgumentList @("-NoExit","-ExecutionPolicy","Bypass","-Command",$FrontendCmd) -WindowStyle Normal
Start-Sleep -Seconds 3
Start-Process "http://127.0.0.1:5173"
Write-Host "`nApplication launched." -ForegroundColor Green
Write-Host "Frontend: http://127.0.0.1:5173"
Write-Host "Backend API: http://127.0.0.1:8000/docs"
Write-Host "Close the two server PowerShell windows to stop the application." -ForegroundColor Cyan
