"""Tray/HUD context menu — port of App.swift makeMenu/menuNeedsUpdate.

Built fresh on every ``aboutToShow`` so checkable states and provider lists
stay current. All store/registry access is defensive: sibling modules may not
exist yet and degrade to disabled/absent menu entries.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu

from ..paths import config_dir, config_file
from ..prefs import Prefs
from . import logos as logos_mod
from .theme import all_themes, export_themes, load_theme, theme_problems
from .widgets import T, family_of, hide_provider, show_provider

logger = logging.getLogger("ai_usage_hud.ui.menu")

ALERTS_FILE = config_file("alerts.json")
EVENTS_EXPORT = config_file("events-export.json")
PROVIDERS_JSON = config_file("providers.json")

_ALERT_DEFAULTS = {
    "warnEnabled": True, "warnAt": 70.0,
    "criticalEnabled": True, "criticalAt": 90.0,
    "resetEnabled": True, "resetFrom": 50.0,
    "billEnabled": True, "billDaysBefore": 1,
    "creditEnabled": True, "creditDaysBefore": 3,
}


def _read_alerts() -> dict:
    try:
        if ALERTS_FILE.exists():
            d = json.loads(ALERTS_FILE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return {**_ALERT_DEFAULTS, **{k: v for k, v in d.items() if k in _ALERT_DEFAULTS}}
    except Exception:
        pass
    return dict(_ALERT_DEFAULTS)


def _write_alerts(d: dict) -> None:
    try:
        ALERTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        ALERTS_FILE.write_text(json.dumps(d, indent=2), encoding="utf-8")
    except OSError:
        logger.exception("alerts.json write failed")


def _alert_settings(store):
    """Prefer store.alert_settings (object) else the JSON file."""
    a = getattr(store, "alert_settings", None)
    if a is not None:
        return a
    return _read_alerts()


def _alert_value(a, key: str, default=None):
    if isinstance(a, dict):
        return a.get(key, default)
    # object with camelCase or snake_case attrs
    for name in (key, _snake(key)):
        if hasattr(a, name):
            return getattr(a, name)
    return default


def _set_alert(store, key: str, value) -> None:
    a = getattr(store, "alert_settings", None)
    if a is not None and not isinstance(a, dict):
        for name in (key, _snake(key)):
            if hasattr(a, name):
                setattr(a, name, value)
                setter = getattr(store, "alert_settings", None)
                # store may expose a property setter — try assigning back
                try:
                    store.alert_settings = a
                except Exception:
                    pass
                return
        # fall through to file
    d = _read_alerts()
    d[key] = value
    _write_alerts(d)


def _snake(key: str) -> str:
    out = []
    for ch in key:
        out.append("_" + ch.lower() if ch.isupper() else ch)
    return "".join(out).lstrip("_")


def _login_enabled() -> bool:
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\CurrentVersion\Run")
            try:
                winreg.QueryValueEx(key, "AIUsageHUD")
                return True
            except FileNotFoundError:
                return False
            finally:
                winreg.CloseKey(key)
        except Exception:
            return False
    return False


def _set_login(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_SET_VALUE)
        if enabled:
            cmd = f'"{sys.executable}" -m ai_usage_hud'
            winreg.SetValueEx(key, "AIUsageHUD", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, "AIUsageHUD")
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:
        logger.exception("login item toggle failed")
        return False


def _reveal(path: Path, sample: str = "") -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if sample and not path.exists():
            path.write_text(sample, encoding="utf-8")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
    except Exception:
        logger.exception("reveal failed for %s", path)


def _snap_state_label(s) -> str:
    st = getattr(s, "state", None)
    kind = getattr(st, "kind", "")
    msg = getattr(st, "message", "") or ""
    if kind == "unavailable":
        return f"{s.info.name} — {msg}"
    if kind == "error":
        return f"{s.info.name} — ⚠︎ {msg}"
    return s.info.name


def build_menu(store, prefs: Prefs, hud, parent=None) -> QMenu:
    """Port of menuNeedsUpdate. `hud` exposes toggle_visible/hud_visible."""
    m = QMenu(parent)

    def act(title: str, fn=None, checkable: bool = False, checked: bool = False):
        a = m.addAction(title)
        a.setCheckable(checkable)
        if checkable:
            a.setChecked(checked)
        if fn is not None:
            a.triggered.connect(fn)
        return a

    def sub(title: str) -> tuple[QMenu, object]:
        sm = QMenu(title, m)
        parent_act = m.addMenu(sm)
        return sm, parent_act

    # -- per-provider "Hide — X" when right-clicked on a row -------------------
    key = getattr(hud, "last_right_click_provider", None)
    if key:
        name = provider_info_name_safe(store, key)
        act(T.t("menu.hideProvider", name),
            lambda: hide_provider(prefs, key))
        m.addSeparator()

    act(T.t("menu.hideHUD") if getattr(hud, "hud_visible", True)
        else T.t("menu.showHUD"),
        lambda: hud.toggle_visible())
    act(T.t("menu.refreshNow"), lambda: _refresh(store))
    m.addSeparator()

    # -- Theme -----------------------------------------------------------------
    themes, tprobs = all_themes(), theme_problems()
    current = load_theme(prefs.theme, prefs).id
    sm, _ = sub(T.t("menu.theme"))
    for t in themes:
        a = sm.addAction(t.name)
        a.setCheckable(True)
        a.setChecked(t.id == current)
        a.triggered.connect(lambda _=False, tid=t.id: setattr(prefs, "theme", tid))
    sm.addSeparator()
    for p in tprobs:
        a = sm.addAction("⚠︎ " + p)
        a.setEnabled(False)
    act_open = sm.addAction(T.t("menu.openThemes"))
    act_open.triggered.connect(lambda: _open_themes_folder())

    # -- Compact / Opacity / Click-through / Language ---------------------------
    c = m.addAction(T.t("menu.compact"))
    c.setCheckable(True); c.setChecked(bool(prefs.compact))
    c.triggered.connect(lambda: setattr(prefs, "compact", not prefs.compact))

    sm, _ = sub(T.t("menu.opacity"))
    for v in (1.0, 0.85, 0.7, 0.5, 0.3):
        a = sm.addAction(f"{int(v * 100)}%")
        a.setCheckable(True); a.setChecked(abs(prefs.opacity - v) < 0.01)
        a.triggered.connect(lambda _=False, vv=v: setattr(prefs, "opacity", vv))

    ct = m.addAction(T.t("menu.clickThrough"))
    ct.setCheckable(True); ct.setChecked(bool(prefs.click_through))
    ct.triggered.connect(lambda: setattr(prefs, "click_through", not prefs.click_through))

    sm, _ = sub(T.t("menu.language"))
    lang_map = {"english": "lang.english", "korean": "lang.korean", "system": "lang.system"}
    for raw, key_l in lang_map.items():
        a = sm.addAction(T.t(key_l))
        a.setCheckable(True); a.setChecked(prefs.language == raw)
        a.triggered.connect(lambda _=False, r=raw: setattr(prefs, "language", r))
    m.addSeparator()

    # -- Providers ---------------------------------------------------------------
    sm, _ = sub(T.t("menu.providers"))
    hdr = sm.addAction(T.t("menu.visibleServices")); hdr.setEnabled(False)
    if prefs.hud_user_sized:
        rs = sm.addAction(T.t("menu.resetWindowSize"))
        rs.triggered.connect(lambda: getattr(hud, "reset_size", lambda: None)())
    snaps = list(getattr(store, "snapshots", []) or [])
    last_family = None
    for s in snaps:
        fam = family_of(s.id)
        if fam and fam["id"] != last_family:
            h = sm.addAction(fam["name"]); h.setEnabled(False)
        last_family = fam["id"] if fam else None
        label = _snap_state_label(s)
        accounts = getattr(store, "accounts", {}) or {}
        acc = accounts.get(s.id)
        stale = getattr(acc, "stale_text", None) if acc else None
        if stale:
            label += f" — ⚠︎ {stale.lower()}"
        a = sm.addAction(label)
        a.setCheckable(True)
        a.setChecked(s.id not in prefs.hidden)
        pid = s.id
        a.triggered.connect(lambda _=False, p=pid: _toggle_provider(prefs, p))
        if fam:
            a.setData(True)  # indentation hint (QMenu has no indent; keep flat)

    offline = [s for s in snaps
               if not getattr(s, "is_connected", False)
               and s.id.split("@", 1)[0] in {"claude", "codex", "antigravity", "grok", "copilot", "muse"}]
    if offline:
        sm.addSeparator()
        for s in offline:
            a = sm.addAction(T.t("menu.connect", s.info.name))
            a.triggered.connect(lambda _=False, p=s.id: _connect(store, p))
    if snaps:
        sm.addSeparator()

    # More Providers (registry extras)
    reg = getattr(store, "registry", None)
    if reg is not None:
        detected = getattr(reg, "detected", {}) or {}
        extras = getattr(reg, "extras", []) or []
        more = QMenu(T.t("menu.moreProviders",
                          str(sum(1 for e in extras if (getattr(e, "id", "") in detected))),
                          str(len(extras))), sm)
        groups = [
            (T.t("menu.installedOnMac"), [e for e in extras if getattr(e, "id", "") in detected]),
            (T.t("menu.notFound"), [e for e in extras if getattr(e, "id", "") not in detected]),
        ]
        for title, specs in groups:
            if not specs:
                continue
            h = more.addAction(title); h.setEnabled(False)
            for spec in specs:
                sid = getattr(spec, "id", "")
                how = detected.get(sid) or T.t("menu.notInstalled")
                fam = family_of(sid)
                prefix = f"{fam['name']} › " if fam else ""
                label = f"{prefix}{getattr(spec, 'name', sid)} — {how}"
                a = more.addAction(label)
                a.setCheckable(True)
                try:
                    a.setChecked(bool(reg.is_enabled(sid)))
                except Exception:
                    pass
                a.triggered.connect(lambda _=False, i=sid: _toggle_catalog(store, prefs, i))
            more.addSeparator()
        ra = more.addAction(T.t("menu.rescan"))
        ra.triggered.connect(lambda: _rescan(store))
        pm = sm.addMenu(more)

        # Extra Accounts
        profiles = getattr(reg, "profiles", []) or []
        problems = getattr(reg, "profile_problems", getattr(reg, "profileProblems", [])) or []
        am = QMenu(T.t("menu.extraAccounts", str(len(profiles))), sm)
        for p in profiles:
            h = am.addAction(f"{_profile_name(p)} — {_profile_detail(p)}")
            h.setEnabled(False)
        for prob in problems:
            h = am.addAction("⚠︎ " + str(prob)); h.setEnabled(False)
        if profiles or problems:
            am.addSeparator()
        ea = am.addAction(T.t("menu.editAccounts"))
        ea.triggered.connect(lambda: _open_accounts())
        sm.addMenu(am)

    sm.addSeparator()
    su = sm.addAction(T.t("menu.showUnavailable"))
    su.setCheckable(True); su.setChecked(bool(prefs.show_unavailable))
    su.triggered.connect(lambda: setattr(prefs, "show_unavailable", not prefs.show_unavailable))
    ac = sm.addAction(T.t("menu.addCustom"))
    ac.triggered.connect(lambda: _open_custom_providers())
    ro = sm.addAction(T.t("menu.resetOrder"))
    ro.setEnabled(bool(prefs.row_order))
    ro.triggered.connect(lambda: _reset_order(store, prefs))
    cr = sm.addAction(T.t("menu.claudeResets"))
    cr.setCheckable(True); cr.setChecked(bool(prefs.claude_reset_credits))
    def _toggle_credits():
        prefs.claude_reset_credits = not prefs.claude_reset_credits
        _refresh_accounts(store)
    cr.triggered.connect(_toggle_credits)
    sm.addSeparator()
    dl = sm.addAction(T.t("menu.downloadLogos"))
    dl.triggered.connect(lambda: _download_logos(prefs))
    if logos_mod.has_downloaded():
        rm = sm.addAction(T.t("menu.removeLogos"))
        rm.triggered.connect(lambda: _remove_logos(prefs))

    # -- Usage chart / dev stats ----------------------------------------------------
    ch = m.addAction(T.t("menu.chart"))
    ch.setCheckable(True); ch.setChecked(bool(prefs.show_chart))
    ch.triggered.connect(lambda: _toggle_chart(store, prefs))
    dv = m.addAction(T.t("menu.devStats"))
    dv.setCheckable(True); dv.setChecked(bool(prefs.show_dev_stats))
    dv.triggered.connect(lambda: _toggle_dev_stats(store, prefs))
    if prefs.show_dev_stats:
        dev = getattr(store, "dev", None)
        counts = getattr(dev, "counts", None) if dev else None
        if counts is not None:
            sr = m.addAction(T.t("menu.saveReceipt"))
            sr.triggered.connect(lambda: _save_receipt(store))

    # -- Notifications ---------------------------------------------------------------
    alerts = _alert_settings(store)
    nm = QMenu(T.t("menu.notifications"), m)
    bill_key = "menu.billDueOne" if int(_alert_value(alerts, "billDaysBefore", 1) or 1) == 1 else "menu.billDue"
    toggles = [
        (T.t("menu.warnAt", str(int(_alert_value(alerts, "warnAt", 70)))), "warnEnabled", _alert_value(alerts, "warnEnabled", True)),
        (T.t("menu.criticalAt", str(int(_alert_value(alerts, "criticalAt", 90)))), "criticalEnabled", _alert_value(alerts, "criticalEnabled", True)),
        (T.t("menu.windowReset", str(int(_alert_value(alerts, "resetFrom", 50)))), "resetEnabled", _alert_value(alerts, "resetEnabled", True)),
        (T.t(bill_key, str(_alert_value(alerts, "billDaysBefore", 1))), "billEnabled", _alert_value(alerts, "billEnabled", True)),
        (T.t("menu.creditExpiry", str(_alert_value(alerts, "creditDaysBefore", 3))), "creditEnabled", _alert_value(alerts, "creditEnabled", True)),
    ]
    for title, key, on in toggles:
        a = nm.addAction(title)
        a.setCheckable(True); a.setChecked(bool(on))
        a.triggered.connect(lambda _=False, k=key, cur=bool(on): _toggle_alert(store, k, not cur))
    nm.addSeparator()
    ea = nm.addAction(T.t("menu.editAlerts"))
    ea.triggered.connect(lambda: _reveal(ALERTS_FILE, "{}"))
    m.addMenu(nm)

    # -- Billing screens stale ---------------------------------------------------------
    stale_names = [s.info.name for s in snaps
                   if (getattr((getattr(store, "accounts", {}) or {}).get(s.id), "stale_text", None))]
    if stale_names:
        a = m.addAction(T.t("menu.billingStale", ", ".join(stale_names)))
        a.setEnabled(False)

    exported = int(getattr(store, "exported_events", 0) or 0)
    oe = m.addAction(T.t("menu.calendarExport", str(exported)))
    oe.triggered.connect(lambda: _reveal(EVENTS_EXPORT))
    m.addSeparator()

    # -- Refresh every ------------------------------------------------------------------
    em = QMenu(T.t("menu.refreshEvery"), m)
    for title, secs in ((T.t("menu.every1"), 60.0), (T.t("menu.every3"), 180.0),
                        (T.t("menu.every5"), 300.0), (T.t("menu.every10"), 600.0)):
        a = em.addAction(title)
        a.setCheckable(True); a.setChecked(abs(prefs.refresh_seconds - secs) < 1)
        a.triggered.connect(lambda _=False, s=secs: _set_interval(store, prefs, s))
    m.addMenu(em)

    # -- Launch at login -----------------------------------------------------------------
    li = m.addAction(T.t("menu.launchAtLogin"))
    li.setCheckable(True); li.setChecked(_login_enabled())
    li.setEnabled(sys.platform == "win32")
    li.triggered.connect(lambda: _set_login(not _login_enabled()))
    m.addSeparator()

    q = m.addAction(T.t("menu.quit"))
    q.triggered.connect(lambda: QApplication_quit())
    return m


def QApplication_quit():
    from PySide6.QtWidgets import QApplication
    QApplication.quit()


# ---------------------------------------------------------------------------
# action helpers

def _refresh(store):
    fn = getattr(store, "refresh", None)
    if callable(fn):
        try:
            fn()
        except Exception:
            logger.exception("store.refresh failed")
    _refresh_accounts(store)


def _connect(store, pid: str):
    fn = getattr(store, "connect", None)
    if callable(fn):
        try:
            fn(pid)
        except Exception:
            logger.exception("connect %s failed", pid)


def _toggle_provider(prefs: Prefs, pid: str):
    if pid in prefs.hidden:
        show_provider(prefs, pid)
    else:
        hide_provider(prefs, pid)


def _toggle_catalog(store, prefs: Prefs, pid: str):
    reg = getattr(store, "registry", None)
    fn = getattr(reg, "toggle", None) if reg else None
    if callable(fn):
        try:
            fn(pid)
        except Exception:
            logger.exception("registry.toggle failed")
    try:
        prefs.hidden = set(prefs.hidden) - {pid}
    except Exception:
        pass
    _refresh(store)


def _rescan(store):
    reg = getattr(store, "registry", None)
    fn = getattr(reg, "rescan", None) if reg else None
    if callable(fn):
        try:
            import threading
            threading.Thread(target=lambda: fn(), daemon=True).start()
        except Exception:
            logger.exception("registry.rescan failed")
    _refresh(store)


def _reset_order(store, prefs: Prefs):
    fn = getattr(store, "reset_order", None)
    if callable(fn):
        try:
            fn()
        except Exception:
            pass
    prefs.row_order = []


def _refresh_accounts(store):
    fn = getattr(store, "refresh_accounts", None)
    if callable(fn):
        try:
            fn()
        except Exception:
            pass


def _set_interval(store, prefs: Prefs, secs: float):
    prefs.refresh_seconds = secs
    fn = getattr(store, "reschedule", None)
    if callable(fn):
        try:
            fn()
        except Exception:
            pass


def _toggle_chart(store, prefs: Prefs):
    prefs.show_chart = not prefs.show_chart
    if prefs.show_chart:
        logs = getattr(store, "logs", None)
        fn = getattr(logs, "refresh_if_due", None) if logs else None
        if callable(fn):
            try:
                fn()
            except Exception:
                pass


def _toggle_dev_stats(store, prefs: Prefs):
    prefs.show_dev_stats = not prefs.show_dev_stats
    if prefs.show_dev_stats:
        dev = getattr(store, "dev", None)
        for obj, meth in ((dev, "refresh_if_due"), (getattr(store, "logs", None), "refresh_if_due")):
            fn = getattr(obj, meth, None) if obj else None
            if callable(fn):
                try:
                    fn(force=True) if meth == "refresh_if_due" and obj is dev else fn()
                except TypeError:
                    try:
                        fn()
                    except Exception:
                        pass
                except Exception:
                    pass


def _toggle_alert(store, key: str, value: bool):
    _set_alert(store, key, value)


def _save_receipt(store):
    try:
        from .dev_stats_view import save_receipt
        save_receipt(store)
    except Exception:
        logger.exception("save_receipt failed")


def _download_logos(prefs: Prefs):
    import threading
    def run():
        try:
            got = logos_mod.download()
            logger.info("logos downloaded: %s", ", ".join(got) or "none")
        except Exception:
            logger.exception("logo download failed")
        # redraw icons
        try:
            from .widgets import reset_icon_cache
            reset_icon_cache()
        except Exception:
            pass
        try:
            prefs.set("logoPromptAnswered", True)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def _remove_logos(prefs: Prefs):
    try:
        logos_mod.remove_downloaded()
        from .widgets import reset_icon_cache
        reset_icon_cache()
    except Exception:
        logger.exception("remove logos failed")


def _open_themes_folder():
    d = config_dir() / "themes"
    d.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))


def _open_custom_providers():
    sample = """[
  {
    "id": "perplexity",
    "name": "Perplexity",
    "color": "#20B8CD",
    "command": "echo '{\\"plan\\":\\"Pro\\",\\"windows\\":[{\\"label\\":\\"1D\\",\\"used\\":12,\\"windowSeconds\\":86400}]}'"
  }
]
"""
    _reveal(PROVIDERS_JSON, sample)


def _open_accounts():
    example = config_dir() / "accounts.example.json"
    sample_acct = """{
  "profiles": [
    { "provider": "codex",  "name": "work", "home": "~/.codex-work" },
    { "provider": "claude", "name": "work", "configDir": "~/.claude-work" }
  ]
}
"""
    _reveal(config_dir() / "accounts.json", "{ \"profiles\": [] }\n")
    try:
        if not example.exists():
            example.write_text(sample_acct, encoding="utf-8")
    except OSError:
        pass


def provider_info_name_safe(store, pid: str) -> str:
    snaps = getattr(store, "snapshots", []) or []
    s = next((s for s in snaps if s.id == pid), None)
    if s is not None:
        return s.info.name
    from ..model import provider_info_lookup
    try:
        return provider_info_lookup(pid).name
    except Exception:
        return pid
