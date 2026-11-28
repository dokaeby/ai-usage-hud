"""Claude Code OAuth usage — port of ClaudeSource in Providers.swift.

Credentials come from `<configDir>/.credentials.json` first, then the OS
credential store read-only (Windows Credential Manager via keyring; the
macOS `security` CLI is never invoked here). Phosphor NEVER writes or
rotates the Claude login: an expired access token with a refresh token
beside it means "Claude Code hasn't run lately", so we raise the
`token-refresh-waiting` idle marker and the store falls back to logs.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Optional

from ..fmt import date as fmt_date, jnum, num
from ..model import (ProviderError, ProviderInfo, UsageWindow, as_utc,
                     provider_info_lookup, utcnow)
from .http_util import http_json, single

_log = logging.getLogger("ai_usage_hud.providers.claude")

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
USAGE_URL_CREDITS = USAGE_URL + "?cedar_ember=1&skip_spend=1"
BETA = "oauth-2025-04-20"
UA = "ai-usage-hud/0.1"

WAITING_MARKER = "token-refresh-waiting"
WAITING_MARKER_LEGACY = "토큰 갱신 대기 · 로컬 로그 유지"


def is_waiting(message: str) -> bool:
    from ..core.l10n import is_token_wait_marker
    return is_token_wait_marker(message) or (message or "").startswith(WAITING_MARKER_LEGACY)


def waiting_since(exp) -> str:
    from ..model import as_utc
    return f"{WAITING_MARKER} expired {int(as_utc(exp).timestamp())}"


def _read_json(path: Path) -> Optional[dict]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def _keyring_get(service: str) -> Optional[str]:
    """Read-only credential-store lookup. Never writes, never enumerates."""
    try:
        import keyring
        for user in (None, "default", ""):
            try:
                val = keyring.get_password(service, user)
            except TypeError:
                val = keyring.get_password(service, "default")
            if val:
                return val
    except Exception:
        pass
    return None


def keychain_services(config_dir: Optional[str] = None,
                      explicit: Optional[str] = None) -> list:
    """Known Claude Code credential item names (never `security dump-keychain`)."""
    if explicit:
        return [explicit]
    out = ["Claude Code-credentials"]
    if config_dir:
        digest = hashlib.sha256(str(config_dir).encode("utf-8")).hexdigest()[:8]
        derived = f"Claude Code-credentials-{digest}"
        if derived not in out:
            out.append(derived)
    return out


def _oauth_of(blob: dict) -> dict:
    o = blob.get("claudeAiOauth")
    return o if isinstance(o, dict) else blob


def _expiry_of(blob: dict) -> float:
    return jnum(_oauth_of(blob).get("expiresAt")) or 0.0


class ClaudeSource:
    def __init__(self, info: Optional[ProviderInfo] = None, prefs=None,
                 service: Optional[str] = None, config_dir: Optional[str] = None):
        self.info = info or provider_info_lookup("claude")
        self.prefs = prefs
        self.service = service
        self.config_dir = Path(config_dir).expanduser() if config_dir else None
        self._cached = None  # (token, plan, expires)

    # -- credentials ----------------------------------------------------

    def _credential_blobs(self) -> list:
        blobs = []
        cdir = self.config_dir or (Path.home() / ".claude")
        f = _read_json(cdir / ".credentials.json")
        if f:
            blobs.append(f)
        for svc in keychain_services(str(cdir), explicit=self.service):
            raw = _keyring_get(svc)
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    blobs.append(obj)
            except ValueError:
                continue
        return [b for b in blobs
                if isinstance(_oauth_of(b).get("accessToken"), str)]

    def credentials(self) -> tuple:
        """-> (access_token, plan, expires). Raises ProviderError."""
        if self._cached:
            token, plan, exp = self._cached
            if exp is None or (as_utc(exp) - utcnow()).total_seconds() > 60:
                return token, plan, exp
        candidates = self._credential_blobs()
        blob = max(candidates, key=_expiry_of, default=None)
        if blob is None:
            raise ProviderError("notConfigured", "Claude Code not logged in")
        oauth = _oauth_of(blob)
        token = oauth.get("accessToken")
        if not isinstance(token, str) or not token:
            raise ProviderError("notConfigured", "no Claude OAuth token")
        exp = fmt_date(oauth.get("expiresAt"))
        plan = (oauth.get("subscriptionType") or "")
        plan = plan.capitalize() if isinstance(plan, str) and plan else None
        if exp is not None and as_utc(exp) < utcnow():
            self._cached = None
            # Short-lived access token + a refresh token beside it: Claude
            # Code refreshes it itself when it runs. We wait and show logs.
            if isinstance(oauth.get("refreshToken"), str):
                raise ProviderError("idle", waiting_since(exp))
            raise ProviderError("expired", "login expired")
        self._cached = (token, plan, exp)
        return token, plan, exp

    # -- usage ------------------------------------------------------------

    def _usage_headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}",
                "anthropic-beta": BETA,
                "User-Agent": UA}

    def reset_credits(self):
        """Limit resets Claude has granted (only when the user turned this on)."""
        from ..core.alerts import Credit
        token, _, _ = self.credentials()
        obj = http_json(USAGE_URL_CREDITS, headers=self._usage_headers(token))
        ember = obj.get("cedar_ember")
        if not isinstance(ember, dict):
            raise ProviderError("parse", "not reported")
        if ember.get("eligible") is not True:
            reason = ember.get("ineligible_reason")
            raise ProviderError("parse",
                                f"not eligible: {reason}" if reason else "not eligible")
        out = []
        for g in ember.get("grants") or []:
            if not isinstance(g, dict) or g.get("paused") is True:
                continue
            left = jnum(g.get("resets_left"))
            if left <= 0:
                continue
            ends = fmt_date(g.get("ends_at"))
            if ends is not None and as_utc(ends) < utcnow():
                continue
            out.append(Credit(title="Limit reset", amount=f"×{int(left)}",
                              expires=ends))
        return out

    @staticmethod
    def windows_from(obj: dict) -> list:
        def window(key):
            w = obj.get(key)
            return w if isinstance(w, dict) else None

        out = []
        five = window("five_hour")
        five_used = num(five.get("utilization")) if five else None
        out.append(UsageWindow(
            label="5H",
            used_percent=five_used if five_used is not None else 0.0,
            resets_at=fmt_date(five.get("resets_at")) if five else None,
            window_seconds=18000,
            active_session=five is not None))
        w = window("seven_day")
        u = num(w.get("utilization")) if w else None
        if u is not None:
            out.append(UsageWindow(label="7D", used_percent=u,
                                   resets_at=fmt_date(w.get("resets_at")),
                                   window_seconds=604800))
        for key, label in (("seven_day_opus", "7D OPUS"),
                           ("seven_day_sonnet", "7D SONNET"),
                           ("seven_day_oauth_apps", "7D APPS"),
                           ("seven_day_cowork", "7D COWORK")):
            w = window(key)
            u = num(w.get("utilization")) if w else None
            if u is None:
                continue
            out.append(UsageWindow(label=label, used_percent=u,
                                   resets_at=fmt_date(w.get("resets_at")),
                                   window_seconds=604800))
        seen = {w.label for w in out}
        for l in obj.get("limits") or []:
            if not isinstance(l, dict) or l.get("kind") != "weekly_scoped":
                continue
            u = num(l.get("percent"))
            if u is None:
                continue
            scope = l.get("scope") if isinstance(l.get("scope"), dict) else {}
            model = scope.get("model") if isinstance(scope.get("model"), dict) else {}
            surface = scope.get("surface") if isinstance(scope.get("surface"), dict) else {}
            name = model.get("display_name") or surface.get("display_name") or "scoped"
            label = f"7D {str(name).upper()}"
            if label in seen:
                continue
            seen.add(label)
            out.append(UsageWindow(label=label, used_percent=u,
                                   resets_at=fmt_date(l.get("resets_at")),
                                   window_seconds=604800))
        return out

    def load(self):
        token, plan, _ = self.credentials()
        try:
            obj = http_json(USAGE_URL, headers=self._usage_headers(token))
        except ProviderError as e:
            if e.kind == "expired":
                # 401 on an unexpired token usually means Claude Code just
                # rotated it: re-read credentials once and retry.
                self._cached = None
                fresh, _, _ = self.credentials()
                if fresh == token:
                    raise
                obj = http_json(USAGE_URL, headers=self._usage_headers(fresh))
            else:
                raise
        windows = self.windows_from(obj)
        if not windows:
            raise ProviderError("parse", "no windows")
        return windows, plan

    def fetch(self) -> ProviderSnapshot:
        def go():
            windows, plan = self.load()
            return windows, plan
        return single(self.info, go)
