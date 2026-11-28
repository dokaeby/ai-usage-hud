"""Application entry — port of App.swift PhosphorMain + AppDelegate.

CLI:
  --demo               dummy data (PHOSPHOR_DEMO / AI_USAGE_HUD_DEMO also work)
  --export-themes [d]  write the five built-in theme JSONs and exit
  --check <id>         fetch one provider once and print the result
  --detect             list detected catalog providers
  --scan-logs          incremental local-log scan, print totals
  --fetch-logos        download official logos and exit
  PHOSPHOR_CYCLE=<s>   with --demo, rotate themes every s seconds (screenshots)
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger("ai_usage_hud.ui.app")


def _args() -> list[str]:
    return sys.argv[1:]


def _arg_value(flag: str) -> Optional[str]:
    args = _args()
    if flag in args:
        i = args.index(flag)
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            return args[i + 1]
        return ""
    return None


def _has(flag: str) -> bool:
    return flag in _args()


# ---------------------------------------------------------------------------
# non-UI commands

def cmd_export_themes() -> int:
    from .theme import export_themes
    target = _arg_value("--export-themes")
    d = Path(target) if target else (Path.home() / ".config" / "ai-usage-hud" / "themes")
    n = export_themes(d)
    print(f"wrote {n} built-in themes to {d}")
    return 0


def _store_cls():
    try:
        from ..store import UsageStore  # type: ignore
        return UsageStore
    except Exception as e:
        logger.debug("store unavailable: %s", e)
        return None


def cmd_check(pid: str) -> int:
    cls = _store_cls()
    if cls is None:
        print("not yet available: store.py is still being written")
        return 2
    store = cls(demo=False)
    try:
        store.start()
        import time
        deadline = time.time() + 30
        snap = None
        while time.time() < deadline:
            snaps = getattr(store, "snapshots", []) or []
            snap = next((s for s in snaps if s.id == pid), None)
            if snap is not None and snap.state.kind != "loading":
                break
            time.sleep(0.5)
        if snap is None:
            print(f"✗ unknown provider {pid}")
            return 2
        st = snap.state
        if st.kind == "ok":
            wins = snap.windows[:3]
            parts = [f"{w.label} {w.amount_text or str(round(w.used_percent)) + '%'}" for w in wins]
            print(f"✓ {snap.info.name} connected{(' (' + snap.plan + ')') if snap.plan else ''} — {' · '.join(parts)}")
            return 0
        if st.kind == "idle":
            print(f"✓ {snap.info.name} connected{(' (' + snap.plan + ')') if snap.plan else ''} — {st.message}")
            return 0
        print(f"✗ {snap.info.name}: {st.message}")
        return 1
    finally:
        try:
            store.stop()
        except Exception:
            pass


def cmd_detect() -> int:
    try:
        from ..core.catalog import Detector
        found = Detector().detected()
    except Exception:
        print("not yet available: provider registry is still being written")
        return 2
    try:
        from ..core.catalog import ProviderCatalog  # type: ignore
        specs = ProviderCatalog.all()
    except Exception:
        specs = []
    for s in specs:
        mark = "●" if getattr(s, "id", "") in found else "○"
        print(f"{mark} {getattr(s, 'id', '?'):<14} {found.get(getattr(s, 'id', ''), '—')}")
    print(f"{len(found)} of {len(specs)} catalog providers found")
    return 0


def cmd_scan_logs() -> int:
    try:
        import time
        from ..usage_logs import UsageLogs
        logs = UsageLogs(load=True)
        logs.refresh_if_due(force=True)
        deadline = time.time() + 300
        while getattr(logs, "scanning", False) and time.time() < deadline:
            time.sleep(0.5)
        snap = logs.snapshot
        for src in ("claude", "codex", "gemini", "cline", "roo"):
            for label, bucket in (("today", snap.today), ("7d", snap.week),
                                  ("30d", snap.month)):
                s = bucket.get(src)
                if s is None:
                    continue
                cost = f"${s.cost:.2f}" if s.cost else "-"
                print(f"{src:<8} {label:<6} {s.tokens:>12,} tokens  {cost}")
        return 0
    except Exception as e:
        print(f"scan failed: {e}")
        return 2


def cmd_fetch_logos() -> int:
    from . import logos
    got = logos.download()
    print("nothing new (already present or unreachable)" if not got else "✓ " + ", ".join(got))
    return 0


# ---------------------------------------------------------------------------
# UI launch

def main() -> int:
    args = _args()

    if "--export-themes" in args:
        return cmd_export_themes()
    if "--check" in args:
        pid = _arg_value("--check")
        return cmd_check(pid) if pid else 2
    if "--detect" in args:
        return cmd_detect()
    if "--scan-logs" in args:
        return cmd_scan_logs()
    if "--fetch-logos" in args:
        return cmd_fetch_logos()

    # ---- UI ----
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtCore import QTimer

    from ..paths import ensure_dirs
    ensure_dirs()

    app = QApplication(sys.argv[:1])
    app.setApplicationName("AI Usage HUD")
    app.setQuitOnLastWindowClosed(False)

    from ..prefs import Prefs
    from .widgets import T
    from .theme import load_theme
    from .hud_window import HUDWindow
    from .tray import TrayIcon
    from .menu import build_menu
    from . import logos

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")

    prefs = Prefs()
    T.bind(prefs)
    demo = "--demo" in args or bool(os.environ.get("PHOSPHOR_DEMO")) \
        or bool(os.environ.get("AI_USAGE_HUD_DEMO"))

    cls = _store_cls()
    store = None
    if cls is not None:
        try:
            store = cls(demo=demo)
        except TypeError:
            try:
                store = cls()
            except Exception:
                logger.exception("UsageStore init failed")
        except Exception:
            logger.exception("UsageStore init failed")
    if store is None:
        # store.py isn't ready — run the HUD with an empty snapshot list so the
        # chrome still works and layout can be verified.
        logger.warning("UsageStore unavailable; running with empty store")
        store = _EmptyStore()

    hud = HUDWindow(store, prefs)
    hud._theme = load_theme(prefs.theme, prefs)
    hud._apply_theme()
    hud._restore_size()
    hud.restore_geometry()
    if not (prefs.hud_width or prefs.hud_height):
        hud.place_top_right()
    hud.show()

    def menu_factory():
        return build_menu(store, prefs, hud, hud)

    tray = None
    if QSystemTrayIcon_supported():
        tray = TrayIcon(store, hud, menu_factory, app)
        tray.show()

    try:
        store.start()
    except Exception:
        logger.exception("store.start failed")

    # theme cycle for --demo screenshots
    cycle = os.environ.get("PHOSPHOR_CYCLE") or os.environ.get("AI_USAGE_HUD_CYCLE")
    if demo and cycle:
        try:
            secs = float(cycle)
            if secs > 0:
                from .theme import all_themes
                def _cycle():
                    themes = all_themes()
                    ids = [t.id for t in themes]
                    if not ids:
                        return
                    i = ids.index(prefs.theme) if prefs.theme in ids else -1
                    prefs.theme = ids[(i + 1) % len(ids)]
                QTimer.singleShot(int(secs * 1000), lambda: _cycle_loop(secs, _cycle))
        except ValueError:
            pass

    # HUD refresh when store signals changes. Store notifies from worker
    # threads — marshal onto the GUI thread via a queued signal.
    notify = lambda: None  # noqa: E731
    try:
        from PySide6.QtCore import QObject, Signal

        class _Bridge(QObject):
            changed = Signal()
            alerted = Signal(str, str)

        bridge = _Bridge()
        bridge.changed.connect(hud.refresh)
        if tray is not None:
            bridge.alerted.connect(tray.showMessage)
        notify = bridge.changed.emit
        store.subscribe(lambda *a, **k: notify())
        store.alert_hook = lambda t, b: bridge.alerted.emit(t, b)
    except Exception:
        pass

    # one-time logo prompt (skipped in demo)
    if not demo and not prefs.logo_prompt_answered:
        QTimer.singleShot(1500, lambda: _ask_logos(app, prefs, hud, notify))
    elif not demo and logos.has_downloaded():
        import threading
        threading.Thread(target=lambda: logos.download(), daemon=True).start()

    return app.exec()


def _cycle_loop(secs: float, fn):
    from PySide6.QtCore import QTimer
    fn()
    QTimer.singleShot(int(secs * 1000), lambda: _cycle_loop(secs, fn))


def QSystemTrayIcon_supported() -> bool:
    from PySide6.QtWidgets import QSystemTrayIcon
    return QSystemTrayIcon.isSystemTrayAvailable()


def _ask_logos(app, prefs, hud, notify=None):
    box = QMessageBox()
    box.setWindowTitle("Use official logos?")
    box.setText("Download each service's icon from its own website "
                "(claude.com, chatgpt.com, gemini.google.com, …) into the icons folder?")
    box.setInformativeText("You can remove them any time from Providers → Remove Downloaded Logos.")
    yes = box.addButton("Download Logos", QMessageBox.AcceptRole)
    box.addButton("Keep Monograms", QMessageBox.RejectRole)
    box.exec()
    prefs.logo_prompt_answered = True
    if box.clickedButton() is yes:
        import threading
        def run():
            try:
                logos.download()
                from .widgets import reset_icon_cache
                reset_icon_cache()
                if notify:
                    notify()
            except Exception:
                logger.exception("logo download failed")
        threading.Thread(target=run, daemon=True).start()


class _EmptyStore:
    """Fallback when store.py isn't importable yet: everything empty/disabled."""

    snapshots: list = []
    last_refresh = None
    refreshing = False
    log: list = []
    accounts: dict = {}
    connect_notes: dict = {}
    revived_at: dict = {}
    exported_events = 0

    def start(self): pass
    def stop(self): pass
    def refresh(self): pass
    def subscribe(self, fn): pass
    def visible(self): return []

    @property
    def monthly_total(self): return None
    @property
    def monthly_sums(self): return {}
    @property
    def registry(self): return None
    @property
    def dev(self): return None
    @property
    def logs(self): return None
    @property
    def status(self): return None
