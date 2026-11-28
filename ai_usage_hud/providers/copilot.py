"""GitHub Copilot quota — port of CopilotSource in Providers.swift.

Uses the GitHub CLI's own login (`gh auth token`); the token is used for the
one request and never logged or stored.
"""
from __future__ import annotations

import logging
from typing import Optional

from ..fmt import date as fmt_date, num
from ..model import ProviderError, ProviderInfo, UsageWindow, provider_info_lookup
from . import shell
from .http_util import http_json, single

_log = logging.getLogger("ai_usage_hud.providers.copilot")

URL = "https://api.github.com/copilot_internal/user"


class CopilotSource:
    def __init__(self, info: Optional[ProviderInfo] = None, prefs=None):
        self.info = info or provider_info_lookup("copilot")
        self.prefs = prefs

    @staticmethod
    def _token() -> str:
        gh = shell.which("gh")
        if not gh:
            raise ProviderError("notConfigured", "GitHub CLI not logged in")
        try:
            token = shell.run([gh, "auth", "token"], timeout=10).stdout.strip()
        except ProviderError:
            token = ""
        if not token:
            raise ProviderError("notConfigured", "GitHub CLI not logged in")
        return token

    def load(self):
        token = self._token()
        obj = http_json(URL, headers={
            "Authorization": f"token {token}",
            "User-Agent": "ai-usage-hud",
        })
        snaps = obj.get("quota_snapshots") if isinstance(obj.get("quota_snapshots"), dict) else {}
        reset = fmt_date(obj.get("quota_reset_date_utc")) or fmt_date(obj.get("quota_reset_date"))
        windows = []
        for key, label in (("premium_interactions", "PREMIUM"),
                           ("chat", "CHAT"),
                           ("completions", "COMPL")):
            q = snaps.get(key)
            if not isinstance(q, dict) or q.get("unlimited") is True:
                continue
            entitled = num(q.get("entitlement"))
            if entitled is None or entitled <= 0:
                continue  # 0 = not part of this plan
            left = num(q.get("percent_remaining"))
            if left is None:
                continue
            windows.append(UsageWindow(label=label,
                                       used_percent=max(0.0, 100.0 - left),
                                       resets_at=reset, window_seconds=30 * 86400))
        if not windows:
            raise ProviderError("notConfigured",
                                "no Copilot plan on this GitHub account")
        sku = obj.get("access_type_sku")
        if isinstance(sku, str) and sku.lower().startswith("free"):
            plan = "Free"
        else:
            cp = obj.get("copilot_plan")
            if isinstance(cp, str) and cp:
                plan = "Individual" if cp == "individual" else cp.capitalize()
            else:
                plan = None
        return windows, plan

    def fetch(self):
        return single(self.info, self.load)
