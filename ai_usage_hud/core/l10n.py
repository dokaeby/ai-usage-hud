"""UI copy — port of PhosphorCore/L10n.swift.

In-app language preference. English is the default; "system" follows the
system preferred languages. Tables are verbatim ports of `en`/`ko` in
L10n.swift; `{0}`, `{1}`, … are positional placeholders.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Optional, Sequence


class AppLanguage:
    """english | korean | system (Swift AppLanguage)."""
    ENGLISH = "english"
    KOREAN = "korean"
    SYSTEM = "system"

    @staticmethod
    def resolve(preferred: Optional[str] = None,
                preferred_languages: Optional[Sequence[str]] = None) -> str:
        """Resolve to "en" or "ko".

        `preferred` is the stored preference ("english"/"korean"/"system").
        `preferred_languages` is the system locale list; when None we probe
        the OS once (`locale`/LANG on POSIX, user locale on Windows).
        """
        if preferred == AppLanguage.ENGLISH:
            return "en"
        if preferred == AppLanguage.KOREAN:
            return "ko"
        langs = list(preferred_languages) if preferred_languages is not None else _system_languages()
        if langs and langs[0].lower().startswith("ko"):
            return "ko"
        return "en"


def _system_languages() -> list[str]:
    try:
        if os.name == "nt":
            import locale
            loc = locale.getlocale()[0] or ""
            return [loc] if loc else ["en-US"]
        for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
            v = os.environ.get(var)
            if v:
                return [p.strip() for p in v.split(":") if p.strip()]
        import locale
        loc = locale.getlocale()[0] or ""
        return [loc] if loc else ["en-US"]
    except Exception:
        return ["en-US"]


def text(key: str, language: str = "en", *args) -> str:
    """Localized string with `{0}` placeholders substituted.

    `language` accepts "en"/"ko" directly or an AppLanguage value
    ("english"/"korean"/"system" — resolved against system languages).
    Fallback: table[lang] -> table["en"] -> key.
    """
    lang = language if language in ("en", "ko") else AppLanguage.resolve(language)
    s = _TABLE.get(lang, {}).get(key) or _TABLE["en"].get(key) or key
    for i, a in enumerate(args):
        s = s.replace("{%d}" % i, str(a))
    return s


# Weekday names for `clock` — Python's %a only knows English.
_WEEKDAY = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "ko": ["월", "화", "수", "목", "금", "토", "일"],
}


def clock(dt: datetime, now: Optional[datetime] = None, language: str = "en") -> str:
    """HH:mm if same local day, else 'EEE HH:mm' (localized weekday)."""
    lang = language if language in ("en", "ko") else AppLanguage.resolve(language)
    now = now or datetime.now(dt.tzinfo)
    local = dt.astimezone() if dt.tzinfo else dt
    n = now.astimezone()
    if local.date() == n.date():
        return local.strftime("%H:%M")
    return f"{_WEEKDAY[lang][local.weekday()]} {local.strftime('%H:%M')}"


def countdown(to: Optional[datetime], now: Optional[datetime] = None,
              language: str = "en") -> str:
    lang = language if language in ("en", "ko") else AppLanguage.resolve(language)
    if to is None:
        return ""
    now = now or datetime.now(to.tzinfo)
    s = int((to - now).total_seconds())
    if s <= 0:
        return text("time.now", lang)
    d, rem = divmod(s, 86_400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d > 0:
        return text("time.daysHours", lang, d, h)
    if h > 0:
        return text("time.hoursMinutes", lang, h, m)
    return text("time.minutes", lang, m)


def display_detail(raw: str, language: str = "en") -> str:
    """Render provider detail strings that may be "l10n:<key>" or
    "unpriced:<model>" markers."""
    lang = language if language in ("en", "ko") else AppLanguage.resolve(language)
    if raw.startswith("l10n:"):
        return text(raw.split(":", 1)[1], lang)
    if raw.startswith("unpriced:"):
        return text("logs.unpriced", lang, raw[len("unpriced:"):])
    return raw


def is_token_wait_marker(message: str) -> bool:
    """Language-agnostic token-wait marker, plus the pre-localization Korean prefix."""
    return message.startswith("token-refresh-waiting") or message.startswith("토큰 갱신 대기")


def stale_text(raw: str, now: Optional[datetime] = None, language: str = "en") -> str:
    lang = language if language in ("en", "ko") else AppLanguage.resolve(language)
    if raw.startswith("cached:"):
        try:
            t = float(raw[len("cached:"):])
        except ValueError:
            t = None
        if t is not None:
            dt = datetime.fromtimestamp(t, tz=now.tzinfo if now else None)
            return text("stale.cached", lang, clock(dt, now=now, language=lang))
    if raw == "logs":
        return text("stale.logs", lang)
    return raw


# Known API credit titles (e.g. Codex "사용량 초기화") shown in the selected language.
_CREDIT_TITLE_KEYS = {
    "사용량 초기화": "credit.usageReset",
    "usage reset": "credit.usageReset",
}


def credit_title(raw: str, language: str = "en") -> str:
    lang = language if language in ("en", "ko") else AppLanguage.resolve(language)
    n = raw.strip()
    key = _CREDIT_TITLE_KEYS.get(n) or _CREDIT_TITLE_KEYS.get(n.lower())
    if key:
        return text(key, lang)
    return raw


def tables_match() -> bool:
    """True when the English and Korean tables define the same keys."""
    return set(_TABLE["en"].keys()) == set(_TABLE["ko"].keys())


# ---------------------------------------------------------------------------
# Verbatim port of `private let en` in L10n.swift
# ---------------------------------------------------------------------------
_EN = {
    # Forecast / depletion
    "forecast.limit": "▲ limit {0} · in {1}",
    "forecast.atReset": "≈ {0}% at reset",
    "forecast.rateOnly": "+{0}%/h",
    "forecast.steadyAtReset": "steady · ≈ {0}% at reset",
    "forecast.steady": "steady",
    "forecast.measuring": "measuring pace",
    "forecast.limitReachedIn": "▲ limit reached · in {0}",
    "forecast.limitReached": "▲ limit reached",
    "forecast.noSession": "no active session",
    "forecast.rate": "+{0}%/h",
    "forecast.rateIdle": "0%/h",
    "pace.ahead": "{0} points ahead of pace — you're burning fast.",
    "pace.under": "{0} points under pace — you have room.",
    "pace.on": "Right on pace.",
    "pace.help": "Pace marker: spreading usage evenly over this window, you'd be at {0}% by now. You're at {1}%. {2}",
    "sparkline.help": "Last 7 days",
    "sparkline.access": "Weekly trend",
    "raid.outBy": "Out by {0}",
    "log.runsDry": "{0} {1} runs dry at {2}",
    "time.now": "now",
    "time.daysHours": "{0}d {1}h",
    "time.hoursMinutes": "{0}h {1}m",
    "time.minutes": "{0}m",

    # Stale / token wait (display only; internal markers stay English)
    "stale.cached": "cached {0} · waiting for token refresh · local logs kept",
    "stale.logs": "from local logs · waiting for token refresh · local logs kept",
    "stale.help": "Waiting for token refresh · local logs active. Claude Code renews its own token the next time it runs; Phosphor does not write that Keychain item. These bars are the last live reading or local log usage.",
    "status.signedIn": "signed in",
    "raid.signedIn": "Signed in",

    # Hide / settings (HUD)
    "hide.action": "Hide — {0}",
    "hide.actionNamed": "Hide — {0}",
    "hide.button": "Hide",
    "hide.help": "Hide this service (restore from Show hidden services)",
    "hidden.count": "Hidden services {0}",
    "hidden.help": "Show hidden services and turn any of them back on",
    "hidden.title": "Visible services",
    "hidden.body": "Hidden providers are left out of the HUD, the menu-bar % and the monthly total. Turn any of them back on here.",
    "hidden.badge": "Hidden",
    "ollama.installed": "installed · models on disk",
    "ollama.loaded": "running · currently loaded in memory",
    "logs.apiEquivalent": "API-equivalent from local logs",
    "logs.unpriced": "{0} tokens unpriced",
    "credit.usageReset": "Usage Reset",

    # Menu / settings
    "menu.hideHUD": "Hide HUD",
    "menu.showHUD": "Show HUD",
    "menu.refreshNow": "Refresh now",
    "menu.theme": "Theme",
    "menu.openThemes": "Open Themes Folder…",
    "menu.compact": "Compact",
    "menu.opacity": "Opacity",
    "menu.clickThrough": "Click-through (hold ⌥ to move · undo here)",
    "menu.language": "Language",
    "lang.english": "English",
    "lang.korean": "한국어",
    "lang.system": "System (macOS)",
    "menu.visibleServices": "Visible services",
    "menu.resetWindowSize": "Reset window size (auto-fit)",
    "menu.connect": "Connect {0}…",
    "menu.installedOnMac": "Installed on this Mac",
    "menu.notFound": "Not found",
    "menu.notInstalled": "not installed",
    "menu.rescan": "Rescan installed tools",
    "menu.moreProviders": "More Providers ({0} found of {1})",
    "menu.extraAccounts": "Extra Accounts ({0})",
    "menu.editAccounts": "Edit accounts.json…",
    "menu.showUnavailable": "Show not-connected providers",
    "menu.addCustom": "Add custom provider…",
    "menu.resetOrder": "Reset Order (drag ≡ on a row to reorder)",
    "menu.claudeResets": "Read Claude reset credits (uses your Claude login outside Claude Code)",
    "menu.downloadLogos": "Download Official Logos",
    "menu.removeLogos": "Remove Downloaded Logos",
    "menu.providers": "Providers",
    "menu.chart": "Usage chart (local logs)",
    "menu.devStats": "GitHub PRs & efficiency (gh, read-only)",
    "menu.saveReceipt": "Save Monthly Receipt (PNG, copied)",
    "menu.warnAt": "Warning at {0}%",
    "menu.criticalAt": "Critical at {0}%",
    "menu.windowReset": "Window reset (from ≥{0}%)",
    "menu.billDue": "Bill due ({0} days before)",
    "menu.billDueOne": "Bill due ({0} day before)",
    "menu.creditExpiry": "Reset credit expiring ({0} days before)",
    "menu.editAlerts": "Edit thresholds (alerts.json)…",
    "menu.notifications": "Notifications",
    "menu.billingStale": "⚠︎ Billing screens need refresh: {0}",
    "menu.calendarExport": "Calendar export ({0} events)…",
    "menu.refreshEvery": "Refresh every",
    "menu.every1": "1 min",
    "menu.every3": "3 min",
    "menu.every5": "5 min",
    "menu.every10": "10 min",
    "menu.launchAtLogin": "Launch at login",
    "menu.quit": "Quit Phosphor",
    "menu.hideProvider": "Hide — {0}",
}

# ---------------------------------------------------------------------------
# Verbatim port of `private let ko` in L10n.swift
# ---------------------------------------------------------------------------
_KO = {
    "forecast.limit": "▲ 한도 {0} · {1} 후",
    "forecast.atReset": "리셋 시 ≈ {0}%",
    "forecast.rateOnly": "+{0}%/h",
    "forecast.steadyAtReset": "안정 · 리셋 시 ≈ {0}%",
    "forecast.steady": "안정",
    "forecast.measuring": "속도 측정 중",
    "forecast.limitReachedIn": "▲ 한도 도달 · {0} 후",
    "forecast.limitReached": "▲ 한도 도달",
    "forecast.noSession": "활성 세션 없음",
    "forecast.rate": "+{0}%/h",
    "forecast.rateIdle": "0%/h",
    "pace.ahead": "고른 속도보다 {0}%p 빨라 소진이 빠릅니다.",
    "pace.under": "고른 속도보다 {0}%p 여유가 있습니다.",
    "pace.on": "고른 속도와 비슷합니다.",
    "pace.help": "페이스 표시: 이 창 동안 고르게 쓰면 지금은 {0}%여야 합니다. 현재 {1}%. {2}",
    "sparkline.help": "최근 7일",
    "sparkline.access": "주간 추이",
    "raid.outBy": "{0}까지 소진",
    "log.runsDry": "{0} {1} 한도 도달 시각 {2}",
    "time.now": "지금",
    "time.daysHours": "{0}일 {1}시간",
    "time.hoursMinutes": "{0}시간 {1}분",
    "time.minutes": "{0}분",

    "stale.cached": "캐시 {0} · 토큰 갱신 대기 · 로컬 로그 유지",
    "stale.logs": "로컬 로그 · 토큰 갱신 대기 · 로컬 로그 유지",
    "stale.help": "토큰 갱신 대기 · 로컬 로그 유지. Claude Code가 다음에 실행될 때 토큰을 갱신합니다. Phosphor는 해당 키체인 항목을 쓰지 않습니다. 이 막대는 마지막 실시간 값 또는 로컬 로그 사용량입니다.",
    "status.signedIn": "로그인됨",
    "raid.signedIn": "로그인됨",

    "hide.action": "숨기기 — {0}",
    "hide.actionNamed": "숨기기 — {0}",
    "hide.button": "숨기기",
    "hide.help": "이 서비스를 숨깁니다 (숨긴 서비스 보기에서 다시 켤 수 있습니다)",
    "hidden.count": "숨긴 서비스 {0}",
    "hidden.help": "숨긴 서비스를 보고 다시 켭니다",
    "hidden.title": "표시할 서비스",
    "hidden.body": "숨긴 서비스는 HUD, 메뉴 막대 %, 월 합계에서 빠집니다. 여기에서 다시 켤 수 있습니다.",
    "hidden.badge": "숨김",
    "ollama.installed": "설치됨 · 디스크의 모델",
    "ollama.loaded": "실행 중 · 메모리에 로드됨",
    "logs.apiEquivalent": "로컬 로그 기준 API 환산",
    "logs.unpriced": "가격 없는 토큰 {0}",
    "credit.usageReset": "사용량 초기화",

    "menu.hideHUD": "HUD 숨기기",
    "menu.showHUD": "HUD 보기",
    "menu.refreshNow": "지금 새로고침",
    "menu.theme": "테마",
    "menu.openThemes": "테마 폴더 열기…",
    "menu.compact": "컴팩트",
    "menu.opacity": "불투명도",
    "menu.clickThrough": "클릭 통과 (이동은 ⌥, 해제는 여기)",
    "menu.language": "언어",
    "lang.english": "English",
    "lang.korean": "한국어",
    "lang.system": "시스템 (macOS)",
    "menu.visibleServices": "표시할 서비스",
    "menu.resetWindowSize": "창 크기 재설정 (자동 맞춤)",
    "menu.connect": "{0}에 연결…",
    "menu.installedOnMac": "이 Mac에 설치됨",
    "menu.notFound": "찾을 수 없음",
    "menu.notInstalled": "설치되지 않음",
    "menu.rescan": "설치된 도구 다시 검색",
    "menu.moreProviders": "다른 서비스 ({0} / {1}개 발견)",
    "menu.extraAccounts": "추가 계정 ({0})",
    "menu.editAccounts": "accounts.json 편집…",
    "menu.showUnavailable": "연결되지 않은 서비스 표시",
    "menu.addCustom": "사용자 지정 서비스 추가…",
    "menu.resetOrder": "순서 재설정 (≡를 끌어 재정렬)",
    "menu.claudeResets": "Claude 리셋 크레딧 읽기 (Claude Code 외부 로그인 사용)",
    "menu.downloadLogos": "공식 로고 다운로드",
    "menu.removeLogos": "받은 로고 삭제",
    "menu.providers": "서비스",
    "menu.chart": "사용량 차트 (로컬 로그)",
    "menu.devStats": "GitHub PR·효율 (gh, 읽기 전용)",
    "menu.saveReceipt": "월간 영수증 저장 (PNG, 복사됨)",
    "menu.warnAt": "경고 {0}%",
    "menu.criticalAt": "위험 {0}%",
    "menu.windowReset": "창 리셋 (≥{0}%에서)",
    "menu.billDue": "결제 예정 ({0}일 전)",
    "menu.billDueOne": "결제 예정 ({0}일 전)",
    "menu.creditExpiry": "리셋 크레딧 만료 ({0}일 전)",
    "menu.editAlerts": "임계값 편집 (alerts.json)…",
    "menu.notifications": "알림",
    "menu.billingStale": "⚠︎ 결제 화면을 다시 읽어야 합니다: {0}",
    "menu.calendarExport": "캘린더 보내기 ({0}개)…",
    "menu.refreshEvery": "새로고침 주기",
    "menu.every1": "1분",
    "menu.every3": "3분",
    "menu.every5": "5분",
    "menu.every10": "10분",
    "menu.launchAtLogin": "로그인 시 실행",
    "menu.quit": "Phosphor 종료",
    "menu.hideProvider": "숨기기 — {0}",
}

_TABLE = {"en": _EN, "ko": _KO}
