"""HUD widgets — Python port of the reusable pieces of Views.swift/Grouping.swift.

Also hosts the small compatibility layer the UI needs from ``core`` modules that
may not exist yet (l10n, ordering, provider_visibility): every import is guarded
and falls back to an equivalent local implementation.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Optional

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QPropertyAnimation,
                            QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
                           QRadialGradient)
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from ..model import ProviderInfo, ProviderSnapshot, UsageWindow, utcnow
from ..paths import icon_path
from .theme import Theme

logger = logging.getLogger("ai_usage_hud.ui.widgets")

# ---------------------------------------------------------------------------
# core.l10n compatibility

try:  # pragma: no cover - depends on sibling module landing
    from ..core import l10n as _l10n
except Exception:  # noqa: BLE001
    _l10n = None

# English fallback table (subset used by the HUD) when core.l10n is absent.
_EN = {
    "forecast.limit": "▲ limit {0} · in {1}",
    "forecast.atReset": "≈ {0}% at reset",
    "forecast.rateOnly": "+{0}%/h",
    "forecast.steadyAtReset": "steady · ≈ {0}% at reset",
    "forecast.steady": "steady",
    "forecast.measuring": "measuring pace",
    "forecast.limitReachedIn": "▲ limit reached · in {0}",
    "forecast.limitReached": "▲ limit reached",
    "forecast.noSession": "no active session",
    "forecast.rate": "+{0}%/h",
    "forecast.rateIdle": "0%/h",
    "pace.ahead": "{0} points ahead of pace — you're burning fast.",
    "pace.under": "{0} points under pace — you have room.",
    "pace.on": "Right on pace.",
    "pace.help": "Pace marker: spreading usage evenly over this window, you'd be at {0}% by now. You're at {1}%. {2}",
    "sparkline.help": "Last 7 days",
    "sparkline.access": "Weekly trend",
    "raid.outBy": "Out by {0}",
    "time.now": "now",
    "time.daysHours": "{0}d {1}h",
    "time.hoursMinutes": "{0}h {1}m",
    "time.minutes": "{0}m",
    "stale.cached": "cached {0} · waiting for token refresh · local logs kept",
    "stale.logs": "from local logs · waiting for token refresh · local logs kept",
    "stale.help": "Waiting for token refresh · local logs active.",
    "status.signedIn": "signed in",
    "raid.signedIn": "Signed in",
    "hide.button": "Hide",
    "hide.help": "Hide this service (restore from Show hidden services)",
    "hidden.count": "Hidden services {0}",
    "hidden.help": "Show hidden services and turn any of them back on",
    "hidden.title": "Visible services",
    "hidden.body": "Hidden providers are left out of the HUD, the menu-bar % and the monthly total. Turn any of them back on here.",
    "hidden.badge": "Hidden",
    "logs.apiEquivalent": "API-equivalent from local logs",
    "logs.unpriced": "{0} tokens unpriced",
    "credit.usageReset": "Usage Reset",
    "menu.hideHUD": "Hide HUD",
    "menu.showHUD": "Show HUD",
    "menu.refreshNow": "Refresh now",
    "menu.theme": "Theme",
    "menu.openThemes": "Open Themes Folder…",
    "menu.compact": "Compact",
    "menu.opacity": "Opacity",
    "menu.clickThrough": "Click-through (hold Alt to move · undo here)",
    "menu.language": "Language",
    "lang.english": "English",
    "lang.korean": "한국어",
    "lang.system": "System",
    "menu.visibleServices": "Visible services",
    "menu.resetWindowSize": "Reset window size (auto-fit)",
    "menu.connect": "Connect {0}…",
    "menu.installedOnMac": "Installed on this PC",
    "menu.notFound": "Not found",
    "menu.notInstalled": "not installed",
    "menu.rescan": "Rescan installed tools",
    "menu.moreProviders": "More Providers ({0} found of {1})",
    "menu.extraAccounts": "Extra Accounts ({0})",
    "menu.editAccounts": "Edit accounts.json…",
    "menu.showUnavailable": "Show not-connected providers",
    "menu.addCustom": "Add custom provider…",
    "menu.resetOrder": "Reset Order (drag ≡ on a row to reorder)",
    "menu.claudeResets": "Read Claude reset credits",
    "menu.downloadLogos": "Download Official Logos",
    "menu.removeLogos": "Remove Downloaded Logos",
    "menu.providers": "Providers",
    "menu.chart": "Usage chart (local logs)",
    "menu.devStats": "GitHub PRs & efficiency",
    "menu.saveReceipt": "Save Monthly Receipt (PNG, copied)",
    "menu.warnAt": "Warning at {0}%",
    "menu.criticalAt": "Critical at {0}%",
    "menu.windowReset": "Window reset (from ≥{0}%)",
    "menu.billDue": "Bill due ({0} days before)",
    "menu.billDueOne": "Bill due ({0} day before)",
    "menu.creditExpiry": "Reset credit expiring ({0} days before)",
    "menu.editAlerts": "Edit thresholds (alerts.json)…",
    "menu.notifications": "Notifications",
    "menu.billingStale": "⚠︎ Billing screens need refresh: {0}",
    "menu.calendarExport": "Calendar export ({0} events)…",
    "menu.refreshEvery": "Refresh every",
    "menu.every1": "1 min",
    "menu.every3": "3 min",
    "menu.every5": "5 min",
    "menu.every10": "10 min",
    "menu.launchAtLogin": "Launch at login",
    "menu.quit": "Quit",
    "menu.hideProvider": "Hide — {0}",
}


def _resolve_lang(prefs) -> str:
    if _l10n is not None:
        try:
            return _l10n.resolve_language(prefs.language)
        except Exception:
            pass
    return "ko" if getattr(prefs, "language", "") == "korean" else "en"


class T:
    """App-side l10n facade (Swift `enum T`). Bind prefs once at startup."""
    _prefs: Any = None

    @classmethod
    def bind(cls, prefs) -> None:
        cls._prefs = prefs

    @classmethod
    def lang(cls) -> str:
        return _resolve_lang(cls._prefs) if cls._prefs is not None else "en"

    @classmethod
    def t(cls, key: str, *args) -> str:
        lang = cls.lang()
        if _l10n is not None:
            try:
                return _l10n.text(key, lang, *args)
            except Exception:
                pass
        s = _EN.get(key, key)
        for i, a in enumerate(args):
            s = s.replace("{" + str(i) + "}", str(a))
        return s

    @classmethod
    def clock(cls, dt: Optional[datetime], now: Optional[datetime] = None) -> str:
        if _l10n is not None and dt is not None:
            try:
                return _l10n.clock(dt, cls.lang())
            except Exception:
                pass
        from ..fmt import clock
        return clock(dt, now)

    @classmethod
    def countdown(cls, dt: Optional[datetime], now: Optional[datetime] = None) -> str:
        if _l10n is not None and dt is not None:
            try:
                return _l10n.countdown(dt, cls.lang())
            except Exception:
                pass
        from ..fmt import countdown
        return countdown(dt, now)

    @classmethod
    def detail(cls, raw: str) -> str:
        if _l10n is not None:
            try:
                return _l10n.display_detail(raw, cls.lang())
            except Exception:
                pass
        if raw.startswith("l10n:"):
            return cls.t(raw.split(":", 1)[1])
        if raw.startswith("unpriced:"):
            return cls.t("logs.unpriced", raw[9:])
        return raw

    @classmethod
    def stale(cls, raw: str, now: Optional[datetime] = None) -> str:
        if _l10n is not None:
            try:
                return _l10n.stale_text(raw, cls.lang())
            except Exception:
                pass
        if raw.startswith("cached:"):
            try:
                ts = float(raw[7:])
                return cls.t("stale.cached", cls.clock(datetime.fromtimestamp(ts, tz=timezone.utc), now))
            except ValueError:
                pass
        if raw == "logs":
            return cls.t("stale.logs")
        return raw

    @classmethod
    def credit(cls, raw: str) -> str:
        if _l10n is not None:
            try:
                return _l10n.credit_title(raw, cls.lang())
            except Exception:
                pass
        return _EN.get("credit.usageReset", raw) if raw.strip().lower() in ("usage reset", "사용량 초기화") else raw


# ---------------------------------------------------------------------------
# core.ordering / provider_visibility compatibility

_GOOGLE_FAMILY = {"id": "google", "name": "Google AI", "billing": "antigravity",
                  "members": ["antigravity", "gemini", "gemini-app", "google-ai-credits",
                              "gemini-api", "vertex"]}


def family_of(pid: str) -> Optional[dict]:
    try:
        from ..core.ordering import family_of as _fo  # type: ignore
        f = _fo(pid)
        if f is not None:
            return {"id": getattr(f, "id", ""), "name": getattr(f, "name", ""),
                    "billing": getattr(f, "billingProvider", getattr(f, "billing_provider", "")),
                    "members": list(getattr(f, "members", [])),
                    "key": getattr(f, "key", f"group:{getattr(f, 'id', '')}")}
    except Exception:
        pass
    base = pid.split("@", 1)[0]
    if base in _GOOGLE_FAMILY["members"]:
        return dict(_GOOGLE_FAMILY, key="group:google")
    return None


class RowOrdering:
    """Local port of PhosphorCore RowOrdering (used when core.ordering is absent)."""

    @staticmethod
    def unit_key(pid: str) -> str:
        f = family_of(pid)
        return f["key"] if f else pid

    @staticmethod
    def sort(ids: list, default_order: list, custom: list, name=lambda x: x) -> list:
        try:
            from ..core.ordering import RowOrdering as _RO
            return _RO.sort(ids, default_order, custom, name)
        except Exception:
            pass
        def idx(lst, k):
            return lst.index(k) if k in lst else 1 << 30
        def base(i):
            return i.split("@", 1)[0]
        fams = [_GOOGLE_FAMILY]
        def unit_default(unit):
            f = next((f for f in fams if f"group:{f['id']}" == unit), None)
            if f:
                return min((idx(default_order, m) for m in f["members"]), default=1 << 30)
            return idx(default_order, base(unit))
        def member_default(i):
            f = family_of(i)
            return f["members"].index(base(i)) if f and base(i) in f["members"] else 0
        def sort_key(i):
            ua = RowOrdering.unit_key(i)
            f = family_of(i)
            if f and ua == f["key"]:
                return (idx(custom, ua), unit_default(ua), idx(custom, i), member_default(i), name(i))
            return (idx(custom, ua), unit_default(ua), idx(custom, i), 0, name(i))
        return sorted(ids, key=sort_key)

    @staticmethod
    def moved(keys: list, key: str, to: int) -> list:
        try:
            from ..core.ordering import RowOrdering as _RO
            return _RO.moved(keys, key, to)
        except Exception:
            pass
        out = [k for k in keys if k != key]
        if key not in keys:
            return list(keys)
        out.insert(max(0, min(to, len(out))), key)
        return out

    @staticmethod
    def drop_index(dragged_mid: float, other_mids: list) -> int:
        try:
            from ..core.ordering import RowOrdering as _RO
            return _RO.drop_index(dragged_mid, other_mids)
        except Exception:
            pass
        return sum(1 for m in other_mids if m < dragged_mid)

    @staticmethod
    def merge(custom: list, scope: list) -> list:
        try:
            from ..core.ordering import RowOrdering as _RO
            return _RO.merge(custom, scope)
        except Exception:
            pass
        s = set(scope)
        return list(scope) + [c for c in custom if c not in s]


def hide_provider(prefs, pid: str) -> None:
    try:
        prefs.hide_provider(pid)
        return
    except Exception:
        pass
    prefs.hidden = set(prefs.hidden) | {pid}


def show_provider(prefs, pid: str) -> None:
    try:
        prefs.show_provider(pid)
        return
    except Exception:
        pass
    prefs.hidden = set(prefs.hidden) - {pid}


# ---------------------------------------------------------------------------
# Small helpers

def hex_to_qcolor(hexstr: str, alpha: float = 1.0) -> QColor:
    c = QColor(hexstr or "#FFFFFF")
    if alpha < 1.0:
        c = QColor(c)
        c.setAlphaF(alpha)
    return c


def _cget(c, key, default=None):
    """Credit field access — CreditInfo dataclass or plain dict."""
    if isinstance(c, dict):
        return c.get(key, default)
    return getattr(c, key, default)


def provider_color(info: ProviderInfo, theme: Theme, alpha: float = 1.0) -> QColor:
    return hex_to_qcolor(theme.tint_hex(info.color_hex), alpha)


def css_rgba(c, alpha: float = 1.0) -> str:
    """Qt stylesheet colour: rgba() — Qt does not accept #RRGGBBAA."""
    col = c if isinstance(c, QColor) else QColor(c)
    a = col.alphaF() * alpha
    return f"rgba({col.red()},{col.green()},{col.blue()},{a:.3f})"


_ICON_CACHE: dict[str, Optional[QPixmap]] = {}


def provider_icon(pid: str, size: int = 32) -> Optional[QPixmap]:
    """icon_path PNG → monogram fallback handled by Badge."""
    if pid in _ICON_CACHE:
        return _ICON_CACHE[pid]
    p = icon_path(pid)
    pm: Optional[QPixmap] = None
    try:
        if p.exists():
            img = QPixmap(str(p))
            if not img.isNull():
                pm = img
    except Exception:
        pm = None
    _ICON_CACHE[pid] = pm
    return pm


def reset_icon_cache() -> None:
    _ICON_CACHE.clear()


# ---------------------------------------------------------------------------
# UsageBar — all five styles, custom-painted

class UsageBar(QWidget):
    """Port of UsageBar: capsule | blocks | segments | hairline | health."""

    def __init__(self, percent: float = 0.0, pace: Optional[float] = None,
                 style: str = "capsule", theme: Optional[Theme] = None,
                 tint: Optional[QColor] = None, parent=None):
        super().__init__(parent)
        self.percent = max(0.0, min(100.0, percent))
        self.pace = pace
        self.style = style
        self.theme = theme or Theme()
        self.tint = tint or self.theme.qcolor("fg")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(14 if style == "blocks" else 8)
        self.setMouseTracking(True)
        self._tip = ""

    def set_values(self, percent: float, pace: Optional[float] = None,
                   tint: Optional[QColor] = None) -> None:
        self.percent = max(0.0, min(100.0, percent))
        self.pace = pace
        if tint is not None:
            self.tint = tint
        self.update()

    def _pace_help(self) -> str:
        p = self.pace
        if p is None:
            return ""
        diff = int(round(self.percent - p))
        if diff > 2:
            verdict = T.t("pace.ahead", str(diff))
        elif diff < -2:
            verdict = T.t("pace.under", str(-diff))
        else:
            verdict = T.t("pace.on")
        return T.t("pace.help", str(int(round(p))), str(int(round(self.percent))), verdict)

    def _pace_tick_x(self, w: float) -> Optional[float]:
        if self.pace is None:
            return None
        return w * self.pace / 100.0

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, self.style in ("capsule", "health", "hairline"))
        w, h = self.width(), self.height()
        t = self.theme
        track = t.qcolor("track")
        fg = t.qcolor("fg")
        frac = self.percent / 100.0
        style = self.style

        if style == "blocks":
            cell = 6.1
            n = max(6, int(w / cell))
            f = int(round(frac * n))
            font = QFont("Consolas")
            font.setPixelSize(10)
            font.setStyleHint(QFont.Monospace)
            p.setFont(font)
            p.setPen(QPen(self.tint))
            p.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft,
                       "█" * f + "░" * (n - f))
        elif style == "segments":
            n = 16
            gap = 2.0
            segw = (w - gap * (n - 1)) / n
            f = int(round(frac * n))
            for i in range(n):
                x = i * (segw + gap)
                p.fillRect(QRectF(x, 0, segw, h), self.tint if i < f else track)
        elif style == "hairline":
            pen = QPen(self.tint)
            pen.setWidthF(0.8)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(0.4, 0.4, w - 0.8, h - 0.8))
            fillw = max(0.0, (w - 3.0) * frac)
            if fillw > 0:
                p.fillRect(QRectF(1.5, 1.5, fillw, h - 3.0), self.tint)
        else:  # capsule / health
            rect = QRectF(0, (h - 6) / 2, w, 6)
            path = QPainterPath()
            path.addRoundedRect(rect, 3, 3)
            p.fillPath(path, track)
            fw = max(5.0, w * frac) if frac > 0 else 0.0
            if fw > 0:
                fill = QRectF(rect.x(), rect.y(), min(fw, w), 6)
                fpath = QPainterPath()
                fpath.addRoundedRect(fill, 3, 3)
                if style == "health":
                    grad = QLinearGradient(fill.topLeft(), fill.bottomLeft())
                    grad.setColorAt(0, self.tint)
                    c2 = QColor(self.tint)
                    c2.setAlphaF(0.6)
                    grad.setColorAt(1, c2)
                    p.fillPath(fpath, QBrush(grad))
                else:
                    p.fillPath(fpath, self.tint)

        # pace tick
        tx = self._pace_tick_x(w)
        if tx is not None:
            p.fillRect(QRectF(tx - 0.75, -2, 1.5, h + 4), fg)
        p.end()

    def enterEvent(self, e):
        tip = self._pace_help()
        if tip:
            self._tip = tip
            self.setToolTip(tip)
        super().enterEvent(e)


# ---------------------------------------------------------------------------
# UsageSparkline

class UsageSparkline(QWidget):
    def __init__(self, values: list, tint: Optional[QColor] = None,
                 theme: Optional[Theme] = None, parent=None):
        super().__init__(parent)
        self.values = list(values or [])
        self.tint = tint or QColor("#888888")
        self.theme = theme
        self.setFixedSize(52, 16)
        self.setToolTip(T.t("sparkline.help"))

    def normalize(self) -> list[float]:
        vals = self.values
        if not vals:
            return []
        lo, hi = min(vals), max(vals)
        if len(vals) == 1 or hi - lo < 1e-9:
            return [0.5] * len(vals)
        return [(v - lo) / (hi - lo) for v in vals]

    def paintEvent(self, _e):
        pts = self.normalize()
        if not pts:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        n = len(pts)

        def pt(i, v):
            x = w / 2 if n == 1 else w * i / (n - 1)
            y = h - v * (h - 2) - 1
            return QPointF(x, y)

        fill = QPainterPath()
        line = QPainterPath()
        first = pt(0, pts[0])
        line.moveTo(first)
        fill.moveTo(QPointF(first.x(), h))
        fill.lineTo(first)
        for i in range(1, n):
            q = pt(i, pts[i])
            line.lineTo(q)
            fill.lineTo(q)
        last = pt(n - 1, pts[-1])
        fill.lineTo(QPointF(last.x(), h))
        fill.closeSubpath()

        c = QColor(self.tint)
        c.setAlphaF(0.22)
        p.fillPath(fill, c)
        c2 = QColor(self.tint)
        c2.setAlphaF(0.95)
        pen = QPen(c2)
        pen.setWidthF(1.15)
        p.setPen(pen)
        p.drawPath(line)
        p.end()


# ---------------------------------------------------------------------------
# Badge — icon or monogram

class Badge(QWidget):
    def __init__(self, info: ProviderInfo, theme: Theme, size: float = 18,
                 raid: bool = False, parent=None):
        super().__init__(parent)
        self.info = info
        self.theme = theme
        self.size = int(round(size))
        self.raid = raid
        self.setFixedSize(self.size, self.size)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.size
        pm = provider_icon(self.info.id, s * 2)
        if pm is not None and not pm.isNull():
            # rounded-rect clip
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, s, s), s * 0.25, s * 0.25)
            p.setClipPath(path)
            if self.raid:
                p.fillRect(self.rect(), QColor(0, 0, 0, 153))
            target = pm.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            x = (s - target.width()) / 2
            y = (s - target.height()) / 2
            if self.theme.monochrome:
                # recolor to fg via composition approximation: draw tinted overlay
                p.drawPixmap(int(x), int(y), target)
                overlay = QPixmap(target.size())
                overlay.fill(Qt.transparent)
                op = QPainter(overlay)
                op.setCompositionMode(QPainter.CompositionMode_SrcIn)
                op.fillRect(overlay.rect(), self.theme.qcolor("fg"))
                op.end()
                p.drawPixmap(int(x), int(y), overlay)
            else:
                p.drawPixmap(int(x), int(y), target)
        else:
            tint = hex_to_qcolor(self.theme.tint_hex(self.info.color_hex))
            if self.raid:
                p.fillRect(self.rect(), QColor(0, 0, 0, 153))
            rect = QRectF(0.5, 0.5, s - 1, s - 1)
            path = QPainterPath()
            path.addRoundedRect(rect, s * 0.28, s * 0.28)
            fill = QColor(tint)
            fill.setAlphaF(0.08 if self.theme.monochrome else 0.22)
            p.fillPath(path, fill)
            tc = QColor(tint)
            tc.setAlphaF(0.85 * tc.alphaF())
            pen = QPen(tc)
            pen.setWidthF(1)
            p.setPen(pen)
            p.drawPath(path)
            fs = s * (0.4 if len(self.info.monogram) > 1 else 0.52)
            font = QFont(self.theme.font_family())
            font.setPixelSize(max(6, int(fs)))
            font.setBold(True)
            p.setFont(font)
            p.setPen(tint)
            p.drawText(self.rect(), Qt.AlignCenter, self.info.monogram)
        p.end()


# ---------------------------------------------------------------------------
# StatusDot

class StatusDot(QWidget):
    """Small health dot; `health` is a ProviderHealth-ish object or None."""

    def __init__(self, theme: Theme, health=None, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.health = health
        self.setFixedSize(8, 8)

    def paintEvent(self, _e):
        if self.health is None:
            return
        level = getattr(self.health, "level", None)
        label = getattr(level, "label", "") if level is not None else ""
        # ProviderHealth.level ordering: operational < partialOutage < majorOutage < maintenance?
        bad = str(label).lower() not in ("", "operational", "none")
        color = self.theme.qcolor("danger" if bad else "warn")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(1, 1, 6, 6))
        p.end()


# ---------------------------------------------------------------------------
# TagRow — wrapping badges

class TagRow(QWidget):
    def __init__(self, tags: list, theme: Theme, tint: QColor, parent=None):
        super().__init__(parent)
        self.tags = list(tags or [])
        self.theme = theme
        self.tint = tint
        self._layout_tags()

    def _layout_tags(self):
        # simple flow layout: vertical list of horizontal rows
        self._rows: list[list[QLabel]] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        row_lay = QHBoxLayout()
        row_lay.setSpacing(4)
        row_lay.setContentsMargins(0, 0, 0, 0)
        cur: list[QLabel] = []
        for tag in self.tags:
            lbl = QLabel(tag)
            lbl.setTextFormat(Qt.PlainText)
            f = QFont(self.theme.font_family())
            f.setPixelSize(8)
            lbl.setFont(f)
            lbl.setStyleSheet(
                f"color:{self.theme.color('fg')};background:{css_rgba(self.tint, 0.2)};"
                "border-radius:8px;padding:1px 5px;")
            lbl.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            cur.append(lbl)
            row_lay.addWidget(lbl)
            if len(cur) >= 4:
                wrap = QWidget()
                wrap.setLayout(row_lay)
                self._rows.append(cur)
                lay.addWidget(wrap)
                cur = []
                row_lay = QHBoxLayout()
                row_lay.setSpacing(4)
                row_lay.setContentsMargins(0, 0, 0, 0)
        if cur or not self._rows:
            wrap = QWidget()
            wrap.setLayout(row_lay)
            self._rows.append(cur)
            lay.addWidget(wrap)
        lay.addStretch(1)


# ---------------------------------------------------------------------------
# Popover helper — frameless popup card

class Popover(QFrame):
    """Frameless popup shown near a widget (Qt.Popup ⇒ auto-dismiss)."""

    def __init__(self, content: QWidget, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.ToolTip)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(content)
        self._content = content

    def show_near(self, anchor: QWidget, prefer: str = "right"):
        pos = anchor.mapToGlobal(QPoint(0, anchor.height()))
        self.adjustSize()
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            x, y = pos.x() + 8, pos.y()
            if prefer == "right":
                x = pos.x() + anchor.width() + 8
                y = pos.y()
            if x + self.width() > avail.right():
                x = pos.x() - self.width() - 8
            if y + self.height() > avail.bottom():
                y = max(avail.top(), pos.y() - self.height() - 4)
            self.move(max(avail.left(), x), max(avail.top(), y))
        else:
            self.move(pos)
        self.show()
        self.raise_()


# ---------------------------------------------------------------------------
# AccountCard

class AccountCard(QFrame):
    """Hover card: plan / price / next bill / credits / source footer."""

    def __init__(self, name: str, account, theme: Theme,
                 health=None, logged: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            "QFrame{background:#1C1C1E;border:1px solid #333;border-radius:10px;}")
        self.setFixedWidth(300)
        lay = QVBoxLayout(self)
        lay.setSpacing(7)
        lay.setContentsMargins(12, 12, 12, 12)

        def lbl(text: str, px: int = 11, bold: bool = False,
                color: str = "#FFFFFF"):
            l = QLabel(text)
            l.setTextFormat(Qt.PlainText)
            f = QFont()
            f.setPixelSize(px)
            if bold:
                f.setBold(True)
            l.setFont(f)
            l.setStyleSheet(f"color:{color};background:transparent;")
            l.setWordWrap(True)
            return l

        lay.addWidget(lbl(name, 13, True))

        stale = getattr(account, "stale_text", None) or getattr(account, "staleText", None)
        if stale:
            lay.addWidget(lbl(f"⚠︎ {stale}. Re-read the billing screen to update billing-screens.json.", 11, False, "#FF9F0A"))
        if health is not None:
            lvl = getattr(getattr(health, "level", None), "label", "?")
            summ = getattr(health, "summary", "")
            col = "#FF453A" if str(lvl).lower() not in ("operational", "none", "") else "#FF9F0A"
            lay.addWidget(lbl(f"● {lvl}: {summ}", 11, False, col))

        def field(title: str, value: Optional[str], note: Optional[str]):
            box = QVBoxLayout()
            box.setSpacing(1)
            box.addWidget(lbl(title, 10, False, "#8E8E93"))
            if value:
                box.addWidget(lbl(value, 12, True))
            else:
                box.addWidget(lbl(f"Couldn't read: {note or 'not reported'}", 11, False, "#8E8E93"))
            lay.addLayout(box)

        from_screen = getattr(account, "from_screen", set())
        plan = getattr(account, "plan", None)
        field("Plan", (plan + " *") if plan and "plan" in from_screen else plan,
              getattr(account, "plan_note", None))
        price = getattr(account, "monthly_price", None)
        if price is not None:
            currency = getattr(account, "currency", "USD")
            from ..fmt import amount
            price_s = "Free" if price == 0 else f"{amount(price, currency)} / month"
            if "price" in from_screen:
                price_s += " *"
            field("Monthly price", price_s, getattr(account, "price_note", None))
        else:
            field("Monthly price", None, getattr(account, "price_note", None))
        bill = getattr(account, "next_bill", None)
        if bill is not None:
            from ..fmt import clock
            v = clock(bill) if hasattr(bill, "year") else str(bill)
            if "bill" in from_screen:
                v += " *"
            field("Next bill", v, getattr(account, "bill_note", None))
        else:
            field("Next bill", None, getattr(account, "bill_note", None))

        credits = getattr(account, "credits", []) or []
        credits_box = QVBoxLayout()
        credits_box.setSpacing(2)
        credits_box.addWidget(lbl("Reset & refill credits", 10, False, "#8E8E93"))
        shown = [c for c in credits if not (name == "Grok Bot" and _cget(c, "title") == "Extra usage credit")]
        for c in shown:
            t = _cget(c, "title", "") or ""
            try:
                t = T.credit(t)
            except Exception:
                pass
            exp = _cget(c, "expires")
            exp_s = ""
            if exp is not None:
                from ..fmt import clock
                exp_s = f" · expires {clock(exp) if hasattr(exp, 'year') else exp}"
            credits_box.addWidget(lbl(f"{t} {_cget(c, 'amount', '') or ''}{exp_s}", 12))
        note = getattr(account, "credits_note", None)
        if note:
            credits_box.addWidget(lbl(note, 11, False, "#8E8E93"))
        if not shown and not note:
            credits_box.addWidget(lbl("None", 12))
        lay.addLayout(credits_box)

        if logged:
            lay.addWidget(lbl(logged, 11, False, "#8E8E93"))

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("color:#3A3A3C;")
        lay.addWidget(sep)
        src = getattr(account, "source", "") or ""
        lay.addWidget(lbl(f"Read from: {src}", 10, False, "#8E8E93"))
        checked = getattr(account, "screen_checked_at", None)
        if checked is not None:
            screen_src = getattr(account, "screen_source", None) or "the service's settings screen"
            from ..fmt import clock
            lay.addWidget(lbl(
                f"* from {screen_src} · last checked {clock(checked) if hasattr(checked, 'year') else checked}",
                10, False, "#8E8E93"))


# ---------------------------------------------------------------------------
# HiddenServicesButton + list

class HiddenServicesList(QFrame):
    def __init__(self, theme: Theme, store, prefs, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            "QFrame{background:#1C1C1E;border:1px solid #333;border-radius:10px;}")
        self.setFixedWidth(260)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.setContentsMargins(12, 12, 12, 12)

        def lbl(text, px=11, bold=False, color="#FFFFFF"):
            l = QLabel(text)
            l.setTextFormat(Qt.PlainText)
            f = QFont(); f.setPixelSize(px)
            if bold: f.setBold(True)
            l.setFont(f)
            l.setStyleSheet(f"color:{color};background:transparent;")
            l.setWordWrap(True)
            return l

        lay.addWidget(lbl(T.t("hidden.title"), 12, True))
        lay.addWidget(lbl(T.t("hidden.body"), 10, False, "#8E8E93"))

        snaps = getattr(store, "snapshots", []) or []
        ids = list(dict.fromkeys([s.id for s in snaps] + sorted(prefs.hidden)))
        hidden = set(prefs.hidden)
        for pid in ids:
            on = pid not in hidden
            snap = next((s for s in snaps if s.id == pid), None)
            name = snap.info.name if snap else provider_info_name(pid)
            btn = QPushButton(("✓ " if on else "○ ") + name + ("" if on else f"  · {T.t('hidden.badge')}"))
            btn.setStyleSheet(
                f"QPushButton{{text-align:left;color:{'#FFFFFF' if on else '#8E8E93'};"
                "background:transparent;border:none;padding:2px 0px;}")
            btn.setCursor(Qt.PointingHandCursor)
            pid_c = pid
            btn.clicked.connect(lambda _=False, p=pid_c, o=on: self._toggle(prefs, p, o))
            lay.addWidget(btn)

    def _toggle(self, prefs, pid, was_on):
        if was_on:
            hide_provider(prefs, pid)
        else:
            show_provider(prefs, pid)


class HiddenServicesButton(QPushButton):
    def __init__(self, theme: Theme, store, prefs, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.store = store
        self.prefs = prefs
        self._pop: Optional[Popover] = None
        self.setFlat(True)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self._toggle)
        self.refresh()

    def refresh(self):
        n = len(self.prefs.hidden)
        self.setText(f" {T.t('hidden.count', str(n))}")
        self.setToolTip(T.t("hidden.help"))
        f = QFont()
        f.setPixelSize(9)
        self.setFont(f)
        self.setStyleSheet(f"QPushButton{{color:{self.theme.color('dim')};background:transparent;border:none;}}")

    def _toggle(self):
        if self._pop is not None and self._pop.isVisible():
            self._pop.close()
            self._pop = None
            return
        content = HiddenServicesList(self.theme, self.store, self.prefs)
        self._pop = Popover(content, self)
        self._pop.show_near(self, prefer="right")


def provider_info_name(pid: str) -> str:
    try:
        from ..model import provider_info_lookup
        return provider_info_lookup(pid).name
    except Exception:
        return pid


# ---------------------------------------------------------------------------
# BlinkCursor

class BlinkCursor(QWidget):
    def __init__(self, color: QColor, parent=None):
        super().__init__(parent)
        self.color = color
        self.setFixedSize(6, 11)
        self._on = True
        self._timer = QTimer(self)
        self._timer.setInterval(550)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        self._on = not self._on
        self.update()

    def paintEvent(self, _e):
        if not self._on:
            return
        p = QPainter(self)
        c = QColor(self.color)
        c.setAlphaF(0.9)
        p.fillRect(self.rect(), c)
        p.end()


# ---------------------------------------------------------------------------
# FamilyGroupView

class FamilyGroupView(QWidget):
    """Collapsible group (Google AI family). Members indented under a header."""

    def __init__(self, family: dict, members: list, theme: Theme, compact: bool,
                 prefs, store, parent=None):
        super().__init__(parent)
        self.family = family
        self.members = members
        self.theme = theme
        self.compact = compact
        self.prefs = prefs
        self.store = store
        self._build()

    @property
    def collapsed(self) -> bool:
        return self.family["id"] in set(self.prefs.collapsed_groups)

    def refresh(self):
        while self.layout().count():
            item = self.layout().takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            else:
                try:
                    from shiboken6 import delete as _sdel
                    _sdel(item)
                except Exception:
                    pass
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5 if self.compact else 8)
        lay.addWidget(self._header())
        if self.collapsed:
            summary = " · ".join(_family_summary(m, self.theme) for m in self.members)
            lbl = QLabel(self.theme.display(summary))
            lbl.setTextFormat(Qt.PlainText)
            f = QFont(self.theme.font_family())
            f.setPixelSize(9)
            lbl.setFont(f)
            lbl.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        else:
            # members rendered by views.py via callback registry
            holder = QWidget()
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(12, 0, 0, 0)
            hl.setSpacing(5 if self.compact else 8)
            # left indent rule
            holder.setStyleSheet(
                "border-left:1px solid " + css_rgba(self.theme.color("dim"), 0.25) + ";")
            for m in self.members:
                w = self.store.row_factory(m) if hasattr(self.store, "row_factory") else None
                if w is not None:
                    hl.addWidget(w)
            lay.addWidget(holder)

    def _header(self) -> QWidget:
        row = QWidget()
        row.setStyleSheet("background:transparent;")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        chev = QLabel("▸" if self.collapsed else "▾")
        chev.setTextFormat(Qt.PlainText)
        f = QFont(); f.setPixelSize(9); f.setBold(True)
        chev.setFont(f)
        chev.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
        chev.setCursor(Qt.PointingHandCursor)
        chev.setToolTip("Expand" if self.collapsed else "Collapse")
        fid = self.family["id"]
        chev.mousePressEvent = lambda e, f=fid: self._toggle(f)
        h.addWidget(chev)
        name_lbl = QLabel(self.theme.display(self.family["name"]))
        name_lbl.setTextFormat(Qt.PlainText)
        f2 = QFont(self.theme.font_family())
        f2.setPixelSize(11 if self.compact else 13)
        f2.setBold(True)
        name_lbl.setFont(f2)
        name_lbl.setStyleSheet(f"color:{self.theme.color('fg')};background:transparent;")
        h.addWidget(name_lbl)
        # plan + monthly price from billing account
        account = None
        accounts = getattr(self.store, "accounts", {}) or {}
        account = accounts.get(self.family.get("billing", ""))
        plan = getattr(account, "plan", None) if account else None
        if plan:
            pl = QLabel(self.theme.display(plan))
            pl.setTextFormat(Qt.PlainText)
            f3 = QFont(self.theme.font_family()); f3.setPixelSize(10)
            pl.setFont(f3)
            pl.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
            h.addWidget(pl)
        h.addStretch(1)
        price = getattr(account, "monthly_price", None) if account else None
        if price is not None:
            currency = getattr(account, "currency", "USD")
            from ..fmt import amount
            txt = amount(price, currency) + self.theme.display("/mo")
            pr = QLabel(txt)
            pr.setTextFormat(Qt.PlainText)
            f4 = QFont(self.theme.font_family()); f4.setPixelSize(10); f4.setBold(True)
            pr.setFont(f4)
            pr.setStyleSheet(f"color:{self.theme.color('fg')};background:transparent;")
            h.addWidget(pr)
        return row

    def _toggle(self, fid: str):
        cur = set(self.prefs.collapsed_groups)
        if fid in cur:
            cur.discard(fid)
        else:
            cur.add(fid)
        self.prefs.collapsed_groups = cur
        self.refresh()


def _family_summary(snap, theme: Theme) -> str:
    short = snap.info.name.replace(" (gcloud)", "")
    gauges = getattr(snap, "gauges", []) or []
    if gauges:
        w = max(gauges, key=lambda w: w.used_percent)
        return f"{short} {round(w.used_percent)}%"
    wins = getattr(snap, "windows", []) or []
    if wins and wins[0].amount_text:
        return f"{short} {wins[0].amount_text}"
    return f"{short} –"


# ---------------------------------------------------------------------------
# Raid layout: RaidFrame / RaidGrid / CombatLog

class RaidFrame(QWidget):
    """MMO-style unit frame: HP bar = quota remaining, mana = second window."""

    REVIVE_DURATION = 2.4

    def __init__(self, snap: ProviderSnapshot, theme: Theme, compact: bool,
                 now: datetime, revived_at: Optional[datetime] = None, parent=None):
        super().__init__(parent)
        self.snap = snap
        self.theme = theme
        self.compact = compact
        self.now = now
        self.revived_at = revived_at
        self.setMinimumWidth(160)
        self._pulse_t = 0.0
        self._anim_timer: Optional[QTimer] = None
        self._ensure_anim()

    # -- data ---------------------------------------------------------
    @property
    def gauges(self):
        return [w for w in (self.snap.windows or []) if w.gauged]

    @property
    def primary(self):
        return self.gauges[0] if self.gauges else None

    @property
    def secondary(self):
        return self.gauges[1] if len(self.gauges) > 1 else None

    @property
    def online(self) -> bool:
        return self.primary is not None

    @property
    def hp(self) -> float:
        return self.primary.remaining_percent if self.primary else 0.0

    @property
    def critical(self) -> bool:
        return any(w.used_percent >= 90 for w in (self.snap.windows or []))

    def _doom(self):
        warns = [w.forecast for w in (self.snap.windows or [])
                 if w.forecast and w.forecast.warns_before_reset]
        if not warns:
            return None
        far = datetime.max.replace(tzinfo=timezone.utc)
        return min(warns, key=lambda f: f.hits_limit_at or far)

    def _revive_progress(self) -> Optional[float]:
        if self.revived_at is None:
            return None
        p = (utcnow() - self.revived_at).total_seconds() / self.REVIVE_DURATION
        return p if 0 <= p < 1 else None

    def _recently_revived(self) -> bool:
        if self.revived_at is None:
            return False
        return (utcnow() - self.revived_at).total_seconds() < 30

    def _ensure_anim(self):
        need = (self.critical and self.online) or self._revive_progress() is not None
        if need and self._anim_timer is None:
            self._anim_timer = QTimer(self)
            self._anim_timer.setInterval(33)
            self._anim_timer.timeout.connect(self._tick_anim)
            self._anim_timer.start()
        elif not need and self._anim_timer is not None:
            self._anim_timer.stop()
            self._anim_timer = None
        self.update()

    def _tick_anim(self):
        self._pulse_t += 0.033
        self.update()
        self._ensure_anim()

    # -- painting ------------------------------------------------------
    def sizeHint(self):
        return QSize(176, 44 if self.compact else 66)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.theme
        w, h = self.width(), self.height()
        revive = self._revive_progress()
        pulse = (0.35 + 0.65 * (0.5 + 0.5 * math.sin(self._pulse_t * 2 * math.pi / 1.25))) \
            if (self.critical or revive is not None) else 1.0
        hp_pct = self.hp
        if revive is not None:
            fill_pct = hp_pct * (1 - (1 - min(1, revive / 0.7)) ** 3)
        else:
            fill_pct = hp_pct

        # frame background
        p.fillRect(self.rect(), QColor(0, 0, 0, 102))
        border = t.qcolor("border") if t.border else t.qcolor("dim")
        bc = QColor(border)
        bc.setAlphaF(0.6 * bc.alphaF())
        pen = QPen(bc)
        pen.setWidthF(1)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(0.5, 0.5, w - 1, h - 1))

        # HP bar (top, 24px)
        bar_h = 24
        bar_rect = QRectF(3, 3, w - 6, bar_h)
        p.fillRect(bar_rect, t.qcolor("track"))
        online = self.online
        if online:
            if hp_pct > 50:
                hp_color = t.qcolor("hpHigh")
            elif hp_pct > 20:
                hp_color = t.qcolor("hpMid")
            else:
                hp_color = t.qcolor("hpLow")
            fw = bar_rect.width() * fill_pct / 100.0
            grad = QLinearGradient(bar_rect.topLeft(), bar_rect.bottomLeft())
            grad.setColorAt(0, hp_color)
            c2 = QColor(hp_color); c2.setAlphaF(0.6)
            grad.setColorAt(1, c2)
            p.fillRect(QRectF(bar_rect.x(), bar_rect.y(), fw, bar_h), QBrush(grad))
            if revive is not None:  # golden sweep
                sweep_w = bar_rect.width() * 0.45
                sx = bar_rect.x() + bar_rect.width() * (revive * 1.5 - 0.45)
                sg = QLinearGradient(QPointF(sx, 0), QPointF(sx + sweep_w, 0))
                sg.setColorAt(0, QColor(255, 243, 176, 0))
                sg.setColorAt(0.5, QColor(255, 243, 176, 230))
                sg.setColorAt(1, QColor(255, 243, 176, 0))
                p.fillRect(QRectF(sx, bar_rect.y(), sweep_w, bar_h), QBrush(sg))

        # name + hp% overlay on bar
        f = QFont("Segoe UI")
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        name_col = QColor("#FFFFFF") if online else QColor("#999999")
        p.setPen(name_col)
        name = self.snap.info.name
        badge_pm = provider_icon(self.snap.info.id, 32)
        bx = bar_rect.x() + 5
        p.drawText(QRectF(bx, bar_rect.y(), bar_rect.width() * 0.6, bar_h),
                   Qt.AlignVCenter | Qt.AlignLeft, name)
        hp_txt = f"{round(hp_pct)}%" if online else "—"
        p.drawText(QRectF(bar_rect.x(), bar_rect.y(), bar_rect.width() - 6, bar_h),
                   Qt.AlignVCenter | Qt.AlignRight, hp_txt)

        y = bar_rect.bottom() + 2
        # mana bar
        if not self.compact and self.secondary is not None:
            mana_rect = QRectF(3, y, w - 6, 5)
            p.fillRect(mana_rect, t.qcolor("track"))
            mw = mana_rect.width() * self.secondary.remaining_percent / 100.0
            p.fillRect(QRectF(mana_rect.x(), mana_rect.y(), mw, 5), t.qcolor("mana"))
            y = mana_rect.bottom() + 2

        if not self.compact:
            status_txt, status_col = self._status_text()
            fs = QFont("Georgia")
            fs.setPixelSize(9)
            fs.setBold(True)
            p.setFont(fs)
            p.setPen(status_col)
            p.drawText(QRectF(5, y, w - 10, 12), Qt.AlignVCenter | Qt.AlignLeft, status_txt)
            from ..fmt import countdown
            cd = countdown(self.primary.resets_at if self.primary else None, self.now)
            p.setFont(QFont("Consolas", 9))
            p.setPen(t.qcolor("dim"))
            p.drawText(QRectF(5, y, w - 10, 12), Qt.AlignVCenter | Qt.AlignRight, cd)

        # critical pulse border
        if self.critical and online:
            dc = QColor(t.qcolor("danger"))
            dc.setAlphaF(pulse * dc.alphaF())
            pen2 = QPen(dc)
            pen2.setWidthF(2)
            p.setPen(pen2)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(1, 1, w - 2, h - 2))

        # revive halo + rising cross
        if revive is not None:
            a = 1.0 - revive
            pen3 = QPen(QColor(255, 217, 102, int(255 * a)))
            pen3.setWidthF(2)
            p.setPen(pen3)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(1, 1, w - 2, h - 2))
            p.setFont(QFont("Segoe UI", 16, QFont.Black))
            p.setPen(QColor(255, 233, 138, int(255 * a)))
            cy = (bar_rect.center().y() - 14 * revive)
            p.drawText(QRectF(0, cy - 8, w, 16), Qt.AlignCenter, "✚")

        p.end()

    def _status_text(self):
        t = self.theme
        if not self.online:
            wins = self.snap.windows or []
            if wins and wins[0].amount_text:
                return f"{wins[0].label} {wins[0].amount_text}", t.qcolor("dim")
            if self.snap.state.kind == "idle":
                return T.t("raid.signedIn"), t.qcolor("dim")
            return "Offline", t.qcolor("dim")
        if self._revive_progress() is not None or self._recently_revived():
            return "Resurrected", QColor("#FFD966")
        if any(w.used_percent >= 95 for w in (self.snap.windows or [])):
            return "Exhausted", t.qcolor("danger")
        doom = self._doom()
        if doom is not None and doom.hits_limit_at is not None:
            return T.t("raid.outBy", T.clock(doom.hits_limit_at, self.now)), t.qcolor("warn")
        if all(w.used_percent < 10 for w in (self.snap.windows or [])):
            return "Rested", t.qcolor("hpHigh")
        return self.snap.plan or "", t.qcolor("dim")


class RaidGrid(QWidget):
    def __init__(self, items: list, theme: Theme, compact: bool, now: datetime,
                 revived_at: dict, row_factory=None, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.items = items
        self.compact = compact
        self.now = now
        self.revived_at = revived_at or {}
        self.row_factory = row_factory
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        cols = 2 if len(self.items) > 3 else 1
        gridw = QWidget()
        gl = QHBoxLayout(gridw)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(6)
        for col in range(cols):
            colw = QWidget()
            cl = QVBoxLayout(colw)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(6)
            for i in range(col, len(self.items), cols):
                s = self.items[i]
                frame = RaidFrame(s, self.theme, self.compact, self.now,
                                  self.revived_at.get(s.id))
                cl.addWidget(frame)
            cl.addStretch(1)
            gl.addWidget(colw, 1)
        lay.addWidget(gridw)


class CombatLog(QFrame):
    def __init__(self, line, theme: Theme, parent=None):
        super().__init__(parent)
        self.setStyleSheet("QFrame{background:transparent;}")
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 4, 6, 4)
        h.setSpacing(6)
        from ..fmt import clock
        ts = QLabel(f"[{clock(line.at)}]")
        ts.setTextFormat(Qt.PlainText)
        ts.setStyleSheet(f"color:{theme.color('dim')};background:transparent;")
        f = QFont("Georgia")
        f.setPixelSize(10)
        ts.setFont(f)
        h.addWidget(ts)
        colors = {"info": theme.color("fg"), "heal": "#FFD966",
                  "warn": theme.color("warn"), "danger": theme.color("danger")}
        body = QLabel(line.text)
        body.setTextFormat(Qt.PlainText)
        body.setStyleSheet(f"color:{colors.get(line.kind, theme.color('fg'))};background:transparent;")
        body.setFont(f)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        h.addWidget(body, 1)
        self.setFixedHeight(26)
        self.setStyleSheet(
            "QFrame{background:rgba(0,0,0,110);border:1px solid " +
            (theme.border or "#888888") + "59;}")
