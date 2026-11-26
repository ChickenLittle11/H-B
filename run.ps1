$ErrorActionPreference = "Stop"

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Creato file .env da .env.example. Inserisci la tua GEMINI_API_KEY in .env!" -ForegroundColor Yellow
}

if (-not (Test-Path ".venv\Scripts\uvicorn.exe")) {
    Write-Host "Creo virtual environment e installo dipendenze..." -ForegroundColor Cyan
    python -m venv .venv
    .\.venv\Scripts\pip.exe install -r requirements.txt
}

Write-Host "Avvio Jarvis su http://localhost:8000 ..." -ForegroundColor Green
.\.venv\Scripts\uvicorn.exe jarvis.app:app --host 127.0.0.1 --port 8000 --reload
