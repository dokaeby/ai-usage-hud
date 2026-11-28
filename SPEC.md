# ai-usage-hud — 상세 명세 (SPEC)

`phosphor-hud`(SwiftUI macOS 메뉴바 상주 AI 사용량 HUD)를 **Windows PC용 Python + PySide6**로 포팅한 프로젝트.
기능 명세의 원천은 원본 소스 `/Users/sec/Documents/python-projects/phosphor-hud` 이며, 각 모듈은 대응 Swift 파일을 1:1로 포팅한다.

## 1. 목표 / 범위

- 모든 구독·API AI 코딩 플랜의 사용량을 하나의 always-on-top 플로팅 HUD로 표시.
- 한도 소진율(%), 리셋 시각, **burn rate(소진 속도)와 한도 도달 예상 시각**을 각 쿼터 바에 표시.
- 트레이 아이콘 `Φ <maxUsed>%`, 우클릭 메뉴로 전체 설정 (별도 설정 창 없음).
- 30+ 프로바이더 자동 감지, 다중 계정, 테마(JSON), 로컬 로그 기반 토큰/비용 집계와 구독 ROI, GitHub PR 효율, 알림, 캘린더 export.
- UI 언어: 영어 기본 + 한국어 + system.

## 2. 기술 스택 / 실행

- Python 3.10+, **PySide6** (QApplication, QSystemTrayIcon, frameless translucent topmost QWidget), `keyring`(Windows Credential Manager).
- 외부 네트워크는 stdlib `urllib` (의존성 최소화). 동시 fetch는 `concurrent.futures.ThreadPoolExecutor`.
- 실행: `.venv/bin/python -m ai_usage_hud` (Windows: `python -m ai_usage_hud`). `--demo`로 더미 데이터.

## 3. 디렉터리 구조

```
ai-usage-hud/
  SPEC.md  README.md  requirements.txt
  ai_usage_hud/
    __init__.py  __main__.py      # CLI flags + app launch
    model.py                       # UsageWindow/Measure/Forecast/ProviderSnapshot/ProviderState/ProviderError/ProviderInfo
    fmt.py                         # countdown/clock/amount/parseISO/date/num
    paths.py                       # config/support/cache dirs (Windows-aware)
    prefs.py                       # JSON-backed prefs (UserDefaults 대체)
    log.py                         # rotating file logger (support/logs)
    core/                          # PhosphorCore 포팅 (순수 로직, Qt 무관)
      token_usage.py  forecast.py  alerts.py  catalog.py  pricing.py
      log_parsers.py  log_scanner.py  ordering.py  profiles.py
      service_status.py  sparkline.py  billing.py  dev_stats.py
      token_refresh.py  window_snap.py  l10n.py  provider_visibility.py
    providers/                     # Phosphor 앱 레이어 데이터 소스
      http_util.py  shell.py  claude.py  codex.py  grok.py  antigravity.py
      copilot.py  muse.py  grokbot.py  custom.py  extras.py
    accounts.py  auth_refresh.py  registry.py  history.py
    usage_logs.py  status_monitor.py  store.py  dev_stats_service.py
    ui/
      app.py  hud_window.py  tray.py  menu.py  views.py  widgets.py
      theme.py  effects.py  usage_chart.py  dev_stats_view.py  logos.py
```

## 4. 핵심 컨벤션 (에이전트 계약)

- **시간**: 모든 시각은 timezone-aware `datetime`(UTC). `model.utcnow()` 사용. 표시용 로컬 변환은 `fmt.to_utc(dt).astimezone()`.
- **ProviderState.kind**: `"loading"|"ok"|"idle"|"unavailable"|"error"`. `ProviderSnapshot.state.windows/plan/message`.
- **ProviderError**: `ProviderError(kind, message, status)` — kind ∈ `notConfigured|expired|idle|http|parse`. `.state` 프로퍼티로 ProviderState 변환.
- **프로바이더 fetch**: 각 소스는 `fetch() -> ProviderSnapshot` 동기 함수. store가 ThreadPoolExecutor로 병렬 호출.
- **HTTP**: `providers/http_util.py::http_json(url, headers=None, timeout=15) -> dict` — 401/403 → `ProviderError("expired",…)`, 비2xx → `ProviderError("http", status=code)`, JSON 파싱 실패 → `parse`.
- **Shell**: `providers/shell.py::run(cmd, timeout=20, cwd=None, env=None) -> (rc, stdout)` 와 `which(name)` — Windows에서 `.exe`/PATHEXT 처리, macOS 호환 경로도 탐색.
- **경로**: `paths.py` 사용. config=`~/.config/ai-usage-hud`(Win: `%APPDATA%\AIUsageHUD`), support/caches 동일 논리. 원본 `~/.config/phosphor` 도 fallback probe 허용.
- **prefs 키**: 원본 UserDefaults 키와 동일 (`theme, compact, opacity, clickThrough, showUnavailable, hiddenProviders, refreshSeconds, claudeResetCredits, providerOverrides, showChart, showDevStats, chartCost, rowOrder, collapsedGroups, hudUserSized, hudWidth, hudHeight, language, logoPromptAnswered`).
- **Vault(시크릿)**: `ai_usage_hud/vault.py` — `get(service)`, `set(service, secret)`, `delete(service)`. keyring 우선, 없으면 env→파일 fallback. 서비스명은 원본과 동일 `"Phosphor: <id>"`.
- **L10n**: `core/l10n.py` — `AppLanguage`, `text(key, lang, *args)`, `clock`, `countdown`, `display_detail`, `is_token_wait_marker`, `stale_text`, `credit_title`. en/ko 테이블은 `Sources/PhosphorCore/L10n.swift`의 dict를 그대로 포팅.
- **Forecast**: `core/forecast.py::make(samples, used_percent, active_session, now, resets_at) -> Forecast` — 원본 QuotaForecast 알고리즘 그대로 (lookback 1h/6h, ≥2 samples & ≥300s span, least-squares, minRate 0.25).
- **로그 스캔**: `core/log_scanner.py` — UsageLedger JSON 영속화, FNV-1a dedupe, per-file offset/size/mtime marks, JSONL 8MB 청크 읽기, needle prefilter. 소스별 roots는 OS별로 분기 (Windows: `%USERPROFILE%\.claude` 등 동일, VS Code globalStorage는 `%APPDATA%\<Host>\User\globalStorage`).
- **테마**: `ui/theme.py` — Theme dataclass + BuiltinThemes 5종(clean/retro/matrix/glasses/raid) + `~/.config/ai-usage-hud/themes/*.json` 로드, `extends` deep-merge. JSON 스키마는 `docs/THEMES.md` 그대로.
- **스토어**: `store.py::UsageStore` — Qt 비의존. `start()/refresh()/stop()`, 속성 `snapshots, last_refresh, refreshing, log, accounts, connect_notes, revived_at, exported_events`; `subscribe(fn)` 리스너. 백그라운드 스레드에서 fetch, UI는 QTimer로 폴링.
- **알림**: Windows에서는 `winotify`/토스트 대신 브리핑 — QSystemTrayIcon.showMessage 사용 (추가 의존성 없음). `core/alerts.py` 엔진은 순수 로직으로 포팅.
- **CLI**: `--demo`, `PHOSPHOR_DEMO`/`AI_USAGE_HUD_DEMO`, `PHOSPHOR_CYCLE`/`AI_USAGE_HUD_CYCLE`, `--export-themes <dir>`, `--check <id>`, `--account <id>`, `--detect`, `--scan-logs`, `--fetch-logos`.

## 5. Windows 적응 매핑

| macOS 원본 | Windows 포팅 |
|---|---|
| NSPanel floating/nonactivating/allSpaces | `Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput`(click-through 시) + `WA_TranslucentBackground` |
| ignoresMouseEvents + ⌥ 홀드 | `Qt.WindowTransparentForInput` 토글, `GetAsyncKeyState(VK_MENU)` 폴링으로 Alt 홀드 시 해제 |
| UserDefaults | prefs.json |
| Keychain `security` CLI | keyring → Credential Manager |
| SMAppService login item | 레지스트리 Run 키 (`HKCU\...\Run`) — menu 토글 |
| NSVisualEffectView material | 테마 backdrop에 따라 반투명 QColor/그라데이션 (acrylic은 Qt 미지원 → solid/clear로 근사) |
| CGWindowListCopyWindowInfo 스냅 | `EnumWindows`(ctypes)로 companion 창 탐색 |
| `~/Library/Application Support` | `%APPDATA%`/`%LOCALAPPDATA%` (paths.py) |
| brew/npm 설치 Connect 스크립트 | winget/choco/scoop/npm 감지 후 안내 (Connect는 선택 기능) |

## 6. 포팅 대상 Swift 파일 → Python 모듈

| Swift | Python |
|---|---|
| PhosphorCore/TokenUsage.swift | core/token_usage.py |
| PhosphorCore/Forecast.swift | core/forecast.py |
| PhosphorCore/Alerts.swift | core/alerts.py |
| PhosphorCore/Catalog.swift | core/catalog.py |
| PhosphorCore/Pricing.swift | core/pricing.py |
| PhosphorCore/LogParsers.swift | core/log_parsers.py |
| PhosphorCore/LogScanner.swift | core/log_scanner.py |
| PhosphorCore/Ordering.swift | core/ordering.py |
| PhosphorCore/Profiles.swift | core/profiles.py |
| PhosphorCore/ServiceStatus.swift | core/service_status.py |
| PhosphorCore/Sparkline.swift | core/sparkline.py |
| PhosphorCore/Billing.swift | core/billing.py |
| PhosphorCore/DevStats.swift | core/dev_stats.py |
| PhosphorCore/TokenRefresh.swift | core/token_refresh.py |
| PhosphorCore/WindowSnap.swift | core/window_snap.py |
| PhosphorCore/L10n.swift | core/l10n.py |
| PhosphorCore/ProviderVisibility.swift | core/provider_visibility.py |
| Phosphor/Model.swift | model.py + fmt.py |
| Phosphor/Providers.swift | providers/{claude,codex,grok,antigravity,copilot,muse,custom}.py |
| Phosphor/GrokBot.swift | providers/grokbot.py (macOS 전용 → Windows는 파일 없으면 unavailable 처리) |
| Phosphor/ExtraSources.swift, Registry.swift | providers/extras.py, registry.py |
| Phosphor/Accounts.swift | accounts.py |
| Phosphor/AuthRefresh.swift | auth_refresh.py |
| Phosphor/Store.swift | store.py |
| Phosphor/History.swift | history.py |
| Phosphor/UsageLogs.swift | usage_logs.py |
| Phosphor/StatusMonitor.swift | status_monitor.py |
| Phosphor/DevStats.swift(+View) | dev_stats_service.py, ui/dev_stats_view.py |
| Phosphor/Theme.swift, BuiltinThemes.swift, THEMES.md | ui/theme.py |
| Phosphor/Views.swift, Grouping.swift, WindowChrome.swift, UsageChart.swift, Logos.swift, L10nUI.swift | ui/* |
| Phosphor/App.swift | ui/app.py, ui/tray.py, ui/menu.py, __main__.py |

## 7. 검증 기준

- `python -m compileall ai_usage_hud` 통과.
- `python -m ai_usage_hud --demo` 실행 시 HUD + 트레이 표시, 더미 데이터 행 표시.
- `python -m ai_usage_hud --export-themes /tmp/themes` 로 5개 테마 JSON 출력.
- `python -m ai_usage_hud --detect` 프로바이더 감지 목록 출력.
- `python -m ai_usage_hud --scan-logs` 로그 스캔 동작 (데이터 없으면 0).
