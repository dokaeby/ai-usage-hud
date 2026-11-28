"""Token history from local session logs — port of UsageLogs.swift.

Claude Code, Codex, Gemini CLI, Cline, Roo Code. Priced at API list rates
from LiteLLM's public table. Read-only: only usage numbers are kept, never
prompts or replies. The ledger lives in `support_file("usage-ledger.json")`.
"""
from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from .core.log_scanner import LogScanner, UsageLedger, load_ledger, save_ledger
from .core.pricing import PriceTable, load as load_price_table
from .core.token_usage import DayKey, local_tz
from .model import as_utc, utcnow
from .paths import cache_file, support_file

_log = logging.getLogger("ai_usage_hud.usage_logs")

LEDGER_FILE = "usage-ledger.json"
PRICES_FILE = "litellm-prices.json"
SOURCES = ["claude", "codex", "gemini", "cline", "roo"]

SCAN_INTERVAL = 600  # at most every 10 minutes


@dataclass
class Snapshot:
    today: dict = field(default_factory=dict)
    week: dict = field(default_factory=dict)
    month: dict = field(default_factory=dict)
    scanned_at: Optional[datetime] = None

    # camelCase aliases matching the Swift field names.
    @property
    def scannedAt(self): return self.scanned_at  # noqa: N802


class UsageLogs:
    def __init__(self, load: bool = True, prices: Optional[PriceTable] = None):
        self.ledger = UsageLedger()
        self.prices = prices if prices is not None else PriceTable()
        self.prices_at: Optional[datetime] = None
        self.priced = 0
        self.daily: list = []
        self.snapshot = Snapshot()
        self.scanning = False
        self._last_scan: Optional[datetime] = None
        self._lock = threading.Lock()
        self._demo_daily: Optional[list] = None
        if load:
            self.ledger = load_ledger(support_file(LEDGER_FILE))
            self._load_prices()
            self._recompute()

    # -- scanning ---------------------------------------------------------

    def refresh_if_due(self, force: bool = False) -> bool:
        """Scan at most every 10 minutes (incremental: only bytes added
        since the last scan). Returns True when a scan was started."""
        with self._lock:
            if self.scanning:
                return False
            if not force and self._last_scan is not None and \
                    (utcnow() - as_utc(self._last_scan)).total_seconds() <= SCAN_INTERVAL:
                return False
            self.scanning = True
            self._last_scan = utcnow()
        threading.Thread(target=self._scan_worker, daemon=True,
                         name="usage-logs-scan").start()
        return True

    def _scan_worker(self) -> None:
        try:
            self._update_prices_if_stale()
            ledger = self.ledger
            LogScanner().scan(ledger)
            save_ledger(ledger, support_file(LEDGER_FILE))
            self.ledger = ledger
            self._recompute()
        except Exception as e:  # noqa: BLE001
            _log.warning("usage log scan failed: %s", e)
        finally:
            with self._lock:
                self.scanning = False

    # -- reading ----------------------------------------------------------

    def models(self, source: str, days: int) -> list:
        """[(model, usage, cost)] sorted by tokens desc."""
        out = []
        for model, usage in self.ledger.model_breakdown(last_days=days,
                                                       source=source):
            out.append((model, usage, self.prices.cost(usage, model)))
        return out

    def sparkline(self, source: str, days: int, cost: bool,
                  now=None) -> list:
        """One point per day for the last `days` days (oldest first),
        including zeros for missing days."""
        now = as_utc(now) or utcnow()
        tz = local_tz()
        keys = [DayKey.of(now - timedelta(days=d), tz) for d in
                range(days - 1, -1, -1)]
        by_day = {t.day: t for t in self.daily if t.source == source}
        return [(by_day[k].cost if cost else float(by_day[k].tokens))
                if k in by_day else 0 for k in keys]

    @property
    def coverage_start(self) -> Optional[datetime]:
        """The earliest day the ledger has fully read (the first scan covers
        7 days, then grows to 30)."""
        if self._demo_daily is not None:
            return utcnow() - timedelta(days=40)
        return self.ledger.since

    def total(self, days: int) -> UsageLedger.Summary:
        if self._demo_daily is not None:
            now = utcnow()
            keep = {DayKey.of(now - timedelta(days=d), local_tz())
                    for d in range(days)}
            s = UsageLedger.Summary()
            for d in self._demo_daily:
                if d.day in keep:
                    s.tokens += d.tokens
                    s.cost += d.cost
            return s
        return self.ledger.summary(last_days=days, prices=self.prices)

    # -- demo -------------------------------------------------------------

    def seed_demo(self) -> None:
        """Made-up daily totals for screenshots (`--demo`)."""
        out = []
        now = utcnow()
        tz = local_tz()
        for k in range(30):
            day = DayKey.of(now - timedelta(days=k), tz)
            wave = (0.6 + 0.4 * math.sin(k * 0.9)
                    + (-0.35 if k % 7 in (5, 6) else 0.1))
            for src, base, per_m in (("claude", 180.0, 0.55),
                                     ("codex", 70.0, 0.9),
                                     ("gemini", 25.0, 0.4)):
                m = max(5.0, base * wave * (0.55 if k == 0 else 1.0))
                out.append(UsageLedger.DayTotal(
                    day=day, source=src, tokens=int(m * 1_000_000),
                    cost=m * per_m, unpriced_tokens=0))
        self._demo_daily = out
        self.daily = out
        self.snapshot = Snapshot(scanned_at=now)

    # -- prices -----------------------------------------------------------

    @staticmethod
    def prices_path() -> object:
        return cache_file(PRICES_FILE)

    def _load_prices(self) -> None:
        self.prices = load_price_table()
        self.priced = len(self.prices.prices)
        try:
            self.prices_at = datetime.fromtimestamp(
                self.prices_path().stat().st_mtime, tz=timezone.utc)
        except (OSError, AttributeError):
            self.prices_at = None

    def _update_prices_if_stale(self) -> None:
        if self.prices_at is not None and not self.prices.is_empty:
            if (utcnow() - as_utc(self.prices_at)).total_seconds() < 86_400:
                return
        # PriceTable.load() refreshes when the cache is missing or >24 h old.
        self._load_prices()

    # -- internals ---------------------------------------------------------

    def _recompute(self) -> None:
        self.daily = self.ledger.daily_totals(self.prices)
        s = Snapshot(scanned_at=self.ledger.scanned_at)
        for src in SOURCES:
            s.today[src] = self.ledger.summary(last_days=1, source=src,
                                               prices=self.prices)
            s.week[src] = self.ledger.summary(last_days=7, source=src,
                                              prices=self.prices)
            s.month[src] = self.ledger.summary(last_days=30, source=src,
                                               prices=self.prices)
        self.snapshot = s
