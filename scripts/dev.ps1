param(
    [switch]$StopAll
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$venvPy = Join-Path $root "backend\.venv\Scripts\python.exe"

if ($StopAll) {
    & powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "infra-local.ps1") -Action stop
    Write-Output "DocMind local infrastructure stopped."
    exit 0
}

Write-Output "[1/3] Starting local PostgreSQL 17 (pgvector) + Redis..."
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "infra-local.ps1") -Action start

Write-Output "[2/3] Starting DocMind FastAPI backend on http://127.0.0.1:8001 ..."
Start-Process -FilePath $venvPy `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8001", "--reload" `
    -WorkingDirectory (Join-Path $root "backend")

Write-Output "[3/3] Starting DocMind React frontend on http://localhost:5174 ..."
Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "dev" `
    -WorkingDirectory (Join-Path $root "frontend")

Write-Output "DocMind services launched! Open http://localhost:5174 in your browser."
