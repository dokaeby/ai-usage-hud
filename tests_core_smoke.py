"""Smoke tests for the PhosphorCore Python port.

Ports the key assertions from phosphor-hud/Tests/PhosphorCoreTests/*.
Run: .venv/bin/python tests_core_smoke.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from ai_usage_hud.core import (  # noqa: E402
    l10n, catalog, forecast, ordering, profiles, billing, dev_stats,
    token_refresh, window_snap, sparkline, provider_visibility,
    service_status, alerts, pricing, log_parsers, log_scanner, token_usage,
)
from ai_usage_hud.core.forecast import ForecastSample, QuotaForecast  # noqa: E402
from ai_usage_hud.core.log_parsers import CodexState  # noqa: E402
from ai_usage_hud.core.log_scanner import UsageLedger, LogSource, LogScanner, matching_lines  # noqa: E402
from ai_usage_hud.core.pricing import PriceTable, ModelPrice  # noqa: E402
from ai_usage_hud.core.catalog import StatusRef, StatusFeed  # noqa: E402
from ai_usage_hud.core.service_status import (  # noqa: E402
    HealthLevel, FeedStatus, Incident, parse_statuspage,
    parse_google_cloud, health_for,
)
from ai_usage_hud.core.alerts import (  # noqa: E402
    AlertSettings, QuotaReading, BillingReading, Credit, AlertMemory, AlertEngine,
)
from ai_usage_hud.core.billing import Staleness, EventsExport, ExportInput  # noqa: E402
from ai_usage_hud.core.ordering import sort as order_sort, moved, drop_index, merge, family_of, unit_key  # noqa: E402
from ai_usage_hud.core.window_snap import SnapRect, SnapConfig, WindowSnap  # noqa: E402
from ai_usage_hud.model import utcnow  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra and not cond else ""))


def iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------------------------------------------------------------- forecast
NOW = datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)
RESET = datetime.fromtimestamp(1_700_000_000 + 3 * 3600, tz=timezone.utc)


def sample(minutes_ago, used, reset=None):
    r = reset or RESET
    return ForecastSample(t=NOW.timestamp() - minutes_ago * 60, u=used,
                          r=r.timestamp())


def test_forecast():
    week = NOW + timedelta(days=7)
    f = QuotaForecast.make(
        [sample(10, 23, week), sample(0, 24, week)], 24,
        now=NOW, resets_at=week, window_seconds=604800)
    check("forecast.rate.twoSamples", f.kind == "rate" and abs(f.rate_per_hour - 6) < 0.01
          and f.warns_before_reset and f.hits_limit_at is not None and f.at_reset == 100)

    f = QuotaForecast.make([sample(5, 10), sample(0, 10.5)], 10.5,
                           now=NOW, resets_at=RESET, window_seconds=18000)
    check("forecast.rate.minSpan", f.kind == "rate" and abs(f.rate_per_hour - 6) < 0.01)

    f = QuotaForecast.make([sample(4, 10), sample(0, 11)], 11,
                           now=NOW, resets_at=RESET, window_seconds=18000)
    check("forecast.measuring.shortSpan", f.kind == "measuring"
          and f.rate_per_hour == 0 and not f.warns_before_reset and f.at_reset == 11)

    f = QuotaForecast.make([sample(0, 23)], 23, now=NOW, resets_at=RESET,
                           window_seconds=604800)
    check("forecast.measuring.single", f.kind == "measuring" and f.at_reset == 23)

    f = QuotaForecast.make([], 40, now=NOW, resets_at=RESET, window_seconds=18000)
    check("forecast.measuring.empty", f.kind == "measuring" and f.rate_per_hour == 0)

    f = QuotaForecast.make([sample(40, 72), sample(20, 72), sample(10, 23), sample(0, 24)],
                           24, now=NOW, resets_at=RESET, window_seconds=604800)
    check("forecast.drop.newCycle", f.kind == "rate" and abs(f.rate_per_hour - 6) < 0.01)

    f = QuotaForecast.make([sample(20, 72), sample(0, 23)], 23,
                           now=NOW, resets_at=RESET, window_seconds=604800)
    check("forecast.drop.oneSample", f.kind == "measuring" and f.at_reset == 23)

    f = QuotaForecast.make([sample(40, 50), sample(20, 50.05), sample(0, 50.1)], 50.1,
                           now=NOW, resets_at=RESET, window_seconds=18000)
    check("forecast.steady", f.kind == "steady" and f.rate_per_hour == 0
          and f.at_reset == 50.1 and not f.warns_before_reset)

    f = QuotaForecast.make([sample(60 - i * 10, 0) for i in range(7)], 0,
                           now=NOW, resets_at=RESET, window_seconds=18000)
    check("forecast.flatZero", f.kind == "steady" and f.rate_per_hour == 0)

    f = QuotaForecast.make([], 100, now=NOW, resets_at=RESET, window_seconds=604800)
    check("forecast.limitReached", f.kind == "limitReached" and f.at_reset == 100
          and f.hits_limit_at == NOW and not f.warns_before_reset)

    f = QuotaForecast.make([sample(0, 100.4)], 100.4, now=NOW, resets_at=RESET,
                           window_seconds=18000)
    check("forecast.overCap", f.kind == "limitReached")

    f = QuotaForecast.make([sample(10, 0), sample(0, 0)], 0, active_session=False,
                           now=NOW, resets_at=None, window_seconds=18000)
    check("forecast.noSession", f.kind == "noSession" and f.rate_per_hour == 0
          and f.hits_limit_at is None)

    far = NOW + timedelta(hours=8)
    f = QuotaForecast.make(
        [ForecastSample(t=NOW.timestamp() - 3600, u=40, r=far.timestamp()),
         ForecastSample(t=NOW.timestamp(), u=50, r=far.timestamp())],
        50, now=NOW, resets_at=far, window_seconds=18000)
    check("forecast.warnsBeforeReset", f.kind == "rate" and abs(f.rate_per_hour - 10) < 0.01
          and f.warns_before_reset and f.at_reset == 100)

    soon = NOW + timedelta(hours=3)
    f = QuotaForecast.make(
        [ForecastSample(t=NOW.timestamp() - 3600, u=48, r=soon.timestamp()),
         ForecastSample(t=NOW.timestamp(), u=50, r=soon.timestamp())],
        50, now=NOW, resets_at=soon, window_seconds=604800)
    check("forecast.afterReset", f.kind == "rate" and abs(f.rate_per_hour - 2) < 0.01
          and not f.warns_before_reset and f.at_reset is not None
          and abs(f.at_reset - 56) < 0.01)


# ------------------------------------------------------------------ alerts
ANOW = iso("2026-11-26T03:00:00Z")
UTC = timezone.utc


def q(used, reset=7200):
    return QuotaReading(provider="claude", provider_name="Claude Code",
                        window="5H", used=used,
                        resets_at=ANOW + timedelta(seconds=reset))


def test_alerts():
    m = AlertMemory()
    s = AlertSettings()
    check("alerts.quiet50", AlertEngine.evaluate([q(50)], [], s, m, now=ANOW, tz=UTC) == [])
    w = AlertEngine.evaluate([q(72)], [], s, m, now=ANOW, tz=UTC)
    check("alerts.warn", [a.kind for a in w] == ["warning"])
    check("alerts.warnOnce", AlertEngine.evaluate([q(75)], [], s, m, now=ANOW, tz=UTC) == [])
    c = AlertEngine.evaluate([q(91)], [], s, m, now=ANOW, tz=UTC)
    check("alerts.critical", [a.kind for a in c] == ["critical"])
    check("alerts.criticalOnce", AlertEngine.evaluate([q(95)], [], s, m, now=ANOW, tz=UTC) == [])

    m2 = AlertMemory()
    a = AlertEngine.evaluate([q(93)], [], AlertSettings(), m2, now=ANOW, tz=UTC)
    check("alerts.jumpCritical", [x.kind for x in a] == ["critical"])
    check("alerts.jumpCriticalOnce",
          AlertEngine.evaluate([q(93)], [], AlertSettings(), m2, now=ANOW, tz=UTC) == [])

    s3 = AlertSettings()
    s3.warn_at = 50
    s3.critical_enabled = False
    m3 = AlertMemory()
    a = AlertEngine.evaluate([q(95)], [], s3, m3, now=ANOW, tz=UTC)
    check("alerts.configurable", [x.kind for x in a] == ["warning"])

    m4 = AlertMemory()
    AlertEngine.evaluate([q(80, reset=-60)], [], AlertSettings(), m4, now=ANOW, tz=UTC)
    r = AlertEngine.evaluate([q(2, reset=18000)], [], AlertSettings(), m4, now=ANOW, tz=UTC)
    check("alerts.reset", [x.kind for x in r] == ["reset"])

    m5 = AlertMemory()
    AlertEngine.evaluate([q(20, reset=-60)], [], AlertSettings(), m5, now=ANOW, tz=UTC)
    check("alerts.smallResetQuiet",
          AlertEngine.evaluate([q(0)], [], AlertSettings(), m5, now=ANOW, tz=UTC) == [])

    m6 = AlertMemory()
    bills = [
        BillingReading(provider="claude", provider_name="Claude",
                       next_bill=ANOW + timedelta(hours=22), price="$30",
                       credits=[Credit(title="Limit reset", amount="×2",
                                       expires=ANOW + timedelta(days=2)),
                                Credit(title="Far", amount=None,
                                       expires=ANOW + timedelta(days=30))]),
        BillingReading(provider="grok", provider_name="Grok",
                       next_bill=ANOW + timedelta(days=5)),
    ]
    a = AlertEngine.evaluate([], bills, AlertSettings(), m6, now=ANOW, tz=UTC)
    check("alerts.billCredit", sorted(x.kind for x in a) == ["bill", "creditExpiry"])
    bill = next(x for x in a if x.kind == "bill")
    check("alerts.billTitle", bill.title == "Claude bills tomorrow", bill.title)
    check("alerts.billOnce",
          AlertEngine.evaluate([], bills, AlertSettings(), m6, now=ANOW, tz=UTC) == [])

    sd = AlertSettings.decode(b'{"warnAt":60,"billEnabled":false}')
    check("alerts.decodeDefaults", sd.warn_at == 60 and not sd.bill_enabled
          and sd.critical_at == 90 and sd.credit_days_before == 3)


# ------------------------------------------------------------------ billing
BNOW = iso("2026-12-05T00:00:00Z")


def test_billing():
    passed = Staleness.reasons(iso("2026-11-30T00:00:00Z"),
                               iso("2026-11-26T00:00:00Z"), now=BNOW)
    check("billing.stale.passed", len(passed) == 1)
    old = Staleness.reasons(iso("2027-01-30T00:00:00Z"),
                            iso("2026-10-01T00:00:00Z"), now=BNOW)
    check("billing.stale.old", old == [("old", 65)], str(old))
    check("billing.stale.fresh",
          Staleness.reasons(iso("2026-12-15T00:00:00Z"),
                            iso("2026-11-26T00:00:00Z"), now=BNOW) == [])
    check("billing.stale.summary",
          Staleness.summary(old) == "Needs refresh: read 65 days ago",
          Staleness.summary(old) or "")

    try:
        from zoneinfo import ZoneInfo
        seoul = ZoneInfo("Asia/Seoul")
    except Exception:
        seoul = timezone(timedelta(hours=9))
    e = EventsExport.build([
        ExportInput(provider="grok", provider_name="Grok",
                    next_bill=iso("2026-12-15T00:00:00+09:00"), price="$30",
                    credits=[], source="App Store",
                    checked_at=iso("2026-11-26T08:00:00+09:00")),
        ExportInput(provider="claude", provider_name="Claude",
                    next_bill=iso("2026-11-30T00:00:00+09:00"), price=None,
                    credits=[Credit(title="Fable reset", amount="×2",
                                    expires=iso("2027-03-09T16:59:00+09:00"))],
                    source="claude.ai",
                    checked_at=iso("2026-11-26T08:00:00+09:00")),
    ], now=BNOW, tz=seoul)
    check("billing.export.kinds", [ev.kind for ev in e.events] == ["bill", "credit-expiry"])
    check("billing.export.date", e.events[0].date == "2026-12-15T00:00:00+09:00",
          e.events[0].date if e.events else "none")
    check("billing.export.title",
          e.events[1].title == "Claude: Fable reset ×2 expires",
          e.events[1].title if len(e.events) > 1 else "")


# ------------------------------------------------------------- service status
SUMMARY = json.dumps({
    "status": {"indicator": "minor"},
    "components": [
        {"name": "Claude Code", "status": "operational"},
        {"name": "claude.ai", "status": "degraded_performance"},
        {"name": "Claude API (api.anthropic.com)", "status": "partial_outage"},
    ],
    "incidents": [
        {"name": "Elevated errors with Codex GitHub reviews", "status": "investigating",
         "impact": "minor", "components": []},
        {"name": "Old", "status": "resolved", "impact": "major",
         "components": [{"name": "Claude Code"}]},
    ],
}).encode()


def test_status():
    f = parse_statuspage(SUMMARY)
    check("status.components", len(f.components) == 3)
    check("status.incidents", len(f.incidents) == 1)
    ref_cc = StatusRef(StatusFeed.ANTHROPIC, ["Claude Code"])
    check("status.ccOk", health_for(ref_cc, f) is None)
    api = health_for(StatusRef(StatusFeed.ANTHROPIC, ["Claude API"]), f)
    check("status.api", api is not None and api.level == HealthLevel.PARTIAL_OUTAGE)
    codex = health_for(StatusRef(StatusFeed.OPENAI, ["Codex"], ["Codex"]), f)
    check("status.codex", codex is not None and codex.level == HealthLevel.DEGRADED
          and "Codex GitHub" in codex.summary)

    data = json.dumps([
        {"external_desc": "Vertex Gemini API errors\nmore", "severity": "medium",
         "affected_products": [{"title": "Vertex Gemini API"}]},
        {"external_desc": "Fixed", "end": "2026-11-01T00:00:00Z", "severity": "high",
         "affected_products": [{"title": "Vertex Gemini API"}]},
        {"external_desc": "BigQuery slow", "severity": "low",
         "affected_products": [{"title": "BigQuery"}]},
    ]).encode()
    f2 = parse_google_cloud(data)
    check("status.gcp.incidents", len(f2.incidents) == 2)
    h = health_for(StatusRef(StatusFeed.GOOGLE_CLOUD, ["Gemini"]), f2)
    check("status.gcp.health", h is not None and h.level == HealthLevel.PARTIAL_OUTAGE
          and h.summary == "Vertex Gemini API errors", h.summary if h else "")


# ------------------------------------------------------------------ profiles
def test_profiles():
    r = profiles.ProfilesConfig.parse(json.dumps({
        "profiles": [
            {"provider": "codex", "name": "Work", "home": "~/.codex-work"},
            {"provider": "claude", "name": "side", "configDir": "~/.claude-side"},
            {"provider": "codex", "name": "nohome"},
            {"provider": "cursor", "name": "x"},
            {"provider": "codex", "name": "work", "home": "/x"},
        ]}).encode(), home="/Users/t")
    check("profiles.ids", [p.id for p in r.profiles] == ["codex@work", "claude@side"])
    check("profiles.home", r.profiles[0].home == "/Users/t/.codex-work")
    check("profiles.problems", len(r.problems) == 3, str(r.problems))

    p = profiles.Profile(provider="claude", name="a", config_dir="/Users/t/.claude-side")
    s = p.claude_keychain_service or ""
    check("profiles.keychain",
          s.startswith("Claude Code-credentials-")
          and len(s) == len("Claude Code-credentials-") + 8)
    check("profiles.keychainOverride",
          profiles.Profile(provider="claude", name="b",
                           keychain_service="X").claude_keychain_service == "X")


# --------------------------------------------------------------- dev_stats
def test_devstats():
    check("devstats.elite", dev_stats.PRBenchmark.place(17)["label"] == "Elite · Top 10%"
          and dev_stats.PRBenchmark.place(17)["top_percent"] is None)
    check("devstats.top10", dev_stats.PRBenchmark.place(2.0)["top_percent"] == 10)
    pl = dev_stats.PRBenchmark.place(1.2)
    check("devstats.good", pl["tier"] == "Good" and pl["top_percent"] == 30
          and pl["label"] == "Good · est. Top 30%")
    check("devstats.fair", dev_stats.PRBenchmark.place(0.93)["tier"] == "Fair"
          and dev_stats.PRBenchmark.place(0.93)["top_percent"] == 45)
    check("devstats.zero", dev_stats.PRBenchmark.place(0)["top_percent"] == 100)

    usd = dev_stats.ROI.usd({"KRW": 1_344_500, "USD": 200}, {"KRW": 1344.5})
    check("devstats.usd", usd is not None and abs(usd - 1200) < 1e-6)
    check("devstats.usdMissing", dev_stats.ROI.usd({"EUR": 10}, {}) is None)
    check("devstats.ratio", dev_stats.ROI.ratio(6000, 1200) == 5
          and dev_stats.ROI.ratio(10, 0) is None)
    check("devstats.perPR", dev_stats.ROI.per_pr(730, 73) == 10
          and dev_stats.ROI.per_pr(5, 0) is None)

    try:
        from zoneinfo import ZoneInfo
        seoul = ZoneInfo("Asia/Seoul")
    except Exception:
        seoul = timezone(timedelta(hours=9))
    n = iso("2026-11-27T02:00:00+09:00")
    qy = dev_stats.GitHubQueries.all("octo", now=n, tz=seoul)
    check("devstats.queryCount", len(qy) == 15)
    m30 = next(x for x in qy if x["key"] == "merged30")
    check("devstats.merged30", m30["q"] == "author:octo type:pr is:merged merged:>=2026-10-27",
          m30["q"])
    mt = next(x for x in qy if x["key"] == "mergedToday")
    check("devstats.mergedToday", mt["q"].endswith("merged:>=2026-11-26T15:00:00Z"), mt["q"])
    cw1 = next(x for x in qy if x["key"] == "commitsW1")
    check("devstats.commitsW1", cw1["endpoint"] == "search/commits")
    c = dev_stats.GitHubQueries.counts("octo", {"merged7": 10, "merged30": 73,
                                                "mergedW1": 20, "mergedW2": 25,
                                                "mergedW3": 15})
    check("devstats.weeks", c.merged_weeks == [10, 20, 25, 15])
    t = dev_stats.DevCounts.trend(c.merged_weeks)
    check("devstats.trend", t is not None and t[1] == 20 and abs(t[2] + 0.5) < 1e-9)
    check("devstats.prsPerWeek", abs(c.prs_per_week - 73 / (30.0 / 7)) < 1e-9)


# ------------------------------------------------------------- token refresh
def fake_jwt(exp):
    import base64
    def b64(o):
        return base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()
    return f"{b64({'alg':'none'})}.{b64({'exp':exp})}.sig"


def test_token_refresh():
    check("tr.jwt", token_refresh.jwt_expiry(fake_jwt(1_700_000_000))
          == datetime.fromtimestamp(1_700_000_000, tz=timezone.utc))
    check("tr.jwtBad", token_refresh.jwt_expiry("not-a-jwt") is None
          and token_refresh.jwt_expiry("aaa") is None)

    now = datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)
    check("tr.needsRefresh.none",
          token_refresh.needs_refresh(None, now=now) is False)
    check("tr.needsRefresh.future",
          token_refresh.needs_refresh(now + timedelta(seconds=600), now=now) is False)
    check("tr.needsRefresh.leeway",
          token_refresh.needs_refresh(now + timedelta(seconds=300), now=now) is True)
    check("tr.needsRefresh.past",
          token_refresh.needs_refresh(now - timedelta(seconds=1), now=now) is True)
    check("tr.needsRefresh.customLeeway",
          token_refresh.needs_refresh(now + timedelta(seconds=301), now=now, leeway=60) is False)

    check("tr.classify.ok", token_refresh.classify(200) == "success"
          and token_refresh.classify(201, "{}") == "success")
    check("tr.classify.perm",
          token_refresh.classify(401, '{"error":"invalid_grant"}') == "permanent"
          and token_refresh.classify(403) == "permanent"
          and token_refresh.classify(400, "refresh_token_expired") == "permanent"
          and token_refresh.classify(400, "refresh_token_reused") == "permanent"
          and token_refresh.classify(400, "REFRESH_TOKEN_INVALIDATED") == "permanent"
          and token_refresh.classify(400, "invalid_grant") == "permanent")
    check("tr.classify.transient",
          token_refresh.classify(400, "invalid_request") == "transient"
          and token_refresh.classify(429) == "transient"
          and token_refresh.classify(500) == "transient"
          and token_refresh.classify(0, "network down") == "transient")

    check("tr.delay", [token_refresh.Cooldown.delay(after_failures=i) for i in (0, 1, 2, 3, 4, 99)]
          == [0, 60, 300, 900, 3600, 3600])
    cd = token_refresh.Cooldown()
    t0 = datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)
    check("tr.cd.initial", cd.can_attempt(now=t0))
    cd.record_transient(now=t0)
    check("tr.cd.backoff",
          not cd.can_attempt(now=t0 + timedelta(seconds=59))
          and cd.can_attempt(now=t0 + timedelta(seconds=60)))
    cd.record_permanent(now=t0 + timedelta(seconds=60), hold=6 * 3600)
    check("tr.cd.hold",
          not cd.can_attempt(now=t0 + timedelta(seconds=60 + 3600))
          and cd.can_attempt(now=t0 + timedelta(seconds=60 + 6 * 3600)))
    cd.record_success(now=t0 + timedelta(seconds=7 * 3600))
    check("tr.cd.success",
          cd.consecutive_failures == 0 and cd.permanent_until is None
          and cd.can_attempt(now=t0 + timedelta(seconds=7 * 3600)))

    auth = {"auth_mode": "chatgpt",
            "tokens": {"access_token": "old-access", "refresh_token": "keep-me",
                       "account_id": "acct-1", "extra_token_field": "stay"},
            "last_refresh": "old", "custom_top": True}
    upd = token_refresh.applying_codex_refresh(auth, {
        "access_token": "new-access", "id_token": "new-id",
        "refresh_token": "", "expires_in": 3600}, now=now)
    tk = upd["tokens"]
    check("tr.codex.merge",
          tk["access_token"] == "new-access" and tk["id_token"] == "new-id"
          and tk["refresh_token"] == "keep-me" and tk["account_id"] == "acct-1"
          and tk["extra_token_field"] == "stay" and upd["auth_mode"] == "chatgpt"
          and upd["custom_top"] is True
          and upd["last_refresh"] == token_refresh._iso(now))
    check("tr.codex.noAccess",
          token_refresh.applying_codex_refresh(auth, {"token_type": "Bearer"}) is None)

    key = "https://auth.x.ai::example-client-id"
    gauth = {key: {"key": "old-key", "refresh_token": "keep-rt",
                   "expires_at": "2020-01-01T00:00:00Z",
                   "oidc_client_id": "example-client-id", "note": "preserve-me"},
             "other": {"key": "untouched"}}
    gu = token_refresh.applying_grok_refresh(gauth, key, {
        "access_token": "new-key", "expires_in": 120}, now=now)
    ge = gu[key]
    check("tr.grok.merge",
          ge["key"] == "new-key" and ge["refresh_token"] == "keep-rt"
          and ge["note"] == "preserve-me" and ge["oidc_client_id"] == "example-client-id"
          and gu["other"]["key"] == "untouched")
    exp = token_refresh.parse_iso_tolerant(ge["expires_at"])
    check("tr.grok.expiry", exp is not None
          and abs((exp - (now + timedelta(seconds=120))).total_seconds()) < 1)
    rot = token_refresh.applying_grok_refresh(gauth, key, {
        "access_token": "newer", "refresh_token": "new-rt", "expires_in": 60}, now=now)
    check("tr.grok.rotate", rot[key]["refresh_token"] == "new-rt")
    check("tr.grok.missing",
          token_refresh.applying_grok_refresh(gauth, "missing",
                                              {"access_token": "x"}) is None)

    check("tr.clientID",
          token_refresh.grok_client_id("plain", {"oidc_client_id": "from-field"}) == "from-field"
          and token_refresh.grok_client_id("https://auth.x.ai::from-map", {}) == "from-map"
          and token_refresh.grok_client_id("plain", {}) is None
          and token_refresh.grok_client_id("https://auth.x.ai::", {}) is None)
    check("tr.grokEntry",
          token_refresh.grok_entry({"https://auth.x.ai::example-client-id": {"key": "tok"}})
          is not None)

    check("tr.parseISO",
          token_refresh.parse_iso_tolerant("2026-11-27T01:48:33Z") is not None
          and token_refresh.parse_iso_tolerant("2026-11-27T01:48:33.376413+00:00") is not None
          and token_refresh.parse_iso_tolerant("2026-11-27T01:48:33+00:00") is not None
          and token_refresh.parse_iso_tolerant("not-a-date") is None)
    check("tr.endpoints",
          token_refresh.CODEX_URL == "https://auth.openai.com/oauth/token"
          and token_refresh.GROK_URL == "https://auth.x.ai/oauth2/token"
          and token_refresh.CODEX_CLIENT_ID == "app_EMoamEEZ73f0CkXaXp7hrann")


# --------------------------------------------------------------- window snap
def test_snap():
    screen = SnapRect(x=0, y=25, width=1440, height=875)
    cfg = SnapConfig(threshold=14, gap=4)
    f = SnapRect(x=3, y=26, width=300, height=200)
    check("snap.bypass", WindowSnap.snap(f, screen, [], cfg, bypass=True) == f)
    out = WindowSnap.snap(SnapRect(x=2, y=28, width=300, height=200), screen, [], cfg)
    check("snap.edges", abs(out.min_x - 4) < 0.01 and abs(out.min_y - 29) < 0.01,
          f"{out}")
    comp = SnapRect(x=100, y=200, width=280, height=360)
    out = WindowSnap.snap(SnapRect(x=comp.max_x + 10, y=comp.min_y + 8,
                                   width=300, height=200), screen, [comp], cfg)
    check("snap.companion",
          abs(out.min_x - (comp.max_x + 4)) < 0.01 and abs(out.min_y - comp.min_y) < 0.01,
          f"{out}")
    comp2 = SnapRect(x=500, y=100, width=200, height=300)
    out = WindowSnap.snap(SnapRect(x=190, y=100, width=300, height=180),
                          screen, [comp2], cfg)
    check("snap.rightEdge", abs(out.max_x - (comp2.min_x - 4)) < 0.01, f"{out}")
    comp3 = SnapRect(x=100, y=200, width=200, height=200)
    f3 = SnapRect(x=400, y=500, width=200, height=150)
    check("snap.noSnap", WindowSnap.snap(f3, screen, [comp3], cfg) == f3)


# ---------------------------------------------------------------- visibility
def test_visibility():
    google = ["antigravity", "gemini", "gemini-app", "google-ai-credits",
              "gemini-api", "vertex"]
    hidden = provider_visibility.hiding("gemini-app", set())
    check("vis.family",
          provider_visibility.visible_members(google, hidden)
          == ["antigravity", "gemini", "google-ai-credits", "gemini-api", "vertex"])
    check("vis.empty", provider_visibility.visible_members(google, set(google)) == [])
    h2 = provider_visibility.hiding("ollama", {"codex"})
    check("vis.reversible",
          provider_visibility.showing("ollama", h2) == {"codex"}
          and provider_visibility.visible(["claude", "codex", "ollama"], h2) == ["claude"])


# ----------------------------------------------------------------- sparkline
def test_sparkline():
    check("spark.weekly", sparkline.is_weekly("7D", None)
          and sparkline.is_weekly("7D EST", None)
          and sparkline.is_weekly("WEEKLY", None)
          and not sparkline.is_weekly("5H", 18000)
          and sparkline.is_weekly("PRO", 604800))
    check("spark.single", sparkline.normalize([42]) == [0.5]
          and sparkline.normalize([3, 3, 3]) == [0.5, 0.5, 0.5])
    pts = sparkline.normalize([0, 50, 100])
    check("spark.norm", len(pts) == 3 and abs(pts[0]) < 1e-9
          and abs(pts[1] - 0.5) < 1e-9 and abs(pts[2] - 1) < 1e-9)
    long = sparkline.downsample([float(i) for i in range(100)], cap=10)
    check("spark.downsample", len(long) == 10 and long[0] == 0 and long[-1] == 99)


# ------------------------------------------------------------------- l10n
def test_l10n():
    check("l10n.enDefault", l10n.AppLanguage.resolve("english", ["ko-KR", "en-US"]) == "en")
    check("l10n.ko", l10n.text("forecast.measuring", "korean") == "속도 측정 중"
          and l10n.text("forecast.noSession", "korean") == "활성 세션 없음"
          and l10n.text("forecast.limitReached", "korean") == "▲ 한도 도달")
    check("l10n.system", l10n.AppLanguage.resolve("system", ["ko-KR"]) == "ko"
          and l10n.AppLanguage.resolve("system", ["en-US", "ko"]) == "en"
          and l10n.AppLanguage.resolve("system", ["ja-JP"]) == "en")
    check("l10n.systemText",
          l10n.text("forecast.steady", "system") in ("안정", "steady"))
    en = l10n.text("forecast.limit", "english", "15:20", "1h 21m")
    ko = l10n.text("forecast.limit", "korean", "15:20", "1시간 21분")
    check("l10n.placeholders",
          en == "▲ limit 15:20 · in 1h 21m"
          and ko == "▲ 한도 15:20 · 1시간 21분 후"
          and l10n.text("forecast.atReset", "korean", "83") == "리셋 시 ≈ 83%"
          and l10n.text("forecast.steadyAtReset", "english", "72") == "steady · ≈ 72% at reset")
    now = datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)
    in90 = now + timedelta(minutes=90)
    check("l10n.countdown",
          l10n.countdown(in90, now=now, language="english") == "1h 30m"
          and l10n.countdown(in90, now=now, language="korean") == "1시간 30분"
          and l10n.countdown(now - timedelta(seconds=10), now=now, language="korean") == "지금")
    tomorrow = now + timedelta(hours=26)
    en_clock = l10n.clock(tomorrow, now=now, language="english")
    ko_clock = l10n.clock(tomorrow, now=now, language="korean")
    check("l10n.clock", en_clock != ko_clock and ":" in ko_clock)
    check("l10n.parity", l10n.tables_match())
    check("l10n.credit",
          l10n.credit_title("사용량 초기화", "english") == "Usage Reset"
          and l10n.credit_title("  사용량 초기화  ", "english") == "Usage Reset"
          and l10n.credit_title("Usage Reset", "korean") == "사용량 초기화"
          and l10n.credit_title("사용량 초기화", "korean") == "사용량 초기화"
          and l10n.credit_title("Guest passes", "english") == "Guest passes")
    check("l10n.marker",
          l10n.is_token_wait_marker("token-refresh-waiting expired 1700000000")
          and l10n.is_token_wait_marker("토큰 갱신 대기 · 로컬 로그 유지 · leftover")
          and not l10n.is_token_wait_marker("cached:1700000000")
          and not l10n.is_token_wait_marker("from local logs"))
    check("l10n.stale",
          l10n.stale_text("cached:1700000000", now=now, language="english").startswith("cached ")
          and l10n.stale_text("logs", language="korean") != "logs")
    check("l10n.detail",
          l10n.display_detail("l10n:forecast.steady", "korean") == "안정"
          and l10n.display_detail("unpriced:gpt-x", "english") == "gpt-x tokens unpriced"
          and l10n.display_detail("plain", "english") == "plain")


# ------------------------------------------------------------------ catalog
def test_catalog():
    specs = catalog.ProviderCatalog.all()
    ids = [s.id for s in specs]
    check("catalog.count", len(specs) >= 25, str(len(specs)))
    check("catalog.unique", len(set(ids)) == len(ids)
          and all(i == i.lower() for i in ids))
    for pid in ["cursor", "gemini", "openai-api", "anthropic-api", "openrouter",
                "windsurf", "cline", "roo", "aider", "kiro", "warp", "amp",
                "jetbrains", "ollama", "gemini-app", "google-ai-credits",
                "gemini-api", "vertex"]:
        if catalog.ProviderCatalog.spec(pid) is None:
            check(f"catalog.spec.{pid}", False)
    check("catalog.google", all(catalog.ProviderCatalog.spec(i) is not None
                                for i in ["antigravity", "gemini", "gemini-app",
                                          "google-ai-credits", "gemini-api", "vertex"]))
    check("catalog.screenOnly",
          catalog.ProviderCatalog.spec("gemini-app").screen_only
          and catalog.ProviderCatalog.spec("gemini").name == "Gemini CLI")
    check("catalog.apiKeyEnv",
          all(s.api_key_env for s in specs if catalog.DataSource.API_KEY in s.sources))

    class FakeProbe(catalog.FileProbe):
        def __init__(self, files=(), executables=()):
            self.files = set(files)
            self.executables = set(executables)
        def exists(self, path):
            return path in self.files or path in self.executables
        def is_executable(self, path):
            return path in self.executables

    home = "/Users/t"
    sep = ";" if __import__("sys").platform == "win32" else ":"
    probe = FakeProbe(files=[f"{home}/.kiro"], executables=["/opt/homebrew/bin/ollama"])
    det = catalog.Detector(home=home, environment_path="/usr/bin", probe=probe)
    found = det.detected()
    check("catalog.detect.path", found.get("kiro") == "~/.kiro", str(found))
    check("catalog.detect.bin", found.get("ollama") == "bin ollama", str(found))
    check("catalog.detect.miss",
          found.get("windsurf") is None and found.get("openrouter") is None)

    on = catalog.ProviderSelection.enabled(specs, {"cursor", "ollama"},
                                           {"ollama": False, "warp": True})
    check("catalog.selection",
          "cursor" in on and "warp" in on and "ollama" not in on and "kiro" not in on)


# -------------------------------------------------------------- log parsers
def jloads(s):
    return json.loads(s)


def test_log_parsers():
    e = log_parsers.claude(jloads(
        '{"type":"assistant","timestamp":"2026-11-25T03:00:00.000Z","requestId":"req_1",'
        '"message":{"id":"msg_1","model":"claude-sonnet-5","usage":'
        '{"input_tokens":10,"output_tokens":20,"cache_read_input_tokens":300,'
        '"cache_creation_input_tokens":40}}}'))
    check("lp.claude", e is not None and e.usage.input == 10 and e.usage.output == 20
          and e.usage.cache_read == 300 and e.usage.cache_write == 40
          and e.model == "claude-sonnet-5" and e.dedupe_key == "claude:msg_1:req_1")
    check("lp.claudeSkip",
          log_parsers.claude(jloads('{"timestamp":"2026-11-25T03:00:00Z","message":{"model":"<synthetic>","usage":{"input_tokens":5}}}')) is None
          and log_parsers.claude(jloads('{"timestamp":"2026-11-25T03:00:00Z","message":{"model":"m","usage":{}}}')) is None
          and log_parsers.claude(jloads('{"type":"user","message":{"content":"hi"}}')) is None)

    st = CodexState()
    check("lp.codex.ctx",
          log_parsers.codex(jloads('{"type":"turn_context","payload":{"model":"gpt-6-astra"}}'), st) is None
          and st.model == "gpt-6-astra")

    def tc(i, c, o):
        return {"timestamp": "2026-11-25T03:00:00Z", "type": "event_msg",
                "payload": {"type": "token_count",
                            "info": {"total_token_usage": {
                                "input_tokens": i, "cached_input_tokens": c,
                                "output_tokens": o}}}}

    a = log_parsers.codex(tc(1000, 400, 50), st)
    check("lp.codex.a", a is not None and a.usage.input == 600 and a.usage.output == 50
          and a.usage.cache_read == 400 and a.model == "gpt-6-astra")
    b = log_parsers.codex(tc(1500, 900, 80), st)
    check("lp.codex.b", b is not None and b.usage.input == 0 and b.usage.output == 30
          and b.usage.cache_read == 500)
    check("lp.codex.repeat", log_parsers.codex(tc(1500, 900, 80), st) is None)
    st2 = CodexState()
    check("lp.codex.nullInfo",
          log_parsers.codex(jloads('{"timestamp":"2026-11-25T03:00:00Z","type":"event_msg","payload":{"type":"token_count","info":null}}'), st2) is None)

    g = log_parsers.gemini(jloads('{"id":"g1","timestamp":"2026-11-25T03:00:00Z",'
                                  '"type":"gemini","model":"gemini-3-pro","tokens":'
                                  '{"input":1000,"output":100,"cached":600,"thoughts":50,'
                                  '"tool":0,"total":1150}}'))
    check("lp.gemini", g is not None and g.usage.input == 400 and g.usage.output == 150
          and g.usage.cache_read == 600)
    check("lp.geminiSkip",
          log_parsers.gemini(jloads('{"id":"u","timestamp":"2026-11-25T03:00:00Z","type":"user","content":"x"}')) is None)

    msgs = [
        {"ts": 1764039600000, "type": "say", "say": "api_req_started",
         "text": '{"tokensIn":12,"tokensOut":34,"cacheWrites":5,"cacheReads":6,"cost":0.0123}'},
        {"ts": 1764039601000, "type": "say", "say": "text", "text": "hello"},
    ]
    ev = log_parsers.cline_task(msgs, "cline", "t1")
    check("lp.cline", len(ev) == 1 and ev[0].usage.logged_cost == 0.0123
          and ev[0].dedupe_key == "cline:t1:1764039600000")


# -------------------------------------------------------------- log scanner
def test_scanner():
    lines = matching_lines(b"a token_count 1\nnoise\nb turn_context\nc token_count 2\n",
                           [b"turn_context", b"token_count"])
    check("scan.matchingLines",
          [l.decode() for l in lines] == ["a token_count 1", "b turn_context", "c token_count 2"])

    with tempfile.TemporaryDirectory() as td:
        f1 = Path(td) / "a.jsonl"
        f2 = Path(td) / "b.jsonl"
        now = iso("2026-11-26T00:00:00Z")
        line = ('{"timestamp":"2026-11-25T03:00:00Z","requestId":"r1",'
                '"message":{"id":"m1","model":"claude-sonnet-5","usage":'
                '{"input_tokens":10,"output_tokens":20}}}')
        f1.write_text(line + "\n")
        f2.write_text(line + "\n")
        src = LogSource(id="claude", format="claude", roots=[td],
                        needles=['"usage"'], file_suffix=".jsonl")
        scanner = LogScanner(sources=[src], window_days=3650, tz=UTC)
        ledger = UsageLedger()
        scanner.scan(ledger, now=now)
        got = ledger.days.get("2026-11-25", {}).get("claude|claude-sonnet-5")
        check("scan.incremental.dedupe",
              got is not None and got.input == 10 and got.output == 20,
              str(ledger.days))

        with open(f1, "ab") as h:
            h.write((('{"timestamp":"2026-11-25T04:00:00Z","requestId":"r2",'
                      '"message":{"id":"m2","model":"claude-sonnet-5","usage":'
                      '{"input_tokens":1,"output_tokens":2}}}\n'
                      '{"timestamp":"').encode()))
        scanner.scan(ledger, now=now)
        got = ledger.days.get("2026-11-25", {}).get("claude|claude-sonnet-5")
        check("scan.incremental.append",
              got is not None and got.input == 11 and got.output == 22, str(got))
        scanner.scan(ledger, now=now)
        got = ledger.days.get("2026-11-25", {}).get("claude|claude-sonnet-5")
        check("scan.incremental.stable",
              got is not None and got.input == 11 and got.output == 22)

    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "a.jsonl"
        now = iso("2026-11-26T00:00:00Z")
        old = ('{"timestamp":"2026-11-10T03:00:00Z","requestId":"r0",'
               '"message":{"id":"m0","model":"x","usage":{"input_tokens":100}}}')
        new = ('{"timestamp":"2026-11-24T03:00:00Z","requestId":"r1",'
               '"message":{"id":"m1","model":"x","usage":{"input_tokens":7}}}')
        f.write_text(old + "\n" + new + "\n")
        src = LogSource(id="claude", format="claude", roots=[td],
                        needles=['"usage"'], file_suffix=".jsonl")
        ledger = UsageLedger()
        LogScanner(sources=[src], window_days=35, initial_days=7, tz=UTC).scan(ledger, now=now)
        check("scan.initialDays", sorted(ledger.days.keys()) == ["2026-11-24"],
              str(ledger.days.keys()))
        check("scan.since",
              ledger.since is not None
              and abs((ledger.since - (now - timedelta(days=7))).total_seconds()) < 1)

    # ledger round-trip + summaries
    ledger = UsageLedger()
    seen = set()
    n2 = iso("2026-11-26T12:00:00Z")
    ledger.add(token_usage.UsageEvent(source="claude", model="m", date=n2,
                                      usage=token_usage.TokenUsage(input=1_000_000)),
               tz=UTC, seen_set=seen)
    ledger.add(token_usage.UsageEvent(source="codex", model="unpriced",
                                      date=n2 - timedelta(days=3),
                                      usage=token_usage.TokenUsage(output=500)),
               tz=UTC, seen_set=seen)
    ledger.add(token_usage.UsageEvent(source="codex", model="m",
                                      date=n2 - timedelta(days=20),
                                      usage=token_usage.TokenUsage(output=10)),
               tz=UTC, seen_set=seen)
    prices = PriceTable({"m": ModelPrice(input=3e-6, output=1.5e-5)})
    today = ledger.summary(last_days=1, prices=prices, now=n2, tz=UTC)
    check("scan.summary.today", today.tokens == 1_000_000
          and abs(today.cost - 3.0) < 1e-9)
    week = ledger.summary(last_days=7, prices=prices, now=n2, tz=UTC)
    check("scan.summary.week",
          week.tokens == 1_000_500 and week.unpriced_tokens == 500)
    month = ledger.summary(last_days=30, source="codex", prices=prices, now=n2, tz=UTC)
    check("scan.summary.month", month.tokens == 510)

    # JSON round-trip
    d = ledger.to_dict()
    back = UsageLedger.from_dict(json.loads(json.dumps(d)))
    check("scan.ledgerRoundTrip", back.days == ledger.days)


# ------------------------------------------------------------------ pricing
def test_pricing():
    table = PriceTable.from_litellm_json(json.dumps({
        "sample_spec": {"input_cost_per_token": 0},
        "claude-sonnet-5": {"input_cost_per_token": 3e-06,
                            "output_cost_per_token": 1.5e-05,
                            "cache_read_input_token_cost": 3e-07,
                            "cache_creation_input_token_cost": 3.75e-06},
        "gpt-6-astra": {"input_cost_per_token": 1e-05,
                        "output_cost_per_token": 5e-05},
        "gemini/gemini-3-pro": {"input_cost_per_token": 2e-06,
                                "output_cost_per_token": 1.2e-05},
        "embedding-only": {"input_cost_per_token": 1e-07},
    }).encode())
    check("price.count", len(table.prices) == 3 and table.prices.get("sample_spec") is None)
    check("price.lookup",
          table.price_for("claude-sonnet-5-20261001") is not None
          and table.price_for("anthropic/claude-sonnet-5") is not None
          and table.price_for("claude-sonnet-5[1m]") is not None
          and table.price_for("gemini-3-pro") is not None
          and table.price_for("mystery-model") is None)

    only_dotted = PriceTable.from_litellm_json(json.dumps({
        "openai.gpt-6.1-terra": {"input_cost_per_token": 1e-06,
                                 "output_cost_per_token": 5e-06}}).encode())
    check("price.dotted",
          only_dotted.price_for("gpt-6.1-terra") is not None
          and only_dotted.cost(token_usage.TokenUsage(input=1_000_000), "gpt-6.1-terra") is not None
          and abs(only_dotted.cost(token_usage.TokenUsage(input=1_000_000), "gpt-6.1-terra") - 1.0) < 1e-9)

    c = table.cost(token_usage.TokenUsage(input=1000, output=1000, cache_read=10000,
                                          cache_write=1000), "claude-sonnet-5")
    check("price.cost", c is not None and abs(c - (0.003 + 0.015 + 0.003 + 0.00375)) < 1e-12)
    g = table.cost(token_usage.TokenUsage(cache_read=1000), "gpt-6-astra")
    check("price.cacheFallback", g is not None and abs(g - 0.01) < 1e-12)
    check("price.loggedCost",
          table.cost(token_usage.TokenUsage(input=5, logged_cost=0.5), "mystery") == 0.5
          and table.cost(token_usage.TokenUsage(input=5), "mystery") is None)

    # the required smoke check: real cached table lookup
    pt = pricing.load()
    p = pt.price_for("claude-sonnet-4-5")
    print(f"  (cached price table: {len(pt.prices)} models; "
          f"claude-sonnet-4-5 -> {p})")
    check("price.sonnet45", p is not None or pt.is_empty,
          "no cached LiteLLM table and fetch unavailable")


# ------------------------------------------------------------------ ordering
def test_ordering():
    defaults = ["claude", "codex", "antigravity", "grok", "grokbot", "copilot", "muse"]
    ids = ["vertex", "claude", "gemini", "grok", "codex", "antigravity", "ollama", "gemini-app"]
    out = order_sort(ids, defaults, [])
    check("ord.google", out == ["claude", "codex", "antigravity", "gemini",
                                "gemini-app", "vertex", "grok", "ollama"], str(out))
    ids2 = ["claude", "codex", "antigravity", "gemini", "grok"]
    custom = ["group:google", "grok", "claude", "codex", "gemini", "antigravity"]
    out = order_sort(ids2, defaults, custom)
    check("ord.custom", out == ["gemini", "antigravity", "grok", "claude", "codex"], str(out))
    out = order_sort(["claude", "muse", "codex"], defaults, ["codex", "claude"])
    check("ord.newAfter", out == ["codex", "claude", "muse"], str(out))
    check("ord.move", moved(["a", "b", "c"], "a", 2) == ["b", "c", "a"])
    check("ord.drop", drop_index(55, [10, 40, 80]) == 2)
    check("ord.merge", merge(["x", "a", "b"], ["b", "a"]) == ["b", "a", "x"])
    check("ord.family",
          family_of("gemini-api") is not None and family_of("gemini-api").id == "google"
          and family_of("codex") is None and unit_key("vertex") == "group:google")


def main():
    test_forecast()
    test_alerts()
    test_billing()
    test_status()
    test_profiles()
    test_devstats()
    test_token_refresh()
    test_snap()
    test_visibility()
    test_sparkline()
    test_l10n()
    test_catalog()
    test_log_parsers()
    test_scanner()
    test_pricing()
    test_ordering()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()
