"""Grok CLI (SuperGrok) usage — port of GrokSource in Providers.swift.

Reads `~/.grok/auth.json` (written by `grok login`), refreshes the OIDC
token when needed, then calls the CLI chat proxy billing endpoint.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .. import auth_refresh
from ..core import token_refresh as tr
from ..fmt import date as fmt_date, num, window_label
from ..model import ProviderError, ProviderInfo, UsageWindow, as_utc, utcnow, \
    provider_info_lookup
from .http_util import http_json, single

BILLING_URL = "https://cli-chat-proxy.grok.com/v1/billing?format=credits"


class GrokSource:
    def __init__(self, info: Optional[ProviderInfo] = None, prefs=None):
        self.info = info or provider_info_lookup("grok")
        self.prefs = prefs

    @staticmethod
    def auth_file() -> Path:
        return Path.home() / ".grok" / "auth.json"

    def _headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}",
                "x-xai-token-auth": "xai-grok-cli"}

    def load(self):
        file = self.auth_file()
        access = auth_refresh.shared().grok_access(file=file)
        try:
            obj = http_json(BILLING_URL, headers=self._headers(access.token))
        except ProviderError as e:
            if e.kind != "expired":
                raise
            fresh = auth_refresh.shared().grok_access(file=file, force=True)
            obj = http_json(BILLING_URL, headers=self._headers(fresh.token))

        cfg = obj.get("config") if isinstance(obj.get("config"), dict) else obj
        used = num(cfg.get("creditUsagePercent"))
        if used is None:
            od_used = cfg.get("onDemandUsed")
            od_cap = cfg.get("onDemandCap")
            u = num(od_used.get("val")) if isinstance(od_used, dict) else None
            cap = num(od_cap.get("val")) if isinstance(od_cap, dict) else None
            if u is not None and cap is not None and cap > 0:
                used = u / cap * 100
        period = cfg.get("currentPeriod") if isinstance(cfg.get("currentPeriod"), dict) else {}
        end = fmt_date(period.get("end")) or fmt_date(cfg.get("billingPeriodEnd"))
        start = fmt_date(period.get("start")) or fmt_date(cfg.get("billingPeriodStart"))
        # Early in a period Grok omits the percentage: an active period with
        # nothing reported is 0% used, not unknown.
        if used is None and start is not None and end is not None \
                and as_utc(start) <= utcnow() < as_utc(end):
            used = 0.0
        if used is None:
            raise ProviderError("parse", "no credit usage in billing response")
        secs = (end - start).total_seconds() if start and end else None
        window = UsageWindow(label=window_label(secs), used_percent=used,
                             resets_at=end, window_seconds=secs)
        raw_plan = obj.get("subscription_tier") or cfg.get("subscriptionTier")
        plan = raw_plan.capitalize() if isinstance(raw_plan, str) and raw_plan else None
        return [window], plan

    def fetch(self):
        return single(self.info, self.load)
