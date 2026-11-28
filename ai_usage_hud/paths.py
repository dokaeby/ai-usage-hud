"""Filesystem locations — Windows-aware port of Model.swift Paths.

config  : user-editable JSON/themes/icons (~/.config/phosphor on macOS)
support : app state/history/ledger
cache   : price table, FX rates
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path


def _is_windows() -> bool:
    return sys.platform == "win32"


def _home() -> Path:
    return Path.home()


def config_dir() -> Path:
    if _is_windows():
        base = os.environ.get("APPDATA") or str(_home() / "AppData" / "Roaming")
        return Path(base) / "AIUsageHUD"
    return _home() / ".config" / "ai-usage-hud"


def support_dir() -> Path:
    if _is_windows():
        base = os.environ.get("LOCALAPPDATA") or str(_home() / "AppData" / "Local")
        return Path(base) / "AIUsageHUD"
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support" / "AIUsageHUD"
    return _home() / ".local" / "share" / "ai-usage-hud"


def cache_dir() -> Path:
    if _is_windows():
        base = os.environ.get("LOCALAPPDATA") or str(_home() / "AppData" / "Local")
        return Path(base) / "AIUsageHUD" / "Cache"
    if sys.platform == "darwin":
        return _home() / "Library" / "Caches" / "AIUsageHUD"
    return _home() / ".cache" / "ai-usage-hud"


CONFIG = config_dir()
SUPPORT = support_dir()
CACHE = cache_dir()

# Also probe the original Phosphor config so existing setups carry over.
PHOSPHOR_CONFIG = _home() / ".config" / "phosphor"
PHOSPHOR_SUPPORT = (
    (_home() / "Library" / "Application Support" / "Phosphor")
    if sys.platform == "darwin"
    else (_home() / ".config" / "phosphor-support")
)


def ensure_dirs() -> None:
    for d in (CONFIG, SUPPORT, CACHE):
        d.mkdir(parents=True, exist_ok=True)
    (CONFIG / "themes").mkdir(exist_ok=True)
    (CONFIG / "icons").mkdir(exist_ok=True)


def config_file(name: str) -> Path:
    return CONFIG / name


def support_file(name: str) -> Path:
    return SUPPORT / name


def cache_file(name: str) -> Path:
    return CACHE / name


def icon_path(pid: str) -> Path:
    # Provider ids can come from user JSON (providers.json) — keep the icon
    # filename inside the icons dir no matter what the id contains.
    safe = re.sub(r"[^A-Za-z0-9_.@-]", "_", pid)
    return CONFIG / "icons" / f"{safe}.png"


def vscode_hosts() -> list[str]:
    """VS Code-family editor data dirs under %APPDATA% (Windows) or
    ~/Library/Application Support (macOS)."""
    if _is_windows():
        base = Path(os.environ.get("APPDATA", _home() / "AppData" / "Roaming"))
        return [base / h for h in (
            "Code", "Code - Insiders", "Cursor", "Windsurf", "VSCodium", "Kiro",
        )]
    base = _home() / "Library" / "Application Support"
    return [base / h for h in (
        "Code", "Code - Insiders", "Cursor", "Windsurf", "VSCodium", "Kiro",
    )]


def cline_roots() -> dict[str, list]:
    """extension-id -> list of globalStorage task dirs for Cline/Roo."""
    hosts = vscode_hosts()
    return {
        "cline": [h / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "tasks"
                  for h in hosts],
        "roo": [h / "User" / "globalStorage" / "rooveterinaryinc.roo-cline" / "tasks"
                for h in hosts],
    }
