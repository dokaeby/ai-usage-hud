"""API list prices — port of PhosphorCore/Pricing.swift.

Prices come from LiteLLM's public `model_prices_and_context_window.json`,
cached at `cache_file("litellm-prices.json")` and refreshed when missing or
older than 24 h. Nothing is guessed: a model missing from the table has no
price.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..paths import cache_file
from ..fmt import jnum
from .token_usage import TokenUsage

log = logging.getLogger("ai_usage_hud.core.pricing")

SOURCE_URL = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
MAX_AGE = 24 * 3600
_TIMEOUT = 15

_TAG_RE = re.compile(r"\[[^\]]*\]$")
_DATE_RE = re.compile(r"[-@]\d{8}$")
_ISO_DATE_RE = re.compile(r"-\d{4}-\d{2}-\d{2}$")
_LATEST_RE = re.compile(r"-latest$")


@dataclass(frozen=True)
class ModelPrice:
    """USD per token."""
    input: float
    output: float
    cache_read: Optional[float] = None
    cache_write: Optional[float] = None

    # camelCase aliases matching the Swift field names.
    @property
    def cacheRead(self) -> Optional[float]:  # noqa: N802
        return self.cache_read

    @property
    def cacheWrite(self) -> Optional[float]:  # noqa: N802
        return self.cache_write


def _prices_path() -> Path:
    return cache_file("litellm-prices.json")


class PriceTable:
    def __init__(self, prices: Optional[dict] = None):
        self.prices: dict = dict(prices or {})

    @classmethod
    def from_litellm_json(cls, data: bytes) -> "PriceTable":
        root = json.loads(data.decode("utf-8"))
        if not isinstance(root, dict):
            raise ValueError("LiteLLM price list is not a JSON object")
        out = {}
        for k, v in root.items():
            if k == "sample_spec" or not isinstance(v, dict):
                continue
            i = jnum(v.get("input_cost_per_token"))
            o = jnum(v.get("output_cost_per_token"))
            # jnum returns 0.0 for missing — but Swift required NSNumber present.
            # Keep the same strictness: both keys must be numeric.
            if not isinstance(v.get("input_cost_per_token"), (int, float)) or \
               not isinstance(v.get("output_cost_per_token"), (int, float)):
                continue
            out[k.lower()] = ModelPrice(
                input=float(i), output=float(o),
                cache_read=(float(v["cache_read_input_token_cost"])
                            if isinstance(v.get("cache_read_input_token_cost"), (int, float)) else None),
                cache_write=(float(v["cache_creation_input_token_cost"])
                             if isinstance(v.get("cache_creation_input_token_cost"), (int, float)) else None),
            )
        return cls(out)

    @property
    def is_empty(self) -> bool:
        return not self.prices

    def price_for(self, model: str) -> Optional[ModelPrice]:
        """Exact name first, then without a provider prefix, a date stamp, or
        a "[1m]"-style tag. If those miss, a suffix match finds official list
        prices stored under `openai.gpt-…` or `vendor/gpt-…` keys. Regional
        markups (azure/eu, …) are a last resort."""
        for key in self.candidates(model):
            p = self.prices.get(key)
            if p is not None:
                return p
        return self._suffix_match(model)

    # camelCase alias used by callers ported from Swift.
    def price(self, model: str) -> Optional[ModelPrice]:
        return self.price_for(model)

    def _suffix_match(self, model: str) -> Optional[ModelPrice]:
        want = (self.candidates(model) or [model.lower()])[0]
        if not want:
            return None
        best = None  # (rank, ModelPrice)
        for k, p in self.prices.items():
            last = k.rsplit("/", 1)[-1]
            if not (last == want or k.endswith("." + want) or k.endswith("/" + want)):
                continue
            if k == want or k == "openai/" + want:
                rank = 0
            elif k.startswith("openai/") or k.startswith("openai.") or k.startswith("global.openai."):
                rank = 1
            elif k.startswith("azure/eu/") or k.startswith("azure/apac/") or k.startswith("azure/us/"):
                rank = 8
            else:
                rank = 4
            if best is None or rank < best[0]:
                best = (rank, p)
        return best[1] if best else None

    @staticmethod
    def candidates(model: str) -> list:
        m = (model or "").lower().strip()
        out = [m]
        mm = _TAG_RE.sub("", m)
        if mm != m:
            m = mm
            out.append(m)
        if "/" in m:
            m = m.rsplit("/", 1)[-1]
            out.append(m)
        for pattern in (_DATE_RE, _ISO_DATE_RE, _LATEST_RE):
            mm = pattern.sub("", m)
            if mm != m:
                m = mm
                out.append(m)
        out += [f"anthropic/{m}", f"openai/{m}", f"gemini/{m}"]
        seen = set()
        return [x for x in out if not (x in seen or seen.add(x))]

    def cost(self, usage: TokenUsage, model: str) -> Optional[float]:
        """API-equivalent cost in USD; the tool's own logged cost wins; None
        when the model has no price."""
        if usage.logged_cost is not None:
            return usage.logged_cost
        p = self.price_for(model)
        if p is None:
            return None
        return (usage.input * p.input + usage.output * p.output
                + usage.cache_read * (p.cache_read if p.cache_read is not None else p.input)
                + usage.cache_write * (p.cache_write if p.cache_write is not None else p.input))


def _fetch(url: str, timeout: int = _TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ai-usage-hud"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def load(refresh: bool = False) -> PriceTable:
    """Load the cached price table, fetching it when missing or stale (>24 h).

    Falls back to whatever is cached (or an empty table) on network failure.
    """
    path = _prices_path()
    stale = True
    if path.exists():
        try:
            stale = (time.time() - path.stat().st_mtime) > MAX_AGE
        except OSError:
            stale = True
    if refresh or stale or not path.exists():
        try:
            data = _fetch(SOURCE_URL)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            log.info("fetched LiteLLM price table (%d bytes)", len(data))
        except Exception as e:  # noqa: BLE001 — keep the stale cache on failure
            log.warning("price table fetch failed: %s", e)
    try:
        return PriceTable.from_litellm_json(path.read_bytes())
    except Exception as e:  # noqa: BLE001
        log.warning("price table unreadable: %s", e)
        return PriceTable()
