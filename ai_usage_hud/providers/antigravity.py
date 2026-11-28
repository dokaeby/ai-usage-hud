"""Antigravity (Google) usage — port of AntigravitySource in Providers.swift.

Runs `agy -p /usage --output-format json` with the CLI's own login. agy
prints the quota report without a model turn; Phosphor never touches
Google credentials.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Optional

from ..fmt import date as fmt_date, jnum, num
from ..model import ProviderError, ProviderInfo, UsageWindow, as_utc, \
    provider_info_lookup, utcnow
from ..paths import support_dir
from .http_util import single
from . import shell

_log = logging.getLogger("ai_usage_hud.providers.antigravity")


def workspace_dir() -> Path:
    return support_dir() / "agy"


def parse_report(obj: dict) -> tuple:
    """-> (windows, plan). Raises ProviderError."""
    if not isinstance(obj, dict) or obj.get("status") != "SUCCESS":
        why = ""
        resp = obj.get("response") if isinstance(obj, dict) else None
        if isinstance(resp, str):
            why = resp[:60]
        raise ProviderError("notConfigured",
                            f"Antigravity: {why}" if why else "no usage report")
    command = obj.get("command") if isinstance(obj.get("command"), dict) else {}
    data = command.get("data") if isinstance(command.get("data"), dict) else {}
    groups = data.get("groups")
    if not isinstance(groups, list):
        why = ""
        resp = obj.get("response")
        if isinstance(resp, str):
            why = resp[:60]
        raise ProviderError("notConfigured",
                            f"Antigravity: {why}" if why else "no usage report")

    windows = []
    for gi, group in enumerate(groups):
        if not isinstance(group, dict):
            continue
        # First group is Gemini models (plain labels); others get a suffix.
        name = str(group.get("name") or "").lower()
        suffix = ""
        if gi != 0 and "gemini" not in name:
            suffix = " CL·GPT" if ("claude" in name or "gpt" in name) else f" {gi + 1}"
        buckets = [b for b in (group.get("buckets") or []) if isinstance(b, dict)]
        buckets.sort(key=lambda b: 0 if b.get("window") == "5h" else 1)
        for bucket in buckets:
            left = num(bucket.get("remaining_fraction"))
            if left is None:
                continue
            w = str(bucket.get("window") or "")
            if w == "5h":
                label, secs = "5H", 18000.0
            elif w == "weekly":
                label, secs = "7D", 604800.0
            else:
                label, secs = w.upper(), None
            reset = fmt_date(bucket.get("reset_time"))
            if reset is not None and as_utc(reset).timestamp() < 86400:
                reset = None  # 1970 = window not started
            used = max(0.0, min(100.0, (1.0 - left) * 100.0))
            windows.append(UsageWindow(label=label + suffix, used_percent=used,
                                       resets_at=reset, window_seconds=secs))
    if not windows:
        raise ProviderError("notConfigured",
                            "no Antigravity quota on this account")
    return windows, None


class AntigravitySource:
    def __init__(self, info: Optional[ProviderInfo] = None, prefs=None):
        self.info = info or provider_info_lookup("antigravity")
        self.prefs = prefs

    def load(self):
        if shell.which("agy") is None:
            raise ProviderError("notConfigured", "Antigravity CLI not installed")
        try:
            workspace_dir().mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        try:
            raw = shell.run(["agy", "-p", "/usage", "--output-format", "json"],
                            timeout=90, cwd=workspace_dir(),
                            env={"AGY_CLI_DISABLE_AUTO_UPDATE": "true"}).stdout
        except ProviderError:
            raise ProviderError("notConfigured", "Antigravity not signed in") from None
        try:
            obj = json.loads(raw)
        except ValueError:
            raise ProviderError("parse", "agy usage report wasn't JSON") from None
        return parse_report(obj)

    def fetch(self):
        return single(self.info, self.load)
