"""GitHub/local dev activity — port of PhosphorCore/DevStats.swift.

Counts merged/opened PRs and commits via GitHub's search API queries
(dates in the machine's local tz rendered as ISO/UTC day strings).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..model import as_utc, utcnow
from .token_usage import local_tz, resolve_tz


@dataclass
class DevCounts:
    login: str
    merged_today: int = 0
    merged_7: int = 0
    merged_30: int = 0
    opened_today: int = 0
    opened_7: int = 0
    opened_30: int = 0
    commits_today: int = 0
    commits_7: int = 0
    commits_30: int = 0
    # Merged PRs and commits per week, newest first:
    # [last 7 days, 8–14 days ago, 15–21, 22–28].
    merged_weeks: list = field(default_factory=list)
    commit_weeks: list = field(default_factory=list)
    # Commits in local repositories (by your git email), counted separately
    # from GitHub.
    local_commits_7: Optional[int] = None
    local_commits_30: Optional[int] = None
    local_repos: Optional[int] = None
    fetched_at: Optional[datetime] = None

    # camelCase aliases matching the Swift field names.
    @property
    def mergedToday(self): return self.merged_today  # noqa: N802
    @property
    def merged7(self): return self.merged_7  # noqa: N802
    @property
    def merged30(self): return self.merged_30  # noqa: N802
    @property
    def openedToday(self): return self.opened_today  # noqa: N802
    @property
    def opened7(self): return self.opened_7  # noqa: N802
    @property
    def opened30(self): return self.opened_30  # noqa: N802
    @property
    def commitsToday(self): return self.commits_today  # noqa: N802
    @property
    def commits7(self): return self.commits_7  # noqa: N802
    @property
    def commits30(self): return self.commits_30  # noqa: N802
    @property
    def mergedWeeks(self): return self.merged_weeks  # noqa: N802
    @property
    def commitWeeks(self): return self.commit_weeks  # noqa: N802
    @property
    def localCommits7(self): return self.local_commits_7  # noqa: N802
    @property
    def localCommits30(self): return self.local_commits_30  # noqa: N802
    @property
    def localRepos(self): return self.local_repos  # noqa: N802
    @property
    def fetchedAt(self): return self.fetched_at  # noqa: N802

    @property
    def prs_per_week(self) -> float:
        """Merged PRs per week over the last 30 days."""
        return self.merged_30 / (30.0 / 7.0)

    @property
    def prsPerWeek(self) -> float:  # noqa: N802
        return self.prs_per_week

    @property
    def commits_per_week(self) -> float:
        return self.commits_30 / (30.0 / 7.0)

    @property
    def commitsPerWeek(self) -> float:  # noqa: N802
        return self.commits_per_week

    @staticmethod
    def trend(weeks: list):
        """This week against the average of the three weeks before (None until
        there's history). Returns (current, previous_average, change)."""
        if not weeks:
            return None
        cur = weeks[0]
        prev = weeks[1:]
        if not prev:
            return None
        avg = sum(prev) / len(prev)
        change = (cur - avg) / avg if avg > 0 else None
        return (cur, avg, change)


class GitHubQueries:
    """Search queries for GitHub's REST search API (dates in UTC, as GitHub
    interprets them)."""

    @staticmethod
    def _day(d: datetime) -> str:
        """yyyy-MM-dd in UTC."""
        return as_utc(d).strftime("%Y-%m-%d")

    @staticmethod
    def _start_of_day_local(now: datetime, tz) -> datetime:
        local = as_utc(now).astimezone(tz)
        return local.replace(hour=0, minute=0, second=0, microsecond=0)

    @staticmethod
    def all(login: str, now: Optional[datetime] = None, tz=None) -> list:
        now = as_utc(now) or utcnow()
        tz = resolve_tz(tz)
        today = GitHubQueries._start_of_day_local(now, tz)

        def ago(n: int) -> datetime:
            return now - timedelta(days=n)

        # local midnight, as a UTC timestamp
        t = today.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

        def day_range(a: int, b: int) -> str:
            return f"{GitHubQueries._day(ago(a))}..{GitHubQueries._day(ago(b))}"

        pr = f"author:{login} type:pr"
        cm = f"author:{login}"
        q = [
            {"key": "mergedToday", "endpoint": "search/issues",
             "q": f"{pr} is:merged merged:>={t}"},
            {"key": "merged7", "endpoint": "search/issues",
             "q": f"{pr} is:merged merged:>={GitHubQueries._day(ago(7))}"},
            {"key": "merged30", "endpoint": "search/issues",
             "q": f"{pr} is:merged merged:>={GitHubQueries._day(ago(30))}"},
            {"key": "openedToday", "endpoint": "search/issues",
             "q": f"{pr} created:>={t}"},
            {"key": "opened7", "endpoint": "search/issues",
             "q": f"{pr} created:>={GitHubQueries._day(ago(7))}"},
            {"key": "opened30", "endpoint": "search/issues",
             "q": f"{pr} created:>={GitHubQueries._day(ago(30))}"},
            {"key": "commitsToday", "endpoint": "search/commits",
             "q": f"{cm} author-date:>={t}"},
            {"key": "commits7", "endpoint": "search/commits",
             "q": f"{cm} author-date:>={GitHubQueries._day(ago(7))}"},
            {"key": "commits30", "endpoint": "search/commits",
             "q": f"{cm} author-date:>={GitHubQueries._day(ago(30))}"},
        ]
        for w in range(1, 4):
            q.append({"key": f"mergedW{w}", "endpoint": "search/issues",
                      "q": f"{pr} is:merged merged:{day_range(7 * w + 7, 7 * w + 1)}"})
            q.append({"key": f"commitsW{w}", "endpoint": "search/commits",
                      "q": f"{cm} author-date:{day_range(7 * w + 7, 7 * w + 1)}"})
        return q

    @staticmethod
    def counts(login: str, results: dict, at: Optional[datetime] = None) -> DevCounts:
        c = DevCounts(login=login, fetched_at=as_utc(at) or utcnow())
        c.merged_today = int(results.get("mergedToday", 0))
        c.merged_7 = int(results.get("merged7", 0))
        c.merged_30 = int(results.get("merged30", 0))
        c.opened_today = int(results.get("openedToday", 0))
        c.opened_7 = int(results.get("opened7", 0))
        c.opened_30 = int(results.get("opened30", 0))
        c.commits_today = int(results.get("commitsToday", 0))
        c.commits_7 = int(results.get("commits7", 0))
        c.commits_30 = int(results.get("commits30", 0))
        c.merged_weeks = [c.merged_7] + [int(results.get(f"mergedW{w}", 0)) for w in range(1, 4)]
        c.commit_weeks = [c.commits_7] + [int(results.get(f"commitsW{w}", 0)) for w in range(1, 4)]
        return c


class PRBenchmark:
    """Where merged-PRs-per-week sits against a published benchmark. No live
    leaderboard exists, and none is invented: this places you within
    LinearB's published tiers, nothing finer."""

    SOURCE = ("LinearB 2026 Software Engineering Benchmarks Report (8.1M PRs, "
              "4,800+ teams, 42 countries): Merge Frequency per dev/week — "
              "Elite > 2.0 (top 10%), Good 1.2–2.0 (top 30%), Fair 0.66–1.2 "
              "(top 60%), Needs focus < 0.66 (bottom 40%). Team-level rate; "
              "an individual estimate is approximate.")
    URL = "https://linearb.io/resources/engineering-benchmarks"

    # Band edges from the report: (PRs/week, top %).
    ANCHORS = [(0.0, 100.0), (0.66, 60.0), (1.2, 30.0), (2.0, 10.0)]

    @staticmethod
    def place(prs_per_week: float) -> dict:
        """Returns {"tier", "top_percent" (None above Elite), "label"}."""
        r = prs_per_week
        if r > 2.0:
            return {"tier": "Elite", "top_percent": None, "label": "Elite · Top 10%"}
        top = 100.0
        anchors = PRBenchmark.ANCHORS
        for i in range(len(anchors) - 1):
            a, b = anchors[i], anchors[i + 1]
            if a[0] <= r <= b[0]:
                top = a[1] + (b[1] - a[1]) * (r - a[0]) / (b[0] - a[0])
        tier = "Good" if r >= 1.2 else ("Fair" if r >= 0.66 else "Needs focus")
        pct = int(round(top))
        return {"tier": tier, "top_percent": pct,
                "label": f"{tier} · est. Top {pct}%"}


class ROI:
    """Subscription return: what your logged use would cost on the API,
    against what the plans cost."""

    @staticmethod
    def usd(amounts: dict, units_per_usd: dict) -> Optional[float]:
        """Converts {"KRW": 290000, "USD": 20} to USD with rates given as
        units per 1 USD; None if a rate is missing."""
        total = 0.0
        for cur, v in amounts.items():
            if cur.upper() == "USD":
                total += v
                continue
            r = units_per_usd.get(cur.upper())
            if not r or r <= 0:
                return None
            total += v / r
        return total

    @staticmethod
    def ratio(api_value_usd: float, spend_usd: float) -> Optional[float]:
        return api_value_usd / spend_usd if spend_usd > 0 and api_value_usd > 0 else None

    @staticmethod
    def per_pr(value: float, merged: int) -> Optional[float]:
        return value / merged if merged > 0 else None
