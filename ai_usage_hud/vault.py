"""Secret storage — Windows Credential Manager via keyring, env/file fallback.

Service names match the original: "Phosphor: <provider-id>" and
"Claude Code-credentials[-suffix]" style entries are read-only (never written).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from .log import get_logger
from .paths import support_dir

_log = get_logger("vault")
_file_cache: Optional[dict] = None


def _file() -> Path:
    return support_dir() / "vault.json"


def _load_file() -> dict:
    global _file_cache
    if _file_cache is None:
        try:
            _file_cache = json.loads(_file().read_text(encoding="utf-8"))
        except Exception:
            _file_cache = {}
    return _file_cache


def _save_file(data: dict) -> None:
    global _file_cache
    _file_cache = data
    try:
        p = _file()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(p)
    except Exception as exc:
        _log.warning("vault file write failed: %s", exc)


def get(service: str) -> Optional[str]:
    """Read a secret. Order: env var AI_USAGE_HUD_<SERVICE> → keyring → vault.json."""
    env_key = "AI_USAGE_HUD_" + "".join(c if c.isalnum() else "_" for c in service).upper()
    env = os.environ.get(env_key)
    if env:
        return env
    try:
        import keyring
        val = keyring.get_password("ai-usage-hud", service)
        if val:
            return val
    except Exception:
        pass
    return _load_file().get(service)


def set(service: str, secret: str) -> bool:
    try:
        import keyring
        keyring.set_password("ai-usage-hud", service, secret)
        return True
    except Exception as exc:
        _log.info("keyring unavailable (%s); using file vault", exc)
    data = _load_file()
    data[service] = secret
    _save_file(data)
    return True


def delete(service: str) -> None:
    try:
        import keyring
        keyring.delete_password("ai-usage-hud", service)
    except Exception:
        pass
    data = _load_file()
    if service in data:
        del data[service]
        _save_file(data)


def has(service: str) -> bool:
    return get(service) is not None
