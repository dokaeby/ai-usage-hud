"""Catalog-sourced providers — port of ExtraSources.swift + APIKeys.

Every reader is honest about what it can see: a provider with no usage API
shows as "installed" with whatever its billing screen said.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .. import vault
from ..core.catalog import DataSource
from ..fmt import date as fmt_date, num
from ..model import ProviderError, ProviderInfo, ProviderSnapshot, \
    ProviderState, UsageWindow, provider_info_lookup, utcnow
from . import shell
from .http_util import http_json, single, idle, unavailable

_log = logging.getLogger("ai_usage_hud.providers.extras")

_IS_WIN = sys.platform == "win32"


# ---------------------------------------------------------------------------
# API keys (env var first, then the vault's "Phosphor: <id>" item)
# ---------------------------------------------------------------------------

class APIKeys:
    @staticmethod
    def key(spec) -> Optional[str]:
        env = getattr(spec, "api_key_env", None)
        if env:
            v = os.environ.get(env)
            if v:
                return v
        try:
            svc = spec.keychain_service
        except Exception:
            svc = f"Phosphor: {spec.id}"
        v = vault.get(svc)
        return v or None

    @staticmethod
    def exists(spec) -> bool:
        env = getattr(spec, "api_key_env", None)
        if env and os.environ.get(env):
            return True
        try:
            svc = spec.keychain_service
        except Exception:
            svc = f"Phosphor: {spec.id}"
        return vault.has(svc)

    @staticmethod
    def how_to(spec) -> str:
        env = getattr(spec, "api_key_env", None)
        try:
            svc = spec.keychain_service
        except Exception:
            svc = f"Phosphor: {spec.id}"
        prefix = f"Set ${env} or " if env else ""
        return f"{prefix}store the key as \"{svc}\""


def _info(spec) -> ProviderInfo:
    return provider_info_lookup(spec.id)


def source_for(spec, evidence: Optional[str], logs_snapshot) -> object:
    """Port of `ExtraSources.source(for:evidence:logs:)`."""
    sid = spec.id
    if sid == "ollama":
        return OllamaSource(spec)
    if sid == "lmstudio":
        return LMStudioSource(spec)
    if sid == "openrouter":
        return OpenRouterSource(spec)
    if sid == "openai-api":
        return OpenAICostSource(spec)
    if sid == "anthropic-api":
        return AnthropicCostSource(spec)
    if sid == "gemini-api":
        return GeminiAPISource(spec)
    if sid == "vertex":
        return VertexSource(spec)
    if DataSource.LOCAL_LOGS in _sources(spec):
        return LogUsageSource(spec, evidence, logs_snapshot)
    return InstalledSource(spec, evidence)


def _sources(spec) -> frozenset:
    return spec.sources or frozenset()


# ---------------------------------------------------------------------------
# Installed-only (no public usage API)
# ---------------------------------------------------------------------------

class InstalledSource:
    """No public usage API: show that it's installed; plan/price/next bill
    come from billing-screens.json."""

    def __init__(self, spec, evidence: Optional[str]):
        self.spec = spec
        self.evidence = evidence
        self.info = _info(spec)

    def fetch(self) -> ProviderSnapshot:
        screen_only = getattr(self.spec, "screen_only", False)
        if self.evidence == "billing-screens.json":
            msg = "No usage API · plan/price from its billing screen (hover)"
        elif self.evidence:
            msg = f"Installed ({self.evidence}) · no usage API — hover for billing screen"
        elif screen_only:
            billing = getattr(self.spec, "billing_url", None) or "its settings page"
            msg = f"Web only · read {billing} into billing-screens.json"
        else:
            machine = "this PC" if _IS_WIN else "this Mac"
            msg = f"Turned on · not found on {machine}"
        if self.evidence is None and not screen_only:
            return unavailable(self.info, msg)
        return idle(self.info, msg)


# ---------------------------------------------------------------------------
# Local session logs (Gemini CLI, Cline, Roo Code)
# ---------------------------------------------------------------------------

class LogUsageSource:
    def __init__(self, spec, evidence: Optional[str], logs_snapshot):
        self.spec = spec
        self.evidence = evidence
        self.logs = logs_snapshot
        self.info = _info(spec)

    def fetch(self) -> ProviderSnapshot:
        sid = self.spec.id
        snap = self.logs
        week = (getattr(snap, "week", {}) or {}).get(sid) if snap else None
        scanned_at = getattr(snap, "scanned_at", None) if snap else None
        tokens = getattr(week, "tokens", 0) if week else 0
        if not week or tokens <= 0:
            why = ("Scanning local logs…" if scanned_at is None
                   else "Installed · no token usage in its logs (35 days)")
            if self.evidence is None:
                return unavailable(self.info, why)
            return idle(self.info, why)
        today = (getattr(snap, "today", {}) or {}).get(sid)
        today_tokens = getattr(today, "tokens", 0) if today else 0
        cost = getattr(week, "cost", 0.0) or 0.0
        windows = [
            UsageWindow.meter("TODAY", used=float(today_tokens), unit="tokens"),
            UsageWindow.meter("7D", used=float(tokens), unit="tokens"),
        ]
        if cost > 0:
            windows.append(UsageWindow.meter("7D EST", used=cost, unit="usd"))
        return ProviderSnapshot(info=self.info,
                                state=ProviderState(kind="ok", windows=windows,
                                                    plan="local logs"))


# ---------------------------------------------------------------------------
# Google
# ---------------------------------------------------------------------------

class GeminiAPISource:
    """Gemini API (AI Studio key). Google offers no usage/billing endpoint for
    API keys, so this only confirms the key works."""

    def __init__(self, spec):
        self.spec = spec
        self.info = _info(spec)

    def fetch(self):
        def go():
            key = APIKeys.key(self.spec)
            if not key:
                raise ProviderError("notConfigured", APIKeys.how_to(self.spec))
            obj = http_json(
                "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                headers={"x-goog-api-key": key})
            models = obj.get("models")
            n = len(models) if isinstance(models, list) else 0
            raise ProviderError(
                "idle",
                f"Key works ({n} models) · Google reports usage only in AI Studio "
                "(aistudio.google.com/usage)")
        return single(self.info, go)


class VertexSource:
    """Vertex AI through gcloud's own configuration. Spend needs a Cloud
    Billing BigQuery export, so this reports whether gcloud is set up."""

    _GCLOUD_EXTRA = [
        r"C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin",
        r"C:\Program Files\Google\Cloud SDK\google-cloud-sdk\bin",
    ] if _IS_WIN else [
        "/opt/homebrew/share/google-cloud-sdk/bin",
        str(Path.home() / "google-cloud-sdk" / "bin"),
    ]

    def __init__(self, spec):
        self.spec = spec
        self.info = _info(spec)

    def fetch(self):
        def go():
            bin_ = shell.which("gcloud", extra=self._GCLOUD_EXTRA)
            if not bin_:
                raise ProviderError("notConfigured", "gcloud not installed")
            project = shell.try_run([bin_, "config", "get-value", "project"],
                                    timeout=15)
            if project is None:
                raise ProviderError("idle",
                                    "gcloud found but not working (reinstall the Cloud SDK)")
            project = project.strip()
            if not project or project == "(unset)":
                raise ProviderError("idle", "gcloud works · no project set")
            raise ProviderError(
                "idle",
                "gcloud project set · Vertex spend is only in Cloud Billing "
                "(BigQuery export)")
        return single(self.info, go)


# ---------------------------------------------------------------------------
# Local model servers (free; shows what's installed and loaded)
# ---------------------------------------------------------------------------

def _model_name(row: dict) -> Optional[str]:
    raw = row.get("name") or row.get("model")
    if isinstance(raw, str) and raw:
        return raw
    return None


def _unique(names):
    seen = set()
    out = []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


class OllamaSource:
    def __init__(self, spec):
        self.spec = spec
        self.info = _info(spec)

    def fetch(self):
        def go():
            base = os.environ.get("OLLAMA_HOST")
            if base:
                base = base if base.startswith("http") else f"http://{base}"
            else:
                base = "http://127.0.0.1:11434"
            try:
                tags = http_json(base.rstrip("/") + "/api/tags", timeout=10)
            except ProviderError:
                raise ProviderError("idle", "Installed · server not running") from None
            try:
                ps = http_json(base.rstrip("/") + "/api/ps", timeout=10)
            except ProviderError:
                ps = {}
            installed_rows = tags.get("models") if isinstance(tags.get("models"), list) else []
            ps_rows = ps.get("models") if isinstance(ps.get("models"), list) else []
            installed = _unique([n for n in (_model_name(r) for r in installed_rows
                                           if isinstance(r, dict)) if n])
            loaded = _unique([n for n in (_model_name(r) for r in ps_rows
                                        if isinstance(r, dict)) if n])
            vram = sum(num(r.get("size_vram")) or 0.0 for r in ps_rows
                       if isinstance(r, dict))
            inst = UsageWindow.meter("INSTALLED", used=float(len(installed)),
                                     unit="models")
            inst.detail = "l10n:ollama.installed"
            inst.tags = installed
            run_w = UsageWindow.meter("LOADED", used=float(len(loaded)),
                                      unit="in RAM")
            run_w.detail = "l10n:ollama.loaded"
            run_w.tags = loaded
            windows = [inst, run_w]
            if vram > 0:
                windows.append(UsageWindow.meter("VRAM", used=vram / 1_073_741_824,
                                                  unit="GB"))
            return windows, "Local · free"
        return single(self.info, go)


class LMStudioSource:
    def __init__(self, spec):
        self.spec = spec
        self.info = _info(spec)

    def fetch(self):
        def go():
            try:
                obj = http_json("http://127.0.0.1:1234/v1/models", timeout=10)
            except ProviderError:
                raise ProviderError("idle", "Installed · server not running") from None
            data = obj.get("data")
            n = len(data) if isinstance(data, list) else 0
            return [UsageWindow.meter("MODELS", used=float(n), unit="available")], \
                "Local · free"
        return single(self.info, go)


# ---------------------------------------------------------------------------
# API keys you give the app
# ---------------------------------------------------------------------------

class OpenRouterSource:
    """`GET /api/v1/key` (limit, usage) and `/api/v1/credits` (balance)."""

    BASE = "https://openrouter.ai/api/v1/"

    def __init__(self, spec):
        self.spec = spec
        self.info = _info(spec)

    def fetch(self):
        def go():
            key = APIKeys.key(self.spec)
            if not key:
                raise ProviderError("notConfigured", APIKeys.how_to(self.spec))

            def get(path):
                obj = http_json(self.BASE + path,
                                headers={"Authorization": f"Bearer {key}"})
                data = obj.get("data")
                return data if isinstance(data, dict) else {}

            windows = []
            try:
                c = get("credits")
                total = num(c.get("total_credits"))
                used = num(c.get("total_usage"))
                if total is not None and used is not None:
                    windows.append(UsageWindow.balance("CREDIT",
                                                       left=total - used,
                                                       total=total, unit="usd"))
            except ProviderError:
                pass
            k = get("key")
            limit = num(k.get("limit"))
            if limit is not None and limit > 0:
                left = num(k.get("limit_remaining"))
                if left is not None:
                    windows.append(UsageWindow.balance("KEY", left=left,
                                                       total=limit, unit="usd"))
            daily = num(k.get("usage_daily"))
            if daily is not None:
                windows.append(UsageWindow.meter("1D", used=daily, unit="usd"))
            monthly = num(k.get("usage_monthly"))
            if monthly is not None:
                windows.append(UsageWindow.meter("30D", used=monthly, unit="usd"))
            else:
                usage = num(k.get("usage"))
                if usage is not None:
                    windows.append(UsageWindow.meter("ALL", used=usage, unit="usd"))
            if not windows:
                raise ProviderError("idle", "Key works · nothing to report")
            plan = "Free tier" if k.get("is_free_tier") is True else "Pay as you go"
            return windows, plan
        return single(self.info, go)


def _month_start() -> datetime:
    """First of the current month, local time (Swift MonthRange.start)."""
    n = datetime.now().astimezone()
    return n.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


class OpenAICostSource:
    """OpenAI organisation costs (`/v1/organization/costs`), Admin key only."""

    URL = "https://api.openai.com/v1/organization/costs"

    def __init__(self, spec):
        self.spec = spec
        self.info = _info(spec)

    def fetch(self):
        def go():
            key = APIKeys.key(self.spec)
            if not key:
                raise ProviderError("notConfigured", APIKeys.how_to(self.spec))
            total = 0.0
            page = None
            pages = 0
            start_ts = int(_month_start().timestamp())
            while True:
                q = {"start_time": str(start_ts), "bucket_width": "1d",
                     "limit": "31"}
                if page:
                    q["page"] = page
                url = self.URL + "?" + urllib.parse.urlencode(q)
                obj = http_json(url, headers={"Authorization": f"Bearer {key}"})
                for b in obj.get("data") or []:
                    if not isinstance(b, dict):
                        continue
                    for res in b.get("results") or []:
                        if isinstance(res, dict):
                            amt = res.get("amount")
                            if isinstance(amt, dict):
                                total += num(amt.get("value")) or 0.0
                page = obj.get("next_page") if obj.get("has_more") is True else None
                pages += 1
                if not page or pages >= 5:
                    break
            return [UsageWindow.meter("MONTH", used=total, unit="usd")], \
                "API · this month"
        return single(self.info, go)


class AnthropicCostSource:
    """Anthropic organisation cost report, Admin key only. Amounts arrive as
    decimal strings in cents."""

    URL = "https://api.anthropic.com/v1/organizations/cost_report"

    def __init__(self, spec):
        self.spec = spec
        self.info = _info(spec)

    def fetch(self):
        def go():
            key = APIKeys.key(self.spec)
            if not key:
                raise ProviderError("notConfigured", APIKeys.how_to(self.spec))
            starting = _month_start().isoformat(timespec="seconds")
            cents = 0.0
            page = None
            pages = 0
            while True:
                q = {"starting_at": starting, "limit": "31"}
                if page:
                    q["page"] = page
                url = self.URL + "?" + urllib.parse.urlencode(q)
                obj = http_json(url, headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                })
                for b in obj.get("data") or []:
                    if not isinstance(b, dict):
                        continue
                    for res in b.get("results") or []:
                        if isinstance(res, dict):
                            cents += num(res.get("amount")) or 0.0
                page = obj.get("next_page") if obj.get("has_more") is True else None
                pages += 1
                if not page or pages >= 5:
                    break
            return [UsageWindow.meter("MONTH", used=cents / 100, unit="usd")], \
                "API · this month"
        return single(self.info, go)


# ---------------------------------------------------------------------------
# Factory helpers used by registry/store
# ---------------------------------------------------------------------------

def all_sources(specs, detected: dict, logs_snapshot) -> list:
    """One fetchable object per enabled spec (port of fetchExtras' source list)."""
    return [source_for(spec, detected.get(spec.id), logs_snapshot)
            for spec in specs]
