"""Grok Bot (desktop app) usage — port of GrokBot.swift.

The Grok Bot app keeps its last plan-usage reading in a small JSON file it
writes itself under its persistence folder. File names are the base32 of a
key like `sand.client.slice.account.<account>.weekly-usage.cache`. Phosphor
only reads that file: no cookies, session or secrets, no network. The
numbers are as fresh as the app's last refresh.

Folders checked (first hit wins):
  - macOS: ~/Library/Application Support/Grok Bot/sand-client-persistence
  - Windows: %APPDATA%\\Grok Bot\\sand-client-persistence (and the macOS
    path for parity)
"""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from ..fmt import date as fmt_date, jnum, num
from ..model import ProviderError, ProviderInfo, UsageWindow, as_utc, utcnow, \
    provider_info_lookup
from .http_util import single

_log = logging.getLogger("ai_usage_hud.providers.grokbot")

USAGE_SUFFIX = ".weekly-usage.cache"
ACCOUNT_SLOT_KEY = "sand.client.slice.client-meta.account-slot"

_B32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def _base32_decode(s: str) -> Optional[str]:
    """RFC 4648 base32 (case-insensitive, padding optional) -> UTF-8."""
    s = "".join(c for c in s.upper() if c != "=")
    if not s:
        return None
    table = {c: i for i, c in enumerate(_B32_ALPHABET)}
    out = bytearray()
    buf = 0
    bits = 0
    for ch in s:
        v = table.get(ch)
        if v is None:
            return None
        buf = (buf << 5) | v
        bits += 5
        if bits >= 8:
            bits -= 8
            out.append((buf >> bits) & 0xFF)
    try:
        return bytes(out).decode("utf-8")
    except UnicodeDecodeError:
        return None


def _folders() -> list:
    h = Path.home()
    out = [h / "Library" / "Application Support" / "Grok Bot" / "sand-client-persistence"]
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            out.insert(0, Path(appdata) / "Grok Bot" / "sand-client-persistence")
    return out


def _read_json(path: Path) -> Optional[dict]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def _plan_label(usage: dict) -> Optional[str]:
    parts = []
    label = usage.get("grokPlanLabel")
    if isinstance(label, str):
        for cut in ("Grok Bot", "Plan"):
            label = label.replace(cut, "")
        label = label.strip()
        if label:
            parts.append(label)
    if usage.get("isSandTrial") is True:
        parts.append("Trial")
    if usage.get("isTeamSeat") is True:
        parts.append("Team")
    return " · ".join(parts) if parts else None


class GrokBotSource:
    def __init__(self, info: Optional[ProviderInfo] = None, prefs=None):
        self.info = info or provider_info_lookup("grokbot")
        self.prefs = prefs

    @staticmethod
    def _folder() -> Optional[Path]:
        for d in _folders():
            if d.is_dir():
                return d
        return None

    @classmethod
    def usage_file(cls) -> Optional[Path]:
        """The usage cache for the signed-in account, or the newest one."""
        folder = cls._folder()
        if folder is None:
            return None
        try:
            names = [p for p in folder.iterdir() if p.is_file()]
        except OSError:
            return None
        keyed = []
        for p in names:
            if p.suffix != ".blob":
                continue
            key = _base32_decode(p.name[:-5])
            if key:
                keyed.append((key, p))
        usage = [(k, p) for k, p in keyed if k.endswith(USAGE_SUFFIX)]
        if not usage:
            return None
        slot = next((p for k, p in keyed if k == ACCOUNT_SLOT_KEY), None)
        if slot is not None:
            obj = _read_json(slot)
            account = obj.get("value") if isinstance(obj, dict) else None
            if isinstance(account, str) and account:
                import urllib.parse
                encoded = urllib.parse.quote(account, safe="-_.~")
                for k, p in usage:
                    if f".{encoded}." in k or f".{account}." in k:
                        return p
        def mtime(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0
        return max((p for _, p in usage), key=mtime)

    @classmethod
    def read(cls, now=None):
        """-> (windows, plan). Raises ProviderError."""
        now = as_utc(now) or utcnow()
        folder = cls._folder()
        if folder is None:
            raise ProviderError("notConfigured", "Grok Bot app not installed")
        file = cls.usage_file()
        obj = _read_json(file) if file else None
        if obj is None:
            raise ProviderError("notConfigured",
                                "Open Grok Bot once to load its usage")
        return cls.parse(obj, now=now)

    @staticmethod
    def parse(obj: dict, now=None):
        now = as_utc(now) or utcnow()
        value = obj.get("value") if isinstance(obj.get("value"), dict) else {}
        if value.get("kind") != "present" \
                or not isinstance(value.get("reading"), dict) \
                or not isinstance(value["reading"].get("usage"), dict):
            raise ProviderError("idle", "Open Grok Bot to load usage")
        usage = value["reading"]["usage"]
        plan = _plan_label(usage)
        used = num(usage.get("percentUsed"))
        if used is None:
            raise ProviderError("idle", "Grok Bot reported no usage yet")
        reset = fmt_date(usage.get("nextResetMs"))
        if reset is not None and as_utc(reset) < now:
            # The reading belongs to the previous period.
            return [UsageWindow(label="7D", used_percent=0.0, resets_at=None,
                                window_seconds=604800)], plan
        windows = [UsageWindow(label="7D",
                               used_percent=min(100.0, max(0.0, used)),
                               resets_at=reset, window_seconds=604800)]
        od = usage.get("onDemand")
        if isinstance(od, dict):
            limit = num(od.get("limitCents"))
            if limit is not None and limit > 0:
                spent = num(od.get("usedCents")) or 0.0
                windows.append(UsageWindow.balance(
                    "EXTRA", left=max(0.0, limit - spent) / 100,
                    total=limit / 100, unit="USD", resets_at=reset))
        return windows, plan

    def fetch(self):
        def go():
            return GrokBotSource.read()
        return single(self.info, go)
