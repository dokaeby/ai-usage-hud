"""Usage store — port of Store.swift.

Owns the snapshots, the combat log, accounts, alerts and the refresh loop.
Threading replaces Swift's MainActor/Task: every fetch runs on worker
threads and results are applied under a lock, then subscribers are called.
"""
from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from . import connect as connect_mod
from .accounts import _money, fetch_account
from .core import ordering as row_ordering
from .core.alerts import (AlertEngine, AlertMemory, AlertSettings,
                          BillingReading, Credit, QuotaReading)
from .core.billing import ExportInput, build as build_events
from .core.catalog import DataSource, ProviderCatalog
from .core.l10n import clock as l10n_clock, text as l10n_text
from .dev_stats_service import DevStatsService
from .fmt import _compact
from .history import History
from .model import (LogLine, ProviderSnapshot, ProviderState, UsageWindow,
                    as_utc, provider_info_lookup, utcnow)
from .paths import config_file, support_file
from .prefs import Prefs
from .providers import (antigravity as antigravity_mod,
                        claude as claude_mod, codex as codex_mod,
                        copilot as copilot_mod, custom as custom_mod,
                        extras as extras_mod, grok as grok_mod,
                        grokbot as grokbot_mod, muse as muse_mod,
                        demo as demo_mod)
from .registry import ProviderRegistry
from .status_monitor import StatusMonitor
from .usage_logs import UsageLogs

_log = logging.getLogger("ai_usage_hud.store")

ALERT_MEMORY_FILE = "alerts-memory.json"
ALERTS_FILE = "alerts.json"
EVENTS_EXPORT_FILE = "events-export.json"

# Fixed order for the native providers; everything else is sorted by name.
ORDER = ["claude", "codex", "antigravity", "grok", "grokbot", "copilot", "muse"]
CONNECT_POLL_SECONDS = 4
ACCOUNTS_INTERVAL = 1800


@dataclass
class MonthlyTotal:
    text: str
    read: int
    of: int


class UsageStore:
    def __init__(self, demo: bool = False, prefs: Optional[Prefs] = None):
        self.demo = demo
        self.prefs = prefs or Prefs()
        self.snapshots: list = []
        self.last_refresh = None
        self.refreshing = False
        self.log: list = []
        self.revived_at: dict = {}
        self.accounts: dict = {}
        self.connect_notes: dict = {}
        self.exported_events = 0
        self.claude_waiting: Optional[str] = None

        self.history = History(persist=not demo)
        self.logs = UsageLogs(load=not demo)
        self.dev = DevStatsService(demo=demo)
        self.status = StatusMonitor()
        self.registry = ProviderRegistry(prefs=self.prefs)
        self._demo_source = demo_mod.DemoSource()
        self._alert_memory = AlertMemory.load(support_file(ALERT_MEMORY_FILE))
        self._accounts_at = None
        self._screens_at = None
        self._previous = {}
        self._listeners = []
        self._lock = threading.Lock()
        self._refreshing_lock = threading.Lock()
        self._stop = threading.Event()
        self._timer: Optional[threading.Thread] = None
        self._timer_stop = threading.Event()
        self._connect_timer: Optional[threading.Thread] = None
        self._polling = False
        self._executor = ThreadPoolExecutor(max_workers=12,
                                            thread_name_prefix="hud-fetch")

        # Provider sources (kept as instances: Claude caches its token).
        self._claude = claude_mod.ClaudeSource(prefs=self.prefs)
        self._codex = codex_mod.CodexSource(prefs=self.prefs)
        self._antigravity = antigravity_mod.AntigravitySource(prefs=self.prefs)
        self._grok = grok_mod.GrokSource(prefs=self.prefs)
        self._copilot = copilot_mod.CopilotSource(prefs=self.prefs)
        self._muse = muse_mod.MuseSource(prefs=self.prefs)
        self._grokbot = grokbot_mod.GrokBotSource(prefs=self.prefs)

        if demo:
            self.logs.seed_demo()
            self.accounts = demo_mod.DemoSource.accounts()

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        if not self.demo:
            def boot():
                try:
                    self.registry.rescan()
                except Exception as e:  # noqa: BLE001
                    _log.warning("registry rescan failed: %s", e)
                self.refresh()
                self.logs.refresh_if_due()
            threading.Thread(target=boot, daemon=True,
                             name="hud-boot").start()
        else:
            self.refresh()
        self._watch_connections()   # resume a sign-in started before a relaunch
        self._reschedule()

    def stop(self) -> None:
        self._stop.set()
        for t in (self._timer, self._connect_timer):
            if t is not None:
                t.join(timeout=2)
        self._executor.shutdown(wait=False, cancel_futures=True)

    def reschedule(self) -> None:
        """Public: apply a new refresh interval (menu "Refresh every")."""
        self._timer_stop.set()
        if self._timer is not None and self._timer.is_alive():
            self._timer.join(timeout=2)
        self._timer_stop = threading.Event()
        self._reschedule()

    def _reschedule(self) -> None:
        interval = 6 if self.demo else max(60.0, self.prefs.refresh_seconds)
        stop = self._timer_stop

        def loop():
            while not stop.wait(interval) and not self._stop.is_set():
                try:
                    self.refresh()
                except Exception as e:  # noqa: BLE001
                    _log.warning("scheduled refresh failed: %s", e)
        self._timer = threading.Thread(target=loop, daemon=True,
                                       name="hud-timer")
        self._timer.start()

    # -- refresh ------------------------------------------------------------

    def refresh(self) -> None:
        with self._refreshing_lock:
            if self.refreshing:
                return
            self.refreshing = True
        threading.Thread(target=self._refresh_worker, daemon=True,
                         name="hud-refresh").start()

    def _refresh_worker(self) -> None:
        try:
            loaded = self._load_snapshots()
            self._apply(loaded)
        except Exception as e:  # noqa: BLE001
            _log.exception("refresh failed")
            self.refreshing = False
            self._notify()

    def _load_snapshots(self) -> list:
        if self.demo:
            snaps, samples = self._demo_source.fetch()
            self.history.seed(samples)
            return snaps

        jobs = [
            ("claude", lambda: _as_list(self._claude.fetch())),
            ("codex", lambda: _as_list(self._codex.fetch())),
            ("antigravity", lambda: _as_list(self._antigravity.fetch())),
            ("grok", lambda: _as_list(self._grok.fetch())),
            ("copilot", lambda: _as_list(self._copilot.fetch())),
            ("muse", lambda: _as_list(self._muse.fetch())),
            ("grokbot", lambda: _as_list(self._grokbot.fetch())),
            ("custom", lambda: custom_mod.CustomSource().fetch_all()),
            ("extras", self._fetch_extras),
        ]
        all_snaps: list = []
        futures = {name: self._executor.submit(fn) for name, fn in jobs}
        for name, fut in futures.items():
            try:
                all_snaps.extend(fut.result())
            except Exception as e:  # noqa: BLE001
                _log.warning("fetch %s failed: %s", name, e)

        all_snaps = self._keep_last_good_on_blip(all_snaps)
        self.claude_waiting = None
        all_snaps = [self._claude_fallback(s) for s in all_snaps]
        self.history.record(all_snaps)
        return all_snaps

    @staticmethod
    def _is_transient(message: str) -> bool:
        return message == "HTTP 429" or message.startswith("HTTP 5")

    def _keep_last_good_on_blip(self, incoming: list) -> list:
        """Rate-limited (429) or a 5xx blip: keep showing the last good
        reading."""
        out = []
        for current in incoming:
            if current.state.kind == "error" and \
                    self._is_transient(current.state.message):
                prev = next((s for s in self.snapshots
                             if s.id == current.id), None)
                if prev is not None and prev.is_connected:
                    out.append(prev)
                    continue
            out.append(current)
        return out

    def _apply(self, loaded: list) -> None:
        annotated = self.history.annotate(loaded)
        annotated = self._decorate(annotated)
        self._narrate(annotated)
        with self._lock:
            self.snapshots = self._sorted(annotated)
            self.last_refresh = utcnow()
            self.refreshing = False
        self._check_alerts()
        if self.demo:
            self._notify()
            return
        self.logs.refresh_if_due()
        self.status.refresh_if_due([s.id for s in self.visible()])
        if self.prefs.show_dev_stats:
            self.dev.refresh_if_due()
        self._refresh_accounts_if_due()
        self._notify()

    def subscribe(self, fn) -> None:
        self._listeners.append(fn)

    def _notify(self) -> None:
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                _log.debug("store subscriber failed", exc_info=True)

    # -- accounts ------------------------------------------------------------

    def _refresh_accounts_if_due(self) -> None:
        screens = self._screen_readings_mtime()
        accounts_stale = self._accounts_at is None or \
            (utcnow() - self._accounts_at).total_seconds() > ACCOUNTS_INTERVAL
        if not (accounts_stale or screens != self._screens_at):
            return
        self._screens_at = screens
        self.refresh_accounts()

    @staticmethod
    def _screen_readings_mtime():
        try:
            return datetime.fromtimestamp(
                config_file("billing-screens.json").stat().st_mtime,
                tz=timezone.utc)
        except OSError:
            return None

    def refresh_accounts(self) -> None:
        self._accounts_at = utcnow()
        claude = self._claude

        def one(pid):
            try:
                return pid, fetch_account(pid, claude, prefs=self.prefs)
            except Exception as e:  # noqa: BLE001
                _log.debug("account fetch %s failed: %s", pid, e)
                return pid, None

        ids = set(ORDER) | {s.id for s in self.snapshots}
        out = {}
        with ThreadPoolExecutor(max_workers=8,
                                thread_name_prefix="hud-accounts") as ex:
            for pid, info in ex.map(one, ids):
                if info is not None:
                    out[pid] = info
        self.accounts = out
        self._write_events_export()
        self._check_alerts()
        self._notify()

    # -- ordering -------------------------------------------------------------

    def _sorted(self, snaps: list) -> list:
        names = {}
        for s in snaps:
            names.setdefault(s.id, s.info.name)
        ids = row_ordering.sort([s.id for s in snaps], ORDER,
                                self.prefs.row_order,
                                lambda i: names.get(i, i))
        by_id = {}
        for s in snaps:
            by_id.setdefault(s.id, s)
        return [by_id[i] for i in ids if i in by_id]

    def save_order(self, keys: list) -> None:
        self.prefs.row_order = row_ordering.merge(self.prefs.row_order, keys)
        self.snapshots = self._sorted(self.snapshots)
        self._notify()

    def reset_order(self) -> None:
        self.prefs.row_order = []
        self.snapshots = self._sorted(self.snapshots)
        self._notify()

    # -- decoration -------------------------------------------------------------

    def _decorate(self, snaps: list) -> list:
        out = []
        for s in snaps:
            s = self._attach_log_spend(s)
            if s.state.kind != "ok":
                out.append(s)
                continue
            windows = []
            for w in s.state.windows:
                if not w.sparkline and w.is_weekly:
                    hist = self.history.sparkline(provider=s.id,
                                                  window=w.label)
                    if hist:
                        w.sparkline = hist
                    elif w.gauged:
                        w.sparkline = [w.used_percent]
                windows.append(w)
            s.state.windows = windows
            out.append(s)
        return out

    @staticmethod
    def _log_source_key(pid: str) -> Optional[str]:
        if pid == "claude" or pid.startswith("claude@"):
            return "claude"
        if pid == "codex" or pid.startswith("codex@"):
            return "codex"
        if pid == "gemini" or pid.startswith("gemini@"):
            return "gemini"
        return None

    def _attach_log_spend(self, s: ProviderSnapshot) -> ProviderSnapshot:
        """Show 7-day API-equivalent $ on the row itself whenever local
        logs have priced usage."""
        key = self._log_source_key(s.id)
        week = self.logs.snapshot.week.get(key) if key else None
        if not key or week is None or week.tokens <= 0:
            return s
        msg = s.state.message

        def series(cost: bool):
            return self.logs.sparkline(source=key, days=7, cost=cost)

        def append_meters(windows):
            if any(w.label in ("7D EST", "7D API") for w in windows):
                return
            if week.cost > 0:
                m = UsageWindow.meter("7D EST", used=week.cost, unit="usd")
                m.detail = "l10n:logs.apiEquivalent"
                m.sparkline = series(True)
                windows.append(m)
            elif not any(w.label == "7D TOK" for w in windows):
                m = UsageWindow.meter("7D TOK", used=float(week.tokens),
                                      unit="tokens")
                if week.unpriced_tokens > 0:
                    m.detail = f"unpriced:{_compact(float(week.unpriced_tokens))}"
                m.sparkline = series(False)
                windows.append(m)

        if s.state.kind == "ok":
            append_meters(s.state.windows)
            return s
        if s.state.kind == "idle":
            windows = []
            append_meters(windows)
            if not windows:
                return s
            plan = s.state.plan
            s.state = ProviderState(kind="ok", windows=windows, plan=plan)
            s.stale_note = msg
            return s
        return s

    # -- Claude token-wait fallback ------------------------------------------------

    def _claude_fallback(self, s: ProviderSnapshot) -> ProviderSnapshot:
        """Claude Code's token is waiting for Claude Code to refresh it:
        instead of a Connect prompt, show today's and this week's tokens
        from Claude Code's own logs."""
        if not (s.id == "claude" or s.id.startswith("claude@")):
            return s
        if s.state.kind != "idle" or not claude_mod.is_waiting(s.state.message):
            return s
        plan = (self.accounts.get(s.id).plan
                if self.accounts.get(s.id) else None) or s.state.plan
        self.claude_waiting = s.state.message
        msg = s.state.message
        windows = []
        note = None
        last = self.history.last_known(s.id)
        if last is not None and last[0]:
            last_windows, last_at = last
            # Always attach a forecast line so the row never goes blank
            # while the token is waiting to refresh.
            windows = []
            for w in last_windows:
                w.forecast = self.history.forecast(s.id, w)
                windows.append(w)
            note = f"cached:{int(last_at.timestamp())}"
        if s.id == "claude":
            w = self.logs.snapshot.week.get("claude")
            if w is not None and w.tokens > 0:
                today = self.logs.snapshot.today.get("claude")
                windows.append(UsageWindow.meter(
                    "TODAY", used=float(today.tokens if today else 0),
                    unit="tokens"))
                if any(x.label == "7D" for x in windows):
                    if w.cost > 0:
                        windows.append(UsageWindow.meter("7D EST",
                                                         used=w.cost,
                                                         unit="usd"))
                else:
                    windows.append(UsageWindow.meter("7D TOK",
                                                     used=float(w.tokens),
                                                     unit="tokens"))
                note = note or "logs"
        if not windows:
            s.state = ProviderState(kind="idle", message=msg, plan=plan)
            return s
        s.state = ProviderState(kind="ok", windows=windows, plan=plan)
        s.stale_note = note
        return s

    # -- extras ---------------------------------------------------------------------

    def _fetch_extras(self) -> list:
        snap = self.logs.snapshot
        detected = self.registry.detected
        sources = [extras_mod.source_for(spec, detected.get(spec.id), snap)
                   for spec in self.registry.enabled_extras]
        for p in self.registry.profiles:
            info = provider_info_lookup(p.id)
            if p.provider == "codex":
                sources.append(codex_mod.CodexSource(info=info, home=p.home,
                                                     prefs=self.prefs))
            elif p.provider == "claude":
                sources.append(claude_mod.ClaudeSource(
                    info=info, prefs=self.prefs,
                    service=p.claude_keychain_service,
                    config_dir=p.config_dir))
        out = []
        with ThreadPoolExecutor(max_workers=8,
                                thread_name_prefix="hud-extras") as ex:
            futs = [ex.submit(_call_fetch, src) for src in sources]
            for f in futs:
                try:
                    out.extend(f.result() or [])
                except Exception as e:  # noqa: BLE001
                    _log.debug("extra fetch failed: %s", e)
        return out

    # -- events export --------------------------------------------------------------

    def _write_events_export(self) -> None:
        if self.demo:
            return
        inputs = []
        for pid, a in self.accounts.items():
            credits = [Credit(title=c.title,
                              amount=c.amount or None,
                              expires=c.expires)
                       for c in a.credits if c.expires is not None]
            if a.next_bill is None and not credits:
                continue
            price = _money(a.monthly_price, a.currency) \
                if a.monthly_price is not None else None
            inputs.append(ExportInput(
                provider=pid,
                provider_name=provider_info_lookup(pid).name,
                next_bill=a.next_bill, price=price, credits=credits,
                source=a.screen_source or a.source,
                checked_at=a.screen_checked_at or self._accounts_at))
        export = build_events(inputs)
        try:
            export.write(config_file(EVENTS_EXPORT_FILE))
            self.exported_events = len(export.events)
        except Exception as e:  # noqa: BLE001
            _log.warning("events export failed: %s", e)

    # -- monthly totals ---------------------------------------------------------------

    @property
    def monthly_sums(self) -> dict:
        sums = {}
        for pid in self._priced_ids():
            a = self.accounts.get(pid)
            if a is not None and a.monthly_price is not None:
                sums[a.currency] = sums.get(a.currency, 0.0) + a.monthly_price
        return sums

    @property
    def monthly_total(self) -> Optional[MonthlyTotal]:
        ids = self._priced_ids()
        if not ids:
            return None
        sums = self.monthly_sums
        read = sum(1 for i in ids
                   if self.accounts.get(i) is not None
                   and self.accounts[i].monthly_price is not None)
        text = ("–" if not sums else " + ".join(
            _money(sums[k], k) for k in sorted(sums)))
        return MonthlyTotal(text=text, read=read, of=len(ids))

    def _priced_ids(self) -> list:
        """Only subscriptions have a monthly price; local servers, API
        meters and log-only rows don't."""
        ids = []
        for s in self.visible():
            pid = s.id
            a = self.accounts.get(pid)
            if a is None:
                continue
            base = pid.split("@", 1)[0]
            # A family (Google AI) is one subscription: only its billing
            # row counts toward the total.
            fam = row_ordering.family_of(pid)
            if fam is not None and base != fam.billing_provider:
                continue
            spec = ProviderCatalog.spec(base)
            if spec is None:
                ids.append(pid)
                continue
            if DataSource.BILLING_SCREEN in spec.sources and (
                    base in ProviderRegistry.NATIVE or bool(a.from_screen)):
                ids.append(pid)
        return ids

    # -- connect ------------------------------------------------------------------------

    def _source_for(self, pid: str):
        if pid == "claude":
            return self._claude
        base = pid.split("@", 1)[0]
        return {
            "claude": self._claude, "codex": self._codex,
            "antigravity": self._antigravity, "grok": self._grok,
            "copilot": self._copilot, "muse": self._muse,
            "grokbot": self._grokbot,
        }.get(base)

    def connect(self, pid: str) -> None:
        name = next((s.info.name for s in self.snapshots if s.id == pid),
                    None) or provider_info_lookup(pid).name
        result = connect_mod.start(pid, name)
        if result == connect_mod.Started.UNSUPPORTED:
            return
        # alreadyOpen: window brought to front; keep the current note
        if result == connect_mod.Started.OPENED:
            self.connect_notes[pid] = (
                "Approve the code in your browser. It isn't done until you "
                "press Approve." if pid == "muse"
                else "Finish signing in in the Terminal window and browser…")
        self.prefs.hidden = set(self.prefs.hidden) - {pid}
        self._watch_connections()
        self._notify()

    def _watch_connections(self) -> None:
        if self.demo or self._connect_timer is not None or \
                not connect_mod.pending_ids():
            return

        def loop():
            while not self._stop.is_set():
                try:
                    self._poll_connections()
                except Exception as e:  # noqa: BLE001
                    _log.debug("connect poll failed: %s", e)
                if not connect_mod.pending_ids():
                    break
                self._stop.wait(CONNECT_POLL_SECONDS)
            self._connect_timer = None
        self._connect_timer = threading.Thread(target=loop, daemon=True,
                                               name="hud-connect")
        self._connect_timer.start()

    def _poll_connections(self) -> None:
        ids = connect_mod.pending_ids()
        if not ids:
            return
        if self._polling:
            return
        self._polling = True
        try:
            for pid in ids:
                src = self._source_for(pid)
                if src is None:
                    connect_mod.finish(pid)
                    continue
                why = connect_mod.failure(pid)
                if why:  # the sign-in script checked and gave up
                    connect_mod.finish(pid)
                    self.connect_notes[pid] = f"Sign-in didn't connect: {why}"
                    self._say(f"{provider_info_lookup(pid).name} sign-in failed",
                              LogLine.KIND_WARN)
                    continue
                fresh = _as_list(src.fetch())
                snap = fresh[0] if fresh else None
                if snap is None or not snap.is_connected:
                    continue
                connect_mod.finish(pid)
                self.connect_notes.pop(pid, None)
                for i, s in enumerate(self.snapshots):
                    if s.id == pid:
                        self.snapshots[i] = snap
                        break
                self._say(f"{snap.info.name} connected", LogLine.KIND_INFO)
                self.refresh()   # full refresh so history/forecast pick it up
        finally:
            self._polling = False

    # -- visible -------------------------------------------------------------------------

    def visible(self) -> list:
        hidden = self.prefs.hidden
        show_unavailable = self.prefs.show_unavailable
        out = []
        for s in self.snapshots:
            if s.id in hidden or (not show_unavailable and not s.is_available):
                continue
            a = self.accounts.get(s.id)
            if a is not None and a.plan_overridden and a.plan:
                s.plan_override = a.plan
            out.append(s)
        return out

    # -- combat log ------------------------------------------------------------------------

    def _say(self, text: str, kind: str, at=None) -> None:
        self.log.append(LogLine(at=as_utc(at) or utcnow(), text=text,
                                kind=kind))
        if len(self.log) > 30:
            del self.log[:len(self.log) - 30]

    def _narrate(self, snaps: list) -> None:
        now = utcnow()
        online = [s for s in snaps if s.windows]
        if not self._previous:
            self._previous = {s.id: s for s in snaps}
            self._say(f"Raid assembled · {len(online)} online",
                      LogLine.KIND_INFO, at=now)
            warns = [(s, w, w.forecast) for s in online for w in s.windows
                     if w.forecast is not None and w.forecast.warns_before_reset]
            if warns:
                far = datetime.max.replace(tzinfo=timezone.utc)
                s, w, f = min(warns, key=lambda t: t[2].hits_limit_at or far)
                if f.hits_limit_at:
                    lang = self.prefs.language
                    self._say(l10n_text("log.runsDry", lang, s.info.name,
                                        w.label,
                                        l10n_clock(f.hits_limit_at, now=now,
                                                   language=lang)),
                              LogLine.KIND_WARN, at=now)
            return

        for s in snaps:
            prev = self._previous.get(s.id)
            if prev is None:
                continue
            name = s.info.name
            if prev.windows and not s.windows and s.is_available:
                self._say(f"{name} has gone offline", LogLine.KIND_DANGER,
                          at=now)
                continue
            if not prev.windows and s.windows:
                self._say(f"{name} joins the raid", LogLine.KIND_INFO, at=now)
            for w in s.windows:
                pw = next((x for x in prev.windows if x.label == w.label),
                          None)
                if pw is None:
                    continue
                reset_moved = ((w.resets_at.timestamp()
                                if w.resets_at else 0)
                               - (pw.resets_at.timestamp()
                                  if pw.resets_at else 0)) > 3600 \
                    if (w.resets_at or pw.resets_at) else False
                if pw.used_percent - w.used_percent >= 25 or \
                        (reset_moved and w.used_percent < pw.used_percent):
                    self.revived_at[s.id] = now
                    self._say(f"✚ {name} {w.label} resurrected · "
                              f"{round(w.remaining_percent)}% HP",
                              LogLine.KIND_HEAL, at=now)
                elif pw.used_percent < 100 and w.used_percent >= 100:
                    self._say(f"☠ {name} has been defeated ({w.label})",
                              LogLine.KIND_DANGER, at=now)
                elif pw.used_percent < 95 and w.used_percent >= 95:
                    self._say(f"{name} is Exhausted · {w.label} at "
                              f"{int(w.used_percent)}%",
                              LogLine.KIND_DANGER, at=now)
                elif pw.used_percent < 90 and w.used_percent >= 90:
                    self._say(f"{name} {w.label} is at {int(w.used_percent)}% "
                              "· low HP", LogLine.KIND_DANGER, at=now)
                elif w.forecast is not None and w.forecast.warns_before_reset \
                        and not (pw.forecast is not None
                                 and pw.forecast.warns_before_reset) \
                        and w.forecast.hits_limit_at:
                    lang = self.prefs.language
                    self._say(l10n_text("log.runsDry", lang, name, w.label,
                                        l10n_clock(w.forecast.hits_limit_at,
                                                   now=now, language=lang)),
                              LogLine.KIND_WARN, at=now)
        self._previous = {s.id: s for s in snaps}

    # -- alerts ------------------------------------------------------------------------------

    @property
    def alert_settings(self) -> AlertSettings:
        return AlertSettings.load(config_file(ALERTS_FILE))

    @alert_settings.setter
    def alert_settings(self, value: AlertSettings) -> None:
        try:
            p = config_file(ALERTS_FILE)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(value.to_dict(), indent=2,
                                    sort_keys=True), encoding="utf-8")
        except OSError as e:
            _log.warning("alerts.json write failed: %s", e)

    def _check_alerts(self) -> None:
        if self.demo:
            return
        quotas = []
        for s in self.snapshots:
            if s.stale_note is not None:
                continue
            for w in s.gauges:
                quotas.append(QuotaReading(provider=s.id,
                                           provider_name=s.info.name,
                                           window=w.label,
                                           used=w.used_percent,
                                           resets_at=w.resets_at))
        bills = []
        for pid, a in self.accounts.items():
            bills.append(BillingReading(
                provider=pid,
                provider_name=provider_info_lookup(pid).name,
                next_bill=(a.next_bill
                           if not a.stale_reasons else None),
                price=(_money(a.monthly_price, a.currency)
                       if a.monthly_price is not None else None),
                credits=[Credit(title=c.title,
                                amount=c.amount or None,
                                expires=c.expires)
                         for c in a.credits if c.expires is not None]))
        fired = AlertEngine.evaluate(
            quotas=quotas, bills=bills,
            settings=self.alert_settings, memory=self._alert_memory)
        for a in fired:
            self._notify_alert(a.title, a.body)
        try:
            self._alert_memory.save(support_file(ALERT_MEMORY_FILE))
        except Exception as e:  # noqa: BLE001
            _log.debug("alert memory save failed: %s", e)

    def _notify_alert(self, title: str, body: str) -> None:
        """Desktop notification hook. The UI (or a notifier backend) can
        replace this; the default logs the alert."""
        hook = getattr(self, "alert_hook", None)
        if callable(hook):
            try:
                hook(title, body)
                return
            except Exception:  # noqa: BLE001
                pass
        _log.info("alert: %s — %s", title, body)
        self._say(f"⚠ {title}: {body}", LogLine.KIND_WARN)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _as_list(result) -> list:
    if result is None:
        return []
    if isinstance(result, ProviderSnapshot):
        return [result]
    if isinstance(result, (list, tuple)):
        return list(result)
    return [result]


def _call_fetch(src):
    fn = getattr(src, "fetch", None)
    if fn is None:
        return []
    return _as_list(fn())
