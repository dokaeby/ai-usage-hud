# AI Usage HUD (ai-usage-hud)

Windows port of [Phosphor HUD](../phosphor-hud) — every AI coding plan you pay for,
in one always-on-top floating HUD, with burn-rate forecasts and limit alerts.
Python + PySide6. See [SPEC.md](SPEC.md) for the full port specification.

## Features (parity with phosphor-hud)

- 30+ providers auto-detected (Claude Code, Codex/ChatGPT, Antigravity, Gemini, Grok,
  Copilot, Cursor, Windsurf, Kiro, Warp, OpenRouter, Ollama, LM Studio, API spend, …)
- Burn rate & run-out time on every quota bar (`▲ limit 15:20 · in 1h 21m`)
- Always-on-top frameless HUD + system tray `Φ NN%` indicator
- Themes as JSON (Clean, Retro CRT, Matrix, Glasses HUD, Raid Frames + custom)
- Local log scanning → token/cost totals, LiteLLM pricing, subscription ROI
- GitHub PR/commit efficiency via `gh` (read-only), LinearB benchmark tier
- Multi-account profiles, billing-screen readings, calendar export
- Alerts: warn/critical thresholds, reset, bill due, credit expiry (tray toasts)
- English / 한국어 / system language

## Install & run (Windows)

```powershell
cd ai-usage-hud
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m ai_usage_hud --demo
```

## CLI

| Flag | Behavior |
|---|---|
| `--demo` / `AI_USAGE_HUD_DEMO=1` | fake data, fast refresh |
| `--detect` | list providers + detection evidence |
| `--scan-logs` | one-shot local log scan totals |
| `--check <id>` | one-shot fetch for a provider |
| `--account <id>` | print plan/price/bill/credits |
| `--export-themes <dir>` | write built-in themes as JSON |
| `--fetch-logos` | download provider icons |

## Privacy

No cookie/session scraping, no browser automation. Reads only what official tools
already store locally (CLI OAuth tokens, app caches, documented APIs with your key).
Tokens are never printed or persisted by this app. All data stays on your PC under
`%APPDATA%\AIUsageHUD` (config) and `%LOCALAPPDATA%\AIUsageHUD` (state).

## License

MIT — port of phosphor-hud (MIT). Not affiliated with any listed provider.
