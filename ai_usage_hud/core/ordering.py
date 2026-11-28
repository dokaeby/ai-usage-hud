"""Row ordering — port of PhosphorCore/Ordering.swift.

Row order in the HUD: top-level units (a single row, or a whole family group)
and, inside a group, its members. A custom order (from dragging rows) wins;
anything not in it keeps the default order after the ones that are.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Sequence


@dataclass(frozen=True)
class ProviderFamily:
    id: str
    name: str
    # The row whose billing-screens.json entry holds the family's subscription
    # (counted once).
    billing_provider: str
    # Members in their default order.
    members: tuple

    @property
    def key(self) -> str:
        return f"group:{self.id}"


GOOGLE_FAMILY = ProviderFamily(
    id="google", name="Google AI", billing_provider="antigravity",
    members=("antigravity", "gemini", "gemini-app", "google-ai-credits",
             "gemini-api", "vertex"),
)

ALL_FAMILIES = [GOOGLE_FAMILY]


def family_of(row_id: str) -> Optional[ProviderFamily]:
    """The family of a row id ("gemini", or a profile id like "gemini@work")."""
    base = row_id.split("@", 1)[0]
    for f in ALL_FAMILIES:
        if base in f.members:
            return f
    return None


def unit_key(row_id: str) -> str:
    f = family_of(row_id)
    return f.key if f else row_id


def _idx(lst: Sequence[str], key: str) -> int:
    try:
        return list(lst).index(key)
    except ValueError:
        return 1 << 60


def _base(row_id: str) -> str:
    return row_id.split("@", 1)[0]


def sort(ids: Sequence[str], default_order: Sequence[str], custom: Sequence[str],
         name: Optional[Callable[[str], str]] = None) -> list[str]:
    """Port of `RowOrdering.sort`. `name` maps a row id to its display name."""
    if name is None:
        name = lambda x: x  # noqa: E731

    def unit_default(unit: str) -> int:
        for f in ALL_FAMILIES:
            if f.key == unit:
                return min((_idx(default_order, m) for m in f.members),
                           default=1 << 60)
        return _idx(default_order, _base(unit))

    def member_default(row_id: str) -> int:
        f = family_of(row_id)
        return _idx(f.members, _base(row_id)) if f else 0

    def cmp(a: str, b: str) -> int:
        ua, ub = unit_key(a), unit_key(b)
        if ua != ub:
            ka = (_idx(custom, ua), unit_default(ua), name(a))
            kb = (_idx(custom, ub), unit_default(ub), name(b))
            for x, y in zip(ka, kb):
                if x != y:
                    return -1 if x < y else 1
            return -1 if ua < ub else (1 if ua > ub else 0)
        ma = (_idx(custom, a), member_default(a))
        mb = (_idx(custom, b), member_default(b))
        for x, y in zip(ma, mb):
            if x != y:
                return -1 if x < y else 1
        na, nb = name(a), name(b)
        if na != nb:
            return -1 if na < nb else 1
        return 0

    from functools import cmp_to_key
    return sorted(ids, key=cmp_to_key(cmp))


def moved(keys: Sequence[str], key: str, to: int) -> list[str]:
    """Moves `key` within `keys` to `index` (clamped)."""
    if key not in keys:
        return list(keys)
    out = [k for k in keys if k != key]
    idx = max(0, min(to, len(out)))
    out.insert(idx, key)
    return out


def drop_index(dragged_mid: float, other_mids: Sequence[float]) -> int:
    """Where a dragged item lands: the number of other items whose middle is
    above its new middle."""
    return sum(1 for m in other_mids if m < dragged_mid)


def merge(custom: Sequence[str], scope: Sequence[str]) -> list[str]:
    """Saves a scope's new order into the custom list, keeping other scopes'
    entries."""
    s = set(scope)
    return list(scope) + [c for c in custom if c not in s]
