"""Usage history — port of History.swift.

Append-only usage log at `support_file("history.jsonl")`, plus the slope
math behind "runs out at 14:32".
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .core.forecast import ForecastSample, QuotaForecast
from .model import UsageWindow, as_utc, utcnow
from .paths import support_file

_log = logging.getLogger("ai_usage_hud.history")

HISTORY_FILE = "history.jsonl"

KEEP_IN_MEMORY = 8 * 3600
KEEP_ON_DISK = 30 * 86400
COMPACT_ABOVE = 4 * 1024 * 1024
SPARK_KEEP = 14 * 86400
SPARK_BUCKET = 3600


@dataclass
class UsageSample:
    """One persisted sample: {"t":…, "p":"claude", "w":"5H", "u":62, "r":…}."""
    t: float          # epoch seconds
    p: str            # provider id
    w: str            # window label
    u: float          # used %
    r: Optional[float] = None   # resetsAt (epoch seconds)

    def to_dict(self) -> dict:
        d = {"t": self.t, "p": self.p, "w": self.w, "u": self.u}
        if self.r is not None:
            d["r"] = self.r
        return d

    @staticmethod
    def from_dict(d: dict) -> Optional["UsageSample"]:
        try:
            return UsageSample(t=float(d["t"]), p=str(d["p"]),
                               w=str(d["w"]), u=float(d["u"]),
                               r=(float(d["r"]) if d.get("r") is not None else None))
        except (KeyError, TypeError, ValueError):
            return None


class History:
    """Lookbacks live on `QuotaForecast`. History keeps a working buffer of
    recent samples."""

    @staticmethod
    def file() -> Path:
        return support_file(HISTORY_FILE)

    def __init__(self, persist: bool = True):
        self.persist = persist
        self.recent: dict = {}    # "<provider>|<window>" -> [UsageSample]
        self.latest: dict = {}    # provider -> window -> newest sample
        self.spark: dict = {}     # "<provider>|<window>" -> downsampled
        if persist:
            self.load()

    # -- recording ------------------------------------------------------

    def record(self, snaps: list, now=None) -> None:
        now = as_utc(now) or utcnow()
        ts = now.timestamp()
        lines = []
        for s in snaps:
            if s.stale_note is not None:
                continue  # never re-record a cached reading
            for w in s.gauges:
                sample = UsageSample(t=ts, p=s.id, w=w.label,
                                     u=w.used_percent,
                                     r=(w.resets_at.timestamp()
                                        if w.resets_at else None))
                self._remember(sample, now)
                lines.append(sample)
        if self.persist and lines:
            self._append(lines)

    def seed(self, samples: list, now=None) -> None:
        """Demo mode: replace memory with synthetic samples."""
        now = as_utc(now) or utcnow()
        self.recent = {}
        self.spark = {}
        self.latest = {}
        for s in sorted(samples, key=lambda x: x.t):
            self._remember(s, now)

    # -- internals ------------------------------------------------------

    def _remember(self, s: UsageSample, now) -> None:
        by_window = self.latest.setdefault(s.p, {})
        if by_window.get(s.w) is None or by_window[s.w].t <= s.t:
            by_window[s.w] = s
        self._remember_recent(s, now)

    def sparkline(self, provider: str, window: str, days: int = 7,
                  now=None) -> list:
        now = as_utc(now) or utcnow()
        cutoff = now.timestamp() - days * 86400
        return [s.u for s in self.spark.get(f"{provider}|{window}", [])
                if s.t >= cutoff]

    def last_known(self, provider: str):
        """The last live reading of `provider`'s gauges, with when it was
        taken -> (windows, at)."""
        by_window = self.latest.get(provider)
        if not by_window:
            return None
        newest = max(s.t for s in by_window.values())
        keep = [s for s in by_window.values() if newest - s.t < 600]
        keep.sort(key=lambda s: (len(s.w), s.w))
        windows = []
        for s in keep:
            windows.append(UsageWindow(
                label=s.w, used_percent=s.u,
                resets_at=(datetime_from_epoch(s.r) if s.r is not None else None),
                window_seconds=(18000.0 if s.w.startswith("5H")
                                else 604800.0 if s.w.startswith("7D") else None),
                active_session=not (s.w.startswith("5H") and s.u == 0
                                    and s.r is None)))
        return windows, datetime_from_epoch(newest)

    # -- forecast --------------------------------------------------------

    def annotate(self, snaps: list, now=None):
        now = as_utc(now) or utcnow()
        out = []
        for s in snaps:
            if s.stale_note is not None or s.state.kind != "ok":
                out.append(s)
                continue
            windows = []
            for w in s.state.windows:
                w2 = w
                w2.forecast = self.forecast(s.id, w, now)
                windows.append(w2)
            s.state.windows = windows
            out.append(s)
        return out

    def forecast(self, provider: str, window: UsageWindow, now=None):
        if not window.gauged:
            return None
        samples = [ForecastSample(t=s.t, u=s.u, r=s.r)
                   for s in self.recent.get(f"{provider}|{window.label}", [])]
        return QuotaForecast.make(
            samples=samples, used_percent=window.used_percent,
            active_session=window.active_session, now=now,
            resets_at=window.resets_at, window_seconds=window.window_seconds)

    # -- disk ------------------------------------------------------------

    def load(self) -> None:
        path = self.file()
        try:
            data = path.read_bytes()
        except OSError:
            return
        if not data:
            return
        now = utcnow()
        all_samples = []
        for line in data.split(b"\n"):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            s = UsageSample.from_dict(obj)
            if s is not None:
                all_samples.append(s)
        for s in all_samples:
            by_window = self.latest.setdefault(s.p, {})
            if by_window.get(s.w) is None or by_window[s.w].t <= s.t:
                by_window[s.w] = s
        for s in all_samples:
            if s.t >= now.timestamp() - SPARK_KEEP:
                self._remember_spark(s, now)
        for s in all_samples:
            if s.t >= now.timestamp() - KEEP_IN_MEMORY:
                self._remember_recent(s, now)
        if len(data) > COMPACT_ABOVE:
            keep = [s for s in all_samples
                    if s.t >= now.timestamp() - KEEP_ON_DISK]
            out = b"".join(json.dumps(s.to_dict(), separators=(",", ":")).encode()
                           + b"\n" for s in keep)
            try:
                _atomic_write(path, out)
            except OSError as e:
                _log.warning("could not compact history: %s", e)

    def _append(self, samples: list) -> None:
        path = self.file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            blob = b"".join(json.dumps(s.to_dict(), separators=(",", ":")).encode()
                            + b"\n" for s in samples)
            with open(path, "ab") as f:
                f.write(blob)
        except OSError as e:
            _log.warning("could not append history: %s", e)

    # -- sample memory ---------------------------------------------------

    def _remember_recent(self, s: UsageSample, now) -> None:
        key = f"{s.p}|{s.w}"
        lst = self.recent.setdefault(key, [])
        lst.append(s)
        cutoff = now.timestamp() - KEEP_IN_MEMORY
        self.recent[key] = [x for x in lst if x.t >= cutoff]
        self._remember_spark(s, now, key=key)

    def _remember_spark(self, s: UsageSample, now, key: Optional[str] = None) -> None:
        key = key or f"{s.p}|{s.w}"
        lst = self.spark.setdefault(key, [])
        if lst and s.t - lst[-1].t < SPARK_BUCKET:
            lst[-1] = s
        else:
            lst.append(s)
        cutoff = now.timestamp() - SPARK_KEEP
        self.spark[key] = [x for x in lst if x.t >= cutoff]


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def datetime_from_epoch(t: float):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, tz=timezone.utc)
