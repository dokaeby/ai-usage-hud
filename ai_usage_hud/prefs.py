"""Preferences — JSON-backed port of Model.swift Prefs (UserDefaults → prefs.json)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .paths import config_file

PREFS_FILE = config_file("prefs.json")

DEFAULTS = {
    "theme": "clean",
    "compact": False,
    "opacity": 1.0,
    "clickThrough": False,
    "showUnavailable": False,
    "hiddenProviders": [],
    "refreshSeconds": 180.0,
    "claudeResetCredits": False,
    "providerOverrides": {},
    "showChart": False,
    "showDevStats": False,
    "chartCost": True,
    "rowOrder": [],
    "collapsedGroups": [],
    "hudUserSized": False,
    "hudWidth": 0.0,
    "hudHeight": 0.0,
    "language": "english",
    "logoPromptAnswered": False,
}

# language choices: english | korean | system
LANGUAGES = ("english", "korean", "system")


class Prefs:
    def __init__(self, path: Optional[Path] = None):
        self._path = path or PREFS_FILE
        self._data = dict(DEFAULTS)
        self._listeners = []
        self.load()

    def load(self) -> None:
        try:
            if self._path.exists():
                data = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._data.update({k: v for k, v in data.items() if k in DEFAULTS})
        except Exception:
            pass

    def save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self._path)
        except Exception:
            pass

    def on_change(self, fn) -> None:
        self._listeners.append(fn)

    def _set(self, key: str, value) -> None:
        self._data[key] = value
        self.save()
        for fn in self._listeners:
            try:
                fn(key, value)
            except Exception:
                pass

    # --- properties ---
    @property
    def theme(self) -> str: return self._data["theme"]
    @theme.setter
    def theme(self, v): self._set("theme", v)

    @property
    def compact(self) -> bool: return self._data["compact"]
    @compact.setter
    def compact(self, v): self._set("compact", bool(v))

    @property
    def opacity(self) -> float: return float(self._data["opacity"])
    @opacity.setter
    def opacity(self, v): self._set("opacity", float(v))

    @property
    def click_through(self) -> bool: return self._data["clickThrough"]
    @click_through.setter
    def click_through(self, v): self._set("clickThrough", bool(v))

    @property
    def show_unavailable(self) -> bool: return self._data["showUnavailable"]
    @show_unavailable.setter
    def show_unavailable(self, v): self._set("showUnavailable", bool(v))

    @property
    def hidden(self) -> set:
        return set(self._data["hiddenProviders"])

    @hidden.setter
    def hidden(self, v): self._set("hiddenProviders", sorted(v))

    @property
    def refresh_seconds(self) -> float: return float(self._data["refreshSeconds"])
    @refresh_seconds.setter
    def refresh_seconds(self, v): self._set("refreshSeconds", float(v))

    @property
    def claude_reset_credits(self) -> bool: return self._data["claudeResetCredits"]
    @claude_reset_credits.setter
    def claude_reset_credits(self, v): self._set("claudeResetCredits", bool(v))

    @property
    def provider_overrides(self) -> dict: return dict(self._data["providerOverrides"])
    @provider_overrides.setter
    def provider_overrides(self, v): self._set("providerOverrides", dict(v))

    @property
    def show_chart(self) -> bool: return self._data["showChart"]
    @show_chart.setter
    def show_chart(self, v): self._set("showChart", bool(v))

    @property
    def show_dev_stats(self) -> bool: return self._data["showDevStats"]
    @show_dev_stats.setter
    def show_dev_stats(self, v): self._set("showDevStats", bool(v))

    @property
    def chart_cost(self) -> bool: return self._data["chartCost"]
    @chart_cost.setter
    def chart_cost(self, v): self._set("chartCost", bool(v))

    @property
    def row_order(self) -> list: return list(self._data["rowOrder"])
    @row_order.setter
    def row_order(self, v): self._set("rowOrder", list(v))

    @property
    def collapsed_groups(self) -> set:
        return set(self._data["collapsedGroups"])
    @collapsed_groups.setter
    def collapsed_groups(self, v): self._set("collapsedGroups", sorted(v))

    @property
    def hud_user_sized(self) -> bool: return self._data["hudUserSized"]
    @hud_user_sized.setter
    def hud_user_sized(self, v): self._set("hudUserSized", bool(v))

    @property
    def hud_width(self) -> float: return float(self._data["hudWidth"])
    @hud_width.setter
    def hud_width(self, v): self._set("hudWidth", float(v))

    @property
    def hud_height(self) -> float: return float(self._data["hudHeight"])
    @hud_height.setter
    def hud_height(self, v): self._set("hudHeight", float(v))

    @property
    def language(self) -> str: return self._data["language"]
    @language.setter
    def language(self, v): self._set("language", v if v in LANGUAGES else "english")

    @property
    def logo_prompt_answered(self) -> bool: return self._data["logoPromptAnswered"]
    @logo_prompt_answered.setter
    def logo_prompt_answered(self, v): self._set("logoPromptAnswered", bool(v))

    # raw access for misc keys
    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def set(self, key: str, value) -> None:
        self._data[key] = value
        self.save()

    def hide_provider(self, pid: str) -> None:
        from .core.provider_visibility import hiding
        self.hidden = hiding(pid, self.hidden)

    def show_provider(self, pid: str) -> None:
        from .core.provider_visibility import showing
        self.hidden = showing(pid, self.hidden)
