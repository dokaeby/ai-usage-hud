"""Formatting helpers — port of Model.swift Fmt + parseISO/num."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

_ISO_FRAC = re.compile(r"\.\d+")


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def parse_iso(s: Optional[str]) -> Optional[datetime]:
    """Accepts ISO8601 with/without fractional seconds; tolerates microseconds.
    Offset-less results are treated as UTC."""
    if not s:
        return None
    from datetime import datetime as _dt
    try:
        return _ensure_utc(_dt.fromisoformat(s.replace("Z", "+00:00")))
    except ValueError:
        pass
    # strip fractional digits beyond milliseconds and retry
    m = _ISO_FRAC.search(s)
    if m and "." in s:
        head = s[:m.start()] + s[m.end():]
        try:
            return _ensure_utc(_dt.fromisoformat(head.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def date(v: Any) -> Optional[datetime]:
    """Accepts epoch seconds, epoch millis, or ISO strings."""
    if isinstance(v, str):
        if not v:
            return None
        try:
            n = float(v)
            return _epoch(n)
        except ValueError:
            return parse_iso(v)
    if isinstance(v, (int, float)) and v > 0:
        return _epoch(float(v))
    return None


def _epoch(n: float) -> datetime:
    if n > 10_000_000_000:
        n /= 1000
    return datetime.fromtimestamp(n, tz=timezone.utc)


def num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


def jnum(v: Any) -> float:
    """JSON number-ish → float, else 0."""
    return num(v) or 0.0


def jdict(v: Any) -> Optional[dict]:
    return v if isinstance(v, dict) else None


def jint(v: Any) -> int:
    n = num(v)
    return int(n) if n is not None else 0


def countdown(to: Optional[datetime], now: Optional[datetime] = None) -> str:
    if to is None:
        return ""
    from .model import utcnow
    now = now or utcnow()
    s = int((to_utc(to) - to_utc(now)).total_seconds())
    if s <= 0:
        return "now"
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d > 0:
        return f"{d}d {h}h"
    if h > 0:
        return f"{h}h {m}m"
    return f"{m}m"


def clock(dt: Optional[datetime], now: Optional[datetime] = None) -> str:
    """HH:mm if same local day, else 'EEE HH:mm'."""
    if dt is None:
        return ""
    from .model import utcnow
    now = now or utcnow()
    local = to_utc(dt).astimezone()
    n = to_utc(now).astimezone()
    if local.date() == n.date():
        return local.strftime("%H:%M")
    return local.strftime("%a %H:%M")


def window_label(seconds: Optional[float]) -> str:
    if not seconds or seconds <= 0:
        return "LIM"
    if abs(seconds - 18000) < 60:
        return "5H"
    if abs(seconds - 604800) < 600:
        return "7D"
    if abs(seconds - 86400) < 600:
        return "1D"
    if seconds >= 86400:
        return f"{round(seconds / 86400)}D"
    if seconds >= 3600:
        return f"{round(seconds / 3600)}H"
    return f"{round(seconds / 60)}M"


def _compact(v: float) -> str:
    a = abs(v)

    def f(x: float, s: str) -> str:
        t = f"{x:.0f}" if x >= 100 else f"{x:.1f}"
        if t.endswith(".0"):
            t = t[:-2]
        return t + s

    if a >= 1e9:
        return f(v / 1e9, "B")
    if a >= 1e6:
        return f(v / 1e6, "M")
    if a >= 1e4:
        return f(v / 1e3, "K")
    if a == round(a):
        return str(int(v))
    return f"{v:.1f}"


def amount(v: float, unit: str, bare: bool = False) -> str:
    u = (unit or "").strip()
    if u.lower() in ("usd", "$"):
        if v >= 10_000:
            return "$" + _compact(v)
        if v >= 1000:
            return "$" + f"{v:,.0f}"
        return f"${v:.2f}"
    n = _compact(v)
    return n if (bare or not u) else f"{n} {u}"
