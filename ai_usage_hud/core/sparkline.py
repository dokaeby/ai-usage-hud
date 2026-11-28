"""Compact trend samples for the HUD sparkline — port of PhosphorCore/Sparkline.swift.

Pure math so it can be unit-tested.
"""
from __future__ import annotations

from typing import Optional, Sequence


def is_weekly(label: str, window_seconds: Optional[float]) -> bool:
    """A weekly (or similarly long) usage row that should show a sparkline."""
    u = (label or "").upper()
    if "7D" in u or "WEEK" in u or "주간" in u or "WEEKLY" in u:
        return True
    if window_seconds is not None and 6 * 86_400 <= window_seconds <= 8 * 86_400:
        return True
    return False


def downsample(values: Sequence[float], cap: int = 28) -> list[float]:
    """Keep at most `cap` points, always preserving the first and last sample."""
    vals = list(values)
    if cap <= 2 or len(vals) <= cap:
        return vals
    out = [vals[0]]
    last = len(vals) - 1
    for i in range(1, cap - 1):
        idx = round(i * last / (cap - 1))
        out.append(vals[min(last, max(1, idx))])
    out.append(vals[last])
    return out


def normalize(values: Sequence[float]) -> list[float]:
    """Map values into 0...1 for drawing. A single sample or a constant series
    becomes a flat mid-line."""
    pts = downsample(values)
    if not pts:
        return []
    lo, hi = min(pts), max(pts)
    if len(pts) == 1 or hi - lo < 1e-9:
        return [0.5 for _ in pts]
    return [(v - lo) / (hi - lo) for v in pts]
