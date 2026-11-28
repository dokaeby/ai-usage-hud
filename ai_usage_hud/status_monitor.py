"""Status monitor — port of StatusMonitor.swift.

Polls the public status pages that cover the providers on screen (every
5 minutes).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from .core import service_status
from .core.catalog import ProviderCatalog
from .model import utcnow

_log = logging.getLogger("ai_usage_hud.status_monitor")

INTERVAL = 300  # seconds


class StatusMonitor:
    def __init__(self):
        self.health: dict = {}       # provider id -> ProviderHealth
        self.checked_at = None
        self._busy = False
        self._lock = threading.Lock()

    def refresh_if_due(self, ids: list) -> bool:
        """Refresh when due (>5 min since last check). Returns True when a
        refresh was started."""
        with self._lock:
            if self._busy:
                return False
            if self.checked_at is not None and \
                    (utcnow() - self.checked_at).total_seconds() <= INTERVAL:
                return False
            self._busy = True
        threading.Thread(target=self._worker, args=(list(ids),),
                         daemon=True, name="status-monitor").start()
        return True

    def _worker(self, ids: list) -> None:
        try:
            refs = []
            for pid in ids:
                base = pid.split("@", 1)[0]
                spec = ProviderCatalog.spec(base)
                if spec is not None and spec.status is not None:
                    refs.append((pid, spec.status))
            feeds = {ref.feed for _, ref in refs}
            parsed = {}
            for feed in feeds:
                try:
                    data = service_status.fetch_feed(
                        getattr(feed, "value", feed))
                    parsed[feed] = service_status.parse(data, feed)
                except Exception as e:  # noqa: BLE001
                    _log.debug("status feed %s failed: %s", feed, e)
            out = {}
            for pid, ref in refs:
                feed_status = parsed.get(ref.feed)
                if feed_status is not None:
                    h = service_status.health_for(ref, feed_status)
                    if h is not None:
                        out[pid] = h
            self.health = out
            self.checked_at = utcnow()
        except Exception as e:  # noqa: BLE001
            _log.warning("status refresh failed: %s", e)
        finally:
            with self._lock:
                self._busy = False
