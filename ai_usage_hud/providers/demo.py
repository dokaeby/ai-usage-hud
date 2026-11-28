"""Demo data (`--demo`) — port of DemoSource in Providers.swift.

Fake but plausible numbers. Each refresh advances a tick so the demo looks
alive: Grok climbs to 99%, then its window resets (Raid Frames shows the
revive).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Optional

from ..accounts import AccountInfo, CreditInfo
from ..core.alerts import Credit
from ..history import UsageSample
from ..model import ProviderSnapshot, ProviderState, UsageWindow, \
    provider_info_lookup, utcnow


@dataclass
class _Row:
    id: str
    plan: str
    # (label, used %, resets in s, window s, burn rate %/h)
    windows: list


class DemoSource:
    def __init__(self):
        self.tick = 0
        self.rows = [
            _Row(id="claude", plan="Max",
                 windows=[("5H", 62, 6000, 18000, 28),
                          ("7D", 41, 300000, 604800, 0.5)]),
            _Row(id="codex", plan="Pro",
                 windows=[("5H", 18, 14000, 18000, 6),
                          ("7D", 77, 90000, 604800, 1.5)]),
            _Row(id="antigravity", plan="Pro",
                 windows=[("5H", 35, 9000, 18000, 4),
                          ("7D", 8, 400000, 604800, 0.2)]),
            _Row(id="gemini", plan="",
                 windows=[("1D", 23, 40000, 86400, 1.4)]),
            _Row(id="copilot", plan="Pro",
                 windows=[("PREMIUM", 54, 1_200_000, 2_592_000, 0.1),
                          ("CHAT", 12, 1_200_000, 2_592_000, 0)]),
            _Row(id="grok", plan="SuperGrok",
                 windows=[("2H", 93, 1500, 7200, 9)]),
            _Row(id="grokbot", plan="Pro",
                 windows=[("7D", 23, 150000, 604800, 0.8)]),
        ]

    # Grok's cycle: 93 → 96 → 99 → reset (2) → 5 → …
    GROK_CYCLE = [(93.0, 1500.0), (96.0, 900.0), (99.0, 300.0),
                  (2.0, 7150.0), (5.0, 6900.0)]

    @staticmethod
    def accounts(now=None) -> dict:
        """Made-up plans and list prices for the demo's hover cards and
        monthly total."""
        now = now or utcnow()

        def a(plan, price, bill_in_days):
            x = AccountInfo(source="demo data", plan=plan,
                            monthly_price=price, currency="USD",
                            next_bill=now + timedelta(days=bill_in_days))
            return x

        claude = a("Max 5x", 100, 12)
        claude.credits = [CreditInfo(title="Full reset", amount="×1",
                                     expires=now + timedelta(days=9))]
        return {
            "claude": claude,
            "codex": a("Pro", 200, 20),
            "antigravity": a("Google AI Pro", 19.99, 4),
            "copilot": a("Pro", 10, 17),
            "grok": a("SuperGrok", 30, 8),
            "grokbot": a("Pro", 20, 25),
        }

    def fetch(self, now=None):
        """-> (snapshots, samples)."""
        now = now or utcnow()
        tick = self.tick
        self.tick += 1
        snaps = []
        samples = []
        ts = now.timestamp()
        for row in self.rows:
            ws = []
            for label, used0, reset_in0, win, rate in row.windows:
                used, reset_in = used0, reset_in0
                if row.id == "grok":
                    g_used, g_reset = self.GROK_CYCLE[tick % len(self.GROK_CYCLE)]
                    used, reset_in = g_used, g_reset
                reset = now + timedelta(seconds=reset_in)
                ws.append(UsageWindow(label=label, used_percent=used,
                                      resets_at=reset, window_seconds=win))
                # An hour of synthetic history at this window's burn rate.
                k = 60
                while k >= 0:
                    t = ts - k * 60
                    u = max(0.0, used - rate * k / 60)
                    if row.id == "grok" and used < 50 and k > (7200 - reset_in) / 60:
                        k -= 5
                        continue
                    samples.append(UsageSample(t=t, p=row.id, w=label, u=u,
                                               r=reset.timestamp()))
                    k -= 5
            snaps.append(ProviderSnapshot(
                info=provider_info_lookup(row.id),
                state=ProviderState(kind="ok", windows=ws,
                                    plan=row.plan or None),
                updated_at=now))
        return snaps, samples
