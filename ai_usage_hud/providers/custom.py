"""Custom providers — port of CustomSource in Providers.swift.

`config_file("providers.json")` is a JSON array:

    [{"id": "perplexity", "name": "Perplexity", "color": "#20B8CD",
      "command": "~/.config/ai-usage-hud/scripts/perplexity.sh"}]

The command must print:

    {"plan": "Pro", "windows": [{"kind": "quota", "label": "1D", "used": 42,
      "resetsAt": "2026-11-25T00:00:00Z", "windowSeconds": 86400},
     {"kind": "balance", "left": 1200, "total": 5000, "unit": "credits"},
     {"kind": "meter", "used": 820000, "unit": "tokens"}]}

A sample file is created on first run when absent.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Optional

from ..fmt import date as fmt_date, num, window_label
from ..model import ProviderError, ProviderInfo, UsageWindow, provider_info_lookup
from ..paths import config_file
from . import shell
from .http_util import single

_log = logging.getLogger("ai_usage_hud.providers.custom")

PROVIDERS_FILE = "providers.json"

SAMPLE = [
    {
        "id": "perplexity",
        "name": "Perplexity",
        "color": "#20B8CD",
        "command": "~/.config/ai-usage-hud/scripts/perplexity.sh",
    }
]


def providers_path() -> Path:
    return config_file(PROVIDERS_FILE)


def ensure_sample() -> None:
    p = providers_path()
    if p.exists():
        return
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(SAMPLE, indent=2) + "\n", encoding="utf-8")
    except OSError as e:
        _log.warning("could not write sample providers.json: %s", e)


def load_entries() -> list:
    ensure_sample()
    try:
        obj = json.loads(providers_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in obj if isinstance(e, dict)] if isinstance(obj, list) else []


def _windows_from(obj: dict) -> list:
    out = []
    for w in obj.get("windows") or []:
        if not isinstance(w, dict):
            continue
        secs = num(w.get("windowSeconds"))
        label = w.get("label") if isinstance(w.get("label"), str) else None
        if not label:
            label = window_label(secs)
        reset = fmt_date(w.get("resetsAt"))
        unit = w.get("unit") if isinstance(w.get("unit"), str) else ""
        kind = w.get("kind") if isinstance(w.get("kind"), str) else "quota"
        if kind == "balance":
            left = num(w.get("left"))
            if left is None:
                continue
            out.append(UsageWindow.balance(label, left=left, total=num(w.get("total")),
                                           unit=unit, resets_at=reset,
                                           window_seconds=secs))
        elif kind == "meter":
            used = num(w.get("used"))
            if used is None:
                continue
            out.append(UsageWindow.meter(label, used=used, unit=unit,
                                         resets_at=reset, window_seconds=secs))
        else:
            used = num(w.get("used"))
            if used is None:
                continue
            out.append(UsageWindow(label=label, used_percent=used,
                                   resets_at=reset, window_seconds=secs))
    return out


class _EntrySource:
    """One custom entry -> one ProviderSnapshot."""

    def __init__(self, entry: dict):
        self.entry = entry
        self.id = str(entry.get("id") or "")
        self.info = provider_info_lookup(
            self.id,
            name=entry.get("name") if isinstance(entry.get("name"), str) else None,
            color_hex=entry.get("color") if isinstance(entry.get("color"), str) else None)

    def fetch(self):
        cmd = self.entry.get("command")
        if not isinstance(cmd, str) or not cmd:
            def missing():
                raise ProviderError("notConfigured", "no command")
            return single(self.info, missing)
        cmd = cmd.replace("~", str(Path.home()), 1) if cmd.startswith("~") else cmd

        def go():
            if sys.platform == "win32":
                raw = shell.run(cmd, timeout=30).stdout  # string -> cmd /c
            else:
                raw = shell.run(["/bin/sh", "-c", cmd], timeout=30).stdout
            try:
                obj = json.loads(raw)
            except ValueError:
                raise ProviderError("parse", "command did not print JSON") from None
            if not isinstance(obj, dict):
                raise ProviderError("parse", "command did not print JSON")
            windows = _windows_from(obj)
            if not windows:
                raise ProviderError("parse", "no windows")
            plan = obj.get("plan") if isinstance(obj.get("plan"), str) else None
            return windows, plan
        return single(self.info, go)


class CustomSource:
    """Fetches every entry in providers.json."""

    def entries(self) -> list:
        return [_EntrySource(e) for e in load_entries() if e.get("id")]

    def fetch_all(self) -> list:
        return [s.fetch() for s in self.entries()]

    def fetch(self) -> list:
        return self.fetch_all()
