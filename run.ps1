# AI Usage HUD — Windows launcher (PowerShell)
if (-not (Test-Path .venv)) {
    python -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt
}
& .venv\Scripts\python -m ai_usage_hud @args
