"""Public status feeds — port of PhosphorCore/ServiceStatus.swift.

Fetches Atlassian Statuspage `summary.json` (and compatible feeds) plus
Google Cloud's `incidents.json`, normalised into components + open incidents.
"""
from __future__ import annotations

import json
import logging
import urllib.request
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Optional

log = logging.getLogger("ai_usage_hud.core.service_status")

_TIMEOUT = 15


class HealthLevel(IntEnum):
    """Ordered worst→best is reversed: operational=0 is best."""
    OPERATIONAL = 0
    MAINTENANCE = 1
    DEGRADED = 2
    PARTIAL_OUTAGE = 3
    MAJOR_OUTAGE = 4

    @classmethod
    def from_statuspage(cls, s: str) -> "HealthLevel":
        s = (s or "").lower()
        if s in ("degraded_performance", "minor"):
            return cls.DEGRADED
        if s == "partial_outage":
            return cls.PARTIAL_OUTAGE
        if s in ("major_outage", "major", "critical"):
            return cls.MAJOR_OUTAGE
        if s in ("under_maintenance", "maintenance"):
            return cls.MAINTENANCE
        return cls.OPERATIONAL

    @property
    def label(self) -> str:
        return {
            HealthLevel.OPERATIONAL: "Operational",
            HealthLevel.MAINTENANCE: "Maintenance",
            HealthLevel.DEGRADED: "Degraded",
            HealthLevel.PARTIAL_OUTAGE: "Partial outage",
            HealthLevel.MAJOR_OUTAGE: "Major outage",
        }[self]


@dataclass
class Incident:
    name: str
    level: HealthLevel
    components: list = field(default_factory=list)


@dataclass
class FeedStatus:
    """One public status feed, normalised."""
    components: dict = field(default_factory=dict)   # name -> HealthLevel
    incidents: list = field(default_factory=list)    # [Incident]


@dataclass(frozen=True)
class ProviderHealth:
    level: HealthLevel
    summary: str
    page_url: str

    @property
    def pageURL(self) -> str:  # noqa: N802
        return self.page_url


FEEDS = {
    "anthropic": "https://status.claude.com/api/v2/summary.json",
    "openai": "https://status.openai.com/api/v2/summary.json",
    "github": "https://www.githubstatus.com/api/v2/summary.json",
    "xai": "https://status.x.ai/api/compat/summary.json",
    "windsurf": "https://status.windsurf.com/api/v2/summary.json",
    "googleCloud": "https://status.cloud.google.com/incidents.json",
}

PAGES = {
    "anthropic": "https://status.claude.com",
    "openai": "https://status.openai.com",
    "github": "https://www.githubstatus.com",
    "xai": "https://status.x.ai",
    "windsurf": "https://status.windsurf.com",
    "googleCloud": "https://status.cloud.google.com",
}


def fetch_feed(name: str, timeout: int = _TIMEOUT) -> bytes:
    """GET a status feed by key ("anthropic", "openai", ...). Raises on error."""
    url = FEEDS[name]
    req = urllib.request.Request(url, headers={"User-Agent": "ai-usage-hud"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def feed_url(feed) -> str:
    key = getattr(feed, "value", feed)
    return FEEDS[key]


def page_url(feed) -> str:
    key = getattr(feed, "value", feed)
    return PAGES[key]


def parse_statuspage(data: bytes) -> FeedStatus:
    """Atlassian Statuspage `summary.json` (and compatible feeds)."""
    o = json.loads(data.decode("utf-8"))
    if not isinstance(o, dict):
        raise ValueError("statuspage summary is not a JSON object")
    comps = {}
    for c in o.get("components") or []:
        if isinstance(c, dict) and isinstance(c.get("name"), str):
            comps[c["name"]] = HealthLevel.from_statuspage(c.get("status") or "")
    incidents = []
    for i in o.get("incidents") or []:
        if not isinstance(i, dict):
            continue
        st = i.get("status") or ""
        if st in ("resolved", "postmortem"):
            continue
        names = [c.get("name") for c in (i.get("components") or [])
                 if isinstance(c, dict) and isinstance(c.get("name"), str)]
        level = HealthLevel.from_statuspage(i.get("impact") or "minor")
        if level == HealthLevel.OPERATIONAL:
            level = HealthLevel.DEGRADED
        incidents.append(Incident(name=i.get("name") or "Incident",
                                  level=level, components=names))
    return FeedStatus(components=comps, incidents=incidents)


def parse_google_cloud(data: bytes) -> FeedStatus:
    """Google Cloud `incidents.json`: open incidents (no `end`) only."""
    arr = json.loads(data.decode("utf-8"))
    if not isinstance(arr, list):
        raise ValueError("google cloud incidents is not a JSON array")
    incidents = []
    for i in arr:
        if not isinstance(i, dict):
            continue
        end = i.get("end")
        if isinstance(end, str) and end:
            continue
        products = [p.get("title") for p in (i.get("affected_products") or [])
                    if isinstance(p, dict) and isinstance(p.get("title"), str)]
        sev = (i.get("severity") or "").lower()
        if sev == "high":
            level = HealthLevel.MAJOR_OUTAGE
        elif sev == "medium":
            level = HealthLevel.PARTIAL_OUTAGE
        else:
            level = HealthLevel.DEGRADED
        desc = i.get("external_desc") or ""
        name = desc.split("\n")[0].strip() if desc.split("\n")[0].strip() else "Incident"
        incidents.append(Incident(name=name, level=level, components=products))
    return FeedStatus(components={}, incidents=incidents)


def parse(data: bytes, feed) -> FeedStatus:
    key = getattr(feed, "value", feed)
    if key == "googleCloud":
        return parse_google_cloud(data)
    return parse_statuspage(data)


def _ci_contains(haystack: str, needle: str) -> bool:
    return needle.lower() in (haystack or "").lower()


def health_for(ref, feed_status: FeedStatus) -> Optional[ProviderHealth]:
    """How the parts of `feed` that matter to `ref` are doing; None when all
    is well."""
    components = tuple(ref.components)
    keywords = tuple(getattr(ref, "incident_keywords", ()))
    feed_key = getattr(getattr(ref, "feed", None), "value", getattr(ref, "feed", ""))

    def matches(name: str) -> bool:
        return any(_ci_contains(name, c) for c in components)

    worst = HealthLevel.OPERATIONAL
    notes = []
    for name, level in feed_status.components.items():
        if matches(name) and level > HealthLevel.OPERATIONAL:
            worst = max(worst, level)
            notes.append(f"{name}: {level.label}")
    for inc in feed_status.incidents:
        hit = any(matches(c) for c in inc.components) or \
            any(_ci_contains(inc.name, k) for k in keywords)
        if hit:
            worst = max(worst, inc.level)
            notes.append(inc.name)
    if worst <= HealthLevel.OPERATIONAL:
        return None
    return ProviderHealth(level=worst,
                          summary=" · ".join(notes[:3]),
                          page_url=page_url(feed_key))
