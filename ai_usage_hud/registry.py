"""Provider registry — port of Registry.swift.

Which catalog providers are installed on this machine and which the user
turned on. Native readers (Claude, Codex, …) always run; this decides the
rest, so the HUD only shows what you actually use unless more are switched
on in Providers → More Providers.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from .core.catalog import DataSource, Detector, ProviderCatalog, ProviderSelection
from .core.profiles import ProfilesConfig
from .prefs import Prefs
from .providers import extras as provider_extras
from .providers import shell

_log = logging.getLogger("ai_usage_hud.registry")


class ProviderRegistry:
    NATIVE = frozenset({"claude", "codex", "antigravity", "grok", "grokbot",
                        "copilot", "muse"})

    def __init__(self, prefs: Optional[Prefs] = None):
        self.prefs = prefs or Prefs()
        self.detected: dict = {}
        self.detected_at = None
        self.profiles: list = []
        self.profile_problems: list = []

    @property
    def extras(self) -> list:
        """Catalog providers beyond the native readers."""
        return [s for s in ProviderCatalog.all() if s.id not in self.NATIVE]

    @property
    def enabled_extras(self) -> list:
        on = set(ProviderSelection.enabled(
            catalog=self.extras, detected=set(self.detected.keys()),
            overrides=self.prefs.provider_overrides))
        return [s for s in self.extras if s.id in on]

    def is_enabled(self, pid: str) -> bool:
        return self.prefs.provider_overrides.get(
            pid, pid in self.detected)

    def toggle(self, pid: str) -> None:
        overrides = self.prefs.provider_overrides
        overrides[pid] = not self.is_enabled(pid)
        self.prefs.provider_overrides = overrides

    def rescan(self) -> None:
        """Re-check installs (cheap file checks) and API keys (vault
        attributes only, never the secret)."""
        all_found = Detector().detected()
        for spec in ProviderCatalog.all():
            if DataSource.API_KEY not in spec.sources:
                continue
            env = spec.api_key_env
            if env and os.environ.get(env):
                all_found[spec.id] = f"${env}"
            elif provider_extras.APIKeys.exists(spec):
                all_found[spec.id] = "key in vault"
        # Screen-only services (Gemini web, Google AI credits, Cursor…) count
        # as "in use" once their billing screen has been read into
        # billing-screens.json.
        try:
            from .accounts import screen_readings_all
            screens = screen_readings_all()
        except Exception:  # noqa: BLE001
            screens = {}
        for spec in ProviderCatalog.all():
            if all_found.get(spec.id) is None and screens.get(spec.id) is not None:
                all_found[spec.id] = "billing-screens.json"
        self.detected = all_found
        from .model import utcnow
        self.detected_at = utcnow()
        self.load_profiles()

    def load_profiles(self) -> None:
        result = ProfilesConfig.load()
        self.profiles = result.profiles
        self.profile_problems = result.problems
