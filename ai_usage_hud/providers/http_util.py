"""HTTP helpers — port of the `HTTP` enum + `Shell` plumbing in Providers.swift.

`http_json` raises `model.ProviderError`:
  - 401/403            -> kind="expired"
  - other non-2xx      -> kind="http", status=<code>
  - network failure    -> kind="http", status=0
  - bad/missing JSON   -> kind="parse"

Tokens and keys are never logged.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Optional

from ..log import get_logger
from ..model import ProviderError, ProviderSnapshot, ProviderInfo, ProviderState

_log = get_logger("providers.http")

USER_AGENT = "ai-usage-hud/0.1"


def http_json(url: str, headers: Optional[dict] = None, timeout: int = 15,
              method: str = "GET", data=None) -> dict:
    """GET/POST JSON. `data` may be bytes/str or a dict (sent as JSON)."""
    status, body = http_raw(url, headers=headers, timeout=timeout,
                            method=method, data=data)
    if status in (401, 403):
        raise ProviderError("expired", "login expired")
    if not (200 <= status < 300):
        raise ProviderError("http", status=status)
    try:
        obj = json.loads(body.decode("utf-8"))
    except Exception:
        raise ProviderError("parse", "not JSON") from None
    if not isinstance(obj, dict):
        raise ProviderError("parse", "not an object")
    return obj


def http_raw(url: str, headers: Optional[dict] = None, timeout: int = 15,
             method: str = "GET", data=None) -> tuple:
    """Low-level request -> (status, body bytes). Network errors -> (0, b"").

    Never raises for HTTP status or transport problems; callers classify.
    """
    hdrs = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    body = None
    if data is not None:
        if isinstance(data, (dict, list)):
            body = json.dumps(data).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(data, str):
            body = data.encode("utf-8")
        else:
            body = bytes(data)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            payload = e.read()
        except Exception:
            payload = b""
        return e.code, payload
    except Exception as e:  # noqa: BLE001 — URLError, timeout, TLS, etc.
        _log.debug("http_raw %s failed: %s", url.split("?")[0], type(e).__name__)
        return 0, b""


def http_post_json(url: str, payload: dict, headers: Optional[dict] = None,
                  timeout: int = 15) -> tuple:
    """POST a JSON body -> (status, parsed dict or raw text)."""
    status, body = http_raw(url, headers=headers, timeout=timeout,
                            method="POST", data=payload)
    text = body.decode("utf-8", errors="replace")
    try:
        obj = json.loads(text)
    except Exception:
        obj = None
    return status, obj if obj is not None else text


def single(info: ProviderInfo, fn, now=None) -> ProviderSnapshot:
    """Port of `UsageSource.single`: run `fn()` -> (windows, plan?) and wrap
    the result or the error into one ProviderSnapshot."""
    from ..model import utcnow
    now = now or utcnow()
    try:
        result = fn()
        windows, plan = result if isinstance(result, tuple) else (result, None)
        return ProviderSnapshot(info=info,
                                state=ProviderState(kind="ok", windows=list(windows or []),
                                                    plan=plan),
                                updated_at=now)
    except ProviderError as e:
        return ProviderSnapshot(info=info, state=e.state, updated_at=now)
    except Exception as e:  # noqa: BLE001
        _log.warning("fetch %s failed: %s", info.id, e)
        return ProviderSnapshot(info=info,
                                state=ProviderState(kind="error", message=str(e)),
                                updated_at=now)


def idle(info: ProviderInfo, message: str, plan: Optional[str] = None,
         now=None) -> ProviderSnapshot:
    """A signed-in-but-nothing-to-count snapshot (Swift `.idle(msg, plan:)`)."""
    from ..model import utcnow
    return ProviderSnapshot(info=info,
                            state=ProviderState(kind="idle", message=message, plan=plan),
                            updated_at=now or utcnow())


def unavailable(info: ProviderInfo, message: str, now=None) -> ProviderSnapshot:
    from ..model import utcnow
    return ProviderSnapshot(info=info,
                            state=ProviderState(kind="unavailable", message=message),
                            updated_at=now or utcnow())
