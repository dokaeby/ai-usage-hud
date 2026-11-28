"""Burn-rate forecast — port of PhosphorCore/Forecast.swift.

Pure slope math behind "+N%/h" and the run-out time. Returns `model.Forecast`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Sequence, Tuple, Union

from ..model import Forecast, as_utc

Epoch = Union[int, float, datetime]


def _epoch(t: Epoch) -> float:
    if isinstance(t, datetime):
        dt = as_utc(t)
        return dt.timestamp()
    return float(t)


@dataclass
class ForecastSample:
    """One usage sample used to fit a burn-rate forecast.

    `t` is epoch seconds or a datetime, `u` is used %, `r` is the resets-at
    epoch/datetime the sample was read against (used to detect reset changes).
    """
    t: Epoch
    u: float
    r: Optional[Epoch] = None

    @property
    def te(self) -> float:
        return _epoch(self.t)

    @property
    def re(self) -> Optional[float]:
        return _epoch(self.r) if self.r is not None else None


class QuotaForecast:
    lookback: float = 60 * 60
    long_lookback: float = 6 * 3600
    # Two samples this far apart are enough to show a rate immediately
    # (one 10-minute poll is plenty).
    min_span: float = 5 * 60
    min_rate: float = 0.25
    min_samples: int = 2

    @staticmethod
    def make(
        samples: Sequence[Union[ForecastSample, Tuple, list]],
        used_percent: float,
        active_session: bool = True,
        now: Optional[datetime] = None,
        resets_at: Optional[datetime] = None,
        window_seconds: Optional[float] = None,
    ) -> Forecast:
        """Port of `QuotaForecast.make`. `samples` may be ForecastSample or
        (t, used) / (t, used, resets_at) tuples with epoch or datetime values."""
        now = as_utc(now) or datetime.now(timezone.utc)
        resets_at = as_utc(resets_at)

        def norm(s) -> ForecastSample:
            if isinstance(s, ForecastSample):
                return s
            if isinstance(s, (tuple, list)):
                t = s[0]
                u = float(s[1])
                r = s[2] if len(s) > 2 else None
                return ForecastSample(t=t, u=u, r=r)
            # dict-like
            return ForecastSample(t=s["t"], u=float(s["u"]), r=s.get("r"))

        samples = [norm(s) for s in samples]

        if not active_session:
            return Forecast(kind="noSession", resets_at=resets_at)
        if used_percent >= 100:
            return Forecast(kind="limitReached", hits_limit_at=now,
                            at_reset=100, resets_at=resets_at)

        now_t = now.timestamp()
        current_reset = resets_at.timestamp() if resets_at else None
        long = (window_seconds or 0) >= 86_400
        lookback = QuotaForecast.long_lookback if long else QuotaForecast.lookback

        pts: list[ForecastSample] = []
        for s in samples:
            t = s.te
            if not (now_t - lookback <= t <= now_t + 1):
                continue
            r = s.re
            if r is not None and current_reset is not None and abs(r - current_reset) > 300:
                continue
            if pts and s.u < pts[-1].u - 1:
                pts = []          # usage dropped: new cycle, discard earlier points
            pts.append(s)

        if len(pts) < QuotaForecast.min_samples:
            return Forecast(kind="measuring",
                            at_reset=used_percent if resets_at else None,
                            resets_at=resets_at)
        first, last = pts[0], pts[-1]
        if last.te - first.te < QuotaForecast.min_span:
            return Forecast(kind="measuring",
                            at_reset=used_percent if resets_at else None,
                            resets_at=resets_at)

        xs = [(p.te - first.te) / 3600 for p in pts]
        ys = [p.u for p in pts]
        n = float(len(pts))
        mx = sum(xs) / n
        my = sum(ys) / n
        num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        den = sum((x - mx) * (x - mx) for x in xs)
        rate = num / den if den > 0 else 0.0

        if rate < QuotaForecast.min_rate:
            return Forecast(kind="steady",
                            at_reset=used_percent if resets_at else None,
                            resets_at=resets_at)

        hits = datetime.fromtimestamp(now_t + (100 - used_percent) / rate * 3600,
                                      tz=timezone.utc)
        at_reset: Optional[float] = None
        before = True
        if resets_at is not None:
            before = hits < resets_at
            at_reset = min(100, used_percent + rate * max(0.0, (resets_at - now).total_seconds()) / 3600)
        return Forecast(kind="rate", hits_limit_at=hits, rate_per_hour=rate,
                        before_reset=before, at_reset=at_reset, resets_at=resets_at)
