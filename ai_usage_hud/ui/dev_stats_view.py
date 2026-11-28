"""Dev stats strip + hover detail + monthly receipt — port of DevStatsView.swift.

Data: ``store.dev`` (DevStatsService port) exposes ``counts``, ``problem``,
``busy``, ``fx``/``fx_date``; ``store.logs`` gives token totals; ``store.monthly_*``
gives subscription spend. Everything is read defensively.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QVBoxLayout, QWidget)

from ..fmt import amount as fmt_amount, clock as fmt_clock, _compact
from ..paths import support_dir
from .theme import Theme
from .widgets import Popover, T

logger = logging.getLogger("ai_usage_hud.ui.dev_stats_view")


# ---------------------------------------------------------------------------
# Efficiency model (mirror of DevStats.swift Efficiency)

@dataclass
class Efficiency:
    counts: object
    placement_label: str
    placement_tier: str
    days: int
    api_value: float
    tokens: int
    merged: int
    spend_text: str
    spend_usd: Optional[float]
    roi: Optional[float]
    cost_per_pr: Optional[float]
    tokens_per_pr: Optional[float]
    value_per_pr: Optional[float]
    krw_per_usd: Optional[float]

    def money(self, usd: float, store) -> str:
        if self.krw_per_usd and _monthly_sums(store).get("KRW", 0) > 0:
            from ..fmt import amount
            return amount(round(usd * self.krw_per_usd), "KRW")
        return fmt_amount(usd, "usd")


def _monthly_sums(store) -> dict:
    fn = getattr(store, "monthly_sums", None)
    if isinstance(fn, dict):
        return fn
    if callable(fn):
        try:
            return fn() or {}
        except Exception:
            pass
    return {}


def _placement(prs_per_week: float) -> tuple[str, str]:
    try:
        from ..core.dev_stats import PRBenchmark  # type: ignore
        pl = PRBenchmark.place(prs_per_week)
        return getattr(pl, "label", str(pl)), getattr(pl, "tier", "")
    except Exception:
        pass
    # fallback tiers (approximation of LinearB-style bands)
    if prs_per_week >= 8:
        return "Elite", "elite"
    if prs_per_week >= 4:
        return "High", "high"
    if prs_per_week >= 1:
        return "Average", "avg"
    return "Low", "low"


def compute_efficiency(store, dev) -> Optional[Efficiency]:
    counts = getattr(dev, "counts", None)
    if counts is None:
        return None
    placement_label, placement_tier = _placement(
        float(getattr(counts, "prs_per_week", 0) or 0))
    logs = getattr(store, "logs", None)
    covered = 0.0
    try:
        from ..paths import support_file  # noqa
    except Exception:
        pass
    coverage_start = getattr(logs, "coverage_start", None) if logs else None
    if isinstance(coverage_start, datetime):
        covered = (datetime.now(timezone.utc) - coverage_start).total_seconds() / 86400
    days = 30 if covered >= 29.5 else 7
    total = None
    fn = getattr(logs, "total", None) if logs else None
    if callable(fn):
        try:
            total = fn(days)
        except Exception:
            total = None
    api_value = float(getattr(total, "cost", 0) or 0) if total else 0.0
    tokens = int(getattr(total, "tokens", 0) or 0) if total else 0
    merged = int(getattr(counts, "merged30" if days == 30 else "merged7", 0) or 0)
    mt = getattr(store, "monthly_total", None)
    spend_text = getattr(mt, "text", None) or "–"
    sums = _monthly_sums(store)
    fx = getattr(dev, "fx", None) or {}
    spend_usd = None
    if sums:
        try:
            krw = float(fx.get("KRW", 0) or 0)
            usd = float(fx.get("USD", 1) or 1)
            total_usd = sum(v / (krw if k == "KRW" and krw else usd) for k, v in sums.items())
            spend_usd = total_usd
        except Exception:
            spend_usd = None
    denom = spend_usd * days / 30 if spend_usd else None
    roi = (api_value / denom) if denom and denom > 0 else None
    cost_per_pr = (spend_usd / getattr(counts, "merged30", 0)) \
        if spend_usd and getattr(counts, "merged30", 0) else None
    tokens_per_pr = (tokens / merged) if merged else None
    value_per_pr = (api_value / merged) if merged else None
    return Efficiency(
        counts=counts, placement_label=placement_label, placement_tier=placement_tier,
        days=days, api_value=api_value, tokens=tokens, merged=merged,
        spend_text=spend_text, spend_usd=spend_usd, roi=roi,
        cost_per_pr=cost_per_pr, tokens_per_pr=tokens_per_pr,
        value_per_pr=value_per_pr,
        krw_per_usd=float(fx.get("KRW", 0) or 0) or None)


# ---------------------------------------------------------------------------
# Strip widget

class DevStatsStrip(QWidget):
    """Compact strip under the header; hover shows the detail popover."""

    def __init__(self, store, dev, theme: Theme, parent=None):
        super().__init__(parent)
        self.store = store
        self.dev = dev
        self.theme = theme
        self._pop: Optional[Popover] = None
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(350)
        self._hover_timer.timeout.connect(self._show_popover)
        self.setStyleSheet(
            f"background:{theme.css('fg', 0.06)};border-radius:6px;")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(8, 6, 8, 6)
        self._lay.setSpacing(3)
        self.setMouseTracking(True)
        self.refresh()

    def enterEvent(self, e):
        self._hover_timer.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover_timer.stop()
        if self._pop is not None:
            self._pop.close()
            self._pop = None
        super().leaveEvent(e)

    def refresh(self):
        while self._lay.count():
            item = self._lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        dev = self.dev
        problem = getattr(dev, "problem", None)
        busy = bool(getattr(dev, "busy", False))
        e = compute_efficiency(self.store, dev)
        if e is None:
            msg = problem or ("Reading GitHub activity…" if busy else "GitHub activity: waiting for gh")
            lbl = QLabel(self.theme.display(msg))
            lbl.setTextFormat(Qt.PlainText)
            f = QFont(self.theme.font_family()); f.setPixelSize(9)
            lbl.setFont(f)
            lbl.setStyleSheet(f"color:{self.theme.color('dim')};background:transparent;")
            self._lay.addWidget(lbl)
            return
        self._lay.addLayout(self._strip_rows(e))

    def _strip_rows(self, e: Efficiency) -> QVBoxLayout:
        t = self.theme
        c = e.counts
        box = QVBoxLayout()
        box.setSpacing(3)
        box.setContentsMargins(0, 0, 0, 0)

        def row(text: str, px: int = 10, bold: bool = False, color: Optional[str] = None):
            l = QLabel(self.theme.display(text))
            l.setTextFormat(Qt.PlainText)
            f = QFont(t.font_family())
            f.setPixelSize(px)
            if bold:
                f.setBold(True)
            l.setFont(f)
            l.setStyleSheet(f"color:{color or t.color('fg')};background:transparent;")
            return l

        r1 = QHBoxLayout(); r1.setSpacing(6)
        r1.addWidget(row("merged PRs", 10, False, t.color("dim")))
        r1.addWidget(row(f"{getattr(c, 'merged_today', 0)}/{getattr(c, 'merged7', 0)}/{getattr(c, 'merged30', 0)}",
                         10, True))
        r1.addStretch(1)
        tier_col = "#F0D48A" if e.placement_tier == "elite" else t.color("fg")
        r1.addWidget(row(e.placement_label, 9, True, tier_col))
        box.addLayout(r1)

        r2 = QHBoxLayout(); r2.setSpacing(6)
        r2.addWidget(row("commits", 10, False, t.color("dim")))
        r2.addWidget(row(f"{getattr(c, 'commits7', 0)}/{getattr(c, 'commits30', 0)}", 10, True))
        r2.addStretch(1)
        if e.roi is not None:
            r2.addWidget(row(f"ROI {e.roi:.0f}x" if e.roi >= 10 else f"ROI {e.roi:.1f}x", 10, True))
        if e.cost_per_pr is not None:
            r2.addWidget(row(f"{e.money(e.cost_per_pr, self.store)}/PR", 10, False, t.color("dim")))
        box.addLayout(r2)

        r3 = QHBoxLayout(); r3.setSpacing(6)
        pw = float(getattr(c, "prs_per_week", 0) or 0)
        cw = float(getattr(c, "commits_per_week", 0) or 0)
        r3.addWidget(row(f"velocity {pw:.1f} PR/wk · {round(cw)} commits/wk", 9, False, t.color("dim")))
        r3.addStretch(1)
        if e.tokens_per_pr is not None:
            r3.addWidget(row(f"{_compact(e.tokens_per_pr)} tok/PR", 9, False, t.color("dim")))
        box.addLayout(r3)
        return box

    def _show_popover(self):
        e = compute_efficiency(self.store, self.dev)
        if e is None:
            return
        content = _DetailCard(e, self.store, self.dev, self.theme)
        self._pop = Popover(content, self)
        self._pop.show_near(self, prefer="right")


class _DetailCard(QFrame):
    def __init__(self, e: Efficiency, store, dev, theme: Theme, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            "QFrame{background:#1C1C1E;border:1px solid #333;border-radius:10px;}")
        self.setFixedWidth(340)
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        lay.setContentsMargins(12, 12, 12, 12)
        c = e.counts

        def lbl(text, px=9, bold=False, color="#FFFFFF", wrap=True):
            l = QLabel(text)
            l.setTextFormat(Qt.PlainText)
            f = QFont(theme.font_family())
            f.setPixelSize(px)
            if bold:
                f.setBold(True)
            l.setFont(f)
            l.setStyleSheet(f"color:{color};background:transparent;")
            if wrap:
                l.setWordWrap(True)
            return l

        lay.addWidget(lbl(f"GitHub · {getattr(c, 'login', '?')}", 12, True))

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)
        rows = [("", "today", "7D", "30D"),
                ("PRs merged", str(getattr(c, "merged_today", 0)), str(getattr(c, "merged7", 0)), str(getattr(c, "merged30", 0))),
                ("PRs opened", str(getattr(c, "opened_today", 0)), str(getattr(c, "opened7", 0)), str(getattr(c, "opened30", 0))),
                ("Commits (GitHub)", str(getattr(c, "commits_today", 0)), str(getattr(c, "commits7", 0)), str(getattr(c, "commits30", 0)))]
        for r, row in enumerate(rows):
            for col, val in enumerate(row):
                l = lbl(val, 9, r == 0, theme.color("dim") if r == 0 else "#FFFFFF", wrap=False)
                if r == 0 and col > 0:
                    l.setStyleSheet(f"color:{theme.color('dim')};background:transparent;")
                grid.addWidget(l, r, col)
        lay.addLayout(grid)

        l7 = getattr(c, "local_commits7", None)
        l30 = getattr(c, "local_commits30", None)
        if l7 is not None and l30 is not None:
            nrepos = getattr(c, "local_repos", 0) or 0
            lay.addWidget(lbl(f"Local git commits (your email, {nrepos} repos, not deduped with GitHub): 7D {l7} · 30D {l30}", 9, False, theme.color("dim")))

        self._weekly(lay, "Merged PRs / week", getattr(c, "merged_weeks", []) or [], lbl, theme)
        self._weekly(lay, "Commits / week", getattr(c, "commit_weeks", []) or [], lbl, theme)
        lay.addWidget(_sep())

        lay.addWidget(lbl(f"Efficiency ({e.days}D local logs)", 10, True))
        lay.addWidget(_kv("API-equivalent value",
                          fmt_amount(e.api_value, "usd") + f" · {_compact(e.tokens)} tokens", lbl, theme))
        lay.addWidget(_kv("Subscriptions / month", e.spend_text +
                          (f" ≈ {fmt_amount(e.spend_usd, 'usd')}" if e.spend_usd else ""), lbl, theme))
        if e.roi is not None:
            lay.addWidget(_kv("Subscription ROI", f"{e.roi:.1f}x (value ÷ {e.days}/30 of monthly spend)", lbl, theme))
        if e.cost_per_pr is not None:
            lay.addWidget(_kv("Cost per merged PR", e.money(e.cost_per_pr, store) + " (monthly spend ÷ 30D PRs)", lbl, theme))
        if e.value_per_pr is not None:
            lay.addWidget(_kv("API value per PR", fmt_amount(e.value_per_pr, "usd"), lbl, theme))
        if e.tokens_per_pr is not None:
            lay.addWidget(_kv("Tokens per PR", _compact(e.tokens_per_pr), lbl, theme))
        lay.addWidget(_sep())

        lay.addWidget(lbl(f"{e.placement_label} · {getattr(c, 'prs_per_week', 0):.1f} merged PRs/week", 10, True))
        lay.addWidget(lbl("Not a live leaderboard. GitHub counts via gh api.", 8, False, theme.color("dim")))
        fx_date = getattr(dev, "fx_date", None)
        fetched = getattr(c, "fetched_at", None)
        fetched_s = fmt_clock(fetched) if isinstance(fetched, datetime) else ""
        fx_s = f" ({fx_date})" if fx_date else ""
        lay.addWidget(lbl(f"FX: open.er-api.com{fx_s}. Updated {fetched_s}.", 8, False, theme.color("dim")))

    def _weekly(self, lay, title, weeks, lbl, theme):
        weeks = list(weeks or [])
        maxv = max(1, max(weeks) if weeks else 1)
        box = QVBoxLayout()
        box.setSpacing(2)
        box.addWidget(lbl(title + " (oldest → newest)", 8, False, theme.color("dim")))
        row = QHBoxLayout()
        row.setSpacing(4)
        row.setAlignment(Qt.AlignLeft)
        for v in reversed(weeks[-12:]):
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(lbl(str(v), 8, False, "#FFFFFF", wrap=False))
            bar = QLabel()
            bar.setTextFormat(Qt.PlainText)
            bar.setFixedSize(34, max(2, int(22 * v / maxv)))
            bar.setStyleSheet("background:#FFFFFF99;border-radius:2px;")
            col.addWidget(bar, 0, Qt.AlignHCenter)
            row.addLayout(col)
        box.addLayout(row)
        lay.addLayout(box)


def _sep() -> QFrame:
    s = QFrame()
    s.setFrameShape(QFrame.HLine)
    s.setStyleSheet("color:#3A3A3C;")
    return s


def _kv(k: str, v: str, lbl, theme):
    row = QHBoxLayout()
    row.setSpacing(6)
    l1 = lbl(k, 9, False, theme.color("dim"), wrap=False)
    l2 = lbl(v, 9, False, "#FFFFFF")
    l2.setAlignment(Qt.AlignRight)
    row.addWidget(l1)
    row.addWidget(l2, 1)
    w = QWidget()
    w.setLayout(row)
    return w


# ---------------------------------------------------------------------------
# Receipt

def save_receipt(store) -> Optional[str]:
    """Render a monthly-receipt card to PNG under support_dir()/receipts and copy it."""
    e = compute_efficiency(store, getattr(store, "dev", None))
    if e is None:
        logger.info("receipt skipped: no efficiency data")
        return None
    counts = e.counts
    lines = [
        f"AI USAGE HUD · {getattr(counts, 'login', '?')} · last 30 days",
        f"PRs merged {getattr(counts, 'merged30', 0)} · opened {getattr(counts, 'opened30', 0)} · commits {getattr(counts, 'commits30', 0)}",
        f"Velocity {getattr(counts, 'prs_per_week', 0):.1f} PRs/wk · {round(float(getattr(counts, 'commits_per_week', 0) or 0))} commits/wk",
        f"API-equivalent value ({e.days}D logs) {fmt_amount(e.api_value, 'usd')} · {_compact(e.tokens)} tokens",
        f"Subscriptions {e.spend_text}/mo",
    ]
    if e.roi is not None:
        lines.append(f"ROI {e.roi:.1f}x")
    if e.cost_per_pr is not None:
        lines.append(e.money(e.cost_per_pr, store) + "/PR")
    lines.append(f"{e.placement_label} vs LinearB 2026 merge-frequency benchmark")
    text = "\n".join(lines)

    card = QWidget()
    card.setStyleSheet("background:#000000;")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(20, 20, 20, 20)
    lay.setSpacing(6)
    for i, line in enumerate(lines):
        l = QLabel(line)
        l.setTextFormat(Qt.PlainText)
        f = QFont("Consolas")
        f.setPixelSize(15 if i == 0 else 12)
        if i == 0:
            f.setBold(True)
        l.setFont(f)
        l.setStyleSheet("color:#00FF41;background:transparent;")
        lay.addWidget(l)
    card.adjustSize()
    pm = card.grab()

    outdir = support_dir() / "receipts"
    try:
        outdir.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.exception("cannot create receipts dir")
        return None
    path = outdir / f"ai-usage-hud-{datetime.now():%Y-%m}.png"
    try:
        pm.save(str(path), "PNG")
    except Exception:
        logger.exception("receipt save failed")
        return None
    try:
        QGuiApplication.clipboard().setText(text)
        QGuiApplication.clipboard().setImage(pm.toImage())
    except Exception:
        pass
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(outdir)))
    except Exception:
        pass
    logger.info("receipt saved to %s", path)
    return str(path)
