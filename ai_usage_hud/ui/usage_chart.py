"""14-day stacked usage chart — port of UsageChart.swift.

QtCharts is avoided on purpose; this paints tokens / API-equivalent cost per
day stacked by tool with QPainter. Data comes from ``store.logs`` (UsageLogs
port): ``logs.daily`` (DayTotal list), ``logs.snapshot`` (per-source summaries),
``logs.scanning``. All access is defensive — the store may not expose them yet.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..fmt import amount as fmt_amount, clock as fmt_clock
from ..model import provider_info_lookup
from .theme import Theme
from .widgets import T

logger = logging.getLogger("ai_usage_hud.ui.usage_chart")

SOURCES = ["claude", "codex", "gemini", "cline", "roo"]
CHART_HEIGHT = 110


def _day_key(dt: datetime) -> str:
    return dt.astimezone().strftime("%Y-%m-%d")


def _as_dt(v) -> Optional[datetime]:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return None


class UsageChartView(QWidget):
    def __init__(self, store, prefs, theme: Theme, parent=None):
        super().__init__(parent)
        self.store = store
        self.prefs = prefs
        self.theme = theme
        self._chart = _Chart(self)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        sep = QWidget()
        sep.setFixedHeight(1)
        sep.setStyleSheet(
            f"background:{self.theme.css('dim', 0.18)};")
        lay.addWidget(sep)
        lay.addSpacing(2)

        head = QHBoxLayout()
        head.setSpacing(6)
        self._title = QLabel()
        self._title.setTextFormat(Qt.PlainText)
        f = QFont(self.theme.font_family())
        f.setPixelSize(10)
        f.setBold(True)
        self._title.setFont(f)
        self._title.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
        head.addWidget(self._title)
        head.addStretch(1)
        self._toggle = QLabel("tokens" if self.prefs.chart_cost else "cost")
        self._toggle.setTextFormat(Qt.PlainText)
        f2 = QFont(self.theme.font_family())
        f2.setPixelSize(9)
        f2.setBold(True)
        self._toggle.setFont(f2)
        self._toggle.setStyleSheet(
            f"color:{self.theme.color('fg')};background:{self.theme.css('fg', 0.12)};"
            "border-radius:8px;padding:1px 6px;")
        self._toggle.setCursor(Qt.PointingHandCursor)
        self._toggle.mousePressEvent = lambda e: self._flip()
        head.addWidget(self._toggle)
        lay.addLayout(head)

        self._empty = QLabel()
        self._empty.setTextFormat(Qt.PlainText)
        f3 = QFont(self.theme.font_family())
        f3.setPixelSize(9)
        self._empty.setFont(f3)
        self._empty.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
        lay.addWidget(self._empty)

        self._chart.setFixedHeight(CHART_HEIGHT)
        lay.addWidget(self._chart)

        self._legend = QHBoxLayout()
        self._legend.setSpacing(8)
        self._legend.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self._legend)

        sums = QHBoxLayout()
        sums.setSpacing(8)
        self._sum_labels = []
        for label in ("Today", "7D", "30D"):
            box = QHBoxLayout()
            box.setSpacing(3)
            l1 = QLabel(self.theme.display(label))
            l1.setTextFormat(Qt.PlainText)
            l1.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
            l1.setFont(f3)
            l2 = QLabel("")
            l2.setTextFormat(Qt.PlainText)
            f4 = QFont(self.theme.font_family()); f4.setPixelSize(10); f4.setBold(True)
            l2.setFont(f4)
            l2.setStyleSheet(f"color:{self.theme.color('fg')};background:transparent;")
            l3 = QLabel("")
            l3.setTextFormat(Qt.PlainText)
            l3.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
            l3.setFont(f3)
            box.addWidget(l1); box.addWidget(l2); box.addWidget(l3)
            box.addStretch(1)
            sums.addLayout(box)
            self._sum_labels.append((l2, l3))
        lay.addLayout(sums)
        self.refresh()

    def _flip(self):
        self.prefs.chart_cost = not self.prefs.chart_cost
        self.refresh()

    # -- data -----------------------------------------------------------
    def _logs(self):
        return getattr(self.store, "logs", None)

    def _daily_rows(self):
        logs = self._logs()
        daily = getattr(logs, "daily", None) if logs else None
        if not daily:
            return []
        keys = {_day_key(datetime.now(timezone.utc) - timedelta(days=i)) for i in range(14)}
        return [r for r in daily if getattr(r, "day", "") in keys]

    def _sources(self, rows) -> list[str]:
        shown = [s for s in SOURCES if any(getattr(r, "source", "") == s for r in rows)]
        return shown

    def refresh(self):
        cost_mode = bool(self.prefs.chart_cost)
        self._title.setText(self.theme.display(
            "API-equivalent cost · 14 days" if cost_mode else "Tokens · 14 days"))
        self._toggle.setText(self.theme.display("cost" if cost_mode else "tokens"))
        rows = self._daily_rows()
        logs = self._logs()
        scanning = bool(getattr(logs, "scanning", False)) if logs else False
        if not rows:
            self._empty.setText(self.theme.display(
                "Reading local logs… (first scan can take a few minutes)" if scanning
                else "No token usage in local logs yet"))
            self._empty.show()
            self._chart.setVisible(False)
            self._rebuild_legend()
        else:
            self._empty.hide()
            self._chart.setVisible(True)
            self._chart.set_data(rows, self._sources(rows), cost_mode, self.theme)
            self._rebuild_legend()
        # summaries
        for i, days in enumerate((1, 7, 30)):
            total = self._total(days)
            l2, l3 = self._sum_labels[i]
            l2.setText(fmt_amount(total.cost, "usd") if hasattr(total, "cost") else "-")
            l3.setText(_compact(getattr(total, "tokens", 0)))
        self._chart.update()

    def _rebuild_legend(self):
        while self._legend.count():
            item = self._legend.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        rows = self._daily_rows()
        for src in self._sources(rows):
            info = provider_info_lookup(src)
            dot = QLabel("●")
            dot.setTextFormat(Qt.PlainText)
            dot.setStyleSheet(f"color:{self.theme.tint_hex(info.color_hex)};background:transparent;")
            f = QFont(self.theme.font_family()); f.setPixelSize(8)
            dot.setFont(f)
            name = QLabel(self.theme.display(info.name))
            name.setTextFormat(Qt.PlainText)
            name.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
            name.setFont(f)
            self._legend.addWidget(dot)
            self._legend.addWidget(name)
        self._legend.addStretch(1)

    def _total(self, days: int):
        logs = self._logs()
        fn = getattr(logs, "total", None) if logs else None
        if callable(fn):
            try:
                return fn(days)
            except Exception:
                pass
        # fallback: sum daily rows within the window
        rows = self._daily_rows()
        now = datetime.now(timezone.utc).astimezone()
        cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        cost = tokens = 0.0
        for r in rows:
            if getattr(r, "day", "") >= cutoff:
                cost += float(getattr(r, "cost", 0) or 0)
                tokens += float(getattr(r, "tokens", 0) or 0)

        class _S:
            pass
        s = _S(); s.cost = cost; s.tokens = int(tokens); s.unpricedTokens = 0
        return s


def _compact(v: float) -> str:
    from ..fmt import _compact as c
    return c(v)


class _Chart(QWidget):
    """Stacked bars for the last 14 days."""

    LEFT_PAD = 34
    RIGHT_PAD = 6
    BOTTOM_PAD = 16

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list = []
        self.sources: list[str] = []
        self.cost_mode = True
        self.theme: Optional[Theme] = None
        self._days: list[str] = []

    def set_data(self, rows, sources, cost_mode, theme):
        self.rows = list(rows)
        self.sources = list(sources)
        self.cost_mode = cost_mode
        self.theme = theme
        now = datetime.now(timezone.utc).astimezone()
        self._days = [_day_key(now - timedelta(days=i)) for i in range(13, -1, -1)]
        self.update()

    def _value(self, row, source=None) -> float:
        if source is not None and getattr(row, "source", "") != source:
            return 0.0
        return float(getattr(row, "cost" if self.cost_mode else "tokens", 0) or 0)

    def paintEvent(self, _e):
        t = self.theme or Theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        plot_w = w - self.LEFT_PAD - self.RIGHT_PAD
        plot_h = h - self.BOTTOM_PAD
        if plot_w <= 0 or plot_h <= 0 or not self._days:
            p.end()
            return

        # totals per day
        day_totals = []
        for d in self._days:
            tot = sum(self._value(r) for r in self.rows if getattr(r, "day", "") == d)
            day_totals.append(tot)
        maxv = max(day_totals) if day_totals else 0
        if maxv <= 0:
            maxv = 1.0
        # nice ceiling
        import math
        mag = 10 ** math.floor(math.log10(maxv)) if maxv > 0 else 1
        maxv = math.ceil(maxv / mag) * mag if maxv > mag else maxv

        n = len(self._days)
        slot = plot_w / n
        bar_w = max(3.0, slot * 0.62)

        # gridlines + y labels (3)
        p.setPen(QPen(t.qcolor("dim")))
        f_axis = QFont(t.font_family())
        f_axis.setPixelSize(8)
        p.setFont(f_axis)
        for i in range(4):
            frac = i / 3
            y = self.BOTTOM_PAD + plot_h * (1 - frac)
            gc = QColor(t.qcolor("dim"))
            gc.setAlphaF(0.0 if i == 0 else 0.25)
            p.setPen(QPen(gc))
            p.drawLine(QLineF(self.LEFT_PAD, y, self.LEFT_PAD + plot_w, y))
            val = maxv * frac
            txt = ("$" + _compact(val)) if self.cost_mode else _compact(val)
            if self.cost_mode and val != round(val):
                txt = fmt_amount(val, "usd")
            p.setPen(t.qcolor("dim"))
            p.drawText(QRectF(0, y - 6, self.LEFT_PAD - 4, 12),
                       Qt.AlignRight | Qt.AlignVCenter, txt)

        # bars
        for i, d in enumerate(self._days):
            x = self.LEFT_PAD + i * slot + (slot - bar_w) / 2
            y_base = self.BOTTOM_PAD + plot_h
            acc = 0.0
            for src in self.sources:
                v = sum(self._value(r, src) for r in self.rows
                        if getattr(r, "day", "") == d)
                if v <= 0:
                    continue
                bh = plot_h * v / maxv
                info = provider_info_lookup(src)
                col = QColor(t.tint_hex(info.color_hex))
                p.fillRect(QRectF(x, y_base - acc - bh, bar_w, bh), col)
                acc += bh

        # x labels every 3 days (M/d)
        for i, d in enumerate(self._days):
            if i % 3 != 0:
                continue
            x = self.LEFT_PAD + i * slot + slot / 2
            try:
                dt = datetime.strptime(d, "%Y-%m-%d").astimezone()
                lbl = dt.strftime("%m/%d")
            except ValueError:
                lbl = d[5:].replace("-", "/")
            p.setPen(t.qcolor("dim"))
            p.drawText(QRectF(x - slot, self.BOTTOM_PAD + plot_h + 2, slot * 2, 12),
                       Qt.AlignHCenter | Qt.AlignTop, lbl)
        p.end()
