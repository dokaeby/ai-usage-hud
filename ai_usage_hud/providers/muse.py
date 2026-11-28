"""Muse Code (Meta) usage — port of MuseSource in Providers.swift.

Runs `muse usage --json` (Muse CLI 1.4.13+); the CLI reads its own login
(Keychain or file), so Phosphor never touches Muse credentials. Sign-in state
is probed read-only via ~/.config/muse/auth.json (provider entry only).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from ..fmt import date as fmt_date, num, window_label
from ..model import Measure, ProviderError, ProviderInfo, UsageWindow, \
    provider_info_lookup
from . import shell
from .http_util import single


def _auth_file() -> Path:
    return Path.home() / ".config" / "muse" / "auth.json"


def signed_in() -> bool:
    if os.environ.get("META_API_KEY"):
        return True
    try:
        obj = json.loads(_auth_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    providers = obj.get("providers") if isinstance(obj, dict) else None
    return isinstance(providers, dict) and isinstance(providers.get("meta"), dict)


def _balance_or_meter(obj: dict) -> list:
    b = obj.get("balance")
    if isinstance(b, dict):
        left = num(b.get("remaining"))
        if left is None:
            left = num(b.get("left"))
        if left is None:
            left = num(b.get("balance"))
        if left is not None:
            total = num(b.get("total"))
            if total is None:
                total = num(b.get("limit"))
            unit = b.get("unit") if isinstance(b.get("unit"), str) else "credits"
            reset = fmt_date(b.get("resetsAt") or b.get("resetsAtMs"))
            return [UsageWindow.balance("BAL", left=left, total=total, unit=unit,
                                        resets_at=reset)]
    u = obj.get("usage")
    if isinstance(u, dict):
        used = num(u.get("tokens"))
        if used is None:
            used = num(u.get("used"))
        if used is not None:
            secs = num(u.get("windowSeconds"))
            if secs is None:
                secs = 604800.0
            reset = fmt_date(u.get("resetsAt") or u.get("resetsAtMs"))
            unit = u.get("unit") if isinstance(u.get("unit"), str) else "tokens"
            return [UsageWindow.meter(window_label(secs), used=used, unit=unit,
                                      resets_at=reset, window_seconds=secs)]
    return []


class MuseSource:
    def __init__(self, info: Optional[ProviderInfo] = None, prefs=None):
        self.info = info or provider_info_lookup("muse")
        self.prefs = prefs

    def load(self):
        if shell.which("muse") is None:
            raise ProviderError("notConfigured", "Muse Code not connected")
        raw = shell.run(["muse", "usage", "--json"], timeout=25).stdout
        try:
            obj = json.loads(raw)
        except ValueError:
            raise ProviderError("parse",
                                "`muse usage --json` did not print JSON "
                                "(needs Muse CLI 1.4.13+)") from None
        if not isinstance(obj, dict):
            raise ProviderError("parse", "`muse usage --json` did not print JSON")

        allowance = obj.get("allowance")
        if not isinstance(allowance, dict):
            extra = _balance_or_meter(obj)
            if extra:
                return extra, None
            reason = obj.get("reason") if isinstance(obj.get("reason"), str) else "no allowance"
            if reason == "api_key":
                raise ProviderError("idle", "Signed in with an API key · no usage data")
            if signed_in():
                raise ProviderError("idle", "Signed in · no usage data yet")
            if reason == "no_allowance" or "login" in reason:
                raise ProviderError("notConfigured", "Muse Code not signed in")
            raise ProviderError("parse", f"Muse: {reason.replace('_', ' ')}")

        windows = []
        for key, label, secs in (("window", "5H", 18000.0), ("weekly", "7D", 604800.0)):
            w = allowance.get(key)
            w = w if isinstance(w, dict) else None
            u = num(w.get("usedPercent")) if w else None
            if u is None:
                u = 0.0 if key == "window" else None  # idle 5h window -> 0%
            if u is None:
                continue
            reset_ms = num(w.get("resetsAtMs")) if w else None
            reset = None
            if reset_ms:
                from datetime import datetime, timezone
                reset = datetime.fromtimestamp(reset_ms / 1000, tz=timezone.utc)
            windows.append(UsageWindow(label=label, used_percent=u,
                                       resets_at=reset, window_seconds=secs))
        windows += _balance_or_meter(obj)
        tier = allowance.get("tier")
        plan = None
        if isinstance(tier, str) and tier:
            plan = tier.replace("Muse Code ", "").replace(" Usage", "")
        return windows, plan

    def fetch(self):
        return single(self.info, self.load)
