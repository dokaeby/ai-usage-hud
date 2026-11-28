"""OAuth token refresh — port of Sources/Phosphor/AuthRefresh.swift.

Refreshes Codex (`~/.codex/auth.json` or $CODEX_HOME) and Grok CLI
(`~/.grok/auth.json`) access tokens through each tool's official OAuth
endpoint and writes the updated auth.json atomically (tmp + replace,
preserving the file mode, default 0600). Cooldown state lives in
`support_file("auth-refresh.json")` and never contains tokens.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .core import token_refresh as tr
from .core.token_refresh import (Cooldown, applying_codex_refresh,
                                 applying_grok_refresh, codex_access_expiry,
                                 grok_client_id, grok_entry, grok_expiry,
                                 jwt_expiry, needs_refresh)
from .fmt import date as fmt_date
from .model import ProviderError, as_utc, utcnow
from .paths import support_file
from .providers.http_util import http_raw

_log = logging.getLogger("ai_usage_hud.auth_refresh")

STATE_FILE = "auth-refresh.json"


@dataclass
class Access:
    token: str
    account_id: Optional[str] = None

    # camelCase alias used by ported callers.
    @property
    def accountID(self):  # noqa: N802
        return self.account_id


def _read_json(path: Path) -> Optional[dict]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def _atomic_write_json(obj: dict, path: Path) -> None:
    """Write JSON atomically, preserving the existing file mode (0600 default)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o600
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        pass
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    data = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class AuthRefresh:
    """Port of the AuthRefresh actor. One instance per process is fine;
    a lock serialises refresh attempts."""

    def __init__(self, state_path: Optional[Path] = None):
        self._state_path = state_path or support_file(STATE_FILE)
        self._lock = threading.Lock()

    # -- public ---------------------------------------------------------

    def codex_access(self, home: Optional[Path] = None, force: bool = False) -> Access:
        home = Path(home) if home else self._codex_home()
        return self._token("codex", home / "auth.json", force=force)

    def grok_access(self, file: Optional[Path] = None, force: bool = False) -> Access:
        file = Path(file) if file else Path.home() / ".grok" / "auth.json"
        return self._token("grok", file, force=force)

    # -- internals ------------------------------------------------------

    @staticmethod
    def _codex_home() -> Path:
        import os
        env = os.environ.get("CODEX_HOME")
        return Path(env) if env else Path.home() / ".codex"

    def _cooldown_key(self, provider: str, path: Path) -> str:
        return f"{provider}:{path}"

    def _cooldown(self, key: str) -> Cooldown:
        return tr.get_cooldown(key, path=self._state_path)

    def _save_cooldown(self, key: str, cd: Cooldown) -> None:
        tr.put_cooldown(key, cd, path=self._state_path)

    def _missing_message(self, provider: str) -> str:
        return ("Codex not logged in with ChatGPT" if provider == "codex"
                else "Grok CLI not logged in")

    def _current_access(self, provider: str, auth: dict) -> Optional[Access]:
        if provider == "codex":
            tokens = auth.get("tokens") if isinstance(auth.get("tokens"), dict) else {}
            token = tokens.get("access_token")
            if isinstance(token, str) and token:
                return Access(token=token, account_id=tokens.get("account_id"))
            return None
        found = grok_entry(auth)
        if found:
            token = found[1].get("key")
            if isinstance(token, str) and token:
                return Access(token=token)
        return None

    def _expiry(self, provider: str, auth: dict):
        if provider == "codex":
            return codex_access_expiry(auth)
        found = grok_entry(auth)
        return grok_expiry(found[1]) if found else None

    def _refresh_token(self, provider: str, auth: dict) -> Optional[str]:
        if provider == "codex":
            tokens = auth.get("tokens") if isinstance(auth.get("tokens"), dict) else {}
            v = tokens.get("refresh_token")
            return v if isinstance(v, str) else None
        found = grok_entry(auth)
        if not found:
            return None
        v = found[1].get("refresh_token")
        return v if isinstance(v, str) else None

    def _apply(self, provider: str, auth: dict, response: dict) -> Optional[dict]:
        if provider == "codex":
            return applying_codex_refresh(auth, response)
        found = grok_entry(auth)
        if not found:
            return None
        return applying_grok_refresh(auth, found[0], response)

    def _post(self, provider: str, auth: dict, refresh: str) -> tuple:
        """-> (status, parsed-obj-or-text). status 0 on transport failure."""
        if provider == "codex":
            status, body = http_raw(
                tr.CODEX_URL, method="POST",
                headers={"Content-Type": "application/json",
                         "Accept": "application/json",
                         "User-Agent": "phosphor-hud/0.2"},
                data={"client_id": tr.CODEX_CLIENT_ID,
                      "grant_type": "refresh_token",
                      "refresh_token": refresh},
                timeout=15)
        else:
            found = grok_entry(auth)
            client_id = grok_client_id(found[0], found[1]) if found else None
            if not client_id:
                raise ProviderError("parse", "Grok auth.json has no OIDC client id")
            form = urllib.parse.urlencode({
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
            })
            status, body = http_raw(
                tr.GROK_URL, method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded",
                         "Accept": "application/json",
                         "User-Agent": "phosphor-hud/0.2"},
                data=form, timeout=15)
        text = body.decode("utf-8", errors="replace")
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def _token(self, provider: str, path: Path, force: bool = False) -> Access:
        with self._lock:
            key = self._cooldown_key(provider, path)
            auth = _read_json(path)
            if auth is None:
                raise ProviderError("notConfigured", self._missing_message(provider))

            def fresh_enough() -> bool:
                if force:
                    return False
                access = self._current_access(provider, auth)
                if access is None:
                    return False
                return not needs_refresh(self._expiry(provider, auth))

            if fresh_enough():
                return self._current_access(provider, auth)

            refresh = self._refresh_token(provider, auth)
            if not refresh:
                access = self._current_access(provider, auth)
                if access is not None and not needs_refresh(
                        self._expiry(provider, auth), leeway=0):
                    return access
                raise ProviderError("expired", "login expired")

            cd = self._cooldown(key)
            now = utcnow()
            if not cd.can_attempt(now):
                access = self._current_access(provider, auth)
                if access is not None and not needs_refresh(
                        self._expiry(provider, auth), leeway=0):
                    return access
                raise ProviderError("expired", "login expired")

            # Reload immediately before the request so a concurrent
            # official-CLI refresh wins the race.
            fresh = _read_json(path)
            if fresh is None:
                raise ProviderError("notConfigured", self._missing_message(provider))
            auth = fresh
            used_refresh = self._refresh_token(provider, auth)
            if not used_refresh:
                raise ProviderError("expired", "login expired")
            if not force:
                access = self._current_access(provider, auth)
                if access is not None and not needs_refresh(
                        self._expiry(provider, auth)):
                    return access

            status, obj = self._post(provider, auth, used_refresh)
            kind = tr.classify(status, obj if isinstance(obj, str) else json.dumps(obj))

            if kind == "success":
                if not isinstance(obj, dict):
                    cd.record_transient(now)
                    self._save_cooldown(key, cd)
                    raise ProviderError("parse", "token refresh: not an object")
                # If the official CLI rotated the refresh token while we were
                # in flight, keep the disk file.
                disk = _read_json(path)
                if disk is not None and self._refresh_token(provider, disk) != used_refresh:
                    cd.record_success(utcnow())
                    self._save_cooldown(key, cd)
                    access = self._current_access(provider, disk)
                    if access is not None:
                        return access
                    raise ProviderError("expired", "login expired")
                updated = self._apply(provider, auth, obj)
                if updated is None:
                    cd.record_transient(utcnow())
                    self._save_cooldown(key, cd)
                    raise ProviderError("parse", "token refresh: missing access_token")
                try:
                    _atomic_write_json(updated, path)
                except OSError as e:
                    cd.record_transient(utcnow())
                    self._save_cooldown(key, cd)
                    raise ProviderError("http", status=0, message=str(e)) from e
                cd.record_success(utcnow())
                self._save_cooldown(key, cd)
                access = self._current_access(provider, updated)
                if access is None:
                    raise ProviderError("parse",
                                        "token refresh: write succeeded but access token missing")
                return access

            if kind == "permanent":
                cd.record_permanent(now)
                self._save_cooldown(key, cd)
                access = self._current_access(provider, auth)
                if access is not None and not needs_refresh(
                        self._expiry(provider, auth), leeway=0):
                    return access
                raise ProviderError("expired", "login expired")

            # transient
            cd.record_transient(now)
            self._save_cooldown(key, cd)
            access = self._current_access(provider, auth)
            if access is not None and not needs_refresh(
                    self._expiry(provider, auth), leeway=0):
                return access
            raise ProviderError("http", status=status if status else 503)


_shared: Optional[AuthRefresh] = None
_shared_lock = threading.Lock()


def shared() -> AuthRefresh:
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = AuthRefresh()
        return _shared
