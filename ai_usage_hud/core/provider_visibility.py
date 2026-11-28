"""Provider visibility set operations — port of PhosphorCore/ProviderVisibility.swift."""
from __future__ import annotations

from typing import Hashable, Iterable, Optional, Sequence, Set


def visible(ids: Iterable, hidden: Set) -> list:
    return [i for i in ids if i not in hidden]


def hiding(item, hidden: Set) -> Set:
    return set(hidden) | {item}


def showing(item, hidden: Set) -> Set:
    return set(hidden) - {item}


def visible_members(members: Sequence[str], hidden: Set[str]) -> list[str]:
    """Family members can be hidden one-by-one; a group with no remaining
    members disappears."""
    return visible(members, hidden)
