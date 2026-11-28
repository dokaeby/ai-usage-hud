"""Core data model — Python port of Sources/Phosphor/Model.swift.

All timestamps are timezone-aware `datetime` objects in UTC.
`used_percent` is 0..100. `measure` describes what a window measures:
  - kind="quota":   used_percent of a limit that resets
  - kind="balance": `left`/`total` of `unit` remain (bar only if total > 0)
  - kind="meter":   `used` of `unit` over a period, no limit
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class Measure:
    kind: str = "quota"  # "quota" | "balance" | "meter"
    left: float = 0.0
    total: Optional[float] = None
    unit: str = ""
    used: float = 0.0


@dataclass
class Forecast:
    """Port of PhosphorCore Forecast. kind: rate|steady|measuring|limitReached|noSession."""
    kind: str = "measuring"
    hits_limit_at: Optional[datetime] = None
    rate_per_hour: float = 0.0
    before_reset: bool = False
    at_reset: Optional[float] = None
    resets_at: Optional[datetime] = None

    @property
    def warns_before_reset(self) -> bool:
        return self.kind == "rate" and self.before_reset and self.hits_limit_at is not None


@dataclass
class UsageWindow:
    label: str                       # "5H", "7D", "PREMIUM", ...
    used_percent: float = 0.0        # 0..100
    resets_at: Optional[datetime] = None
    window_seconds: Optional[float] = None
    forecast: Optional[Forecast] = None
    active_session: bool = True
    measure: Measure = field(default_factory=Measure)
    detail: Optional[str] = None
    tags: list = field(default_factory=list)
    sparkline: list = field(default_factory=list)

    @property
    def remaining_percent(self) -> float:
        return max(0.0, 100.0 - self.used_percent)

    @property
    def gauged(self) -> bool:
        m = self.measure
        if m.kind == "quota":
            return True
        if m.kind == "balance":
            return (m.total or 0) > 0
        return False

    @property
    def is_weekly(self) -> bool:
        from .core.sparkline import is_weekly
        return is_weekly(self.label, self.window_seconds)

    @property
    def amount_text(self) -> Optional[str]:
        from .fmt import amount
        m = self.measure
        if m.kind == "quota":
            return None
        if m.kind == "balance":
            if m.total and m.total > 0:
                return f"{amount(m.left, m.unit, bare=True)} of {amount(m.total, m.unit)} left"
            return f"{amount(m.left, m.unit)} left"
        return amount(m.used, m.unit)

    @property
    def pace_percent(self) -> Optional[float]:
        if not self.resets_at or not self.window_seconds or self.window_seconds <= 0:
            return None
        from .model import utcnow
        now = utcnow()
        elapsed = self.window_seconds - (self.resets_at - now).total_seconds()
        return min(max(elapsed / self.window_seconds * 100, 0), 100)

    @staticmethod
    def balance(label, left, total=None, unit="", resets_at=None, window_seconds=None):
        used = min(100, max(0, (total - left) / total * 100)) if total and total > 0 else 0
        return UsageWindow(label=label, used_percent=used, resets_at=resets_at,
                           window_seconds=window_seconds,
                           measure=Measure(kind="balance", left=left, total=total, unit=unit))

    @staticmethod
    def meter(label, used, unit, resets_at=None, window_seconds=None):
        return UsageWindow(label=label, used_percent=0, resets_at=resets_at,
                           window_seconds=window_seconds,
                           measure=Measure(kind="meter", used=used, unit=unit))


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    name: str
    monogram: str
    color_hex: str


_PROVIDER_PALETTE = ["#F59E0B", "#22D3EE", "#A3E635", "#F472B6", "#60A5FA", "#C084FC"]
_provider_catalog_cache = None


def provider_catalog() -> dict:
    """ProviderInfo catalog: built-ins first, then PhosphorCore catalog specs."""
    global _provider_catalog_cache
    if _provider_catalog_cache is not None:
        return _provider_catalog_cache
    from .core.catalog import ProviderCatalog
    entries = [
        ("claude", "Claude Code", "C", "#D97757"),
        ("codex", "Codex", "Cx", "#10A37F"),
        ("gemini", "Gemini CLI", "G", "#4796E3"),
        ("cursor", "Cursor", "Cu", "#9CA3AF"),
        ("copilot", "Copilot", "Co", "#8B5CF6"),
        ("grok", "Grok CLI", "X", "#E5E7EB"),
        ("grokbot", "Grok Bot", "GB", "#7DD3FC"),
        ("perplexity", "Perplexity", "P", "#20B8CD"),
        ("muse", "Muse Code", "M", "#0866FF"),
        ("kimi", "Kimi", "K", "#6366F1"),
        ("z.ai", "z.ai", "Z", "#3B82F6"),
        ("openrouter", "OpenRouter", "OR", "#94A3B8"),
        ("minimax", "MiniMax", "Mm", "#F43F5E"),
        ("deepseek", "DeepSeek", "D", "#4D6BFE"),
        ("mistral", "Mistral", "Mi", "#FA520F"),
        ("warp", "Warp", "W", "#01A4FF"),
        ("kilo", "Kilo", "Ki", "#F8F675"),
        ("antigravity", "Antigravity", "A", "#34A853"),
        ("factory", "Droid", "Dr", "#F97316"),
        ("amp", "Amp", "Am", "#EF4444"),
    ]
    result = {i: ProviderInfo(i, n, m, c) for i, n, m, c in entries}
    for spec in ProviderCatalog.all():
        result.setdefault(spec.id, ProviderInfo(spec.id, spec.name, spec.monogram, spec.color_hex))
    _provider_catalog_cache = result
    return result


def provider_info_lookup(pid: str, name: Optional[str] = None, color_hex: Optional[str] = None) -> ProviderInfo:
    cat = provider_catalog()
    if "@" in pid:
        base_id = pid.split("@", 1)[0].lower()
        if base_id in cat:
            base = cat[base_id]
            profile = pid.split("@", 1)[1]
            return ProviderInfo(pid, name or f"{base.name} · {profile}", base.monogram,
                                color_hex or base.color_hex)
    key = pid.lower()
    if key in cat:
        k = cat[key]
        return ProviderInfo(k.id, name or k.name, k.monogram, color_hex or k.color_hex)
    display = name or pid.capitalize()
    mono = display[:2]
    idx = sum(ord(c) for c in pid) % len(_PROVIDER_PALETTE)
    return ProviderInfo(pid, display, mono, color_hex or _PROVIDER_PALETTE[idx])


@dataclass
class LogLine:
    KIND_INFO = "info"
    KIND_HEAL = "heal"
    KIND_WARN = "warn"
    KIND_DANGER = "danger"
    at: datetime
    text: str
    kind: str = "info"

    def __post_init__(self):
        if not hasattr(self, "id"):
            self.id = uuid.uuid4().hex


@dataclass
class ProviderState:
    """kind: loading|ok|idle|unavailable|error"""
    kind: str = "loading"
    windows: list = field(default_factory=list)
    plan: Optional[str] = None
    message: str = ""


@dataclass
class ProviderSnapshot:
    info: ProviderInfo
    state: ProviderState = field(default_factory=ProviderState)
    updated_at: Optional[datetime] = None
    plan_override: Optional[str] = None
    stale_note: Optional[str] = None

    @property
    def id(self) -> str:
        return self.info.id

    @property
    def windows(self):
        return self.state.windows if self.state.kind == "ok" else []

    @property
    def plan(self):
        if self.plan_override:
            return self.plan_override
        return self.state.plan

    @property
    def needs_sign_in(self) -> bool:
        if self.state.kind == "unavailable":
            return True
        if self.state.kind == "error":
            m = self.state.message
            return "expired" in m or m == "HTTP 401" or m == "HTTP 403"
        return False

    @property
    def is_available(self) -> bool:
        return self.state.kind != "unavailable"

    @property
    def gauges(self):
        return [w for w in self.windows if w.gauged]

    @property
    def is_connected(self) -> bool:
        return self.state.kind in ("ok", "idle")

    @property
    def max_used(self) -> float:
        return max((w.used_percent for w in self.gauges), default=0.0)


class ProviderError(Exception):
    """Port of ProviderError. kind: notConfigured|expired|idle|http|parse."""
    def __init__(self, kind: str, message: str = "", status: Optional[int] = None):
        super().__init__(message or kind)
        self.kind = kind
        self.message = message
        self.status = status

    def __str__(self):
        if self.kind == "http":
            return f"HTTP {self.status}"
        if self.kind == "parse":
            return f"parse: {self.message}"
        return self.message or self.kind

    @property
    def state(self) -> ProviderState:
        if self.kind == "notConfigured":
            return ProviderState(kind="unavailable", message=self.message)
        if self.kind == "idle":
            return ProviderState(kind="idle", message=self.message)
        return ProviderState(kind="error", message=str(self))


def error_state(exc: Exception) -> ProviderState:
    if isinstance(exc, ProviderError):
        return exc.state
    return ProviderState(kind="error", message=str(exc))
