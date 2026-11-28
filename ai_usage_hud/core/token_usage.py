"""Token counts normalised across tools — port of PhosphorCore/TokenUsage.swift.

`input` never includes cached tokens. All timestamps are timezone-aware UTC.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from ..fmt import parse_iso, date as _date


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def local_tz():
    """The machine's local timezone (Swift `TimeZone.current`)."""
    return datetime.now().astimezone().tzinfo


def resolve_tz(tz=None):
    """Accept a tzinfo, an IANA name ("Asia/Seoul", "UTC"), or None → local."""
    if tz is None:
        return local_tz()
    if isinstance(tz, str):
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz)
    return tz


@dataclass
class TokenUsage:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    # Cost the tool itself logged (Cline/Roo), in USD; when present it wins
    # over the price table.
    logged_cost: Optional[float] = None

    # camelCase aliases matching the Swift field names.
    @property
    def cacheRead(self) -> int:  # noqa: N802
        return self.cache_read

    @property
    def cacheWrite(self) -> int:  # noqa: N802
        return self.cache_write

    @property
    def loggedCost(self) -> Optional[float]:  # noqa: N802
        return self.logged_cost

    @property
    def total(self) -> int:
        return self.input + self.output + self.cache_read + self.cache_write

    @property
    def is_zero(self) -> bool:
        return self.total == 0 and (self.logged_cost or 0) == 0

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        if self.logged_cost is None and other.logged_cost is None:
            cost = None
        else:
            cost = (self.logged_cost or 0) + (other.logged_cost or 0)
        return TokenUsage(
            input=self.input + other.input,
            output=self.output + other.output,
            cache_read=self.cache_read + other.cache_read,
            cache_write=self.cache_write + other.cache_write,
            logged_cost=cost,
        )

    def __iadd__(self, other: "TokenUsage") -> "TokenUsage":
        return self + other


@dataclass
class UsageEvent:
    """One usage record pulled from a log line."""
    source: str            # provider id: claude, codex, gemini, cline, roo
    model: str
    date: datetime
    usage: TokenUsage
    # Stable id for de-duplication across resumed sessions (None = never duplicated).
    dedupe_key: Optional[str] = None

    @property
    def dedupeKey(self) -> Optional[str]:  # noqa: N802
        return self.dedupe_key


class DayKey:
    """"yyyy-MM-dd" in the given time zone (the machine's own by default)."""

    @staticmethod
    def of(dt: Optional[datetime], tz=None) -> str:
        if dt is None:
            return ""
        tz = resolve_tz(tz)
        local = dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=timezone.utc).astimezone(tz)
        return local.strftime("%Y-%m-%d")

    @staticmethod
    def date(key: str, tz=None) -> Optional[datetime]:
        parts = key.split("-")
        if len(parts) != 3:
            return None
        try:
            y, m, d = (int(p) for p in parts)
        except ValueError:
            return None
        tz = resolve_tz(tz)
        return datetime(y, m, d, tzinfo=tz)


class ISO:
    """ISO-8601 parsing tolerant of fractional seconds (Swift ISO8601DateFormatter)."""

    @staticmethod
    def parse(s: Optional[str]) -> Optional[datetime]:
        return parse_iso(s)
