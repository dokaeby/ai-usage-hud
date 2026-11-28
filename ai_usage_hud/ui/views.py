"""HUD content — Python port of Views.swift + Grouping.swift.

``HudView`` rebuilds its rows whenever the store signals a change or the 20s
tick fires (countdowns/forecasts age). Rows are cheap QLabel/QWidget trees, so
a full rebuild is the simplest correct diff.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMenu, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from ..fmt import _compact
from ..fmt import amount as fmt_amount
from ..model import ProviderSnapshot, UsageWindow, utcnow
from .dev_stats_view import DevStatsStrip
from .theme import Theme
from .usage_chart import UsageChartView
from .widgets import (AccountCard, Badge, BlinkCursor, CombatLog,
                      FamilyGroupView, HiddenServicesButton, Popover, RaidGrid,
                      RowOrdering, StatusDot, TagRow, T, UsageBar,
                      UsageSparkline, css_rgba, family_of, hide_provider,
                      provider_color)

logger = logging.getLogger("ai_usage_hud.ui.views")

CONNECT_SUPPORTED = {"claude", "codex", "antigravity", "grok", "copilot", "muse"}
EMPTY_TEXT = "No providers yet. Log in to claude / codex / gemini, or add providers.json"


def _cget(c, key, default=None):
    """Credit field access — CreditInfo dataclass or plain dict."""
    if isinstance(c, dict):
        return c.get(key, default)
    return getattr(c, key, default)


# ---------------------------------------------------------------------------
# ForecastLine

class ForecastLine(QWidget):
    def __init__(self, forecast, theme: Theme, now: datetime, parent=None):
        super().__init__(parent)
        self.forecast = forecast
        self.theme = theme
        self.now = now
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        emphasis = forecast.warns_before_reset or forecast.kind == "limitReached"
        caption = self._caption(forecast, now)
        rate = self._rate(forecast)
        col = theme.color("warn" if emphasis else "dim")
        cap = QLabel(theme.display(caption))
        cap.setTextFormat(Qt.PlainText)
        f = QFont(theme.font_family())
        f.setPixelSize(10)
        if emphasis:
            f.setBold(True)
        cap.setFont(f)
        cap.setStyleSheet(f"color:{col};background:transparent;")
        h.addWidget(cap)
        h.addStretch(1)
        if rate:
            rl = QLabel(theme.display(rate))
            rl.setTextFormat(Qt.PlainText)
            rl.setFont(f)
            rl.setStyleSheet(f"color:{col};background:transparent;")
            h.addWidget(rl)

    @staticmethod
    def _rate_value(f) -> str:
        r = f.rate_per_hour
        return str(int(round(r))) if r >= 10 else f"{r:.1f}"

    def _caption(self, f, now) -> str:
        kind = f.kind
        if kind == "rate":
            if f.warns_before_reset and f.hits_limit_at is not None:
                return T.t("forecast.limit", T.clock(f.hits_limit_at, now),
                           T.countdown(f.hits_limit_at, now))
            if f.at_reset is not None:
                return T.t("forecast.atReset", str(int(round(f.at_reset))))
            return T.t("forecast.rateOnly", self._rate_value(f))
        if kind == "steady":
            if f.at_reset is not None:
                return T.t("forecast.steadyAtReset", str(int(round(f.at_reset))))
            return T.t("forecast.steady")
        if kind == "measuring":
            return T.t("forecast.measuring")
        if kind == "limitReached":
            if f.resets_at is not None and f.resets_at > now:
                return T.t("forecast.limitReachedIn", T.countdown(f.resets_at, now))
            return T.t("forecast.limitReached")
        if kind == "noSession":
            return T.t("forecast.noSession")
        return ""

    def _rate(self, f) -> Optional[str]:
        if f.kind == "rate":
            return T.t("forecast.rate", self._rate_value(f))
        if f.kind in ("steady", "measuring"):
            return T.t("forecast.rateIdle")
        return None


# ---------------------------------------------------------------------------
# WindowLine

class WindowLine(QWidget):
    def __init__(self, w: UsageWindow, theme: Theme, tint: QColor,
                 now: datetime, label_width: float, parent=None):
        super().__init__(parent)
        self.w = w
        self.theme = theme
        self.now = now
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.setContentsMargins(0, 0, 0, 0)

        lbl = QLabel(theme.display(w.label))
        lbl.setTextFormat(Qt.PlainText)
        f = QFont(theme.font_family())
        f.setPixelSize(10)
        lbl.setFont(f)
        lbl.setStyleSheet(f"color:{theme.color('dim')};background:transparent;")
        lbl.setFixedWidth(int(label_width))
        row.addWidget(lbl)

        if w.gauged:
            bar = UsageBar(w.used_percent, w.pace_percent, theme.bar, theme, tint)
            row.addWidget(bar, 1)
            pct = QLabel(f"{round(w.used_percent)}%")
            pct.setTextFormat(Qt.PlainText)
            f2 = QFont(theme.font_family())
            f2.setPixelSize(12)
            f2.setBold(True)
            pct.setFont(f2)
            pct.setStyleSheet(f"color:{tint.name(QColor.HexArgb)};background:transparent;")
            pct.setFixedWidth(40)
            pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(pct)
        else:
            amt = QLabel(theme.display(w.amount_text or ""))
            amt.setTextFormat(Qt.PlainText)
            f2 = QFont(theme.font_family())
            f2.setPixelSize(12)
            f2.setBold(True)
            amt.setFont(f2)
            amt.setStyleSheet(f"color:{tint.name(QColor.HexArgb)};background:transparent;")
            amt.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row.addWidget(amt, 1)

        if w.is_weekly:
            spark_vals = w.sparkline or [w.used_percent if w.gauged else 0]
            row.addWidget(UsageSparkline(spark_vals, tint, theme))

        cd = QLabel(T.countdown(w.resets_at, now))
        cd.setTextFormat(Qt.PlainText)
        f3 = QFont("Consolas" if theme.font == "monospaced" else theme.font_family())
        f3.setPixelSize(10)
        cd.setFont(f3)
        cd.setStyleSheet(f"color:{theme.color('dim')};background:transparent;")
        cd.setFixedWidth(46)
        cd.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(cd)
        lay.addLayout(row)

        indent = int(label_width + 8)
        if w.gauged and w.amount_text:
            a = QLabel(theme.display(w.amount_text))
            a.setTextFormat(Qt.PlainText)
            f4 = QFont(theme.font_family()); f4.setPixelSize(10)
            a.setFont(f4)
            a.setStyleSheet(f"color:{theme.color('dim')};background:transparent;")
            a.setContentsMargins(indent, 0, 0, 0)
            lay.addWidget(a)
        if w.tags:
            tagw = TagRow(w.tags, theme, tint)
            tagw.setContentsMargins(indent, 0, 0, 0)
            lay.addWidget(tagw)
        elif w.detail:
            d = QLabel(theme.display(T.detail(w.detail)))
            d.setTextFormat(Qt.PlainText)
            f5 = QFont(theme.font_family()); f5.setPixelSize(9)
            d.setFont(f5)
            d.setStyleSheet(f"color:{theme.color('dim')};background:transparent;")
            d.setWordWrap(True)
            d.setContentsMargins(indent, 0, 0, 0)
            lay.addWidget(d)
        if w.forecast is not None:
            fl = ForecastLine(w.forecast, theme, now)
            fl.setContentsMargins(indent, 0, 0, 0)
            lay.addWidget(fl)


# ---------------------------------------------------------------------------
# ProviderRow

class ProviderRow(QWidget):
    hide_requested = Signal(str)

    def __init__(self, snap: ProviderSnapshot, theme: Theme, compact: bool,
                 now: datetime, label_width: float, store, prefs,
                 reorder_scope: list, parent=None):
        super().__init__(parent)
        self.snap = snap
        self.theme = theme
        self.compact = compact
        self.now = now
        self.store = store
        self.prefs = prefs
        self.reorder_scope = reorder_scope
        self._hover = False
        self._card_timer: Optional[QTimer] = None
        self._popover: Optional[Popover] = None
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self._build()

    # -- build ----------------------------------------------------------
    def _build(self):
        while self.layout() is not None:
            lay = self.layout()
            while lay.count():
                it = lay.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5 if self.compact else 8)
        (self._compact_row if self.compact else self._full_row)(lay)
        # hover hide button + reorder grip overlays (children of the row)
        self._hide_btn = QLabel("−", self)
        self._hide_btn.setTextFormat(Qt.PlainText)
        f = QFont()
        f.setPixelSize(12)
        f.setBold(True)
        self._hide_btn.setFont(f)
        self._hide_btn.setStyleSheet(
            f"color:{self.theme.color('dim')};background:transparent;")
        self._hide_btn.setCursor(Qt.PointingHandCursor)
        self._hide_btn.setToolTip(T.t("hide.help"))
        self._hide_btn.setFixedSize(16, 16)
        self._hide_btn.hide()
        pid = self.snap.id
        self._hide_btn.mousePressEvent = lambda e, p=pid: hide_provider(self.prefs, p)
        self._reorder_grip = QLabel("≡", self)
        self._reorder_grip.setTextFormat(Qt.PlainText)
        gf = QFont()
        gf.setPixelSize(8)
        gf.setBold(True)
        self._reorder_grip.setFont(gf)
        self._reorder_grip.setStyleSheet(
            f"color:{self.theme.color('dim')};background:transparent;")
        self._reorder_grip.setFixedSize(12, 16)
        self._reorder_grip.setCursor(Qt.SizeAllCursor)
        self._reorder_grip.setToolTip("Drag to reorder")
        self._reorder_grip.hide()
        self._grip_drag = _GripDrag(self._reorder_grip, self, self.reorder_scope, self.prefs)
        self._reorder_grip.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "_hide_btn"):
            self._hide_btn.move(self.width() - 20, 2)
            self._reorder_grip.move(2, 2)

    # -- rows ------------------------------------------------------------
    def _tint(self, w: UsageWindow) -> QColor:
        if w.used_percent >= 90:
            return self.theme.qcolor("danger")
        return provider_color(self.snap.info, self.theme)

    def _status_dot(self) -> Optional[StatusDot]:
        health = self._health()
        if health is None:
            return None
        return StatusDot(self.theme, health, self)

    def _health(self):
        status = getattr(self.store, "status", None)
        health_map = getattr(status, "health", None) if status else None
        if isinstance(health_map, dict):
            return health_map.get(self.snap.id)
        return None

    def _account(self):
        accounts = getattr(self.store, "accounts", {}) or {}
        return accounts.get(self.snap.id)

    def _connect_note(self) -> Optional[str]:
        notes = getattr(self.store, "connect_notes", {}) or {}
        return notes.get(self.snap.id)

    def _connect_supported(self) -> bool:
        base = self.snap.id.split("@", 1)[0]
        return base in CONNECT_SUPPORTED

    def _connect(self):
        fn = getattr(self.store, "connect", None)
        if callable(fn):
            try:
                fn(self.snap.id)
            except Exception:
                logger.exception("connect failed for %s", self.snap.id)

    def _credit_lines(self):
        account = self._account()
        if account is None:
            return []
        credits = getattr(account, "credits", []) or []
        return [c for c in credits
                if not (self.snap.id == "grokbot"
                        and _cget(c, "title") == "Extra usage credit")]

    def _title(self) -> str:
        prompt = self.theme.prompt
        prefix = (prompt + " ") if prompt else ""
        return prefix + self.theme.display(self.snap.info.name)

    def _compact_row(self, lay: QVBoxLayout):
        t = self.theme
        row = QHBoxLayout()
        row.setSpacing(6)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(Badge(self.snap.info, t, 14))
        nm = QLabel(t.display(self.snap.info.name))
        nm.setTextFormat(Qt.PlainText)
        f = QFont(t.font_family()); f.setPixelSize(11); f.setBold(True)
        nm.setFont(f)
        nm.setStyleSheet(f"color:{provider_color(self.snap.info, t).name(QColor.HexArgb)};background:transparent;")
        row.addWidget(nm)
        dot = self._status_dot()
        if dot:
            row.addWidget(dot)
        row.addStretch(1)
        state = self.snap.state
        if state.kind == "idle":
            s = QLabel(t.display(T.t("status.signedIn")))
            s.setTextFormat(Qt.PlainText)
            f2 = QFont(t.font_family()); f2.setPixelSize(10)
            s.setFont(f2)
            s.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
            row.addWidget(s)
        elif not self.snap.windows:
            off = QLabel(t.display("off"))
            off.setTextFormat(Qt.PlainText)
            f2 = QFont(t.font_family()); f2.setPixelSize(10)
            off.setFont(f2)
            off.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
            row.addWidget(off)
        for w in self.snap.windows[:2]:
            txt = f"{round(w.used_percent)}%" if w.gauged else (w.amount_text or "")
            wl = QLabel(txt)
            wl.setTextFormat(Qt.PlainText)
            f3 = QFont(t.font_family()); f3.setPixelSize(11); f3.setBold(True)
            wl.setFont(f3)
            col = t.color("warn") if (w.forecast and w.forecast.warns_before_reset) else \
                self._tint(w).name(QColor.HexArgb)
            wl.setStyleSheet(f"color:{col};background:transparent;")
            row.addWidget(wl)
        lay.addLayout(row)

    def _full_row(self, lay: QVBoxLayout):
        t = self.theme
        snap = self.snap
        # header
        row = QHBoxLayout()
        row.setSpacing(7)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(Badge(snap.info, t, 18))
        title = QLabel(self._title())
        title.setTextFormat(Qt.PlainText)
        f = QFont(t.font_family()); f.setPixelSize(13); f.setBold(True)
        title.setFont(f)
        title.setStyleSheet(
            f"color:{provider_color(snap.info, t).name(QColor.HexArgb)};background:transparent;")
        row.addWidget(title)
        dot = self._status_dot()
        if dot:
            row.addWidget(dot)
        if snap.plan:
            account = self._account()
            stale_plan = snap.plan_override is not None and \
                getattr(account, "stale_text", None) is not None
            plan_lbl = QLabel(t.display(("⚠︎ " if stale_plan else "") + snap.plan))
            plan_lbl.setTextFormat(Qt.PlainText)
            f2 = QFont(t.font_family()); f2.setPixelSize(10)
            plan_lbl.setFont(f2)
            col = t.color("warn") if stale_plan else t.color("dim")
            plan_lbl.setStyleSheet(f"color:{col};background:transparent;")
            if stale_plan:
                plan_lbl.setToolTip(getattr(account, "stale_text", "") or "")
            row.addWidget(plan_lbl)
        row.addStretch(1)
        lay.addLayout(row)

        account = self._account()
        stale = getattr(account, "stale_text", None) if account else None
        if stale:
            sl = QLabel(t.display(f"⚠︎ billing screen {stale.lower()}"))
            sl.setTextFormat(Qt.PlainText)
            f3 = QFont(t.font_family()); f3.setPixelSize(9)
            sl.setFont(f3)
            sl.setStyleSheet(f"color:{t.color('warn')};background:transparent;")
            lay.addWidget(sl)

        state = snap.state
        if state.kind == "loading":
            l = QLabel("…")
            l.setTextFormat(Qt.PlainText)
            f4 = QFont(t.font_family()); f4.setPixelSize(10)
            l.setFont(f4)
            l.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
            lay.addWidget(l)
        elif state.kind == "ok":
            label_width = self._label_width()
            for w in snap.windows:
                wl = WindowLine(w, t, self._tint(w), self.now, label_width)
                opacity = 0.6 if (snap.stale_note and w.gauged) else 1.0
                from PySide6.QtWidgets import QGraphicsOpacityEffect
                fx = QGraphicsOpacityEffect(wl)
                fx.setOpacity(opacity)
                wl.setGraphicsEffect(fx)
                lay.addWidget(wl)
            if snap.stale_note:
                sl = QLabel(t.display("◷ " + T.stale(snap.stale_note, self.now)))
                sl.setTextFormat(Qt.PlainText)
                f5 = QFont(t.font_family()); f5.setPixelSize(9)
                sl.setFont(f5)
                sl.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
                sl.setToolTip(T.t("stale.help"))
                lay.addWidget(sl)
            for c in self._credit_lines():
                title = T.credit(_cget(c, "title", "") or "")
                exp = _cget(c, "expires")
                exp_s = ""
                if exp is not None:
                    from ..fmt import clock as _clk
                    exp_s = f" · until {_clk(exp) if hasattr(exp, 'year') else exp}"
                cl = QLabel(t.display(f"↻ {title} {_cget(c, 'amount', '') or ''}{exp_s}"))
                cl.setTextFormat(Qt.PlainText)
                f6 = QFont(t.font_family()); f6.setPixelSize(9)
                cl.setFont(f6)
                cl.setStyleSheet(
                    f"color:{provider_color(snap.info, t).name(QColor.HexArgb)};background:transparent;")
                lay.addWidget(cl)
        elif state.kind == "idle":
            msg = state.message or ""
            try:
                from ..providers.claude import is_waiting  # type: ignore
                if is_waiting(msg):
                    msg = T.t("stale.logs")
            except Exception:
                if T.t("stale.logs") and msg.startswith("token-refresh-waiting"):
                    msg = T.t("stale.logs")
            l = QLabel(t.display(msg))
            l.setTextFormat(Qt.PlainText)
            f7 = QFont(t.font_family()); f7.setPixelSize(9)
            l.setFont(f7)
            l.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
            l.setWordWrap(True)
            lay.addWidget(l)
        else:  # error / unavailable
            row2 = QHBoxLayout()
            row2.setSpacing(8)
            row2.setContentsMargins(0, 0, 0, 0)
            note = self._connect_note()
            if note:
                nl = QLabel(note)
                nl.setTextFormat(Qt.PlainText)
                f8 = QFont(t.font_family()); f8.setPixelSize(9)
                nl.setFont(f8)
                nl.setStyleSheet(
                    f"color:{provider_color(snap.info, t).name(QColor.HexArgb)};background:transparent;")
                nl.setWordWrap(True)
                row2.addWidget(nl, 1)
            else:
                ml = QLabel(t.display(state.message or ""))
                ml.setTextFormat(Qt.PlainText)
                f8 = QFont(t.font_family()); f8.setPixelSize(9)
                ml.setFont(f8)
                ml.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
                row2.addWidget(ml, 1)
            # Connect only for sign-in problems
            pending = self._connect_pending()
            if self._connect_supported() and (note is not None or snap.needs_sign_in):
                btn = QPushButton(t.display("Show" if pending else "Connect"))
                f9 = QFont(t.font_family()); f9.setPixelSize(10); f9.setBold(True)
                btn.setFont(f9)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setFlat(True)
                tint = provider_color(snap.info, t)
                btn.setStyleSheet(
                    "QPushButton{color:" + css_rgba(tint) + ";background:"
                    + css_rgba(tint, 0.22) + ";border-radius:8px;padding:2px 8px;}"
                    "QPushButton:hover{background:" + css_rgba(tint, 0.33) + ";}")
                btn.setToolTip(f"Opens {snap.info.name}'s official sign-in.")
                btn.clicked.connect(self._connect)
                row2.addWidget(btn)
            lay.addLayout(row2)

    def _label_width(self) -> float:
        longest = max((len(self.theme.display(w.label))
                       for w in self.snap.windows), default=0)
        return max(34.0, longest * 7.2 + 4)

    def _connect_pending(self) -> bool:
        fn = getattr(self.store, "connect_pending", None)
        if callable(fn):
            try:
                return bool(fn(self.snap.id))
            except Exception:
                return False
        return False

    # -- hover / popover ---------------------------------------------------
    def enterEvent(self, e):
        self._hover = True
        self._hide_btn.show()
        self._hide_btn.raise_()
        self._reorder_grip.show()
        self._reorder_grip.raise_()
        account = self._account()
        logged = self._logged_line()
        if account is not None or logged:
            if self._card_timer is None:
                self._card_timer = QTimer(self)
                self._card_timer.setSingleShot(True)
                self._card_timer.setInterval(350)
                self._card_timer.timeout.connect(self._show_card)
            self._card_timer.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._hide_btn.hide()
        self._reorder_grip.hide()
        if self._card_timer is not None:
            self._card_timer.stop()
        if self._popover is not None:
            self._popover.close()
            self._popover = None
        super().leaveEvent(e)

    def _logged_line(self) -> Optional[str]:
        snap_id = self.snap.id
        if snap_id.split("@", 1)[0] not in ("claude", "codex"):
            return None
        logs = getattr(self.store, "logs", None)
        snap = getattr(logs, "snapshot", None) if logs else None
        week = getattr(snap, "week", {}) or {}
        key = snap_id.split("@", 1)[0]
        w = week.get(key)
        if w is None or getattr(w, "tokens", 0) <= 0:
            return None
        cost = getattr(w, "cost", 0) or 0
        unpriced = getattr(w, "unpricedTokens", 0) or 0
        cost_s = f" · ≈{fmt_amount(cost, 'usd')} API-equivalent" if cost > 0 else ""
        unp_s = f" ({_compact(unpriced)} unpriced)" if unpriced > 0 else ""
        return f"Logs 7D: {_compact(getattr(w, 'tokens', 0))} tokens{cost_s}{unp_s}"

    def _show_card(self):
        if not self._hover:
            return
        account = self._account()
        logged = self._logged_line()
        health = self._health()
        content = None
        if account is not None:
            content = AccountCard(self.snap.info.name, account, self.theme,
                                  health=health, logged=logged)
        elif logged:
            content = QLabel(logged)
            content.setTextFormat(Qt.PlainText)
            content.setStyleSheet("color:#FFFFFF;background:transparent;")
            content.setWordWrap(True)
            content.setFixedWidth(280)
        if content is None:
            return
        self._popover = Popover(content, self)
        self._popover.show_near(self, prefer="right")

    def _context_menu(self, pos: QPoint):
        m = QMenu(self)
        act = m.addAction(T.t("menu.hideProvider", self.snap.info.name))
        act.triggered.connect(lambda: hide_provider(self.prefs, self.snap.id))
        m.exec(self.mapToGlobal(pos))


class _GripDrag:
    """Simplified row drag-reorder: press on the ≡ grip, release computes the
    drop index from sibling midpoints and merges the scope into row_order."""

    def __init__(self, grip: QLabel, row: QWidget, scope: list, prefs):
        self.grip = grip
        self.row = row
        self.scope = scope
        self.prefs = prefs
        self._start: Optional[QPoint] = None
        self._moved = False
        grip.mousePressEvent = self._press
        grip.mouseMoveEvent = self._move
        grip.mouseReleaseEvent = self._release

    def _press(self, e: QMouseEvent):
        if e.button() == Qt.LeftButton:
            self._start = e.globalPosition().toPoint()
            self._moved = False

    def _move(self, e: QMouseEvent):
        if self._start is not None and not self._moved:
            if (e.globalPosition().toPoint() - self._start).manhattanLength() > 4:
                self._moved = True

    def _release(self, e: QMouseEvent):
        start = self._start
        self._start = None
        if start is None or not self._moved:
            return
        self._moved = False
        # drop index = release Y in container coords vs sibling row midpoints
        container = self.row.parentWidget()
        if container is None:
            return
        rows = [w for w in container.findChildren(ProviderRow)
                if w.reorder_scope is self.scope]
        if len(rows) < 2 or self.row not in rows:
            return
        rel = container.mapFromGlobal(e.globalPosition().toPoint())
        dragged_mid = float(rel.y())
        others = [r for r in rows if r is not self.row]
        mids = [float(r.mapTo(container, r.rect().center()).y()) for r in others]
        idx = RowOrdering.drop_index(dragged_mid, mids)
        new_order = RowOrdering.moved(list(self.scope), self.row.snap.id, idx)
        if new_order != list(self.scope):
            try:
                self.prefs.row_order = RowOrdering.merge(
                    list(self.prefs.row_order), new_order)
            except Exception:
                logger.exception("row_order merge failed")


# ---------------------------------------------------------------------------
# Header

class _Header(QWidget):
    def __init__(self, theme: Theme, store, prefs, now: datetime,
                 count: int, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.store = store
        self.prefs = prefs
        self.now = now
        self.count = count
        self._build()

    def _build(self):
        t = self.theme
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.setContentsMargins(0, 0, 0, 0)

        title = QLabel(t.header_text(self.count))
        title.setTextFormat(Qt.PlainText)
        f = QFont(t.font_family()); f.setPixelSize(11); f.setBold(True)
        title.setFont(f)
        title.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
        row.addWidget(title)
        if t.effects.get("cursor"):
            row.addWidget(BlinkCursor(t.qcolor("fg")))
        row.addStretch(1)

        status = self._status_text()
        if status:
            st = QLabel(t.display(status))
            st.setTextFormat(Qt.PlainText)
            f2 = QFont(t.font_family()); f2.setPixelSize(10)
            st.setFont(f2)
            st.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
            row.addWidget(st)

        if self.prefs.hidden:
            self._hidden_btn = HiddenServicesButton(t, self.store, self.prefs)
            row.addWidget(self._hidden_btn)

        chart_btn = QPushButton()
        chart_btn.setFlat(True)
        chart_btn.setFixedSize(18, 18)
        chart_btn.setCursor(Qt.PointingHandCursor)
        chart_btn.setToolTip("Show or hide the 14-day usage chart")
        self._chart_btn = chart_btn
        self._paint_chart_btn()
        chart_btn.clicked.connect(self._toggle_chart)
        row.addWidget(chart_btn)
        lay.addLayout(row)

        mt = getattr(self.store, "monthly_total", None)
        if mt is not None:
            mrow = QHBoxLayout()
            mrow.setSpacing(6)
            mrow.setContentsMargins(0, 0, 0, 0)
            ml = QLabel(t.display("Monthly"))
            ml.setTextFormat(Qt.PlainText)
            f3 = QFont(t.font_family()); f3.setPixelSize(10)
            ml.setFont(f3)
            ml.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
            mrow.addWidget(ml)
            txt = getattr(mt, "text", "") or (mt[0] if isinstance(mt, tuple) else "")
            mv = QLabel(txt)
            mv.setTextFormat(Qt.PlainText)
            f4 = QFont(t.font_family()); f4.setPixelSize(12); f4.setBold(True)
            mv.setFont(f4)
            mv.setStyleSheet(f"color:{t.color('fg')};background:transparent;")
            mrow.addWidget(mv)
            mrow.addStretch(1)
            read = getattr(mt, "read", None) or (mt[1] if isinstance(mt, tuple) and len(mt) > 1 else None)
            of = getattr(mt, "of", None) or (mt[2] if isinstance(mt, tuple) and len(mt) > 2 else None)
            if read is not None and of is not None:
                pl = QLabel(t.display(f"price read for {read} of {of}"))
                pl.setTextFormat(Qt.PlainText)
                f5 = QFont(t.font_family()); f5.setPixelSize(9)
                pl.setFont(f5)
                pl.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
                mrow.addWidget(pl)
            lay.addLayout(mrow)

    def _status_text(self) -> str:
        if getattr(self.store, "refreshing", False):
            return self.theme.display("sync…")
        last = getattr(self.store, "last_refresh", None)
        if last is None:
            return ""
        m = int((utcnow() - last).total_seconds() / 60)
        return self.theme.display("live" if m < 1 else f"{m}m ago")

    def _paint_chart_btn(self):
        on = bool(self.prefs.show_chart)
        self._chart_btn.setText("▤" if on else "▥")
        self._chart_btn.setStyleSheet(
            f"QPushButton{{color:{self.theme.color('dim')};background:transparent;border:none;font-size:10px;}}")

    def _toggle_chart(self):
        self.prefs.show_chart = not self.prefs.show_chart
        self._paint_chart_btn()


# ---------------------------------------------------------------------------
# HudView — the scrollable content

class HudView(QWidget):
    """RootView port. Rebuilds on a 20s tick and on store.subscribe()."""

    _store_ping = Signal()

    def __init__(self, store, prefs, theme_getter, parent=None):
        super().__init__(parent)
        self.store = store
        self.prefs = prefs
        self._theme_getter = theme_getter   # callable() -> Theme
        self._theme: Optional[Theme] = None
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(14, 14, 14, 14)
        self._lay.setSpacing(10)
        self._lay.setAlignment(Qt.AlignTop)
        self._rows_widget: Optional[QWidget] = None
        self._tick = QTimer(self)
        self._tick.setInterval(20_000)
        self._tick.timeout.connect(self.refresh)
        self._tick.start()
        # store notifies from worker threads — hop to the GUI thread.
        self._store_ping.connect(self.refresh)
        try:
            store.subscribe(lambda *a, **k: self._store_ping.emit())
        except Exception:
            pass
        self.refresh()

    @property
    def theme(self) -> Theme:
        t = self._theme_getter()
        if t is not self._theme:
            self._theme = t
        return t

    # -- main rebuild ------------------------------------------------------
    def refresh(self):
        t = self.theme
        # clear
        while self._lay.count():
            it = self._lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
            else:
                # spacer/stretch items own no widget — free the C++ object
                try:
                    from shiboken6 import delete as _sdel
                    _sdel(it)
                except Exception:
                    pass
        self._rows_widget = None
        now = utcnow()
        items = self._visible()
        spacing = 6 if self.prefs.compact else 10
        self._lay.setSpacing(spacing)

        self._lay.addWidget(_Header(t, self.store, self.prefs, now, len(items), self))

        if self.prefs.show_dev_stats and t.layout != "raid":
            dev = getattr(self.store, "dev", None)
            if dev is not None:
                self._lay.addWidget(DevStatsStrip(self.store, dev, t, self))

        if not items:
            lbl = QLabel(t.display(EMPTY_TEXT))
            lbl.setTextFormat(Qt.PlainText)
            f = QFont(t.font_family()); f.setPixelSize(10)
            lbl.setFont(f)
            lbl.setStyleSheet(f"color:{t.color('dim')};background:transparent;")
            lbl.setWordWrap(True)
            self._lay.addWidget(lbl)
        elif t.layout == "raid":
            revived = getattr(self.store, "revived_at", {}) or {}
            grid = RaidGrid(items, t, self.prefs.compact, now, revived, self)
            self._lay.addWidget(grid)
            if not self.prefs.compact:
                log = getattr(self.store, "log", []) or []
                if log:
                    self._lay.addWidget(CombatLog(log[-1], t, self))
            if self.prefs.show_chart:
                self._lay.addWidget(UsageChartView(self.store, self.prefs, t, self))
        else:
            self._list_layout(items, t, now)
            if self.prefs.show_chart:
                self._lay.addWidget(UsageChartView(self.store, self.prefs, t, self))
        self._lay.addStretch(1)

    def _visible(self) -> list:
        fn = getattr(self.store, "visible", None)
        if callable(fn):
            try:
                return list(fn())
            except Exception:
                logger.exception("store.visible() failed")
        # fallback: filter snapshots by prefs
        hidden = set(self.prefs.hidden)
        show_unavail = bool(self.prefs.show_unavailable)
        return [s for s in (getattr(self.store, "snapshots", []) or [])
                if s.id not in hidden and (show_unavail or s.is_available)]

    def _list_layout(self, items: list, t: Theme, now: datetime):
        # group consecutive family members
        segments = self._segments(items)
        # scope = ordered row unit keys (family groups count as one row)
        scope = []
        for kind, payload in segments:
            if kind == "single":
                scope.append(payload.id)
            else:
                fam, _ = payload
                scope.append(fam.get("key") or f"group:{fam['id']}")
        # shared label width across all windows
        all_windows = [w for kind, payload in segments
                       for m in (payload[1] if kind == "group" else [payload])
                       for w in m.windows]
        label_width = self._label_width(all_windows, t)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6 if self.prefs.compact else 10)
        for kind, payload in segments:
            if kind == "single":
                snap = payload
                row = ProviderRow(snap, t, self.prefs.compact, now, label_width,
                                  self.store, self.prefs, scope, holder)
                hl.addWidget(row)
            else:
                family, members = payload
                member_scope = [m.id for m in members]
                grp = FamilyGroupView(family, members, t, self.prefs.compact,
                                      self.prefs, _GroupStoreAdapter(self, members, t, now, label_width, member_scope), holder)
                hl.addWidget(grp)
        self._lay.addWidget(holder)
        self._rows_widget = holder

    def _segments(self, items: list):
        """[(kind, payload)] — consecutive family members form a group."""
        out = []
        for s in items:
            f = family_of(s.id)
            if f is not None:
                if out and out[-1][0] == "group" and out[-1][1][0]["id"] == f["id"]:
                    out[-1][1][1].append(s)
                else:
                    out.append(("group", (f, [s])))
            else:
                out.append(("single", s))
        return out

    @staticmethod
    def _label_width(windows: list, t: Theme) -> float:
        longest = max((len(t.display(w.label)) for w in windows), default=0)
        return max(34.0, longest * 7.2 + 4)

    def row_factory(self, snap):
        """Used by FamilyGroupView to render member rows."""
        t = self.theme
        now = utcnow()
        items = self._visible()
        segments = self._segments(items)
        scope = [s.id for s in items]
        all_windows = [w for s in items for w in s.windows]
        label_width = self._label_width(all_windows, t)
        return ProviderRow(snap, t, self.prefs.compact, now, label_width,
                           self.store, self.prefs, scope, self)


class _GroupStoreAdapter:
    """Minimal store-like shim so widgets.FamilyGroupView can call row_factory."""

    def __init__(self, hud: HudView, members: list, theme: Theme, now: datetime,
                 label_width: float, scope: list):
        self._hud = hud
        self.accounts = getattr(hud.store, "accounts", {}) or {}
        self.row_factory = lambda snap: ProviderRow(
            snap, theme, hud.prefs.compact, now, label_width,
            hud.store, hud.prefs, scope, hud)


# ---------------------------------------------------------------------------
# Panel chrome (backdrop + border + effects) — used by hud_window

def panel_stylesheet(theme: Theme) -> str:
    """QSS for the HUD frame: backdrop colour, border, radius."""
    bd = theme.backdrop
    btype = bd.get("type", "material")
    opacity = float(bd.get("opacity") or 0)
    if btype == "solid":
        bg = bd.get("color") or "#000000"
        # blend opacity toward black like the Swift material shade does
        bg = _blend(bg, "#000000", opacity if btype != "solid" else 1.0)
    elif btype == "clear":
        bg = f"rgba(0,0,0,{opacity:.3f})"
    else:  # material → dark translucent (acrylic unsupported in Qt)
        bg = f"rgba(10,10,12,{0.55 + opacity * 0.3:.3f})"
    border = theme.border or "transparent"
    return (f"background:{bg};border:{theme.border_width}px solid {border};"
            f"border-radius:{theme.corner}px;")


def _blend(hex1: str, hex2: str, t: float) -> str:
    def rgb(h):
        h = h.lstrip("#")
        if len(h) == 8:
            h = h[:6]
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    a, b = rgb(hex1), rgb(hex2)
    m = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return "#{:02X}{:02X}{:02X}".format(*m)
