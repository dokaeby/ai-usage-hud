"""Dev stats service — port of DevStats.swift.

GitHub PRs and commits for the account the GitHub CLI is signed in to,
via `gh api` (gh's own login: Phosphor never sees the token), plus commits
in local repositories. Refreshed every 30 minutes.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from .core.dev_stats import DevCounts, GitHubQueries, PRBenchmark, ROI
from .model import as_utc, utcnow
from .paths import cache_file, support_file
from .providers import shell
from .providers.http_util import http_raw

_log = logging.getLogger("ai_usage_hud.dev_stats")

CACHE_FILE = "dev-stats.json"
FX_FILE = "fx-usd.json"
FX_URL = "https://open.er-api.com/v6/latest/USD"

REFRESH_AFTER = 1800  # 30 minutes


class DevStatsService:
    def __init__(self, demo: bool = False):
        self.demo = demo
        self.counts: Optional[DevCounts] = None
        self.problem: Optional[str] = None
        self.busy = False
        self.fx: dict = {}
        self.fx_date: Optional[str] = None
        self._lock = threading.Lock()
        if demo:
            # Sample numbers for screenshots (`--demo`): a made-up account,
            # never a real one.
            c = DevCounts(login="octocat")
            c.merged_today = 2
            c.merged_7 = 18
            c.merged_30 = 71
            c.opened_today = 3
            c.opened_7 = 21
            c.opened_30 = 77
            c.commits_today = 9
            c.commits_7 = 142
            c.commits_30 = 583
            c.merged_weeks = [18, 15, 21, 14]
            c.commit_weeks = [142, 131, 170, 119]
            c.local_commits_7 = 96
            c.local_commits_30 = 402
            c.local_repos = 6
            self.counts = c
            return
        self._load_cache()
        self._load_fx()

    # -- refresh ----------------------------------------------------------

    def refresh_if_due(self, force: bool = False) -> bool:
        """Refresh when due (>30 min since last fetch). Returns True when a
        refresh was started."""
        if self.demo:
            return False
        with self._lock:
            if self.busy:
                return False
            if not force and self.counts is not None and \
                    self.counts.fetched_at is not None and \
                    (utcnow() - as_utc(self.counts.fetched_at)).total_seconds() \
                    <= REFRESH_AFTER:
                return False
            self.busy = True
        threading.Thread(target=self._worker, daemon=True,
                         name="dev-stats").start()
        return True

    def _worker(self) -> None:
        try:
            self._update_fx_if_stale()
            gh = shell.which("gh")
            if not gh:
                self.problem = "GitHub CLI (gh) not installed"
                return
            login = shell.try_run([gh, "api", "user", "--jq", ".login"],
                                  timeout=15)
            login = (login or "").strip()
            if not login:
                self.problem = "gh isn't signed in (gh auth login)"
                return
            results = {}
            for q in GitHubQueries.all(login=login):
                # Search allows 30 requests a minute; 15 queries a refresh
                # stays well inside it.
                out = shell.try_run(
                    [gh, "api", "-X", "GET", q["endpoint"], "-f",
                     f"q={q['q']}", "--jq", ".total_count"], timeout=20)
                if out:
                    try:
                        results[q["key"]] = int(out.strip())
                    except ValueError:
                        pass
            if results.get("merged30") is None:
                self.problem = "GitHub search didn't answer"
                return
            c = GitHubQueries.counts(login=login, results=results)
            d7, d30, repos = self._local_commits()
            c.local_commits_7 = d7
            c.local_commits_30 = d30
            c.local_repos = repos
            self.counts = c
            self.problem = None
            try:
                path = support_file(CACHE_FILE)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(_counts_to_dict(c), indent=2),
                                encoding="utf-8")
            except OSError as e:
                _log.warning("could not save dev stats: %s", e)
        except Exception as e:  # noqa: BLE001
            self.problem = str(e)
            _log.warning("dev stats refresh failed: %s", e)
        finally:
            with self._lock:
                self.busy = False

    # -- local commits -----------------------------------------------------

    @staticmethod
    def _local_commits() -> tuple:
        """Commits by your git email in repositories directly under
        ~/Projects, ~/Developer, ~/code, ~/src (all branches,
        deduplicated)."""
        git = shell.which("git", extra=["/usr/bin/git", "/usr/bin"])
        if not git:
            return (0, 0, 0)
        email = shell.try_run([git, "config", "--global", "user.email"],
                              timeout=5)
        email = (email or "").strip()
        if not email:
            return (0, 0, 0)
        repos = []
        home = Path.home()
        for root in ("Projects", "Developer", "code", "src"):
            d = home / root
            try:
                names = [p for p in d.iterdir() if p.is_dir()]
            except OSError:
                continue
            for r in names:
                if (r / ".git").exists():
                    repos.append(r)
        d7 = d30 = 0
        for r in repos:
            for days, is_week in ((30, False), (7, True)):
                out = shell.try_run(
                    [git, "-C", str(r), "log", "--all",
                     f"--since={days} days ago", f"--author={email}",
                     "--format=%H"], timeout=15)
                n = len(set((out or "").split()))
                if is_week:
                    d7 += n
                else:
                    d30 += n
        return (d7, d30, len(repos))

    # -- exchange rates ----------------------------------------------------

    @staticmethod
    def _fx_path() -> Path:
        return cache_file(FX_FILE)

    def _load_fx(self) -> None:
        try:
            obj = json.loads(self._fx_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        rates = obj.get("rates") if isinstance(obj, dict) else None
        if isinstance(rates, dict):
            self.fx = {k: float(v) for k, v in rates.items()
                       if isinstance(v, (int, float))}
            upd = obj.get("time_last_update_utc")
            self.fx_date = upd if isinstance(upd, str) else None

    def _update_fx_if_stale(self) -> None:
        try:
            age = utcnow().timestamp() - self._fx_path().stat().st_mtime
        except OSError:
            age = None
        if age is not None and age < 86_400 and self.fx:
            return
        status, body = http_raw(FX_URL, timeout=15)
        if status != 200:
            return
        try:
            obj = json.loads(body.decode("utf-8"))
            rates = obj.get("rates")
            if not isinstance(rates, dict):
                return
            path = self._fx_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            self._load_fx()
        except (ValueError, OSError):
            pass

    # -- cache --------------------------------------------------------------

    @staticmethod
    def _cache_path() -> Path:
        return support_file(CACHE_FILE)

    def _load_cache(self) -> None:
        try:
            obj = json.loads(self._cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(obj, dict):
            self.counts = _counts_from_dict(obj)


def _counts_to_dict(c: DevCounts) -> dict:
    return {
        "login": c.login,
        "mergedToday": c.merged_today, "merged7": c.merged_7,
        "merged30": c.merged_30,
        "openedToday": c.opened_today, "opened7": c.opened_7,
        "opened30": c.opened_30,
        "commitsToday": c.commits_today, "commits7": c.commits_7,
        "commits30": c.commits_30,
        "mergedWeeks": c.merged_weeks, "commitWeeks": c.commit_weeks,
        "localCommits7": c.local_commits_7, "localCommits30": c.local_commits_30,
        "localRepos": c.local_repos,
        "fetchedAt": c.fetched_at.isoformat() if c.fetched_at else None,
    }


def _counts_from_dict(d: dict) -> Optional[DevCounts]:
    login = d.get("login")
    if not isinstance(login, str) or not login:
        return None
    c = DevCounts(login=login)
    c.merged_today = int(d.get("mergedToday", 0))
    c.merged_7 = int(d.get("merged7", 0))
    c.merged_30 = int(d.get("merged30", 0))
    c.opened_today = int(d.get("openedToday", 0))
    c.opened_7 = int(d.get("opened7", 0))
    c.opened_30 = int(d.get("opened30", 0))
    c.commits_today = int(d.get("commitsToday", 0))
    c.commits_7 = int(d.get("commits7", 0))
    c.commits_30 = int(d.get("commits30", 0))
    c.merged_weeks = [int(x) for x in d.get("mergedWeeks") or []]
    c.commit_weeks = [int(x) for x in d.get("commitWeeks") or []]
    c.local_commits_7 = int(d.get("localCommits7", 0))
    c.local_commits_30 = int(d.get("localCommits30", 0))
    lr = d.get("localRepos")
    c.local_repos = int(lr) if lr is not None else None
    fa = d.get("fetchedAt")
    if isinstance(fa, str):
        try:
            c.fetched_at = as_utc(datetime.fromisoformat(fa.replace("Z", "+00:00")))
        except ValueError:
            pass
    return c


# ---------------------------------------------------------------------------
# Efficiency — what the efficiency strip shows
# ---------------------------------------------------------------------------

class Efficiency:
    """Worked out from GitHub counts, log totals and subscription prices."""

    def __init__(self, store, dev: DevStatsService):
        c = dev.counts
        self.counts = None
        self.placement = None
        self.days = 0
        self.api_value = 0.0
        self.tokens = 0
        self.merged = 0
        self.spend_usd = None
        self.spend_text = "–"
        self.roi = None
        self.cost_per_pr = None
        self.tokens_per_pr = None
        self.value_per_pr = None
        self.krw_per_usd = None
        if c is None:
            return
        self.counts = c
        self.placement = PRBenchmark.place(c.prs_per_week)
        covered = 0.0
        cs = store.logs.coverage_start
        if cs is not None:
            covered = (utcnow() - as_utc(cs)).total_seconds() / 86_400
        self.days = 30 if covered >= 29.5 else 7
        t = store.logs.total(days=self.days)
        self.api_value = t.cost
        self.tokens = t.tokens
        self.merged = c.merged_30 if self.days == 30 else c.merged_7
        self.spend_usd = None
        self.spend_text = store.monthly_total[0] if store.monthly_total else "–"
        sums = store.monthly_sums
        self.spend_usd = (None if not sums
                          else ROI.usd(sums, units_per_usd=dev.fx))
        # Same period on both sides: the subscription prorated to the days
        # the logs cover.
        self.roi = (None if self.spend_usd is None else
                    ROI.ratio(api_value_usd=self.api_value,
                              spend_usd=self.spend_usd * self.days / 30))
        self.cost_per_pr = (None if self.spend_usd is None else
                            ROI.per_pr(self.spend_usd, merged=c.merged_30))
        self.tokens_per_pr = ROI.per_pr(float(self.tokens), merged=self.merged)
        self.value_per_pr = ROI.per_pr(self.api_value, merged=self.merged)
        self.krw_per_usd = dev.fx.get("KRW")

    def money(self, usd: float, store) -> str:
        """Money in won when the subscriptions are mostly billed in won,
        else dollars."""
        if self.krw_per_usd and (store.monthly_sums.get("KRW") or 0) > 0:
            v = round(usd * self.krw_per_usd)
            return f"₩{v:,}"
        from .fmt import amount
        return amount(usd, "usd")
