# Starts the MoniGrot dev stack: the AI executive service (Python) and the web app (Next.js).
# Usage (from the bizit folder):   .\dev.ps1
# Each opens in its own window; close a window (or Ctrl+C in it) to stop that part.

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Svc  = Join-Path $Root "executive-service"
$Web  = Join-Path $Root "dima"

if (-not (Test-Path (Join-Path $Svc ".venv\Scripts\python.exe"))) {
    Write-Host "Setting up the Python environment (first run only)..." -ForegroundColor Yellow
    Push-Location $Svc
    py -3 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -q -e ".[dev]"
    Pop-Location
}
if (-not (Test-Path (Join-Path $Web "node_modules"))) {
    Write-Host "Installing web app dependencies (first run only)..." -ForegroundColor Yellow
    Push-Location $Web; npm install; Pop-Location
}

Write-Host "Starting AI executive service on http://127.0.0.1:8010 ..." -ForegroundColor Cyan
Start-Process powershell -WorkingDirectory $Svc -ArgumentList "-NoExit", "-Command", ".\.venv\Scripts\python.exe -m uvicorn executive_service.main:app --host 127.0.0.1 --port 8010 --reload"

Write-Host "Starting web app on http://localhost:3000 ..." -ForegroundColor Cyan
Start-Process powershell -WorkingDirectory $Web -ArgumentList "-NoExit", "-Command", "npm run dev"

Write-Host "Done. Open http://localhost:3000 once the web window says 'Ready'." -ForegroundColor Green
