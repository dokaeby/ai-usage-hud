"""Shared OAuth refresh helpers — port of PhosphorCore/TokenRefresh.swift.

Pure JSON/date math for Codex (`~/.codex/auth.json`) and Grok CLI
(`~/.grok/auth.json`) token refresh. Cooldown state persists via
`support_file("auth-refresh.json")`.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from ..fmt import parse_iso
from ..model import as_utc, utcnow
from ..paths import support_file

log = logging.getLogger("ai_usage_hud.core.token_refresh")

CODEX_URL = "https://auth.openai.com/oauth/token"
# Public Codex CLI OAuth client id, as used by the official CLI.
CODEX_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"

# Official xAI OIDC token endpoint
# (https://auth.x.ai/.well-known/openid-configuration).
GROK_URL = "https://auth.x.ai/oauth2/token"

DEFAULT_LEEWAY = 5 * 60
PERMANENT_HOLD = 6 * 3600

REFRESH_STATE_FILE = "auth-refresh.json"


def _iso(dt: datetime, fractional: bool = False) -> str:
    dt = as_utc(dt)
    if fractional:
        return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso_tolerant(s: Optional[str]) -> Optional[datetime]:
    """ISO-8601 with optional fractional seconds (Swift TokenRefresh.parseISO)."""
    if not s:
        return None
    dt = parse_iso(s)
    if dt is not None:
        return as_utc(dt)
    # tolerate >3 fractional digits by truncating to milliseconds
    m = re.search(r"\.\d+", s)
    if m:
        digits = m.group(0)[1:]
        truncated = s[:m.start()] + "." + digits[:3] + s[m.end():]
        dt = parse_iso(truncated)
        if dt is not None:
            return as_utc(dt)
        plain = s[:m.start()] + s[m.end():]
        return as_utc(parse_iso(plain))
    return None


def jwt_expiry(jwt: str) -> Optional[datetime]:
    """`exp` claim from an unsigned JWT payload. None when not a JWT."""
    parts = jwt.split(".")
    if len(parts) < 2:
        return None
    mid = parts[1].replace("-", "+").replace("_", "/")
    pad = (4 - len(mid) % 4) % 4
    mid += "=" * pad
    try:
        data = base64.b64decode(mid)
        obj = json.loads(data.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    exp = obj.get("exp")
    if isinstance(exp, bool):
        return None
    if isinstance(exp, (int, float)):
        return datetime.fromtimestamp(float(exp), tz=timezone.utc)
    if isinstance(exp, str):
        try:
            return datetime.fromtimestamp(float(exp), tz=timezone.utc)
        except ValueError:
            return None
    return None


def needs_refresh(expiry: Optional[datetime], now: Optional[datetime] = None,
                  leeway: float = DEFAULT_LEEWAY) -> bool:
    if expiry is None:
        return False
    now = as_utc(now) or utcnow()
    return (as_utc(expiry) - now).total_seconds() <= leeway


def classify(status: int, body: str = "") -> str:
    """"success" | "transient" | "permanent"."""
    if 200 <= status < 300:
        return "success"
    lower = (body or "").lower()
    revoked = ("invalid_grant" in lower or "refresh_token_expired" in lower
               or "refresh_token_reused" in lower or "refresh_token_invalidated" in lower)
    if status in (401, 403):
        return "permanent"
    if status == 400 and revoked:
        return "permanent"
    if revoked:
        return "permanent"
    return "transient"


# ---------------------------------------------------------------------------
# Cooldown
# ---------------------------------------------------------------------------

@dataclass
class Cooldown:
    """Backoff so a revoked refresh token is not retried in a tight loop."""
    last_attempt: Optional[datetime] = None
    consecutive_failures: int = 0
    permanent_until: Optional[datetime] = None

    # camelCase aliases
    @property
    def lastAttempt(self): return self.last_attempt  # noqa: N802
    @property
    def consecutiveFailures(self): return self.consecutive_failures  # noqa: N802
    @property
    def permanentUntil(self): return self.permanent_until  # noqa: N802

    @staticmethod
    def delay(after_failures: int) -> float:
        """After 0 failures: immediately; then 1 min, 5 min, 15 min, 1 hour."""
        table = [0, 60, 300, 900, 3600]
        return table[min(max(0, after_failures), len(table) - 1)]

    def can_attempt(self, now: Optional[datetime] = None) -> bool:
        now = as_utc(now) or utcnow()
        until = as_utc(self.permanent_until)
        if until is not None and now < until:
            return False
        last = as_utc(self.last_attempt)
        if last is None:
            return True
        return (now - last).total_seconds() >= self.delay(self.consecutive_failures)

    def record_success(self, now: Optional[datetime] = None) -> None:
        self.last_attempt = as_utc(now) or utcnow()
        self.consecutive_failures = 0
        self.permanent_until = None

    def record_transient(self, now: Optional[datetime] = None) -> None:
        self.last_attempt = as_utc(now) or utcnow()
        self.consecutive_failures += 1

    def record_permanent(self, now: Optional[datetime] = None,
                         hold: float = PERMANENT_HOLD) -> None:
        self.last_attempt = as_utc(now) or utcnow()
        self.consecutive_failures += 1
        self.permanent_until = datetime.fromtimestamp(
            self.last_attempt.timestamp() + hold, tz=timezone.utc)

    # ---- persistence ------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "lastAttempt": self.last_attempt.timestamp() if self.last_attempt else None,
            "consecutiveFailures": self.consecutive_failures,
            "permanentUntil": self.permanent_until.timestamp() if self.permanent_until else None,
        }

    @staticmethod
    def from_dict(d: dict) -> "Cooldown":
        def _dt(v):
            if isinstance(v, (int, float)):
                return datetime.fromtimestamp(v, tz=timezone.utc)
            if isinstance(v, str):
                return as_utc(parse_iso_tolerant(v))
            return None
        return Cooldown(last_attempt=_dt(d.get("lastAttempt")),
                        consecutive_failures=int(d.get("consecutiveFailures", 0)),
                        permanent_until=_dt(d.get("permanentUntil")))


# ---------------------------------------------------------------------------
# auth.json merges
# ---------------------------------------------------------------------------

def _s(v) -> Optional[str]:
    return v if isinstance(v, str) else None


def _n(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


def applying_codex_refresh(auth: dict, response: dict,
                           now: Optional[datetime] = None) -> Optional[dict]:
    """Merge a Codex `/oauth/token` JSON response into `auth.json`, keeping
    unknown fields."""
    now = as_utc(now) or utcnow()
    access = _s(response.get("access_token"))
    if not access:
        return None
    auth = dict(auth)
    tokens = dict(auth.get("tokens") or {})
    tokens["access_token"] = access
    idt = _s(response.get("id_token"))
    if idt:
        tokens["id_token"] = idt
    refresh = _s(response.get("refresh_token"))
    if refresh:
        tokens["refresh_token"] = refresh
    auth["tokens"] = tokens
    auth["last_refresh"] = _iso(now)
    return auth


def applying_grok_refresh(auth: dict, entry_key: str, response: dict,
                          now: Optional[datetime] = None) -> Optional[dict]:
    """Merge a Grok OIDC token response into the named entry of `auth.json`,
    keeping unknown fields."""
    now = as_utc(now) or utcnow()
    entry = auth.get(entry_key)
    if not isinstance(entry, dict):
        return None
    access = _s(response.get("access_token"))
    if not access:
        return None
    entry = dict(entry)
    entry["key"] = access
    refresh = _s(response.get("refresh_token"))
    if refresh:
        entry["refresh_token"] = refresh
    seconds = _n(response.get("expires_in"))
    if seconds is not None and seconds > 0:
        expires = datetime.fromtimestamp(now.timestamp() + seconds, tz=timezone.utc)
    else:
        jwt = jwt_expiry(access)
        expires = jwt if jwt is not None else datetime.fromtimestamp(
            now.timestamp() + 3600, tz=timezone.utc)
    entry["expires_at"] = _iso(expires, fractional=True)
    auth = dict(auth)
    auth[entry_key] = entry
    return auth


def grok_entry(auth: dict) -> Optional[tuple]:
    """First usable Grok OIDC entry (has a `key` and usually a
    `refresh_token`). Returns (key, entry) or None."""
    for k, v in auth.items():
        if isinstance(v, dict):
            token = _s(v.get("key"))
            if token:
                return (k, v)
    return None


def grok_client_id(entry_key: str, entry: dict) -> Optional[str]:
    """Client id from the auth entry (`oidc_client_id`) or an
    `issuer::client_id` map key. None rather than inventing one."""
    if isinstance(entry, dict):
        cid = _s(entry.get("oidc_client_id"))
        if cid:
            return cid
    if "::" in entry_key:
        cid = entry_key.split("::", 1)[1].strip()
        if cid:
            return cid
    return None


def codex_access_expiry(auth: dict) -> Optional[datetime]:
    tokens = auth.get("tokens") if isinstance(auth, dict) else None
    if not isinstance(tokens, dict):
        return None
    at = _s(tokens.get("access_token"))
    return jwt_expiry(at) if at else None


def grok_expiry(entry: dict) -> Optional[datetime]:
    if isinstance(entry, dict):
        s = _s(entry.get("expires_at"))
        if s:
            return parse_iso_tolerant(s)
        k = _s(entry.get("key"))
        if k:
            return jwt_expiry(k)
    return None


# ---------------------------------------------------------------------------
# Cooldown persistence (auth-refresh.json)
# ---------------------------------------------------------------------------

def _state_path(path=None):
    return path or support_file(REFRESH_STATE_FILE)


def load_cooldowns(path=None) -> dict:
    """{"codex": {...}, "grok": {...}} cooldown records."""
    try:
        d = json.loads(_state_path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cooldowns(state: dict, path=None) -> None:
    p = _state_path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.warning("could not save auth-refresh state: %s", e)


def get_cooldown(provider: str, path=None) -> Cooldown:
    state = load_cooldowns(path)
    rec = state.get(provider)
    return Cooldown.from_dict(rec) if isinstance(rec, dict) else Cooldown()


def put_cooldown(provider: str, cooldown: Cooldown, path=None) -> None:
    state = load_cooldowns(path)
    state[provider] = cooldown.to_dict()
    save_cooldowns(state, path)
