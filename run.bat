@echo off
rem AI Usage HUD — Windows launcher
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python -m ai_usage_hud %*
