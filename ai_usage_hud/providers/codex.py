"""Codex (ChatGPT plan) usage — port of CodexSource in Providers.swift.

Reads `$CODEX_HOME/auth.json` (or a profile's `home`), refreshes the access
token through auth.openai.com when needed (see auth_refresh.py), then calls
the same `wham/usage` endpoint Codex CLI uses.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from .. import auth_refresh
from ..fmt import date as fmt_date, num, window_label
from ..model import ProviderError, ProviderInfo, UsageWindow, provider_info_lookup
from .http_util import http_json, single

USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"


def _codex_home(home: Optional[str] = None) -> Path:
    if home:
        return Path(home).expanduser()
    env = os.environ.get("CODEX_HOME")
    return Path(env).expanduser() if env else Path.home() / ".codex"


class CodexSource:
    def __init__(self, info: Optional[ProviderInfo] = None,
                 home: Optional[str] = None, prefs=None):
        self.info = info or provider_info_lookup("codex")
        self.home = home
        self.prefs = prefs

    def _headers(self, access: auth_refresh.Access) -> dict:
        h = {"Authorization": f"Bearer {access.token}",
             "User-Agent": "codex-cli"}
        if access.account_id:
            h["ChatGPT-Account-Id"] = access.account_id
        return h

    def load(self):
        home = _codex_home(self.home)
        access = auth_refresh.shared().codex_access(home=home)
        try:
            obj = http_json(USAGE_URL, headers=self._headers(access))
        except ProviderError as e:
            if e.kind != "expired":
                raise
            fresh = auth_refresh.shared().codex_access(home=home, force=True)
            merged = auth_refresh.Access(
                token=fresh.token,
                account_id=fresh.account_id or access.account_id)
            obj = http_json(USAGE_URL, headers=self._headers(merged))

        rl = obj.get("rate_limit") if isinstance(obj.get("rate_limit"), dict) else {}
        windows = []
        for key in ("primary_window", "secondary_window"):
            w = rl.get(key)
            if not isinstance(w, dict):
                continue
            u = num(w.get("used_percent"))
            if u is None:
                continue
            secs = num(w.get("limit_window_seconds"))
            reset = fmt_date(w.get("reset_at"))
            if reset is None:
                after = num(w.get("reset_after_seconds"))
                if after:
                    from ..model import utcnow
                    from datetime import timedelta
                    reset = utcnow() + timedelta(seconds=after)
            windows.append(UsageWindow(label=window_label(secs),
                                       used_percent=u, resets_at=reset,
                                       window_seconds=secs))
        if not windows:
            raise ProviderError("parse", "no rate_limit windows")
        # A null slot means that window isn't running; keep the 5H row at 0%.
        if not any(w.label == "5H" for w in windows) and (
                ("primary_window" in rl and rl["primary_window"] is None)
                or ("secondary_window" in rl and rl["secondary_window"] is None)):
            windows.insert(0, UsageWindow(label="5H", used_percent=0,
                                         resets_at=None, window_seconds=18000,
                                         active_session=False))
        plan = obj.get("plan_type")
        plan = plan.capitalize() if isinstance(plan, str) and plan else None
        return windows, plan

    def fetch(self) -> "object":
        return single(self.info, self.load)
